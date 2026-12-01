"""Regression checks for the native scanner button, route selection and localized diagnostics."""
from copy import deepcopy
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from test_desktop_scanner import App, make_state
from desktop_scanner import ScannerUI, monitor
from film_project import DEFAULT_RECIPE
from lang_scanner import ROWS
from language import LANGUAGES, current_language, set_language, tr, translate_message
from scan_route import effective_driver
from workstation import Workstation


class RoutingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.station = Workstation(Path(directory.name))
        self.station._start_worker = Mock()
        data = make_state()
        self.station.scanner = data["scanner"]
        self.station.oem = data["oem"]
        self.roll = self.station.album.roll()

    def start(self, **params):
        self.station.begin_scan({"rollId": self.roll["id"], **params})
        return self.station._start_worker.call_args.args[1]["driverMode"]

    def test_auto_f235_uses_direct_driver_and_preserves_operator_session(self):
        self.assertEqual(self.roll["scanSettings"]["driverMode"], "auto")
        self.assertEqual(self.start(), "tlx")
        self.station._start_worker.reset_mock()
        self.station.oem.update(open=True, ready=True, bufferFrames=0, scanRolls=0, session="test-session")
        self.station.scanner["available"] = False
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(self.roll["scanSettings"]["driverMode"], "auto")
        self.station._start_worker.assert_not_called()
        self.assertEqual(self.start(driverMode="demo-existing"), "demo-existing")
        self.assertEqual(self.station._start_worker.call_args.kwargs["session"], "test-session")

    def test_auto_preserves_buffer_and_blocks_busy_window(self):
        self.station.oem.update(open=True, connected=True, ready=True, bufferFrames=44, scanRolls=0)
        with self.assertRaisesRegex(ValueError, "bufor"):
            self.start()
        self.station.oem.update(bufferFrames=0, ready=False, busy=True, modal="Scan Warnings")
        with self.assertRaises(ValueError):
            self.start()
        self.station._start_worker.assert_not_called()

    def test_auto_preserves_other_paths_and_explicit_choice(self):
        self.assertEqual(self.start(output="raw16"), "tlx")
        self.assertEqual(self.start(output="lab", batchDirectory=str(self.station.storage)), "tlx")
        self.assertEqual(self.start(driverMode="tlx", batchDirectory=""), "tlx")
        self.assertEqual(self.roll["scanSettings"]["driverMode"], "tlx")
        for model in ["F-135 / F-135 Plus", "F-335", "Pakon (rozruch)"]:
            self.station.scanner["devices"] = [{"model": model}]
            self.assertEqual(self.start(driverMode="auto"), "tlx")


class NativeScannerLanguageTests(unittest.TestCase):
    def setUp(self):
        self.initial_language = current_language()
        self.addCleanup(set_language, self.initial_language)
        set_language("pl")
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def app(self):
        app = App(self.root)
        wrapper = tk.Frame(self.root)
        self.addCleanup(wrapper.destroy)
        panel = app.panel = ScannerUI(app, wrapper)
        panel.refresh(deepcopy(app.station.data))
        return app, panel

    def test_each_language_shows_localized_status_and_same_driver_codes(self):
        for code in LANGUAGES:
            with self.subTest(language=code):
                set_language(code)
                app, panel = self.app()
                self.assertEqual(panel.start.cget("text"), tr("Skanuj rolkę"))
                self.assertEqual(panel.start_new.cget("text"), tr("Skanuj nową rolkę"))
                if code != "pl":
                    self.assertNotEqual(panel.start_new.cget("text"), "Skanuj nową rolkę")
                    stale = "Wybrana rolka uległa zmianie. Sprawdź bieżącą rolkę przed skanowaniem."
                    self.assertNotEqual(translate_message(stale), stale)
                self.assertEqual(panel._get("driverMode"), "auto")
                self.assertEqual(panel.variables["driverMode"].get(), tr("Automatyczny wybór sterownika"))
                self.assertEqual(panel.feedback.get(), tr("Gotowy do rozpoczęcia skanu."))
                app.station.data.update(scanning=True, log=[{"time":"12:00", "message":"Skaner gotowy. Podaj film zgodnie z sygnalizacją skanera."}])
                panel.refresh(deepcopy(app.station.data))
                self.assertEqual(panel.feedback.get(), tr("Skaner gotowy. Podaj film zgodnie z sygnalizacją skanera."))
                app.station.data["oem"].update(open=True, phase="buffered", scanRolls=0, bufferFrames=44, scanText="Scanning (25%)")
                panel.refresh(deepcopy(app.station.data))
                output = panel.readout.get("1.0", "end")
                self.assertIn(tr("Klatki") + ": 44", output)
                self.assertIn(tr("Skanowanie"), output)
                self.assertNotIn("%", output)
                self.assertEqual(translate_message("Zeskanowano klatki: 44."), tr("Zeskanowano klatki: {count}.", count=44))
                self.assertFalse(app.station.calls)
        self.assertGreater(len(ROWS), 300)

    def test_button_acknowledges_start_then_shows_immediate_or_worker_failure(self):
        app, panel = self.app()
        app.station.begin_scan = Mock(side_effect=RuntimeError("test rejection"))
        panel.start.invoke()
        self.assertIn("Przekazuję", panel.feedback.get())
        self.assertTrue(panel.start.instate(["disabled"]))
        panel.start.invoke()
        self.assertEqual(len(app.pending), 1)
        app.finish()
        self.assertIn("test rejection", panel.feedback.get())
        app.station.begin_scan.assert_called_once()
        app.station.begin_scan.side_effect = None
        panel.start.invoke()
        app.finish()
        app.station.data["rolls"][0].update(status="error", lastError="InitializeScanner\nCN_CiDllRoot EC_WIN_LoadLibrary (126) PakonIMAu.dll")
        panel.refresh(deepcopy(app.station.data))
        self.assertIn("PakonIMAu.dll", panel.feedback.get())
        self.assertFalse(panel.start.instate(["disabled"]))

    def test_new_roll_validation_rejection_reenables_both_buttons_and_keeps_source(self):
        app, panel = self.app()
        original = deepcopy(app.station.data["rolls"])
        message = "Wybrana rolka uległa zmianie. Sprawdź bieżącą rolkę przed skanowaniem."
        app.station.begin_scan = Mock(side_effect=ValueError(message))
        panel.start_new.invoke()
        app.finish()
        self.assertEqual(app.station.begin_scan.call_args.kwargs, {"new_roll": True})
        self.assertEqual(app.station.data["rolls"], original)
        self.assertEqual(panel.roll["id"], "a")
        self.assertIn(message, panel.feedback.get())
        self.assertFalse(panel.start_new.instate(["disabled"]))
        self.assertFalse(panel.start.instate(["disabled"]))

    def test_primary_actions_remain_together_in_a_narrow_window(self):
        for language in LANGUAGES:
            with self.subTest(language=language):
                set_language(language)
                _, panel = self.app()
                starts_width = panel.start.winfo_reqwidth() + panel.start_new.winfo_reqwidth() + 5
                self.assertLessEqual(starts_width, 370)
                panel._layout_actions(starts_width)
                self.assertEqual(panel.start.grid_info()["row"], panel.start_new.grid_info()["row"])
                self.assertGreater(panel.cancel.grid_info()["row"], panel.start.grid_info()["row"])
                self.assertGreater(panel.sheet.grid_info()["row"], panel.start_new.grid_info()["row"])
                panel._layout_actions(1200)
                self.assertEqual(panel.sheet.grid_info()["row"], panel.start.grid_info()["row"])

    def test_explicit_direct_route_offers_separate_mode_change_only(self):
        app, panel = self.app()
        app.station.data["rolls"][0]["scanSettings"]["driverMode"] = "tlx"
        app.station.data["scanner"]["available"] = False
        app.station.data["oem"].update(open=True, ready=True, bufferFrames=0, scanRolls=0)
        panel.refresh(deepcopy(app.station.data))
        self.assertTrue(panel.start.instate(["disabled"]))
        self.assertEqual(panel._alternative(), "demo-existing")
        panel.mode_button.invoke()
        app.finish()
        self.assertEqual(panel._get("driverMode"), "demo-existing")
        self.assertFalse(panel.start.instate(["disabled"]))
        self.assertTrue(all(call[0] == "settings" for call in app.station.calls))
        app.station.data["oem"].update(canImport=True, bufferFrames=4)
        panel.refresh(deepcopy(app.station.data))
        self.assertTrue(panel.start.instate(["disabled"]))
        self.assertFalse(panel.import_button.instate(["disabled"]))
        self.assertIn("bufor", panel.feedback.get())


if __name__ == "__main__":
    unittest.main()
