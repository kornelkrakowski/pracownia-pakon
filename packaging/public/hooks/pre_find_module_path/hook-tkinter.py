"""Use the pinned python.org Windows distribution's Tcl/Tk files, even on a headless build host."""
from pathlib import Path
import sys


def pre_find_module_path(api):
    base = Path(sys.base_prefix)
    if not (base / 'DLLs/_tkinter.pyd').is_file():
        raise SystemExit('Install Tcl/Tk with the Python 3.12.10 x64 installer before building.')
