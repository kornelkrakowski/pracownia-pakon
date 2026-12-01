"""Progress of real local exports, with controlled pauses or failures in rendering."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
import tifffile

import imaging
from workstation import Workstation


class ExportProgressTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.target = self.root / "output"
        self.target.mkdir()
        self.station = Workstation(self.root / "profile")
        self.addCleanup(self.station.close)
        self.images = []
        for i in range(3):
            path = self.root / f"source-{i}.tif"
            tifffile.imwrite(path, np.full((4, 6, 3), 500 + i, np.uint16), photometric="rgb")
            self.images.append(str(path))
        self.station.import_images({"paths": self.images[:2]})
        self.ids = [f["id"] for f in self.station.frames]
        self.options = {"format": "tiff", "directory": str(self.target)}

    def test_selected_and_project_exports_share_one_count_across_rolls(self):
        self.assertIsNone(self.station.export_progress())
        render = imaging.export_frame
        snapshots = []

        def observe(*args, **kwargs):
            snapshots.append(self.station.export_progress())
            return render(*args, **kwargs)

        with patch.object(imaging, "export_frame", side_effect=observe):
            paths = self.station.export({**self.options, "ids": [self.ids[-1]]})
            self.assertEqual(len(paths), 1)
            first = self.station.state()["exportProgress"]
            self.assertEqual((first["status"], first["completed"], first["total"]), ("done", 1, 1))
            self.station.manage_roll("add", {"name": "Second"})
            self.station.import_images({"paths": self.images[2:]})
            result = self.station.export_project(self.options)
        self.assertEqual(len(result["paths"]), 3)
        second = self.station.export_progress()
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(snapshots[0]["id"], first["id"])
        self.assertEqual([(s["id"], s["completed"], s["total"], s["status"]) for s in snapshots[1:]],
                         [(second["id"], n, 3, "running") for n in range(3)])
        self.assertEqual((second["completed"], second["total"], second["status"]), (3, 3, "done"))
        second["status"] = "changed by reader"
        self.assertEqual(self.station.export_progress()["status"], "done")
        kept = self.station.export_project({**self.options, "ids": [self.ids[1], self.station.frames[0]["id"]]})
        self.assertEqual(len(kept["paths"]), self.station.export_progress()["total"])
        self.assertEqual(self.station.export_progress()["completed"], 2)

    def test_failed_render_and_failed_publication_never_report_success(self):
        render = imaging.export_frame
        seen = []

        def stop_second(*args):
            seen.append(self.station.export_progress())
            if len(seen) == 2:
                raise OSError("test renderer")
            return render(*args)

        with patch.object(imaging, "export_frame", side_effect=stop_second):
            with self.assertRaisesRegex(OSError, "test renderer"):
                self.station.export_project(self.options)
        failed = self.station.export_progress()
        self.assertEqual((failed["completed"], failed["total"], failed["status"]), (1, 2, "error"))
        self.assertEqual(list(self.target.iterdir()), [])
        with patch("shutil.copyfileobj", side_effect=OSError("test disk")):
            with self.assertRaisesRegex(OSError, "test disk"):
                self.station.export({**self.options, "ids": self.ids})
        final = self.station.export_progress()
        self.assertNotEqual(failed["id"], final["id"])
        self.assertEqual((final["completed"], final["total"], final["status"]), (2, 2, "error"))
        self.assertEqual(list(self.target.iterdir()), [])

    def test_batch_auto_export_allows_polling_and_editing_another_roll(self):
        original_roll = self.station.album.active_id
        self.station.manage_roll("add", {"name": "Batch"})
        self.station.scanner.update(available=True, connected=True)
        started, allow_export = threading.Event(), threading.Event()
        render = imaging.export_frame

        def pause_render(*args):
            started.set()
            if not allow_export.wait(8):
                raise TimeoutError("test release")
            return render(*args)

        with patch.object(self.station.backend, "ScannerSession") as factory, patch.object(imaging, "export_frame", side_effect=pause_render):
            factory.return_value.scan.return_value = [Path(p) for p in self.images]
            self.station.begin_scan({"batchDirectory": str(self.root), "autoExport": "jpeg"})
            try:
                self.assertTrue(started.wait(5))
                state = self.station.state()
                self.assertTrue(state["scanning"])
                job = state["exportProgress"]
                self.assertEqual((job["completed"], job["total"], job["status"]), (0, 3, "running"))
                self.station.manage_roll("select", {"id": original_roll})
                self.station.edit({"id": self.ids[0], "settings": {"warmth": 80}})
            finally:
                allow_export.set()
                self.station.worker.join(8)
        self.assertFalse(self.station.scanning)
        self.assertIsNone(self.station.scan_error)
        self.assertEqual(self.station.album.active_id, original_roll)
        self.assertEqual(self.station.frame(self.ids[0])["settings"]["warmth"], 80)
        self.assertEqual(self.station.export_progress(), {**job, "completed": 3, "status": "done"})
        self.assertEqual(len(list(self.root.glob("*/Eksport/*.jpg"))), 3)

    def test_progress_readable_during_render_and_concurrent_jobs_keep_distinct_ids(self):
        started, allow_first, queued = (threading.Event() for _ in range(3))
        render = imaging.export_frame
        snapshots, settings = [], []

        def observe(*args):
            snapshots.append(self.station.export_progress())
            settings.append(args[3]["warmth"])
            if len(snapshots) == 1:
                started.set()
                if not allow_first.wait(8):
                    raise TimeoutError("test release")
            return render(*args)

        def second_export():
            queued.set()
            return self.station.export({**self.options, "ids": self.ids[:1]})

        with patch.object(imaging, "export_frame", side_effect=observe), ThreadPoolExecutor(4) as pool:
            first_job = pool.submit(self.station.export, {**self.options, "ids": self.ids})
            try:
                self.assertTrue(started.wait(5))
                progress = pool.submit(self.station.state).result(2)["exportProgress"]
                with self.station.lock:
                    self.assertEqual(pool.submit(self.station.export_progress).result(2), progress)
                pool.submit(self.station.edit, {"id": self.ids[1], "settings": {"warmth": 25}}).result(2)
                second_job = pool.submit(second_export)
                self.assertTrue(queued.wait(5))
                self.assertEqual(self.station.export_progress()["id"], progress["id"])
            finally:
                allow_first.set()
            paths_1, paths_2 = first_job.result(6), second_job.result(6)
        self.assertTrue(set(paths_1).isdisjoint(paths_2))
        self.assertEqual([s["completed"] for s in snapshots], [0, 1, 0])
        self.assertEqual([s["total"] for s in snapshots], [2, 2, 1])
        self.assertEqual(snapshots[0]["id"], snapshots[1]["id"])
        self.assertNotEqual(snapshots[1]["id"], snapshots[2]["id"])
        self.assertEqual(settings[1], 0)  # deep copy from the original request
        self.assertEqual(self.station.frame(self.ids[1])["settings"]["warmth"], 25)
        self.assertEqual(self.station.export_progress(), {**snapshots[2], "completed": 1, "status": "done"})
