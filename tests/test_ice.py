"""Exercise ICE decisions and installed OEM interfaces without opening a device."""
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import ice_support
import scanner_backend
import scanner_demo


class IceTests(unittest.TestCase):
    def test_silver_and_chromogenic_bw_are_distinct(self):
        for output in ("lab", "raw16"):
            with self.assertRaisesRegex(ValueError, "srebrowego"):
                ice_support.validate_ice(True, "bw", output)
            ice_support.validate_ice(False, "bw", output)
            ice_support.validate_ice(True, "bw_c41", output)
        with self.assertRaises(ValueError):
            ice_support.validate_ice("false", "c41", "lab")

    def test_missing_oem_library_only_blocks_requested_oem_rendering(self):
        with self.assertRaisesRegex(ValueError, "DMLDICELib"):
            ice_support.validate_ice(True, "c41", "lab", oem_library_present=False)
        ice_support.validate_ice(False, "c41", "lab", oem_library_present=False)
        ice_support.validate_ice(True, "c41", "raw16", oem_library_present=False)
        ice_support.validate_ice(True, "c41", "lab", oem_library_present=None)

    def test_raw_capture_evidence_is_distinct_from_oem_cleaning(self):
        captured = ice_support.frame_ice("tlx", True, "raw16", ir_file=True)
        self.assertTrue(captured["capture_requested"])
        self.assertEqual(captured["ir_evidence"], "separate_plane")
        self.assertFalse(captured["render_requested"])
        self.assertEqual(captured["correction"], "not_requested")
        for backend in ("tlx", "demo"):
            lab = ice_support.frame_ice(backend, True, "lab")
            self.assertTrue(lab["render_requested"])
            self.assertEqual(lab["ir_evidence"], "none_reported")
            self.assertEqual(lab["correction"], "requested_unverified")

    def test_openpakon_cut_raw_and_developed_share_the_export_switch(self):
        for output in ("lab", "raw16"):
            for switch in (False, True):
                ice = ice_support.frame_ice("openpakon", switch, output, service_ir=True)
                self.assertIsNone(ice["capture_requested"])
                self.assertEqual(ice["ir_evidence"], "service_reported")
                self.assertEqual(ice["render_requested"], switch)
                self.assertEqual(ice["correction"], "requested_unverified" if switch else "not_requested")

    def test_disabled_oem_control_cannot_confirm_an_ice_request(self):
        ui = Mock()
        ui.api.IsWindowEnabled.return_value = False
        with self.assertRaisesRegex(scanner_backend.ScannerError, "Scratch Removal"):
            scanner_demo._Windows.set_scratch(ui, 1, scanner_demo.SCAN_SCRATCH_CONTROL, True)
        ui.set_checked.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows TLX bridge")
    def test_manifest_records_ir_evidence_from_the_returned_nonempty_file(self):
        with tempfile.TemporaryDirectory() as temp:
            roll = Path(temp)
            session = scanner_backend.ScannerSession()
            session._events = queue.Queue()
            session._events.put(json.dumps({"type": "done"}))
            captures = []
            for index, sidecar in enumerate(("ok.ir.tif", "empty.ir.tif", "missing.ir.tif", "../other.tif")):
                name = f"n{index:03d}.tif"
                (roll / name).write_bytes(b"synthetic RGB")
                captures.append({"file": name, "infrared": sidecar, "product": None, "specifier": None})
            (roll / "ok.ir.tif").write_bytes(b"synthetic IR")
            (roll / "empty.ir.tif").touch()
            metadata = roll / "roll.json"
            metadata.write_text(json.dumps({"ice_requested": True, "output": "raw16", "frames": captures}))
            with patch.object(scanner_backend, "_installation", return_value=(roll, None, None, [])):
                self.assertEqual(len(session._wait_for_roll(roll, roll / "stop", None, None)), 4)
            evidence = [frame["ice"] for frame in json.loads(metadata.read_text())["frames"]]
            self.assertEqual([i["ir_evidence"] for i in evidence], ["separate_plane"] + ["none_reported"] * 3)
            self.assertTrue(all(i["correction"] == "not_requested" for i in evidence))

    @unittest.skipUnless(os.name == "nt", "Windows OEM SDK")
    def test_production_scan_and_render_flags(self):
        if scanner_backend._installation()[-1]:
            self.skipTest("Brak lokalnego zestawu Pakon.")
        with tempfile.TemporaryDirectory() as temp:
            binary, interop = scanner_backend._build(temp)
            for output, switch, expected in (
                ("lab", "true", {"scan": 0x8, "save": 0xf4}),
                ("lab", "false", {"scan": 0, "save": 0x74}),
                ("raw16", "true", {"scan": 0x8, "save": 0x404}),
                ("raw16", "false", {"scan": 0, "save": 0x404}),
            ):
                result = subprocess.run([binary, interop, "--check-ice", output, switch], check=True,
                                        capture_output=True, timeout=15, text=True, encoding="utf-8")
                self.assertEqual(json.loads(result.stdout), expected)

    @unittest.skipUnless(os.name == "nt", "Windows resources")
    def test_stock_dialogs_contain_the_two_distinct_scratch_control_ids(self):
        # DLGTEMPLATEEX stores the 4-byte control ID, ordinal button class, and
        # UTF-16 caption contiguously. Inspect bytes without executing the EXE.
        binary = scanner_backend._installation()[0] / "TLXClientDemo.exe"
        if not binary.is_file():
            self.skipTest("Brak klienta producenta.")
        resources = Path(binary).read_bytes()
        for control, caption in ((scanner_demo.SCAN_SCRATCH_CONTROL, "Scratch Removal"),
                                 (scanner_demo.SAVE_SCRATCH_CONTROL, "Use Scratch Removal (if available)")):
            header = struct.pack("<IHH", control, 0xffff, 0x80)
            template = header + (caption + "\0").encode("utf-16le")
            self.assertGreaterEqual(resources.find(template), 0, caption)
