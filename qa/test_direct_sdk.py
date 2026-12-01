"""Offline x86 OEM dispatcher and saved-frame checks; no COM device creation or scan."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scanner_backend as sdk


@unittest.skipUnless(os.name == "nt", "Windows x86 TLX type library")
class DirectSdkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sdk._installation()[-1]:
            raise unittest.SkipTest("OEM SDK unavailable")
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        cls.binary, cls.interop = sdk._build(cls.work.name)

    def invoke(self, *args):
        return subprocess.run([self.binary, self.interop, *args], encoding="utf-8", capture_output=True, timeout=30)

    def event(self, operation, mask, rc=0):
        result = self.invoke("--check-event", operation, mask)
        self.assertEqual(result.returncode, rc, result.stdout)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_information_and_clean_warning_on_same_callback(self):
        events = self.event("13", "48000000")
        self.assertEqual([e.get("phase") for e in events], ["scanning", None])
        self.assertFalse(events[0]["notice"])
        self.assertTrue(events[1]["notice"])
        self.assertIn("HARDWARE_CB_CLEANING_REQUIRED", events[1]["message"])
        self.assertEqual(events[1]["code"], "0x48000000")

    def test_real_fault_does_not_disappear_among_warnings(self):
        events = self.event("13", "48000010", rc=1)
        self.assertEqual(events[0]["type"], "error")
        self.assertIn("HARDWARE_CB_MOTOR_FAULT", events[0]["message"])
        self.assertEqual(self.event("15", "00000800", rc=1)[0]["type"], "error")

    def test_dx_and_framing_can_continue(self):
        event, = self.event("scan", "00000303")
        for code in ("SCANW_DX_BAD", "SCANW_FILM_PRODUCT_AND_SPECIFIER_BAD", "SCANW_FRAMING_IN_MIDDLE", "SCANW_FRAMING_AT_END"):
            self.assertIn(code, event["message"])
        self.assertTrue(event["notice"])
        self.assertEqual(self.event("scan", "00000000"), [])

    def test_calibration_cache_respects_oem_settings_and_serial(self):
        compiler = sdk._installation()[2]
        probe = Path(self.work.name) / "CalibrationCacheProbe.exe"
        stage = Path(__file__).resolve().parents[1]
        compiled = subprocess.run([compiler, "/nologo", "/platform:x86", "/main:CalibrationCacheProbe",
                                   "/reference:System.Web.Extensions.dll", "/reference:" + str(self.interop),
                                   "/out:" + str(probe), stage / "scanner_tlx.cs", stage / "qa" / "DirectCalibrationProbe.cs"],
                                  capture_output=True, timeout=30)
        self.assertEqual(compiled.returncode, 0, compiled.stdout)
        # This isolated harness has no assembly-resolve handler like production Main.
        import shutil
        shutil.copy2(self.interop, probe.parent / self.interop.name)
        result = subprocess.run([probe], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"verified serial", result.stdout)

    def test_buffered_save_uses_absolute_extensionless_path_and_only_retries_117(self):
        compiler = sdk._installation()[2]
        stage = Path(__file__).resolve().parents[1]
        probe = Path(self.work.name) / "DirectBufferedSaveProbe.exe"
        compiled = subprocess.run([compiler, "/nologo", "/platform:x86", "/main:DirectBufferedSaveProbe",
                                   "/reference:System.Web.Extensions.dll", "/reference:" + str(self.interop),
                                   "/out:" + str(probe), stage / "scanner_tlx.cs", stage / "qa" / "DirectBufferedSaveProbe.cs"],
                                  capture_output=True, timeout=30)
        self.assertEqual(compiled.returncode, 0, compiled.stdout)
        import shutil
        shutil.copy2(self.interop, probe.parent / self.interop.name)
        with tempfile.TemporaryDirectory(prefix="TLX test ") as destination:
            result = subprocess.run([probe, destination], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"Buffered save verified", result.stdout)

    def test_lamp_hold_uses_f235_family_and_obeys_idle_cancel_and_error_paths(self):
        compiler = sdk._installation()[2]
        stage = Path(__file__).resolve().parents[1]
        probe = Path(self.work.name) / "DirectLampProbe.exe"
        compiled = subprocess.run([compiler, "/nologo", "/platform:x86", "/main:DirectLampProbe",
                                   "/reference:System.Web.Extensions.dll", "/reference:" + str(self.interop),
                                   "/out:" + str(probe), stage / "scanner_tlx.cs", stage / "qa" / "DirectLampProbe.cs"],
                                  capture_output=True, timeout=30)
        self.assertEqual(compiled.returncode, 0, compiled.stdout)
        import shutil
        shutil.copy2(self.interop, probe.parent / self.interop.name)
        result = subprocess.run([probe], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"Passed lamp policy", result.stdout)

    def test_whole_strip_must_exist_before_release(self):
        # One uncompressed 2x2 greyscale strip in a classic TIFF.
        path = Path(self.work.name) / "frame.tif"
        body = 8 + 2 + 9 * 12 + 4
        tags = [(256, 4, 2), (257, 4, 2), (258, 3, 8), (259, 3, 1),
                (262, 3, 1), (273, 4, body), (277, 3, 1), (278, 4, 2), (279, 4, 4)]
        header = b"II" + struct.pack("<HIH", 42, 8, len(tags))
        image = header + b"".join(struct.pack("<HHII", k, t, 1, n) for k, t, n in tags) + b"\0" * 4 + b"\xff" * 4
        path.write_bytes(image)
        self.assertEqual(self.invoke("--verify-tiff", path).returncode, 0)
        for broken in (image[:8], image[:-1], image[:8] + b"\xff" * 12):
            path.write_bytes(broken)
            self.assertEqual(self.invoke("--verify-tiff", path).returncode, 1)


if __name__ == "__main__":
    unittest.main()
