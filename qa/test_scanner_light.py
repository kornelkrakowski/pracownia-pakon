"""Offline regression checks for the native scanner light and its shared monitor."""
from copy import deepcopy
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import Mock, patch

from test_desktop_scanner import make_state
from app import LocalServer
from desktop import Desktop
from desktop_scanner import LIGHTS, monitor, scanner_light_state
from scanner_monitor import scanner_notices
from language import LANGUAGES, current_language, set_language, tr
from workstation import Workstation


class PhaseTests(unittest.TestCase):
    def test_known_direct_advisories_and_unknown_warning_bits(self):
        prefix = "Ostrzeżenie skanera: "
        clean = "Skaner zaleca czyszczenie obiektywu i listwy świetlnej."
        dx = "Nie odczytano pełnego kodu DX. Klatki można zapisać z numeracją kolejnościową."
        framing = "Skaner przekazał raport kadrowania. Sprawdź podział klatek na stykówce."
        cleaning = prefix + "0x48000000 HARDWARE_CB_CLEANING_REQUIRED, HARDWARE_CB_FILM_SENSE_ENTRY"
        self.assertEqual(scanner_notices({"scanNotice": cleaning}), [clean])
        report = prefix + "0x00000803 SCANW_DX_BAD, SCANW_FILM_PRODUCT_AND_SPECIFIER_BAD, SCANW_FRAMING_BAD"
        self.assertEqual(scanner_notices({"scanNotice":report}), [dx,framing])
        mixed = report + ", 0x00100000"
        self.assertEqual(scanner_notices({"scanNotice":mixed}), [dx,framing,mixed])

    def test_device_observations(self):
        for state, expected in (
                ({}, "unknown"),
                ({"scanner": {"connected": False}, "oem": {"checkedAt": "12:01"}}, "offline"),
                ({"scanner": {"backend": "OpenPakon", "serviceState": "unknown"}}, "unknown"),
                ({"scanner": {"connected": True, "backend": "OpenPakon", "available": True,
                             "devices": [{"started": False}]}}, "cold"),
                ({"scanner": {"connected": True, "available": True}, "rolls": [{"lastError": "Old fault"}],
                  "scanError": "Old fault", "scanPhase": "idle"}, "ready"),
                ({"scanner": {"connected": True, "devices": [{"started": False}]}}, "error"),
                ({"scanner": {"connected": True, "available": True}, "oem": {"open": True, "phase": "idle"}}, "warning"),
                ({"scanner": {"connected": True}, "oem": {"open": True, "ready": True, "phase": "idle"},
                  "activeRollId":"a", "rolls":[{"id":"a","scanSettings":{"driverMode":"demo-existing"}}]}, "ready"),
                ({"oem": {"open": True, "phase": "notice", "noticeKind": "dx", "canImport": True}}, "buffered")):
            with self.subTest(state=state):
                self.assertEqual(scanner_light_state(state), expected)

    def test_operation_telemetry_takes_priority_over_maintenance(self):
        panel = {"open": True, "phase": "notice", "noticeKind": "cleaning", "notice": "Lens"}
        for phase in ("warming", "preparing", "scanning", "ready", "saving", "error"):
            state = {"scanPhase": phase, "scanning": True, "oem": panel}
            with self.subTest(phase=phase):
                self.assertEqual(scanner_light_state(state), phase)
                title, details = monitor(state)
                self.assertEqual(title, tr(LIGHTS[phase][0]))
                self.assertIn(tr("Informacja") + "\nLens", details)
                self.assertNotIn(tr("Ostatni błąd operacji"), details)


class HttpLightTests(unittest.TestCase):
    def test_api_state_and_passive_poll_publish_shared_light(self):
        state = make_state()
        station = Mock()
        station.state.side_effect = lambda: deepcopy(state)
        server = LocalServer(0, station)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        self.addCleanup(client.close)
        for phase in ("warming", "ready", "scanning", "saving", "error"):
            state.update(scanning=True, scanPhase=phase)
            client.request("GET", "/api/state")
            fetched = json.loads(client.getresponse().read())
            self.assertEqual(fetched["scannerLight"], scanner_light_state(state))
            client.request("POST", "/api/oem-status", body="{}", headers={"Content-Type":"application/json"})
            polled = json.loads(client.getresponse().read())
            self.assertEqual(polled["state"]["scannerLight"], fetched["scannerLight"])
            self.assertEqual(set(fetched["driverProblems"]), {"tlx", "demo", "demo-existing"})
        self.assertEqual(station.refresh.call_count, 5)
        station.begin_scan.assert_not_called()


class WindowTests(unittest.TestCase):
    def test_clickable_header_and_scanner_monitor_in_every_language(self):
        initial = current_language()
        self.addCleanup(set_language, initial)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch("workstation.scanner_monitor.desktop_provider", return_value=None):
            station = Workstation(Path(directory.name))
        simulation = station.state()
        simulated = make_state()
        simulation.update(scanner=simulated["scanner"], oem=simulated["oem"])
        station.state = lambda: deepcopy(simulation)
        station.refresh = Mock(return_value=simulated["scanner"])
        station.begin_scan = Mock(side_effect=AssertionError("Unexpected acquisition"))
        root = tk.Tk()
        window = Desktop(root, station)
        self.addCleanup(window._destroy)
        root.geometry("810x550+16000+16000")
        header, panel = window.scanner_light, window.scanner_ui
        note = "Skaner zaleca czyszczenie obiektywu i listwy świetlnej."
        for code in LANGUAGES:
            window.change_language(code)
            window.view("project")
            header, panel = window.scanner_light, window.scanner_ui
            root.update_idletasks()
            peers = [w.cget("text") for w in header.widget.master.winfo_children() if isinstance(w, ttk.Button)]
            self.assertIn(tr("Importuj…"), peers)
            self.assertIn(tr("Eksportuj…"), peers)
            header.widget.invoke()
            self.assertEqual(window.page, "scanner")
            self.assertEqual(panel.monitor_tabs.select(), str(panel.monitor_page))
            self.assertNotEqual(panel.oem_button.master, panel.monitor_page)
            simulation.update(oem=dict(open=True, phase="notice", noticeKind="cleaning", notice=note))
            for phase in ("preparing", "warming", "ready", "scanning", "saving", "error"):
                simulation.update(scanning=True, scanPhase=phase)
                for page in ("scanner", "project", "sheet", "edit"):
                    window.view(page)
                    root.update_idletasks()
                    self.assertTrue(header.widget.winfo_ismapped())
                    self.assertEqual(header.code, phase)
                    self.assertEqual(header.widget.cget("text"), tr("Skaner · {state}", state=tr(LIGHTS[phase][0])))
                    self.assertEqual(panel.phase.cget("text"), tr(LIGHTS[phase][0]))
                    self.assertEqual(header.images[LIGHTS[phase][1]].get(7, 7), self.rgb(LIGHTS[phase][1]))
                    self.assertLessEqual(header.widget.winfo_rootx() + header.widget.winfo_width(),
                                         root.winfo_rootx() + root.winfo_width())
                self.assertIn(tr(note), panel.feedback.get())
            simulation.update(scanning=False, scanPhase="idle", oem={"phase":"closed", "open":False})
        station.begin_scan.assert_not_called()

    @staticmethod
    def rgb(color):
        return tuple(int(color[i:i+2],16) for i in (1,3,5))


if __name__ == "__main__":
    unittest.main()
