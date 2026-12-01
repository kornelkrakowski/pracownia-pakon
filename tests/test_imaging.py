import struct
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import imagecodecs
from PIL import Image
import tifffile

import imaging


class ImagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write_tiff(self, name, array):
        path = self.folder / name
        tifffile.imwrite(path, array, photometric="rgb" if array.ndim == 3 else "minisblack")
        return path

    def test_positive_round_trip_retains_sub_byte_precision_and_geometry(self):
        frame = np.arange(77 * 100 * 3, dtype="uint16").reshape(77, 100, 3)
        path = self.write_tiff("original.tif", frame)
        out = self.folder / "export.tif"
        crop = [11, 7, 68, 50]
        settings = {"rotation": 90, "flip": True}
        imaging.export_frame(path, out, crop, settings)
        expected = np.rot90(frame[7:57, 11:79], -1)[:, ::-1]
        np.testing.assert_array_equal(tifffile.imread(out), expected)
        preview = imaging.render_preview(path, crop, settings)
        np.testing.assert_array_equal(np.asarray(preview), np.rint(expected / 257).astype("uint8"))

    def test_negative_profiles_and_zones_share_export_pipeline(self):
        ramp = np.linspace(600, 55000, 240, dtype="uint16")[None, :, None]
        rgb = np.tile(ramp, (63, 1, 3))
        rgb[:, :, 2] //= 3
        path = self.write_tiff("negative.tif", rgb)
        out = self.folder / "export.tif"
        profiles = {}
        for process in ("c41", "ecn2", "bw"):
            settings = {"process": process}
            profiles[process] = np.asarray(imaging.render_preview(path, settings=settings))
            self.assertGreater(int(profiles[process][30, 1, 0]), int(profiles[process][30, 235, 0]))
        self.assertFalse(np.array_equal(profiles["c41"], profiles["ecn2"]))
        np.testing.assert_array_equal(profiles["bw"][:, :, 0], profiles["bw"][:, :, 2])
        settings = {"process": "c41", "exposure": .3, "contrast": 5, "warmth": -20,
                    "zones": {"midtones": {"red": 8}}, "saturation": 7}
        imaging.export_frame(path, out, settings=settings)
        proof = np.asarray(imaging.render_preview(path, settings=settings)).astype("int16")
        quantized = np.rint(tifffile.imread(out) / 257).astype("int16")
        self.assertLessEqual(np.max(np.abs(proof - quantized)), 1)

    def test_auto_detection_in_both_directions_and_for_three_aspect_ratios(self):
        rng = np.random.default_rng(8)
        for width in (75, 150, 271):
            ribbon = np.full((100, 4 * (width + 4) + 4, 3), 237, dtype="uint8")
            expected = []
            for i in range(4):
                start = (width + 4) * i + 4
                ribbon[:, start:start + width] = rng.integers(20, 200, (100, width, 3), dtype="uint8")
                expected.append([start, 0, width, 100])
            for vertical in (False, True):
                path = self.write_tiff("roll.tif", ribbon.swapaxes(0, 1) if vertical else ribbon)
                frames = imaging.detect_frames(path)
                expected_rects = [[y, x, h, w] for x, y, w, h in expected] if vertical else expected
                self.assertEqual(frames, expected_rects)

    def test_unmarked_ribbon_only_divides_on_explicit_format(self):
        path = self.write_tiff("strip.tif", np.full((100, 600, 3), 90, dtype="uint8"))
        self.assertEqual(imaging.detect_frames(path), [[0, 0, 600, 100]])
        self.assertEqual(len(imaging.detect_frames(path, "full")), 4)
        self.assertEqual(len(imaging.detect_frames(path, "half")), 8)

    def test_registered_ir_and_flat_corrections(self):
        frame = np.full((60, 60, 3), 32000, dtype="uint16")
        frame[27:30, 27:30] = 400
        ir = np.full(frame.shape[:2], 56000, dtype="uint16")
        ir[27:30, 27:30] = 400
        path = self.write_tiff("frame.tif", frame)
        infrared = self.write_tiff("ir.tif", ir)
        corrected = np.asarray(imaging.render_preview(path, settings={"ir_path": str(infrared), "dust": 60}))
        self.assertEqual(int(corrected[28, 28, 0]), int(corrected[17, 17, 0]))
        reference = np.linspace(.65, 1.0, 60)[None, :, None]
        flat = self.write_tiff("flat.tif", np.uint16(np.ones_like(frame) * reference * 60000))
        shaded = self.write_tiff("shaded.tif", np.uint16(frame * reference))
        even = np.asarray(imaging.render_preview(shaded, settings={"flat_path": str(flat)}))
        self.assertLessEqual(int(np.ptp(even[5, :, 0])), 1)

    def test_planar_raw_and_binary_ppm_retain_channels(self):
        frame = np.arange(300, dtype="uint16").reshape(10, 10, 3) * 313
        for fmt in ("raw", "ppm"):
            with self.subTest(fmt=fmt):
                path = self.folder / ("scan." + fmt)
                if fmt == "raw":
                    path.write_bytes(struct.pack("<4I", 16, 10, 10, 48) + frame.transpose(2, 0, 1).astype("<u2").tobytes())
                else:
                    path.write_bytes(b"P6\n# scanner\n10 10\n65535\n" + frame.astype(">u2").tobytes())
                out = self.folder / "export.tif"
                self.assertEqual(imaging.inspect_image(path), (10, 10))
                imaging.export_frame(path, out)
                np.testing.assert_array_equal(tifffile.imread(out), frame)

    def test_recorded_f135_stream_marker_and_three_ccd_lines(self):
        height, travel = 1000, 88
        lines = travel + 8
        rng = np.random.default_rng(6)
        scene = rng.integers(0, 32000, (height, travel, 3), dtype="uint16") * 2
        for has_ir in (True, False):
            stride = height * (4 if has_ir else 3)
            wire = np.zeros((lines, stride), dtype="<u2")
            for c in range(3):
                wire[4 * c:4 * c + travel, c:height * 3:3] = scene[:, :, c].T
            wire[:, 0] |= 1
            if has_ir:
                wire[:, height * 3:] = 45000
            path = self.folder / "roll.raw"
            # USB capture starts partway into the previous line.
            path.write_bytes(np.zeros(53, dtype="<u2").tobytes() + wire.tobytes())
            path.with_suffix(".raw.flat.json").write_text(json.dumps({"row_samples": stride, "ir_lane": has_ir}))
            self.assertEqual(imaging.inspect_image(path), (travel, height))
            out = self.folder / "decoded.tif"
            imaging.export_frame(path, out)
            np.testing.assert_array_equal(tifffile.imread(out), scene)
            wire[:, 7] |= 1
            path.write_bytes(wire.tobytes())
            with self.assertRaisesRegex(ValueError, "znacznika fazy"):
                imaging.inspect_image(path)

    def test_rgb16_png_lzw_tiff_and_wide_gamut_profile(self):
        pixels = (np.arange(4800, dtype="uint16").reshape(40, 40, 3) * 11)
        output = self.folder / "export.tif"
        png = self.folder / "16bit.png"
        png.write_bytes(imagecodecs.png_encode(pixels))
        imaging.export_frame(png, output)
        np.testing.assert_array_equal(tifffile.imread(output), pixels)
        lzw = self.folder / "compressed.tif"
        tifffile.imwrite(lzw, pixels, photometric="rgb", compression="lzw")
        imaging.export_frame(lzw, output)
        np.testing.assert_array_equal(tifffile.imread(output), pixels)
        profile = imagecodecs.cms_profile("linearrgb")
        tifffile.imwrite(lzw, pixels, photometric="rgb", compression="lzw", iccprofile=profile)
        imaging.export_frame(lzw, output)
        converted = tifffile.imread(output)
        expected = imagecodecs.cms_transform(pixels, profile, imaging.SRGB, colorspace="rgb", outcolorspace="rgb")
        self.assertLessEqual(np.max(abs(converted.astype(int) - expected.astype(int))), 2)
        self.assertFalse(np.array_equal(converted, pixels))

    def test_jpeg_export_and_bad_crop_leave_source_intact(self):
        path = self.write_tiff("scan.tif", np.full((37, 53, 3), 32000, dtype="uint16"))
        out = self.folder / "test.jpg"
        imaging.export_frame(path, out)
        with Image.open(out) as photo:
            self.assertEqual(photo.size, (53, 37))
            self.assertEqual(photo.format, "JPEG")
        before = out.read_bytes()
        with self.assertRaises(ValueError):
            imaging.export_frame(path, out, [3, 3, 60, 40])
        self.assertEqual(out.read_bytes(), before)
        with self.assertRaises(ValueError):
            imaging.export_frame(path, path)


if __name__ == "__main__":
    unittest.main()
