"""Simulated TLXClientDemo windows. No OEM processes or hardware are accessed."""
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import numpy as np
import tifffile

import scanner_demo as demo
from scanner_backend import ScannerError
from scanner_notices import notice_kind


DX_REPORT = """DX Read: Bad
Product And Specifier: Bad
Mof:
Motor Speed: Good
Framing - Good: No
Framing - Add In Middle: Yes
Framing - Add At End: Yes
Framing - Add At Beginning: No
Framing - Bad: No
MaxFilmLength: Good"""
CLEANING_REPORT = """The following hardware faults were reported by FX35:
   -  Lens/Light Bar Cleaning Required (0x8000000)

The following error was logged in the error log:
   -  CN_Global FN_uiDriverPollPPB EC_HardwareFault (135) 0x48000000"""


class DialogModel:
    def __init__(self, count=3, stage="buffered"):
        self.stage = stage
        self.group = [{"file": "000" if i != 1 else "", "folder": "", "dx": "DX_Error", "edge": "-2147483648"}
                      for i in range(count)]
        self.index = min(1, count - 1)
        self.edits = None
        self.options = {(131, 1015): True}
        self.clicks, self.edited = [], []
        self.modal = ""
        self.main = 102
        self.process = SimpleNamespace(pid=81, stamp=33, poll=lambda: None, close=Mock())
        self.api = SimpleNamespace(IsWindowEnabled=self.enabled, IsWindowVisible=lambda handle: bool(handle), GetDlgItem=self.get_item)
        self.ignore_apply = False
        self.modal_ok = "OK"
        self.details = DX_REPORT
        self.ignore_name = False

    def get_item(self, window, ident):
        return ident if (window, ident) != (999, 2) or self.modal_ok else None

    def enabled(self, ident):
        if ident == 102:
            return not self.modal
        if ident == 1001:
            return self.stage == "scanning"
        if ident == 1004:
            return self.stage == "saving"
        if ident == 1002:
            return self.stage == "buffered"
        if ident == 1013:
            return self.stage == "scanned"
        if ident == 1000:
            return self.stage in {"idle", "scanned", "buffered"}
        if ident == 1006:
            return self.index < len(self.group) - 1
        if ident == 1007:
            return self.index > 0
        return True

    def windows(self):
        return [102] + ([130] if self.stage == "scan-options" else []) + ([131] if self.stage == "save-options" else []) + ([999] if self.modal else [])

    def text(self, ident):
        if ident in (102, 130, 131, 999, 2):
            return {102: "TLXClientDemo", 130: "Scan Settings", 131: "Save Settings", 999: self.modal, 2: self.modal_ok}[ident]
        data = self.edits if self.edits is not None else self.group[self.index]
        return {3: "Disconnect", 1047: str(self.index + 1), 1048: str(len(self.group) if self.stage in {"buffered", "save-options", "saving"} else 0),
                1055: str(int(self.stage == "scanned")), 1050: "1", 1049: data["dx"], 1032: data["edge"],
                1051: "30", 1054: "4", 1031: data["file"], 1053: data["folder"],
                1022: "Scanning" if self.stage == "scanning" else "Progress", 1023: "Progress"}[ident]

    def native_progress(self, main, ident):
        return 37 if self.stage == "scanning" and ident == 1009 else None

    def owns(self, handle):
        return bool(handle)

    def modal_details(self, _):
        return self.details

    def report_button(self, _):
        return 2 if self.modal_ok == "OK" else None

    def child(self, _, ident):
        return ident

    def click(self, window, ident):
        self.clicks.append((window, ident))
        if (window, ident) == (999, 2):
            self.modal = ""
        elif (window, ident) == (102, 1000):
            self.stage = "scan-options"
        elif (window, ident) == (130, 1):
            self.stage = "scanned"
            self.modal = "Scan Warnings"
        elif (window, ident) == (102, 1013):
            self.stage = "buffered"
        elif ident in (1006, 1007):
            self.index += 1 if ident == 1006 else -1
            self.edits = None
        elif (window, ident) == (102, 1002):
            self.stage = "save-options"
        elif (window, ident) == (131, 1):
            self.stage = "buffered"
            record = self.group[self.index]
            name = record["dx"] if self.ignore_name else record["file"]
            tifffile.imwrite(Path(record["folder"]) / (name + ".tif"), np.full((8, 8), self.index, dtype=np.uint8))

    def edit(self, _, ident, value):
        self.edited.append(ident)
        if ident not in (1031, 1053):
            raise AssertionError("DX or another field modified")
        if self.edits is None:
            self.edits = self.group[self.index].copy()
        self.edits[{1031: "file", 1053: "folder"}[ident]] = value

    def message(self, ident, _):
        if ident != 1008:
            raise AssertionError("Unexpected action")
        if not self.ignore_apply:
            self.group[self.index].update(self.edits)
            self.edits = None

    def set_checked(self, w, ident, value):
        self.options[(w, ident)] = value

    def checked(self, w, ident):
        return self.options.get((w, ident), False)

    set_scratch = set_checked

    def select_tiff(self, window):
        self.options[(window, 1033)] = "tiff"


class DemoAdapterTests(unittest.TestCase):
    def make_roll(self, ui, folder=None):
        with patch.object(demo, "_Windows", return_value=ui):
            roll = demo._DemoRoll(ui.process, folder, None, Mock())
        roll.main = 102
        return roll

    def test_import_reads_every_frame_retains_original_paths_position_and_edge(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            ui = DialogModel()
            ui.group[2].update(dx="00A", edge="-1")
            original, start = deepcopy(ui.group), ui.index
            roll = self.make_roll(ui, Path(tmp).resolve() / "frames")
            files = roll.export_group(3, None, capture=False)
            self.assertEqual([int(tifffile.imread(p)[0, 0]) for p in files], [0, 1, 2])
            self.assertEqual(ui.group, original)
            self.assertEqual(ui.index, start)
            for forbidden in ((102, 1000), (102, 1005), (102, 1013), (102, 1012), (102, 2)):
                self.assertNotIn(forbidden, ui.clicks)
            self.assertEqual(ui.clicks.count((131, 1)), 3)
            manifest = json.loads((roll.folder / "roll.json").read_text(encoding="utf-8"))
            self.assertIsNone(manifest["ice_requested"])
            self.assertEqual([f["edge_name"] for f in manifest["frames"]], [None, None, "00A"])
            self.assertEqual([f["edge_number"] for f in manifest["frames"]], [None, None, -1])
            for frame in manifest["frames"]:
                self.assertIsNone(frame["ice"]["capture_requested"])
                self.assertEqual(frame["ice"]["correction"], "requested_unverified")

    def test_real_scan_flow_simulated_handles_warning_then_hands_group_to_operator(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            ui = DialogModel(stage="idle")
            roll = self.make_roll(ui, Path(tmp).resolve() / "frames")
            roll.connect()
            count = roll.capture("c41", 16, "35mm", True)
            files = roll.export_group(count, True, capture=True)
            self.assertEqual(len(files), 3)
            self.assertTrue(ui.options[(130, 1031)])
            self.assertTrue(ui.options[(131, 1015)])
            self.assertEqual(roll.warnings, [DX_REPORT])
            self.assertEqual(ui.stage, "buffered")
            self.assertTrue(demo._panel_state(roll)["canImport"])
            self.assertFalse(demo._panel_state(roll)["ready"])

    def test_zero_based_operator_pointer_preserved_even_if_initially_last_frame(self):
        class ZeroBased(DialogModel):
            def text(self, ident):
                return str(self.index) if ident == 1047 else super().text(ident)

        for count in (1, 3):
            with self.subTest(count=count), tempfile.TemporaryDirectory(dir=".") as tmp:
                ui = ZeroBased(count=count)
                ui.index = count - 1
                roll = self.make_roll(ui, Path(tmp).resolve() / "frames")
                files = roll.export_group(count, None, capture=False)
                self.assertEqual([int(tifffile.imread(p)[0, 0]) for p in files], list(range(count)))
                self.assertEqual(ui.index, count - 1)

    def test_explicit_aggressive_framing_acknowledged_before_scan_or_blocked(self):
        ui = DialogModel(stage="idle")
        roll = self.make_roll(ui)
        self.assertEqual(roll.capture("c41", 16, "35mm", False, gap_framing=True), 3)
        self.assertTrue(ui.options[(130, 1032)])
        ui = DialogModel(stage="idle")
        roll = self.make_roll(ui)
        ui.api.IsWindowVisible = lambda handle: handle != 1032
        with self.assertRaisesRegex(ScannerError, "Aggressive Framing"):
            roll.capture("c41", 16, "35mm", False, gap_framing=True)
        self.assertNotIn((130, 1), ui.clicks)
        with self.assertRaisesRegex(ScannerError, "35 mm"):
            roll.capture("c41", 16, "aps", False, gap_framing=True)

    def test_multiple_groups_from_one_new_capture_form_one_ordered_roll(self):
        class Segments(DialogModel):
            def __init__(self):
                super().__init__(count=6, stage="idle")
                self.queue = []
                self.saved = 0

            def click(self, window, ident):
                super().click(window, ident)
                if (window, ident) == (130, 1):
                    self.queue = [2, 1, 3]
                if (window, ident) == (102, 1013):
                    self.saved += self.queue.pop(0)
                    self.stage = "buffered"

            def enabled(self, ident):
                if ident == 1013:
                    return bool(self.queue)
                return super().enabled(ident)

            def text(self, ident):
                if ident == 1048:
                    return str(self.saved)
                if ident == 1055:
                    return str(len(self.queue))
                return super().text(ident)

        with tempfile.TemporaryDirectory(dir=".") as tmp:
            ui = Segments()
            roll = self.make_roll(ui, Path(tmp).resolve() / "frames")
            count = roll.capture("c41", 16, "35mm", False)
            files = roll.export_group(count, False, capture=True)
            self.assertEqual(len(files), 6)
            self.assertEqual([f.name for f in files], [f"n{i:03d}.tif" for i in range(1, 7)])
            self.assertEqual(ui.clicks.count((102, 1000)), 1)
            self.assertEqual(ui.clicks.count((102, 1013)), 3)
            self.assertNotIn((102, 1012), ui.clicks)
            # Later requests cannot treat this held group as part of a new scan.
            with self.assertRaisesRegex(ScannerError, "pustych"):
                roll.capture("c41", 16, "35mm", False)
            self.assertEqual(ui.clicks.count((102, 1000)), 1)

    def test_short_lived_untitled_modal_does_not_consume_the_next_action(self):
        ui = DialogModel(stage="buffered")
        roll = self.make_roll(ui)
        ui.windows = Mock(side_effect=[[102, 999], [102]])
        with patch.object(demo.time, "sleep"):
            self.assertTrue(roll.wait("gotowość", lambda: True))
        self.assertEqual(ui.clicks, [])

    def test_stale_session_does_not_issue_input(self):
        ui = DialogModel()
        roll = self.make_roll(ui)
        with self.assertRaisesRegex(ScannerError, "zmieniła"):
            demo._active(roll, "other")
        self.assertEqual(ui.clicks, [])

    def test_monitor_runtime_activity_and_warnings_are_passive(self):
        ui = DialogModel(stage="scanning")
        roll = self.make_roll(ui)
        scan = demo._panel_state(roll)
        self.assertEqual((scan["phase"], scan["scanProgress"], scan["saveProgress"]), ("scanning", 37, None))
        ui.stage = "saving"
        self.assertEqual(demo._panel_state(roll)["phase"], "saving")
        ui.modal = "Scan Warnings"
        info = demo._panel_state(roll)
        self.assertEqual((info["phase"], info["noticeKind"]), ("notice", "dx"))
        self.assertFalse(info["canImport"])
        ui.modal, ui.stage = "", "idle"
        self.assertTrue(demo._panel_state(roll)["ready"])
        self.assertEqual(ui.clicks, [])

    def test_ignored_path_is_detected_before_disk_save(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            ui = DialogModel()
            ui.ignore_apply = True
            roll = self.make_roll(ui, Path(tmp).resolve() / "frames")
            with self.assertRaisesRegex(ScannerError, "ścieżki"):
                roll.export_group(3, None, False)
            self.assertNotIn((131, 1), ui.clicks)
            self.assertEqual(ui.index, 1)

    def test_unknown_modal_or_unexpected_warning_action_requires_operator(self):
        for title, caption in (("Confirmation", "OK"), ("Scan Warnings", "Yes")):
            ui = DialogModel(stage="scanning")
            ui.modal, ui.modal_ok = title, caption
            roll = self.make_roll(ui)
            roll.phase = "scanning"
            with self.assertRaises(ScannerError):
                roll.wait("test", lambda: True)
            self.assertEqual(ui.clicks, [])

    def test_exact_f235_reports_and_mixed_or_unknown_faults(self):
        self.assertEqual(notice_kind("WTO_HardwareError", CLEANING_REPORT), "cleaning")
        for bad in (CLEANING_REPORT.replace("0x48000000", "0x48000040"),
                    CLEANING_REPORT + "\n - Motor Fault", "Lens/Light Bar Cleaning Required"):
            self.assertIsNone(notice_kind("WTO_HardwareError", bad))
        self.assertEqual(notice_kind("Scan Warnings", DX_REPORT.replace("\n", " · ")), "dx")
        for bad in (DX_REPORT.replace("Speed: Good", "Speed: Bad"), DX_REPORT + "\nWrite Error",
                    DX_REPORT.replace("Framing - Bad: No", "Framing - Bad: Yes")):
            self.assertIsNone(notice_kind("Scan Warnings", bad))

    def test_operator_recovers_queued_roll_with_report_without_new_transport(self):
        ui = DialogModel(stage="scanned")
        ui.modal = "Scan Warnings"
        ui.ignore_name = True
        with tempfile.TemporaryDirectory() as tmp, patch.object(demo, "_binary", return_value=Path("OEM.exe")), \
                patch.object(demo, "_installed_client", return_value=ui.process), \
                patch.object(demo, "_exclusive_session", side_effect=nullcontext), \
                patch.object(demo, "_Windows", return_value=ui):
            status = demo._panel_state(self.make_roll(ui))
            self.assertTrue(status["canImport"])
            self.assertEqual(ui.clicks, [])
            original = deepcopy(ui.group)
            events = []
            files = demo.import_buffer(tmp, events.append, expected_session=status["session"])
            self.assertEqual([p.name for p in files], ["n001.tif", "n002.tif", "n003.tif"])
            self.assertEqual([int(tifffile.imread(p)[0, 0]) for p in files], [0, 1, 2])
            self.assertEqual(ui.group, original)
            self.assertIn((999, 2), ui.clicks)
            self.assertIn((102, 1013), ui.clicks)
            self.assertNotIn((102, 1000), ui.clicks)
            self.assertNotIn((102, 1012), ui.clicks)
            self.assertTrue(any(isinstance(m, dict) and m["notice"] for m in events))

    def test_cleaning_report_during_scan_continues_but_unknown_hardware_stops(self):
        for detail, expected in ((CLEANING_REPORT, True), (CLEANING_REPORT + " Motor fault", False)):
            ui = DialogModel(stage="scanning")
            ui.modal, ui.details = "WTO_HardwareError", detail
            roll = self.make_roll(ui)
            roll.phase = "scanning"
            if expected:
                self.assertTrue(roll.wait("transport", lambda: True))
                self.assertEqual(roll.warnings, [detail])
            else:
                with self.assertRaises(ScannerError):
                    roll.wait("transport", lambda: True)
                self.assertEqual(ui.clicks, [])

    def test_partial_save_error_preserves_verified_files_manifest_and_oem_group(self):
        class Damaged(DialogModel):
            def click(self, window, ident):
                super().click(window, ident)
                if (window, ident) == (131, 1) and self.index == 1:
                    frame = self.group[self.index]
                    out = Path(frame["folder"]) / (frame["file"] + ".tif")
                    with out.open("r+b") as short:
                        short.truncate(out.stat().st_size - 10)
        with tempfile.TemporaryDirectory() as tmp:
            ui = Damaged()
            original = deepcopy(ui.group)
            roll = self.make_roll(ui, Path(tmp) / "frames")
            with self.assertRaisesRegex(ScannerError, "niekompletny TIFF"):
                roll.export_group(3, None, False)
            self.assertTrue((roll.folder / "n001.tif").is_file())
            partial = json.loads((roll.folder / "roll.partial.json").read_text(encoding="utf-8"))
            self.assertEqual([frame["file"] for frame in partial["frames"]], ["n001.tif"])
            self.assertFalse((roll.folder / "roll.json").exists())
            self.assertEqual(ui.group, original)
            self.assertEqual(ui.index, 1)
            self.assertNotIn((102, 1012), ui.clicks)

    def test_import_existing_save_group_keeps_another_queued_roll_separate(self):
        class AnotherRoll(DialogModel):
            def text(self, ident):
                return "1" if ident == 1055 else super().text(ident)
        ui = AnotherRoll()
        with tempfile.TemporaryDirectory() as tmp, patch.object(demo, "_binary", return_value=Path("OEM.exe")), \
                patch.object(demo, "_installed_client", return_value=ui.process), \
                patch.object(demo, "_exclusive_session", side_effect=nullcontext), patch.object(demo, "_Windows", return_value=ui):
            files = demo.import_buffer(tmp)
            self.assertEqual(len(files), 3)
            self.assertNotIn((102, 1013), ui.clicks)
            self.assertNotIn((102, 1012), ui.clicks)

    def test_empty_completed_group_reports_no_frames_without_long_timeout_or_release(self):
        class Empty(DialogModel):
            def text(self, ident):
                return "0" if ident == 1048 else super().text(ident)
        ui = Empty(stage="idle")
        roll = self.make_roll(ui)
        clock = iter(i * .15 for i in range(500))
        with patch.object(demo.time, "monotonic", side_effect=lambda: next(clock)), patch.object(demo.time, "sleep"):
            with self.assertRaisesRegex(ScannerError, "żadnych klatek"):
                roll.capture("c41", 16, "35mm", False)
        self.assertNotIn((102, 1012), ui.clicks)

    def test_existing_process_open_only_brings_window_forward(self):
        ui = DialogModel()
        ui.foreground = Mock()
        with patch.object(demo, "_binary", return_value=Path("OEM.exe")), \
             patch.object(demo, "_installed_client", return_value=ui.process), \
             patch.object(demo, "_Windows", return_value=ui):
            self.assertTrue(demo.open_controls()["canImport"])
        ui.foreground.assert_called_once_with(102)
        self.assertEqual(ui.clicks, [])

    def test_public_import_uses_verified_process_and_no_transport(self):
        ui = DialogModel()
        with tempfile.TemporaryDirectory(dir=".") as tmp, \
             patch.object(demo, "_binary", return_value=Path("OEM.exe")), \
             patch.object(demo, "_installed_client", return_value=ui.process), \
             patch.object(demo, "_exclusive_session", side_effect=nullcontext), \
             patch.object(demo, "_Windows", return_value=ui):
            with self.assertRaises(ScannerError):
                demo.import_buffer(tmp, expected_session="different")
            files = demo.import_buffer(tmp, expected_session="81-33-102")
            self.assertEqual(len(files), 3)
            self.assertNotIn((102, 1000), ui.clicks)
            self.assertNotIn((102, 1012), ui.clicks)
            self.assertNotIn((102, 2), ui.clicks)

    def test_raw_rejected_before_oem_is_loaded(self):
        with patch.object(demo, "_binary", side_effect=AssertionError("hardware access")):
            with self.assertRaises(ScannerError):
                demo.scan(".", output="raw16")


if __name__ == "__main__":
    unittest.main()
