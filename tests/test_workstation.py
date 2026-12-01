import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import tifffile
from PIL import Image

from app import LocalServer
from workstation import Workstation


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "próba.tif"
        self.pixels = np.arange(40 * 60 * 3, dtype=np.uint16).reshape(40, 60, 3) * 9
        tifffile.imwrite(self.source, self.pixels, photometric="rgb")
        self.station = Workstation(self.folder / "dane")
        self.server = LocalServer(0, self.station, dialog=lambda _: [str(self.source)])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.station.close)

    def post(self, action, data):
        request = Request(self.server.url + "/api/" + action, data=json.dumps(data).encode(),
                          headers={"Content-Type": "application/json", "Origin": self.server.url})
        with urlopen(request, timeout=8) as response:
            return json.load(response)

    def test_import_edit_export_and_portable_project(self):
        source = self.post("dialog", {"kind": "images"})["paths"]
        frame = self.post("import", {"paths": source})["state"]["frames"][0]
        frame_id = frame["id"]
        with urlopen(self.server.url + "/api/preview/" + frame_id + "?size=200") as r, Image.open(r) as image:
            self.assertEqual(image.size, (60, 40))
        self.post("update", {"id": frame_id, "crop": [2, 1, 30, 20], "settings": {"rotation": 90}})
        project = self.post("save", {"path": str(self.folder / "sesja")})["path"]
        doc = json.loads(Path(project).read_text(encoding="utf-8"))
        self.assertEqual(doc["rolls"][0]["frames"][0]["source"], self.source.name)
        self.post("new", {})
        state = self.post("open", {"path": project})["state"]
        reopened = state["frames"][0]
        self.assertEqual(reopened["crop"], [2, 1, 30, 20])
        data = {"ids": [reopened["id"]], "directory": str(self.folder), "format": "tiff", "numbering": "edge"}
        first = self.post("export", data)["paths"][0]
        second = self.post("export", data)["paths"][0]
        self.assertNotEqual(first, second)
        self.assertEqual(Path(first).name, "n01.tif")
        np.testing.assert_array_equal(tifffile.imread(first), np.rot90(self.pixels[1:21, 2:32], -1))
        self.assertFalse(state["dirty"])

    def test_failed_import_or_open_keeps_current_roll(self):
        self.station.import_images({"paths": [self.source]})
        before = self.station.state()
        with self.assertRaises(HTTPError):
            self.post("import", {"paths": [str(self.source), str(self.folder / "brak.tif")]})
        self.assertEqual(self.station.frames, before["frames"])
        project = self.station.save(self.folder / "zapis.pakon")
        damaged = json.loads(Path(project).read_text(encoding="utf-8"))
        damaged["rolls"][0]["frames"][0]["source"] = "brak.tif"
        broken = self.folder / "brak.pakon"
        broken.write_text(json.dumps(damaged))
        with self.assertRaises(HTTPError):
            self.post("open", {"path": str(broken)})
        self.assertEqual(self.station.project, Path(project))
        self.assertEqual(self.station.frames, before["frames"])

    def test_v1_becomes_one_roll_and_bulk_planning_is_atomic(self):
        legacy_path = self.folder / "Archiwum.pakon"
        record = {"name": "Pierwsza", "source": self.source.name, "settings": {"exposure": 1},
                  "crop": [0, 0, 60, 40]}
        legacy_path.write_text(json.dumps({"type": "pracownia-pakon", "version": 1,
                                         "name": "Archiwum", "frames": [record]}), encoding="utf-8")
        old = self.post("open", {"path": str(legacy_path)})["state"]
        self.assertEqual((len(old["rolls"]), old["totalFrames"], old["frames"][0]["settings"]["exposure"]), (1, 1, 1))
        self.post("save", {"path": str(self.folder / "Bezpieczna kopia.pakon")})
        self.assertEqual(json.loads(legacy_path.read_text(encoding="utf-8"))["version"], 1)
        self.post("new", {})
        planned = self.post("roll-add", {"names": ["Portra 400", "Tri-X", "Ektar"]})["state"]
        self.assertEqual([r["name"] for r in planned["rolls"]], ["Portra 400", "Tri-X", "Ektar"])
        self.assertEqual(planned["activeRollId"], planned["rolls"][0]["id"])
        with self.assertRaises(HTTPError):
            self.post("roll-add", {"names": ["Ostatnia", "   "]})
        self.assertEqual(self.station.state()["rolls"], planned["rolls"])
        self.assertIn(str(legacy_path), [p["path"] for p in Workstation(self.station.storage).state()["recentProjects"]])

    def test_new_roll_owns_its_frames_and_continuation_appends_to_it(self):
        project = self.folder / "projekt.pakon"
        previous = self.station.album.roll()
        source_id = previous["id"]
        self.post("import", {"paths": [str(self.source)]})
        original_ids = [f["id"] for f in previous["frames"]]
        self.station.save(project)
        self.station.scanner.update(available=True, connected=True)
        self.station.manage_roll("settings", {"id": source_id, "scanSettings": {"film": "bw", "resolution": 8}})
        entered = threading.Event()
        finish = threading.Event()

        def capture(folder, film, log, **settings):
            self.assertEqual((film, settings["resolution"]), ("bw", 8))
            entered.set()
            if not finish.wait(5):
                raise TimeoutError("Test capture was not released")
            return [self.source]

        with patch.object(self.station.backend, "scan", side_effect=capture) as scanner:
            response = self.post("scan-new-roll", {"rollId": source_id})["state"]
            new_id = response["activeRollId"]
            self.assertNotEqual(source_id, new_id)
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises(HTTPError):
                    self.post("scan-new-roll", {"rollId": source_id})
            finally:
                finish.set()
            self.station.worker.join(5)
            with self.assertRaises(HTTPError):
                self.post("scan-new-roll", {"rollId": source_id})
            self.post("scan", {"rollId": new_id})
            self.station.worker.join(5)
            self.assertEqual(scanner.call_count, 2)

        saved = json.loads(project.read_text(encoding="utf-8"))
        self.assertEqual(saved["activeRollId"], new_id)
        self.assertEqual([r["id"] for r in saved["rolls"]], [source_id, new_id])
        self.assertEqual([f["id"] for f in previous["frames"]], original_ids)
        self.assertEqual(len(saved["rolls"][1]["frames"]), 2)
        self.assertEqual(saved["rolls"][1]["scanSettings"]["film"], "bw")

    def test_new_roll_validation_and_worker_start_failures_keep_current_roll(self):
        original = self.station.album.roll()
        initial = self.station.state()["rolls"]
        settings = {"rollId": original["id"]}
        self.station.scanner.update(available=True, connected=True)
        with self.assertRaises(ValueError):
            self.station.begin_scan({**settings, "batchDirectory": str(self.folder / "missing")}, new_roll=True)
        with patch("workstation.threading.Thread.start", side_effect=RuntimeError("test")), self.assertRaises(RuntimeError):
            self.station.begin_scan(settings, new_roll=True)
        self.assertEqual(self.station.state()["rolls"], initial)
        self.assertEqual(self.station.album.active_id, original["id"])
        self.assertFalse(self.station.scanning)

    def test_undo_last_scan_removes_only_the_last_capture_after_reopen(self):
        project = self.folder / "projekt.pakon"
        self.station.save(project)
        self.station.scanner.update(available=True, connected=True)
        original_bytes = self.source.read_bytes()
        second_source = self.folder / "second.tif"
        second_source.write_bytes(original_bytes)
        first_id = self.station.album.active_id
        with patch.object(self.station.backend, "scan", side_effect=[[self.source], [self.source, second_source]]):
            self.post("scan", {"rollId": first_id})
            self.station.worker.join(5)
            self.post("scan-new-roll", {"rollId": first_id})
            self.station.worker.join(5)
        second_id = self.station.album.active_id
        self.post("import", {"paths": [str(second_source)], "rollId": second_id})
        imported_id = self.station.frames[-1]["id"]
        self.station.edit({"id": imported_id, "settings": {"warmth": 13}})
        self.post("roll-select", {"id": first_id})
        self.post("save", {"path": str(project)})
        state = self.post("open", {"path": str(project)})["state"]
        last = state["lastScan"]
        self.assertEqual((last["rollId"], last["frameCount"]), (second_id, 2))
        self.assertEqual(last["rollName"], self.station.album.roll(second_id)["name"])
        self.post("undo-last-scan", {"scanId": last["id"]})
        with self.assertRaises(HTTPError):
            self.post("undo-last-scan", {"scanId": last["id"]})
        saved = json.loads(project.read_text(encoding="utf-8"))
        self.assertEqual([len(r["frames"]) for r in saved["rolls"]], [1, 1])
        retained = saved["rolls"][1]["frames"][0]
        self.assertEqual(retained["settings"]["warmth"], 13)
        self.assertEqual(self.source.read_bytes(), original_bytes)
        self.assertEqual(second_source.read_bytes(), original_bytes)

    def test_undo_rejects_busy_stale_and_failed_save_without_partial_changes(self):
        project = self.folder / "project.pakon"
        self.station.save(project)
        self.station.scanner.update(available=True, connected=True)
        with patch.object(self.station.backend, "scan", return_value=[self.source]):
            self.post("scan", {"rollId": self.station.album.active_id})
            self.station.worker.join(5)
        scan_id = self.station.state()["lastScan"]["id"]
        before = project.read_bytes()
        with self.assertRaises(HTTPError):
            self.post("undo-last-scan", {})
        with self.assertRaises(HTTPError):
            self.post("undo-last-scan", {"scanId": "nieaktualny"})
        with patch.object(self.station, "scanning", True), self.assertRaises(HTTPError):
            self.post("undo-last-scan", {"scanId": scan_id})
        with patch("workstation.write_json", side_effect=OSError("test")), self.assertRaises(HTTPError):
            self.post("undo-last-scan", {"scanId": scan_id})
        self.assertEqual(len(self.station.frames), 1)
        self.assertEqual(self.station.state()["lastScan"]["id"], scan_id)
        self.assertEqual(project.read_bytes(), before)
        self.post("undo-last-scan", {"scanId": scan_id})
        self.assertIsNone(self.station.state()["lastScan"])
        self.assertEqual(len(self.station.album.rolls), 1)
        self.assertFalse(self.station.frames)
        self.assertTrue(self.source.exists())

    def test_batch_session_dx_ir_and_recovery_after_acquisition_failure(self):
        class Capture:
            closed = False
            fail = False
            def scan(inner, destination, film, log, **kwargs):
                if inner.fail:
                    raise RuntimeError("Utracono połączenie.")
                folder = destination / "scan-unit"
                folder.mkdir()
                for name in ("n001.tif", "n001.ir.tif"):
                    tifffile.imwrite(folder / name, self.pixels, photometric="rgb")
                metadata = {"frames": [{"file": "n001.tif", "infrared": "n001.ir.tif", "product": 85,
                                        "specifier": 7, "edge_name": "12A", "edge_number": 12}]}
                (folder / "roll.json").write_text(json.dumps(metadata))
                return [folder / "n001.tif"]
            def close(inner):
                inner.closed = True

        capture = Capture()
        self.station.scanner.update(available=True, connected=True)
        data = {"film": "c41", "output": "raw16", "ice": True, "batchDirectory": str(self.folder), "autoExport": "jpeg"}
        with patch("workstation.scanner_backend.ScannerSession", return_value=capture) as factory:
            self.station.begin_scan(data)
            self.station.worker.join(8)
            frame = self.station.frames[0]
            self.assertIsNone(self.station.scan_error)
            self.assertEqual(frame["settings"]["process"], "c41")
            self.assertTrue(Path(frame["settings"]["ir_path"]).exists())
            self.assertEqual(len(list((self.station.project.parent / "Eksport").glob("*.jpg"))), 1)
            progress = self.station.state()["exportProgress"]
            self.assertEqual((progress["status"], progress["completed"], progress["total"]), ("done", 1, 1))
            self.station.edit({"id": frame["id"], "settings": {"warmth": 15}})
            self.station.bind_stock({"id": frame["id"], "name": "Film testowy"})
            first = self.station.project
            self.station.begin_scan(data)
            self.station.worker.join(8)
            self.assertEqual(first, self.station.project)
            saved = json.loads(first.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["rolls"]), 2)
            self.assertEqual(saved["rolls"][0]["frames"][0]["settings"]["warmth"], 15)
            self.assertTrue(first.exists())
            self.assertEqual(self.station.frames[0]["settings"]["warmth"], 15)
            self.assertEqual(self.station.frames[0]["stockName"], "Film testowy")
            with self.subTest("failed scan leaves previous project available"):
                previous = self.station.project
                capture.fail = True
                self.station.begin_scan(data)
                self.station.worker.join(8)
                self.assertIn("Utracono", self.station.scan_error)
                self.assertTrue(capture.closed)
                self.assertEqual(self.station.project, previous)
                self.assertFalse(self.station.scanning)
            factory.assert_called_once()

    def test_origin_guard_and_invalid_crop(self):
        frame = self.post("import", {"paths": [str(self.source)]})["state"]["frames"][0]
        with self.assertRaises(HTTPError):
            self.post("update", {"id": frame["id"], "crop": [0, 0, 100, 3]})
        self.assertEqual(self.station.frames[0]["crop"], [0, 0, 60, 40])
        # Only the Origin header is relevant. Windows can reset a connection
        # with an unread request body before the client receives the rejection.
        foreign = Request(self.server.url + "/api/new", data=b"", headers={
            "Origin": "https://example.org", "Content-Type": "application/json"})
        with self.assertRaises(HTTPError) as err:
            urlopen(foreign, timeout=3)
        self.assertEqual(err.exception.code, 403)
        self.assertEqual(len(self.station.frames), 1)

    def test_lamp_preference_and_reuse_across_individual_rolls(self):
        station = self.station
        self.assertFalse(station.state()["keepWarm"])
        station.scanner.update(connected=True, available=True, keepWarmSupported=True)
        with patch.object(station.backend, "ScannerSession") as factory:
            session = factory.return_value
            session.scan.return_value = [self.source]
            self.post("keep-warm", {"enabled": True})
            factory.assert_not_called()
            self.assertTrue(Workstation(station.storage).keep_warm)
            station.begin_scan({})
            station.worker.join(8)
            self.assertIsNone(station.scan_error)
            old_timer = station._idle_release
            self.assertIsNotNone(old_timer)
            station.begin_scan({}, new_roll=True)
            station.worker.join(8)
            self.assertIsNone(station.scan_error)
            self.assertEqual([len(roll["frames"]) for roll in station.album.rolls], [1, 1])
            factory.assert_called_once()
            self.assertEqual(session.scan.call_count, 2)
            self.assertIs(session.scan.call_args.kwargs["keep_warm"], True)
            old_timer.function()
            session.close.assert_not_called()
            station._idle_release.function()
            session.close.assert_called_once()
            self.assertFalse(station.state()["warmSession"])
            station.scanner["keepWarmSupported"] = False
            with patch.object(station.backend, "scan", return_value=[self.source]) as ordinary:
                station.begin_scan({})
                station.worker.join(8)
                self.assertIsNone(station.scan_error)
                self.assertNotIn("keep_warm", ordinary.call_args.kwargs)
            self.post("keep-warm", {"enabled": False})
            self.assertFalse(Workstation(station.storage).keep_warm)


if __name__ == "__main__":
    unittest.main()
