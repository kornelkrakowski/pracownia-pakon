"""Offline regression tests for DX failures, stable subsets and portable filenames."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import tifffile

from frame_numbering import clean_edge_name, clean_edge_number, edge_label, export_stems, is_dx_error
from workstation import BASE_SETTINGS, Workstation


class TestFrameNumbers(unittest.TestCase):
    def test_oem_legacy_failure_names_and_valid_lab_labels(self):
        for value in ("DX_ERROR", " dx ErRoR ", "dX _ Error", "DX_ERROR (2)", "001_DX_ERROR-5",
                      "klatka-Dx.Error-4", "DX Error_003", "DX Error (2) (3)"):
            with self.subTest(value=value):
                self.assertTrue(is_dx_error(value))
                self.assertIsNone(clean_edge_name(value))
        for value in ("", " ?", "N/A", "UNKNOWN", "-2147483648", "−1", "19999999", None):
            self.assertIsNone(clean_edge_name(value))
        for label in ("00", "00A", "0A", "12A", "S", "SA", "1/2", "1A / 2", "DX Error in laboratory"):
            self.assertEqual(clean_edge_name("  " + label + "  "), label)
        for value in (False, None, 2.5, 2000, -7, "-2147483648", "10000000000"):
            self.assertIsNone(clean_edge_number(value))
        self.assertEqual([clean_edge_number(v) for v in ("-6", "-1", 0, "003", " +1999 ")],
                         [-6, -1, 0, 3, 1999])
        self.assertEqual(edge_label({"edge_name":"00A", "edge_number":-1}), "00A")
        for value, label in ((0, "0"), ("1", "0A"), (2, "1"), (3, "1A"), (69, "34A"),
                             (1999, "999A"), (-2, None), (-2147483648, None)):
            self.assertEqual(edge_label({"edge_name":"DX_ERROR", "edge_number":value}), label)

    def test_preserve_other_native_labels_after_sanitizing_and_casefolding(self):
        dx = ["12/A", "12:A", "12_a", "12_A-2", "DX_ERROR"]
        frames = [{"id": str(i), "name": label, "dx": {"edge_name": label}} for i, label in enumerate(dx)]
        numbers = export_stems(frames, "edge")
        self.assertEqual(list(numbers.values()), ["klatka-12_A","klatka-12_A-3","klatka-12_a-4","klatka-12_A-2","n05"])
        self.assertEqual(export_stems(frames, "order")["4"], "n05")


class TestExportNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "output"
        self.output.mkdir()
        self.station = Workstation(self.root / "state")
        self.addCleanup(self.station.close)
        self.old = self.root / "stary.pakon"
        records = []
        labels = [("DX_ERROR", -2147483648), ("  12A  ", 99), ("12a", None),
                  (" dx ErRoR (2) ", "-1"), (None, 3), ("−2", -3)]
        for n, (edge, half_frame) in enumerate(labels, 1):
            folder = self.root / str(n)
            folder.mkdir()
            image = folder / "DX_ERROR.tif"
            tifffile.imwrite(image, np.full((6, 8, 3), n * 2000, np.uint16), photometric="rgb")
            records.append({"name": "DX_ERROR", "source": f"{n}/DX_ERROR.tif",
                            "crop": [0,0,8,6], "settings": BASE_SETTINGS,
                            "dx":{"edge_name":edge, "edge_number":half_frame}})
        self.old.write_text(json.dumps({"type":"pracownia-pakon","version":1,"name":"Negatyw","frames":records}), encoding="utf-8")
        self.original = self.old.read_bytes()
        self.station.open(str(self.old))
        self.roll_id = self.station.album.active_id
        self.ids = [f["id"] for f in self.station.frames]
        self.opts = {"directory":str(self.output), "format":"tiff", "numbering":"edge"}

    def roll(self, ids, **extra):
        return list(map(Path, self.station.export({**self.opts, "ids":ids, **extra})))

    def test_export_whole_roll_and_single_non_first_from_legacy_without_resaving(self):
        expected = ["n01.tif", "klatka-12A.tif", "klatka-12a-2.tif", "n04.tif", "klatka-1A.tif", "n06.tif"]
        paths = self.roll(self.ids)
        self.assertEqual([p.name for p in paths], expected)
        for n, p in enumerate(paths, 1):
            self.assertEqual(int(tifffile.imread(p)[0,0,0]), n*2000)
        second = self.output / "subset"
        second.mkdir()
        for i in [3,2,4,0]:
            chosen = self.roll([self.ids[i]],directory=str(second))[0]
            self.assertEqual(chosen.name, expected[i])
        self.assertEqual(self.old.read_bytes(), self.original)
        order_names = self.roll(self.ids, numbering="order",directory=str(second))
        self.assertTrue(all("dx_error" not in p.name.casefold() for p in order_names))

    def test_existing_files_casefolded_and_original_names_kept_for_other_frames(self):
        for name in ("KLATKA-12a.TIF","KLATKA-12a-3.TIF","N04.TiF"):
            (self.output / name).write_bytes(b"existing file")
        paths = self.roll([self.ids[1], self.ids[2], self.ids[3]])
        self.assertEqual([p.name for p in paths], ["klatka-12A-4.tif","klatka-12a-2.tif","n04-2.tif"])
        original = {p: p.read_bytes() for p in self.output.iterdir()}
        again = self.roll([self.ids[3], self.ids[1], self.ids[2]])
        self.assertEqual(len(set(again)), 3)
        self.assertTrue(set(again).isdisjoint(original))
        self.assertTrue(all(p.read_bytes()==bits for p,bits in original.items()))

    def test_project_subset_keeps_roll_position_and_repeated_project_export(self):
        self.station.manage_roll("add", {"name":"Druga"})
        self.station.import_images({"paths":[str(self.root / str(n) / "DX_ERROR.tif") for n in (1,2)]})
        b = self.station.frames[1]["id"]
        self.assertEqual(self.roll([self.ids[3]],rollId=self.roll_id)[0].name,"n04.tif")
        with self.assertRaises(ValueError):
            self.roll([b],rollId=self.roll_id)
        (self.output / "EKSPORT - NEGATYW").mkdir()
        ids = [b, self.ids[3], self.ids[2]]
        result = self.station.export_project({**self.opts,"ids":ids})
        folder = Path(result["folder"])
        self.assertEqual(folder.name,"Eksport - Negatyw (2)")
        paths = [Path(p).relative_to(folder).as_posix() for p in result["paths"]]
        self.assertEqual(paths, ["01 - Negatyw/klatka-12a-2.tif", "01 - Negatyw/n04.tif","02 - Druga/n02.tif"])
        again = self.station.export_project({**self.opts,"ids":ids})
        self.assertNotEqual(again["folder"],result["folder"])
        self.assertTrue(all(Path(p).is_file() for p in result["paths"] + again["paths"]))
        self.assertEqual(len(self.station.export_project(self.opts)["paths"]),8)

    def test_invalid_export_selection_is_rejected_before_publication(self):
        for ids in ([], None, [self.ids[0],self.ids[0]], ["nieznana"], [self.ids[0],"nieznana"], [{}]):
            with self.subTest(ids=ids):
                with self.assertRaises(ValueError):
                    self.station.export_project({**self.opts,"ids":ids})
                with self.assertRaises(ValueError):
                    self.roll(ids)
                self.assertFalse(any(self.output.iterdir()))

    def test_existing_roll_manifest_with_bad_dx_and_valid_half_frame(self):
        source = self.root / "1" / "DX_ERROR.tif"
        class FileScanner:
            @staticmethod
            def scan(folder, *_args, **_kwargs):
                paths = []
                records = []
                for index, code in enumerate((-2147483648, 29), 1):
                    path = folder / f"n{index:03d}.tif"
                    path.write_bytes(source.read_bytes())
                    paths.append(path)
                    records.append({"file":path.name, "edge_name":"  DX_ERROR  ", "edge_number":code})
                (folder / "roll.json").write_text(json.dumps({"frames":records}), encoding="utf-8")
                return paths
        self.station.reset()
        self.station.backend = FileScanner
        self.station.scanner = {"connected":True, "available":True}
        self.station.begin_scan({})
        self.station.worker.join(8)
        self.assertFalse(self.station.scanning)
        self.assertIsNone(self.station.scan_error)
        ids = [f["id"] for f in self.station.frames]
        self.assertEqual([p.name for p in self.roll(ids)], ["n01.tif","klatka-14A.tif"])

