"""Exercise native scanner controls with a fake station and a hidden Tk root."""
from copy import deepcopy
from pathlib import Path
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_scanner import CHOICES, ScannerUI, monitor
from film_project import DEFAULT_RECIPE


def make_state():
    def roll(key):
        return {"id": key, "name": "Ta sama nazwa", "status": "queued", "frameCount": 0,
                "scanSettings": dict(DEFAULT_RECIPE), "filmCount": {"started": False, "count": 0}}
    return {"scanner": {"devices": [{"model": "Pakon F-235"}], "available": True, "connected": True,
                        "aps": True, "demoInstalled": True, "demoAvailable": True, "backend": "Pakon OEM TLX",
                        "ice": {"oem_library_present": True}},
            "oem": {"open": False, "available": True}, "rolls": [roll("a"), roll("b")], "activeRollId": "a",
            "scanning": False, "log": [], "warmSession": False}


class Station:
    def __init__(self):
        self.data = make_state()
        self.calls = []

    def manage_roll(self, action, data):
        self.calls.append((action, deepcopy(data)))
        roll = next(r for r in self.data["rolls"] if r["id"] == data["id"])
        roll["scanSettings"] = dict(data["scanSettings"])

    def begin_scan(self, data, *, new_roll=False):
        self.calls.append(("scan-new-roll" if new_roll else "scan", deepcopy(data)))

    def import_oem(self, data):
        self.calls.append(("import", deepcopy(data)))

    def cancel(self):
        self.calls.append(("cancel",))

    def set_keep_warm(self, value):
        self.calls.append(("keep-warm", value))
        self.data["keepWarm"] = value

    def open_oem(self):
        self.calls.append(("OEM",))

    def refresh(self):
        self.calls.append(("passive",))


class App:
    def __init__(self, root):
        self.root, self.station, self.messages = root, Station(), []
        self.pending = []

    def run(self, action, done=None):
        self.pending.append((action, done))

    def finish(self):
        while self.pending:
            action, done = self.pending.pop(0)
            result = action()
            self.panel.refresh(deepcopy(self.station.data))
            if done:
                done(result)

    def select_roll(self, key):
        self.station.data["activeRollId"] = key
        self.panel.refresh(deepcopy(self.station.data))

    def message(self, text):
        self.messages.append(text)

    def view(self, name):
        self.messages.append(name)


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = App(self.root)
        self.panel = self.app.panel = ScannerUI(self.app, self.root)
        self.data = self.app.station.data
        self.update()

    def update(self):
        self.panel.refresh(deepcopy(self.data))

    def choose(self, key, value):
        self.panel._set(key, value)
        self.panel._changed()
        self.app.finish()

    def test_idle_refresh_never_touches_driver(self):
        for state in ("idle", "scanning", "warning", "saving", "buffered"):
            self.data["oem"].update(open=True, phase=state, bufferFrames=None, scanRolls=0,
                                    scanText="Scanning (23%)", saveText="Saving 12,5 %",
                                    warning="Lamp", message="Checking (1%)")
            self.update()
            self.assertNotIn("%", self.panel.readout.get("1.0", "end"))
        self.assertIn("Lamp", self.panel.readout.get("1.0", "end"))
        self.assertIn("Rolki: 0", self.panel.readout.get("1.0", "end"))
        self.assertNotIn("Klatki: 0", self.panel.readout.get("1.0", "end"))
        self.assertEqual(self.app.station.calls, [])
        self.assertEqual(self.app.pending, [])

    def test_scan_payload_and_roll_identity(self):
        self.choose("expectedFrames", 24)
        self.choose("film", "ecn2")
        self.choose("resolution", 8)
        self.choose("output", "raw16")
        self.panel.variables["gapFraming"].set(True)
        self.panel.controls["ice"].invoke()
        self.app.finish()
        self.panel.start.invoke()
        self.app.select_roll("b")
        self.app.finish()
        name, args = self.app.station.calls[-1]
        self.assertEqual((name, args["rollId"], args["film"], args["expectedFrames"]), ("scan", "a", "ecn2", 24))
        self.assertEqual((args["resolution"], args["output"], args["ice"], args["gapFraming"]),
                         (8, "raw16", True, True))
        self.assertEqual(self.panel._get("expectedFrames"), 36)
        self.assertEqual(self.panel._get("film"), "c41")
        self.panel.next_button.invoke()
        self.assertEqual(self.data["activeRollId"], "a")

    def test_menu_restrictions_and_unavailable_transport(self):
        self.choose("film", "bw")
        self.assertTrue(self.panel.controls["ice"].instate(["disabled"]))
        self.choose("film_format", "aps")
        self.assertTrue(self.panel.controls["gapFraming"].instate(["disabled"]))
        self.assertNotIn(CHOICES["film"]["positive"], self.panel.controls["film"].cget("values"))
        self.data["scanner"]["aps"] = False
        self.update()
        self.assertTrue(self.panel.start.instate(["disabled"]))
        self.choose("film_format", "35mm")
        self.choose("film", "c41")
        self.data["scanner"]["ice"]["oem_library_present"] = False
        self.update()
        self.assertTrue(self.panel.controls["ice"].instate(["disabled"]))
        self.choose("output", "raw16")
        self.assertFalse(self.panel.controls["ice"].instate(["disabled"]))
        self.choose("driverMode", "demo-existing")
        self.assertTrue(self.panel.start.instate(["disabled"]))
        self.assertTrue(self.panel.controls["output"].instate(["disabled"]))
        self.assertTrue(self.panel.controls["batch"].instate(["disabled"]))
        self.assertEqual(self.panel._get("output"), "lab")
        self.data["oem"].update(open=True, ready=True)
        self.data["scanner"]["available"] = False
        self.update()
        self.assertFalse(self.panel.start.instate(["disabled"]))

    def test_folder_and_retry_after_failed_scan(self):
        self.data["rolls"][0]["status"] = "error"
        self.update()
        self.assertIn("Ponów", self.panel.start.cget("text"))
        self.panel.controls["batch"].invoke()
        self.panel.start.invoke()
        self.assertFalse(self.app.pending)
        self.assertIn("folder", self.app.messages[-1])
        self.panel.variables["batchDirectory"].set("C:/film")
        self.choose("autoExport", "tiff")
        self.panel.start.invoke()
        self.app.finish()
        self.assertEqual(self.app.station.calls[-1][1]["batchDirectory"], "C:/film")
        self.assertEqual(self.app.station.calls[-1][1]["autoExport"], "tiff")
        self.data["warmSession"] = True
        self.update()
        self.panel.cancel.invoke()
        self.app.finish()
        self.assertEqual(self.app.station.calls[-1], ("cancel",))

    def test_oem_and_cancel_are_separate_explicit_operations(self):
        self.panel.oem_button.invoke()
        self.app.finish()
        self.assertEqual(self.app.station.calls, [("OEM",)])
        self.data["oem"].update(open=True, phase="buffered", canImport=True, bufferFrames=44)
        self.update()
        with patch("desktop_scanner.messagebox.askyesno", return_value=True):
            self.panel.import_button.invoke()
            self.app.finish()
            self.assertEqual(self.app.station.calls[-1], ("import", {"rollId": "a"}))
            self.data.update(scanning=True, scanningRollId="a", activeRollId="b")
            self.update()
            self.assertTrue(self.panel.start.instate(["disabled"]))
            self.assertTrue(self.panel.import_button.instate(["disabled"]))
            self.assertTrue(self.panel.oem_button.instate(["disabled"]))
            self.assertTrue(self.panel.target.instate(["disabled"]))
            self.assertEqual(self.panel.roll["id"], "a")
            self.panel.cancel.invoke()
            self.app.finish()
        self.assertEqual(self.app.station.calls[-1], ("cancel",))

    def test_next_segment_and_frame_plan(self):
        self.data["rolls"][0].update(frameCount=8, filmCount={"started": True, "count": 7})
        self.update()
        self.assertIn("dalszy odcinek", self.panel.start.cget("text"))
        self.assertIn("7", self.panel.count_note.cget("text"))

    def test_keep_warm_is_a_station_preference_and_accepts_explicit_supported_choice(self):
        self.assertFalse(self.panel.keep_warm_value.get())
        self.assertTrue(self.panel.keep_warm.instate(["disabled"]))
        self.assertIn("żywotność", self.panel.keep_warm_note.cget("text"))
        self.data["scanner"]["keepWarmSupported"] = True
        self.update()
        self.panel.keep_warm.invoke()
        self.assertTrue(self.panel.keep_warm.instate(["disabled"]))
        self.assertTrue(self.panel.start.instate(["disabled"]))
        self.update()
        self.assertTrue(self.panel.keep_warm_value.get())
        self.app.finish()
        self.assertEqual(self.app.station.calls, [("keep-warm", True)])
        self.assertFalse(self.panel.keep_warm.instate(["disabled"]))
        self.assertIn("Zakończ sesję", self.panel.keep_warm_note.cget("text"))
        self.app.select_roll("b")
        self.assertTrue(self.panel.keep_warm_value.get())
        self.assertNotIn("keepWarm", self.panel._payload())
        self.assertNotIn("keepWarm", self.data["rolls"][1]["scanSettings"])
        self.data["scanner"].update(connected=False, keepWarmSupported=False)
        self.update()
        self.assertFalse(self.panel.keep_warm.instate(["disabled"]))
        self.panel.keep_warm.invoke()
        self.app.finish()
        self.assertEqual(self.app.station.calls[-1], ("keep-warm", False))
        self.assertTrue(self.panel.keep_warm.instate(["disabled"]))

    def test_keep_warm_disables_new_opt_ins_in_demo_or_during_a_scan_and_restores_failed_save(self):
        self.data["scanner"]["keepWarmSupported"] = True
        self.update()
        self.choose("driverMode", "demo")
        self.assertTrue(self.panel.keep_warm.instate(["disabled"]))
        self.choose("driverMode", "demo-existing")
        self.assertTrue(self.panel.keep_warm.instate(["disabled"]))
        self.data.update(keepWarm=True, scanning=True)
        self.update()
        self.assertTrue(self.panel.keep_warm.instate(["disabled"]))
        self.data["scanning"] = False
        self.update()
        self.assertFalse(self.panel.keep_warm.instate(["disabled"]))
        with patch.object(self.app.station, "set_keep_warm", side_effect=ValueError("test rejection")):
            self.panel.keep_warm.invoke()
            self.app.finish()
        self.assertTrue(self.panel.keep_warm_value.get())
        self.assertIn("test rejection", self.app.messages)
        self.assertFalse(self.panel.keep_warm.instate(["disabled"]))

    def test_new_roll_and_continue_share_the_recipe_and_start_lock(self):
        self.data["rolls"][0]["frameCount"] = 8
        self.update()
        self.choose("expectedFrames", 24)
        self.choose("film", "ecn2")
        self.choose("resolution", 8)
        self.choose("output", "raw16")
        self.panel.controls["batch"].invoke()
        self.panel.variables["batchDirectory"].set("C:/film")
        self.choose("autoExport", "tiff")
        expected = {"rollId": "a", **self.panel._payload()}
        self.panel.start_new.invoke()
        self.assertTrue(self.panel.start.instate(["disabled"]))
        self.assertTrue(self.panel.start_new.instate(["disabled"]))
        self.panel.start_new.invoke()
        self.panel.start.invoke()
        self.assertEqual(len(self.app.pending), 1)
        self.app.finish()
        self.assertEqual(self.app.station.calls[-1], ("scan-new-roll", expected))
        self.panel.start.invoke()
        self.app.finish()
        self.assertEqual(self.app.station.calls[-1], ("scan", expected))

    def test_new_roll_requires_valid_options_idle_connected_scanner(self):
        self.panel.controls["batch"].invoke()
        self.panel.start_new.invoke()
        self.assertFalse(self.app.pending)
        self.assertIn("folder", self.app.messages[-1])
        self.panel.controls["batch"].invoke()
        self.data["scanning"] = True
        self.update()
        self.assertTrue(self.panel.start_new.instate(["disabled"]))
        self.panel.start_new.invoke()
        self.data["scanning"] = False
        self.data["scanner"]["connected"] = False
        self.update()
        self.assertTrue(self.panel.start_new.instate(["disabled"]))
        self.panel.start_new.invoke()
        self.assertFalse(self.app.pending)

    def test_refresh_preserves_partial_folder_and_catches_external_settings(self):
        self.panel.controls["batch"].invoke()
        self.panel.variables["batchDirectory"].set("C:/sca")
        self.update()
        self.assertEqual(self.panel.variables["batchDirectory"].get(), "C:/sca")
        self.data["rolls"][0]["scanSettings"]["resolution"] = 4
        self.update()
        self.assertEqual(self.panel._get("resolution"), 4)


if __name__ == "__main__":
    unittest.main()
