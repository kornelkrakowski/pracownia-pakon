"""Regression tests for project persistence, export and roll-targeted scanning."""

import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import tifffile

from app import LocalServer
from workstation import Workstation


class TestProjects(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "wyniki"
        self.out.mkdir()
        self.a = self.source("pierwsza", 4500)
        self.b = self.source("druga", 22500)
        self.station = Workstation(self.root / "storage")
        self.server = LocalServer(0, self.station, dialog=lambda kind: [])
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.station.close)

    def source(self, name, tone):
        folder = self.root / name
        folder.mkdir()
        path = folder / "klatka.tif"
        pixels = np.full((20, 30, 3), tone, dtype=np.uint16)
        tifffile.imwrite(path, pixels, photometric="rgb")
        return path

    def request(self, action, body=None):
        req = Request(self.server.url + "/api/" + action)
        if body is not None:
            req.data = json.dumps(body).encode("utf-8")
            req.add_header("Content-Type", "application/json")
        try:
            with urlopen(req, timeout=8) as response:
                return json.load(response)
        except HTTPError as exc:
            message = exc.read().decode()
            raise AssertionError(f"/api/{action} -> {exc.code}: {message}") from exc

    def test_independent_rolls_round_trip_and_export_without_collisions(self):
        state = self.request("state")
        a = state["activeRollId"]
        self.request("project-rename", {"name": "Listopad"})
        self.request("roll-rename", {"id": a, "name": "Góry"})
        first = self.request("import", {"paths": [str(self.a)]})["state"]["frames"][0]
        b = self.request("roll-add", {"name": "Morze"})["state"]["activeRollId"]
        self.assertNotEqual(a, b)
        self.request("import", {"paths": [str(self.b)]})
        self.request("roll-settings", {"id": b, "scanSettings": {"resolution": 8, "film": "bw"}})
        self.request("roll-order", {"ids": [b, a]})
        self.request("roll-select", {"id": a})
        edited = self.request("update", {"id": first["id"], "crop": [3, 5, 9, 8]})
        self.assertEqual(edited["state"]["totalFrames"], 2)
        project = Path(self.request("save", {"path": str(self.root / "projekt")})["path"])
        saved = json.loads(project.read_text(encoding="utf-8"))
        self.assertEqual({f["source"] for r in saved["rolls"] for f in r["frames"]},
                         {"pierwsza/klatka.tif", "druga/klatka.tif"})
        move = self.root / "przeniesiony"
        move.mkdir()
        shutil.copy2(project, move)
        for source in (self.a, self.b):
            shutil.copytree(source.parent, move / source.parent.name)
        self.request("new", {})
        reopened = self.request("open", {"path": str(move / project.name)})["state"]
        self.assertEqual(reopened["projectName"], "Listopad")
        self.assertEqual([r["name"] for r in reopened["rolls"]], ["Morze", "Góry"])
        self.assertEqual([r["frameCount"] for r in reopened["rolls"]], [1, 1])
        self.assertEqual(reopened["rolls"][0]["scanSettings"]["resolution"], 8)
        self.assertEqual(reopened["rolls"][0]["scanSettings"]["film"], "bw")
        self.assertEqual(Path(reopened["frames"][0]["source"]).parent.parent, move)
        self.assertEqual(self.request("roll-select", {"id": a})["state"]["frames"][0]["crop"], [3, 5, 9, 8])
        export = {"directory": str(self.out), "format": "tiff", "numbering": "order"}
        one = list(map(Path, self.request("export-project", export)["paths"]))
        self.assertEqual(len(one), 2)
        self.assertEqual(len({p.parent for p in one}), 2)
        data = {int(tifffile.imread(p)[0, 0, 0]): tifffile.imread(p).shape for p in one}
        self.assertEqual(data, {4500: (8, 9, 3), 22500: (20, 30, 3)})
        snapshots = {p: p.read_bytes() for p in one}
        two = list(map(Path, self.request("export-project", export)["paths"]))
        self.assertTrue(set(two).isdisjoint(one))
        self.assertTrue(all(p.read_bytes() == bits for p, bits in snapshots.items()))

    def test_interrupted_export_does_not_publish_a_partial_project(self):
        self.request("import", {"paths": [str(self.a)]})
        self.request("roll-add", {"name": "Druga"})
        self.request("import", {"paths": [str(self.b)]})
        missing = self.b.with_suffix(".missing")
        self.b.rename(missing)
        options = {"directory": str(self.out), "format": "tiff"}
        with self.assertRaisesRegex(AssertionError, "400"):
            self.request("export-project", options)
        self.assertEqual(list(self.out.iterdir()), [])
        missing.rename(self.b)
        self.assertEqual(len(self.request("export-project", options)["paths"]), 2)

    def test_live_edit_during_mocked_scan_goes_to_its_original_roll(self):
        active = self.request("state")["activeRollId"]
        source_frame = self.request("import", {"paths": [str(self.a)]})["state"]["frames"][0]
        dest = self.request("roll-add", {"name": "Skanowana"})["state"]["activeRollId"]
        started, finish = threading.Event(), threading.Event()
        image_b = self.b

        class FakeScanner:
            @staticmethod
            def status():
                return {"available": True, "connected": True, "devices": [], "message": "Test"}

            @staticmethod
            def scan(directory, film, log, **opts):
                started.set()
                if not finish.wait(timeout=12):
                    raise RuntimeError("Test timed out waiting for the editor")
                return [image_b]

        self.station.backend = FakeScanner
        self.addCleanup(finish.set)
        self.request("scanner", {})
        self.request("scan", {"rollId": dest, "film": "c41", "output": "lab"})
        self.assertTrue(started.wait(2))
        try:
            editing = self.request("roll-select", {"id": active})["state"]
            self.assertEqual(editing["scanningRollId"], dest)
            self.request("update", {"id": source_frame["id"], "settings": {"exposure": 1.5}})
        finally:
            finish.set()
        self.station.worker.join(timeout=8)
        done = self.request("state")
        self.assertFalse(done["scanning"])
        self.assertEqual(done["activeRollId"], active)
        self.assertEqual(len(done["frames"]), 1)
        self.assertEqual(done["frames"][0]["settings"]["exposure"], 1.5)
        target = self.request("roll-select", {"id": dest})["state"]
        self.assertEqual(Path(target["frames"][0]["source"]), self.b)
        self.assertEqual(target["totalFrames"], 2)


if __name__ == "__main__":
    unittest.main()
