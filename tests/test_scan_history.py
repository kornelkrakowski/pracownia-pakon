import json
from pathlib import Path
import tempfile
import unittest

from scan_history import last_scan, recover_legacy, tag_scan, without_scan


class ScanHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.roll = {"id": "test-roll", "name": "First roll", "frames": []}

    def segment(self, number, start, *, buffer=False):
        run = self.base / f"Rolka-{number:04d}"
        folder = run / f"scan-{number:012x}"
        folder.mkdir(parents=True)
        names = ["n001.tif", "n002.tif"]
        rows = []
        for i, name in enumerate(names):
            source = folder / name
            source.touch()
            rows.append({"id": f"{number}:{i}", "source": str(source), "captureIndex": start+i, "captureMode": "lab"})
        (folder/"roll.json").write_text(json.dumps({"frames": [{"file": n} for n in names]}), encoding="utf-8")
        first = "import bufora" if buffer else "skanowanie"
        last = "Zaimportowano klatki z bufora" if buffer else "Zeskanowano klatki"
        (run/"Przebieg skanowania.txt").write_text(
            f"10:00:00 Rozpoczęto {first} do: {run}\n10:01:00 {last}: 2.\n", encoding="utf-8")
        self.roll["frames"].extend(rows)
        return folder, rows

    def test_import_of_same_file_and_buffer_are_preserved(self):
        _, early = self.segment(1, 1)
        _, later = self.segment(2, 3)
        _, buffer = self.segment(3, 5, buffer=True)
        self.roll["frames"].append({"id": "manual-import", "source": later[0]["source"], "captureIndex": 7})
        self.roll["frames"].reverse()
        recover_legacy([self.roll])
        token = last_scan([self.roll])["id"]
        result, removed = without_scan(self.roll, token)
        self.assertEqual(set(removed), {r["id"] for r in later})
        self.assertEqual([f["captureIndex"] for f in result["frames"]], [5,4,3,2,1])
        self.assertTrue(all("scanId" not in f for f in buffer))
        self.assertEqual(last_scan([result])["id"], early[0]["scanId"])

    def test_legacy_rejects_missing_partial_or_ambiguous_evidence(self):
        def partial(d, f):
            self.roll["frames"].remove(f[0])
        cases = {
            "partial selection": partial,
            "missing log": lambda d,f:(d.parent/"Przebieg skanowania.txt").unlink(),
            "missing original": lambda d,f:Path(f[0]["source"]).unlink(),
            "missing manifest": lambda d,f:(d/"roll.json").unlink(),
            "bad count": lambda d,f:(d/"roll.json").write_text('{"frames":[]}'),
            "duplicate physical index": lambda d,f:f[1].update(captureIndex=f[0]["captureIndex"]),
            "duplicate frame reference": lambda d,f:self.roll["frames"].append(dict(f[0])),
            "mismatched destination": lambda d,f:(d.parent/"Przebieg skanowania.txt").write_text(
                "10:00:00 Rozpoczęto skanowanie do: Rolka-0100\n10:01:00 Zeskanowano klatki: 2.",encoding="utf-8"),
        }
        for i,(label,change) in enumerate(cases.items()):
            with self.subTest(case=label):
                self.roll["frames"] = []
                self.segment(2*i+1, 1)
                folder,frames = self.segment(2*i+2, 3)
                change(folder,frames)
                recover_legacy([self.roll])
                self.assertIsNone(last_scan([self.roll]))

    def test_conflicting_order_or_independent_rolls_do_not_infer_history(self):
        _, early = self.segment(2, 1)
        _, later = self.segment(1, 3)
        recover_legacy([self.roll])
        self.assertIsNone(last_scan([self.roll]))
        other = {"id":"another","name":"Other","frames":list(later)}
        self.roll["frames"] = list(early)
        recover_legacy([self.roll,other])
        self.assertIsNone(last_scan([self.roll,other]))

    def test_explicit_groups_follow_scan_order_through_roll_merge(self):
        a = [{"id":"a","captureIndex":1}]
        b = [{"id":"b","captureIndex":2}]
        tag_scan([self.roll],a)
        self.roll["frames"].extend(a)
        other = {"id":"other","name":"Other","frames":[]}
        tag_scan([self.roll,other],b)
        other["frames"].extend(b)
        self.assertEqual(last_scan([other,self.roll])["rollId"],"other")
        self.roll["frames"].extend(other["frames"])
        self.assertIsNone(last_scan([self.roll,other]))
        self.assertEqual(last_scan([self.roll])["id"],b[0]["scanId"])
