"""Collect the complete redistributable Tk/Tcl libraries from the official Windows CPython."""
from pathlib import Path
import sys

root = Path(sys.base_prefix) / 'tcl'
datas = []
for directory, target, required in [('tcl8.6','_tcl_data','init.tcl'), ('tk8.6','_tk_data','tk.tcl'),
                                    ('tcl8','tcl8',None)]:
    source = root / directory
    if not source.is_dir() or required and not (source/required).is_file():
        raise SystemExit(f'Incomplete CPython Tcl/Tk installation: {source}')
    datas.append((str(source), target))
