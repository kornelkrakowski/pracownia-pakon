import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import scanner_backend as scanner


class ScannerDataTests(unittest.TestCase):
    def test_lookup_requires_an_assigned_iso_for_the_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            table = Path(folder) / "dx.dpi"
            table.write_text("#  7   EXAMPLE   FAMILY\n0 50 100 0 0 0 0 0 0 0 0 0 0 0 0 0\n")
            self.assertEqual(scanner._film_table(table), {
                (7, 1): {"iso": 50, "film_family": "EXAMPLE FAMILY"},
                (7, 2): {"iso": 100, "film_family": "EXAMPLE FAMILY"},
            })


@unittest.skipUnless(os.name == "nt", "Windows OEM SDK")
class PassiveScannerTests(unittest.TestCase):
    def test_read_only_device_status(self):
        state = scanner.status()
        self.assertIsInstance(state["connected"], bool)
        self.assertIsInstance(state["available"], bool)
        self.assertEqual(bool(state["devices"]), state["connected"])
        for item in state["devices"]:
            self.assertIn(item["pid"], scanner.MODELS)

    def test_all_warm_ids_select_the_expected_oem_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(scanner, "_installation", return_value=(root, None, None, [])), \
                    patch.object(scanner, "_other_clients", return_value=[]):
                for pid, engine in scanner.ENGINES.items():
                    device = dict(pid=pid, model=scanner.MODELS[pid], started=True, driver="Pakon")
                    (root / engine).touch()
                    with self.subTest(pid=pid), patch.object(scanner, "_present_devices", return_value=[device]):
                        state = scanner.status()
                        self.assertTrue(state["available"])
                        self.assertEqual(state["aps"], pid == "35F2")
                        self.assertEqual(state["keepWarmSupported"], pid == "35F2")

    def test_a_known_competing_session_blocks_hardware_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "TLA.dll").touch()
            device = dict(pid="35F2", model="F-235", started=True, driver="F235USB")
            with patch.object(scanner, "_installation", return_value=(root, None, None, [])), \
                    patch.object(scanner, "_present_devices", return_value=[device]), \
                    patch.object(scanner, "_other_clients", return_value=["TLXClientDemo.exe"]), \
                    patch.object(scanner, "_build", side_effect=AssertionError("bridge started")):
                with self.assertRaisesRegex(scanner.ScannerError, "TLXClientDemo"):
                    scanner.scan(folder)

    def test_x86_sdk_load_and_16_bit_rgb_ir_tiffs(self):
        missing = scanner._installation()[-1]
        if missing:
            self.skipTest("Brak lokalnej instalacji OEM: " + ", ".join(missing))
        with tempfile.TemporaryDirectory() as folder:
            binary, interop = scanner._build(folder)
            probe = subprocess.run([binary, interop, "--check"], capture_output=True, text=True,
                                   encoding="utf-8", timeout=20, check=True)
            self.assertIn("x32", json.loads(probe.stdout)["message"])
            # An open workstation can own the SDK. Neither path sends a scan request.
            oem = scanner._installation()[0]
            session = subprocess.run([binary, interop, "--serve", oem], cwd=oem, input="",
                                     capture_output=True, encoding="utf-8", timeout=20)
            if session.returncode:
                self.assertEqual(session.returncode, 1)
                self.assertEqual(json.loads(session.stdout), {
                    "type": "error", "message": "Skaner jest używany przez inną sesję aplikacji.",
                })
            rgb = Path(folder) / "frame.tif"
            subprocess.run([binary, interop, "--test-tiff", rgb], check=True, timeout=20)
            # Read the TIFF directory and pixels, including values above 8 bits.
            for path, samples, expected in [
                (rgb, 3, (1, 300, 1024, 2, 301, 1025, 3, 302, 1026, 511, 303, 1027)),
                (rgb.with_suffix(".ir.tif"), 1, (4092, 4093, 4094, 4095)),
            ]:
                data = path.read_bytes()
                magic, offset = struct.unpack_from("<HI", data, 2)
                self.assertEqual(magic, 42)
                (count,) = struct.unpack_from("<H", data, offset)
                tags = {}
                for index in range(count):
                    tag, kind, length, value = struct.unpack_from("<HHII", data, offset + 2 + 12 * index)
                    tags[tag] = value
                self.assertEqual((tags[256], tags[257], tags[277]), (2, 2, samples))
                if samples == 1:
                    self.assertEqual(tags[258], 16)
                else:
                    self.assertEqual(struct.unpack_from("<3H", data, tags[258]), (16, 16, 16))
                self.assertEqual(struct.unpack_from("<" + "H"*len(expected), data, tags[273]), expected)


if __name__ == "__main__":
    unittest.main()
