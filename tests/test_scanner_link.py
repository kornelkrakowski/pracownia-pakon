import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from app import LocalServer
import scanner_link


class TunnelTests(unittest.TestCase):
    def test_existing_remote_client_receives_text_including_notice(self):
        host = scanner_link.Host(Path("."), None)
        host._record({"message": "Brak kodu DX.", "notice": True})
        self.assertEqual(host.log, ["Brak kodu DX."])

    def test_transfers_original_frames_ir_and_dx_between_two_workstations(self):
        requests = []
        class Device:
            @staticmethod
            def status():
                return {"available": True, "connected": True, "message": "Test", "backend": "TLX"}

            class ScannerSession:
                def scan(self, folder, film, log, **args):
                    requests.append(args)
                    log({"message": "Oczekiwanie na film.", "phase": "ready"})
                    log({"message": "Brak kodu DX.", "notice": True})
                    log("Odebrano dane testowe.")
                    (folder / "n001.tif").write_bytes(b"RGB" * 50_000)
                    (folder / "n001.ir.tif").write_bytes(b"IR" * 1000)
                    meta = {"frames": [{"file": "n001.tif", "infrared": "n001.ir.tif", "product": 7}]}
                    (folder / "roll.json").write_text(json.dumps(meta), encoding="utf-8")
                    return [folder / "n001.tif"]

                def close(self):
                    pass

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host = scanner_link.Host(root / "pc", Device)
            server = LocalServer(0, None, scanner_host=host)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {"PAKON_BRIDGE_PORT": str(server.server_port)}):
                    self.assertTrue(scanner_link.status()["available"])
                    messages = []
                    frames = scanner_link.scan(root / "mac", "c41", messages.append, keep_warm=True)
                    self.assertIs(requests[0]["keep_warm"], True)
                    self.assertEqual(len(frames), 1)
                    self.assertEqual(frames[0].read_bytes(), b"RGB" * 50_000)
                    self.assertEqual((frames[0].parent / "n001.ir.tif").read_bytes(), b"IR" * 1000)
                    self.assertEqual(json.loads((frames[0].parent / "roll.json").read_text())["frames"][0]["product"], 7)
                    self.assertIsNone(host.owner)
                    self.assertIn("Odebrano dane testowe.", messages)
                    self.assertIn({"message": "Oczekiwanie na film.", "phase": "ready"}, messages)
                    self.assertIn({"message": "Brak kodu DX.", "notice": True}, messages)
                    with self.assertRaises(RuntimeError):
                        scanner_link._json("file/unknown/0")
            finally:
                server.shutdown()
                server.server_close()
                host.close()


if __name__ == "__main__":
    unittest.main()
