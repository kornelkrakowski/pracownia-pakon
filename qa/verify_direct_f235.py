"""Attended F-235 SDK initialization only. Never calls ScanPictures or opens the OEM panel."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scanner_backend as sdk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initialize-empty", action="store_true", help="initialize real hardware with an empty film path")
    parser.add_argument("--clean-profile", action="store_true", help="preflight with factory machine defaults only (no device operations)")
    args = parser.parse_args()
    if args.initialize_empty and args.clean_profile:
        parser.error("--clean-profile is an offline preflight only")
    state = sdk.status()
    if args.initialize_empty and ([d.get("pid") for d in state.get("devices", [])] != ["35F2"] or not state.get("available")):
        raise SystemExit(state.get("message") or "A single, idle F-235 must be available.")
    folder = sdk._installation()[0]
    with tempfile.TemporaryDirectory(prefix="pakon-direct-init-") as work:
        binary, interop = sdk._build(work)
        check = [binary, interop, "--initialize-only", folder] if args.initialize_empty else [binary, interop, "--check-clean-profile" if args.clean_profile else "--check-profile"]
        result = subprocess.run(check, cwd=folder, timeout=465, encoding="utf-8", errors="replace",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        print(result.stdout.strip())
        raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
