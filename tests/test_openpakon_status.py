"""Exercise the local OpenPakon status and acquisition phases with a synthetic service."""
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import scanner_unix


class Response(list):
    def getheader(self, name):
        return "text/event-stream"


class LocalMacScannerTests(unittest.TestCase):
    def test_scanner_status_preserves_cold_and_busy_information(self):
        for state, processing in (("cold", False), ("warm", True), ("unknown", False)):
            with self.subTest(state=state), patch("scanner_unix._state", return_value={"state": state, "processing": processing}):
                status = scanner_unix.status()
                self.assertEqual(status["serviceState"], state)
                self.assertEqual(status["processing"], processing)
                self.assertEqual(status["available"], state == "cold")

    def test_feed_and_actual_data_drive_indicator_before_save(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            folder = None

            @contextmanager
            def events(route, payload, timeout):
                nonlocal folder
                if route == "scan":
                    folder = root / payload["order"]
                    folder.mkdir()
                    raw = folder / "strip.raw"
                    raw.write_bytes(b"test")
                    result = [{"type": "order", "order": folder.name},
                              {"type": "progress", "bytes": 8},
                              {"type": "feed", "message": "Feed film"},
                              {"type": "progress", "bytes": 8},
                              {"type": "progress", "bytes": 12},
                              {"type": "progress", "bytes": 32},
                              {"type": "done", "path": str(raw)}]
                elif route == "save":
                    output = folder / "tiff"
                    output.mkdir()
                    (output / "frame_1.tif").write_bytes(b"synthetic TIFF")
                    result = [{"type": "done", "folder": str(output), "count": 1}]
                else:
                    result = [{"type": "done", "count": 1}]
                yield Response(b"data:" + json.dumps(event).encode() for event in result)

            def metadata(route, payload=None):
                if route == "frames":
                    return {"folder": str(folder)}
                self.assertEqual(route, "autoframe")
                return {"centres": [10], "frame_w": 20}

            log = []
            with patch.object(scanner_unix, "_state", return_value={"state": "warm", "work_dir": work}), \
                    patch.object(scanner_unix, "_response", side_effect=events), \
                    patch.object(scanner_unix, "_json", side_effect=metadata):
                frames = scanner_unix.ScannerSession().scan(root / "output", on_log=log.append)
            self.assertEqual(len(frames), 1)
            self.assertEqual([event["phase"] for event in log if isinstance(event, dict)],
                             ["warming", "ready", "scanning", "saving"])
