"""Use real native export controls with isolated image files. No device or network."""
from pathlib import Path
import sys
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import imaging
from desktop import Desktop
from language import LANGUAGES, current_language, set_language, tr
from workstation import Workstation


class NativeExportTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, current_language())
        set_language("pl")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        with patch("workstation.scanner_monitor.desktop_provider", return_value=None):
            self.station = Workstation(self.path)
        self.station.refresh = lambda: None
        self.addCleanup(self.station.close)
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = Desktop(self.root, self.station)
        self.addCleanup(self.app._destroy)

    def wait(self, check):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.root.update()
            if check():
                return
            time.sleep(.015)
        self.fail("Timed out waiting for native progress")

    def test_project_export_advances_across_rolls_without_blocking_tk(self):
        for i in range(2):
            if i:
                self.station.manage_roll("add", {"name": "B"})
            source = self.path / f"source-{i}.png"
            Image.new("RGB", (36, 24), color=(i * 80, 85, 100)).save(source)
            self.station.import_images({"paths": [str(source)], "film": "positive", "mode": "frames"})
        self.app.refresh()
        started = threading.Event()
        release = threading.Event()
        original = imaging.export_frame

        def delayed(*args, **kwargs):
            if Path(args[0]).stem == "source-1":
                started.set()
                if not release.wait(8):
                    raise TimeoutError("Test did not release export")
            return original(*args, **kwargs)

        with patch("desktop.Options") as dialog, patch("desktop.filedialog.askdirectory", return_value=str(self.path)), \
                patch("imaging.export_frame", side_effect=delayed):
            dialog.return_value.result = ["tiff", "order"]
            try:
                self.app.export_frames(None, project=True)
                self.assertEqual(self.app.export_label.cget("text"), tr("Przygotowywanie eksportu…"))
                self.wait(lambda: started.is_set() and self.app.export_bar.cget("value") == 1 and
                          str(self.app.export_bar.cget("mode")) == "determinate")
                self.assertEqual(self.app.export_label.cget("text"), tr("Eksport · klatki: {count}/{total}", count=1, total=2))
                self.assertEqual(self.app.export_bar.cget("maximum"), 2)
                self.app.view("sheet")
                self.assertEqual(self.app.page, "sheet")
                self.assertEqual(self.app.export_strip.winfo_manager(), "grid")
                clicked = []
                self.root.after(5, lambda: clicked.append(True))
                self.wait(lambda: clicked)
            finally:
                release.set()
                self.wait(lambda: self.app.pending == 0)
        self.assertIn("2/2", self.app.export_label.cget("text"))
        self.assertEqual(len(list(self.path.rglob("*.tif"))), 2)
        self.assertIn(str(self.path), self.app.last_message.get())
        self.app.export_terminal_until = 0
        self.app._show_export_progress(self.station.export_progress())
        self.assertFalse(self.app.export_strip.winfo_manager())
        self.assertEqual(self.app.status_label.winfo_manager(), "grid")

    def test_automatic_progress_failure_and_small_footer_in_all_languages(self):
        job = {"id": "batch", "status": "running", "completed": 0, "total": 1}
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.minsize(1, 1)
        self.root.geometry("550x450+16000+16000")
        with patch.object(self.station, "export_progress", side_effect=lambda: dict(job)):
            for language in LANGUAGES:
                self.app.change_language(language)
                job.update(id=language, completed=0, status="running")
                self.wait(lambda: self.app.export_label.cget("text") == tr("Eksport · klatki: {count}/{total}", count=0, total=1))
                self.assertEqual(str(self.app.export_bar.cget("mode")), "indeterminate")
                job["completed"] = 1
                self.wait(lambda: self.app.export_label.cget("text") == tr("Zapisywanie plików eksportu…"))
                self.assertLessEqual(self.app.export_bar.winfo_x() + self.app.export_bar.winfo_width(),
                                     self.app.export_strip.winfo_width())
                job["status"] = "error"
                self.wait(lambda: self.app.export_label.cget("text") == tr("Błąd eksportu"))
                self.assertEqual(self.app.pending_exports, 0)

    def test_darkroom_frame_contact_sheet_selection_and_roll_all_report_progress(self):
        source = self.path / "source.png"
        Image.new("RGB", (36, 24)).save(source)
        frames = []
        for i in range(2):
            if i:
                self.station.manage_roll("add", {"name": "B"})
            self.station.import_images({"paths": [str(source)], "film": "positive", "mode": "frames"})
            frames.append(self.station.state()["frames"][0]["id"])
        self.app.refresh()
        with patch("desktop.Options") as dialog, patch("desktop.filedialog.askdirectory", return_value=str(self.path)):
            dialog.return_value.result = ["jpeg", "order"]
            self.app.view("edit")
            self.app.frames.export_current()
            self.wait(lambda: self.app.pending == 0)
            self.assertIn("1/1", self.app.export_label.cget("text"))
            self.app.view("sheet")
            self.app.frames.scope.set("project")
            self.app.refresh()
            self.app.frames.selection = set(frames)
            self.app.frames.export_selected()
            self.wait(lambda: self.app.pending == 0)
            self.assertIn("2/2", self.app.export_label.cget("text"))
            dialog.side_effect = [SimpleNamespace(result=["roll"]), SimpleNamespace(result=["jpeg", "order"])]
            self.app.export_dialog()
            self.wait(lambda: self.app.pending == 0)
            self.assertIn("1/1", self.app.export_label.cget("text"))
        self.assertEqual(len(list(self.path.rglob("*.jpg"))), 4)


if __name__ == "__main__":
    unittest.main()
