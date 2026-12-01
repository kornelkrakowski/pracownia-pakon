import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import tifffile

from app import LocalServer
from frame_numbering import export_stems
import scanner_link
from workstation import Workstation


class OperatorConnectionTests(unittest.TestCase):
    def test_phase_notices_and_terminal_empty_scan_keep_previous_frames(self):
        observations = []
        with tempfile.TemporaryDirectory() as tmp:
            station = Workstation(Path(tmp))
            station.scanner.update(available=True, connected=True)
            station.oem_driver = None
            image = Path(tmp) / "previous.tif"
            tifffile.imwrite(image, np.zeros((64, 64), dtype=np.uint8))
            station.import_images({"paths": [str(image)]})
            previous = [f["id"] for f in station.frames]
            def empty(destination, film, log, **kwargs):
                for phase in ("warming", "ready", "scanning", "saving"):
                    log({"message": phase, "phase": phase})
                    observations.append(station.state()["scanPhase"])
                log({"message": "DX read bad", "notice": True})
                return []
            with patch.object(station.backend, "scan", side_effect=empty):
                station.begin_scan({"driverMode": "tlx"})
                station.worker.join(5)
            state = station.state()
            self.assertEqual(observations, ["warming", "ready", "scanning", "saving"])
            self.assertEqual(state["scanPhase"], "error")
            self.assertEqual(state["scanNotice"], "DX read bad")
            self.assertIn("żadnych klatek", state["scanError"])
            self.assertEqual([f["id"] for f in state["frames"]], previous)
            self.assertIn("DX read bad", (Path(tmp) / "Skany/Rolka-0001/Przebieg skanowania.txt").read_text(encoding="utf-8"))
            station.close()

    def test_remote_monitor_and_existing_buffer_import_do_not_start_capture(self):
        usb = {"connected": True, "available": False, "devices": [], "message": "Panel Pakon otwarty."}
        hardware = SimpleNamespace(status=lambda: usb, ScannerSession=Mock())
        panel = {"available": True, "canImport": True, "open": True, "ready": False,
                 "session": "session-f235", "bufferFrames": 2, "scanRolls": 0, "phase": "buffered"}
        def capture_buffer(folder, log, *, cancel, expected_session):
            self.assertEqual(expected_session, panel["session"])
            paths = [folder / f"n{i:03d}.tif" for i in (1, 2)]
            for path in paths:
                tifffile.imwrite(path, np.zeros((40, 60), dtype=np.uint8))
            (folder / "roll.json").write_text(json.dumps({"frames": [
                {"file": p.name, "edge_name": "DX_ERROR", "edge_number": -2147483648} for p in paths]}))
            return paths
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host = scanner_link.Host(root / "pc", hardware)
            server = LocalServer(0, None, scanner_host=host)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {"PAKON_BRIDGE_PORT": str(server.server_port)}), \
                        patch("scanner_demo.desktop_state", return_value=panel), \
                        patch("scanner_demo.open_controls") as open_panel, \
                        patch("scanner_demo.import_buffer", side_effect=capture_buffer) as importer:
                    station = Workstation(root / "mac")
                    try:
                        station.refresh()
                        self.assertTrue(station.state()["oem"]["supported"])
                        self.assertEqual(station.oem["phase"], "buffered")
                        self.assertEqual(station.oem["bufferFrames"], 2)
                        station.open_oem()
                        open_panel.assert_called_once()
                        station.import_oem({"rollId": station.album.active_id})
                        station.worker.join(10)
                        self.assertFalse(station.scanning)
                        self.assertIsNone(station.scan_error)
                        self.assertEqual(len(station.frames), 2)
                        self.assertIsNone(station.frames[0]["dx"]["edge_name"])
                        self.assertNotIn("ice", station.frames[0])
                        importer.assert_called_once()
                        hardware.ScannerSession.return_value.scan.assert_not_called()
                    finally:
                        station.close()
            finally:
                server.shutdown()
                server.server_close()
                host.close()

    def test_dx_fallback_starts_at_first_readable_after_leader(self):
        frames = [{"id": str(i), "name": "DX_ERROR", "dx": {}, "captureIndex": i, "readable": i == 3}
                  for i in range(1, 6)]
        stems = export_stems(frames[::-1], "edge")
        self.assertEqual([stems[f["id"]] for f in frames],
                         ["rozbieg-01", "rozbieg-02", "n01", "n02", "n03"])


if __name__ == "__main__":
    unittest.main()
