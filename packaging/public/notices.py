"""Reproduce the Windows notice bundle from the exact licensed local distributions."""
from importlib.metadata import distribution
from pathlib import Path
import os
import re
import sys

stage = Path(os.environ["PAKON_RELEASE_SOURCE"])
notices = []


def section(label, content):
    if isinstance(content, bytes):
        content = content.decode('utf-8-sig', 'replace')
    if content.strip():
        notices.append(label + '\n' + '=' * len(label) + '\n' + content.strip() + '\n')


section('Pracownia Pakon 1.5.4 — third-party notices for Windows x64', """
The bundled CPython 3.12.10 interpreter, Tcl/Tk, PyInstaller bootloader,
NumPy, Pillow, tifffile and imagecodecs retain their original licenses.
The image decoding libraries include work by the Independent JPEG Group.
Upstream source and versions:
https://www.python.org/downloads/release/python-31210/
https://github.com/python/cpython/tree/v3.12.10
https://github.com/pyinstaller/pyinstaller/tree/v6.22.3
https://pypi.org/project/numpy/2.5.5/#files
https://pypi.org/project/pillow/13.0.0/#files
https://pypi.org/project/tifffile/2026.11.26/#files
https://pypi.org/project/imagecodecs/2026.11.11/#files
https://github.com/openssl/openssl/tree/openssl-3.0.16

The application excludes the optional imagecodecs HEIF, Jetraw and JPEG XS
extensions. It uses Microsoft's Visual C++ x64 v14 Redistributable supplied
by the user's Windows installation. At startup it makes a temporary private
copy of the installed msvcp140.dll under the name expected by the numpy
wheel. Obtain the redistributable directly from Microsoft:
https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist

Scanner drivers, OpenPakon, Kodak/Pakon TLX, firmware and Digital ICE are
separate products provided by their respective owners; none is included.
""")
base = Path(sys.base_prefix)
section('Python 3.12.10 and incorporated software', (base/'LICENSE.txt').read_bytes())
section('Tk 8.6 binary distribution', (base/'tcl/tk8.6/license.terms').read_bytes())
combined = (stage/'packaging/mac/Python-LICENSES.txt').read_text(encoding='utf-8-sig')
heads = list(re.finditer(r'(?m)^(LICENSE\.[^\n\r]+)\r?\n=+\r?\n', combined))
subs = {'LICENSE.bzip2.txt','LICENSE.expat.txt','LICENSE.libffi.txt','LICENSE.liblzma.txt',
        'LICENSE.mpdecimal.txt','LICENSE.openssl-3.txt','LICENSE.sqlite.txt','LICENSE.tcl.txt','LICENSE.zlib.txt'}
assert subs <= {h.group(1).strip() for h in heads}
for i, h in enumerate(heads):
    name = h.group(1).strip()
    if name in subs:
        section(name, combined[h.end():heads[i+1].start() if i+1<len(heads) else len(combined)])
for pkg in ('pyinstaller','numpy','Pillow','tifffile','imagecodecs'):
    dist = distribution(pkg)
    for path in sorted(dist.files, key=str):
        name = path.as_posix()
        if '.dist-info/licenses/' in name or name.startswith('imagecodecs/licenses/'):
            section(f'{pkg} {dist.version} / {name}', path.locate().read_bytes())
out = Path(os.environ["PAKON_RELEASE_NOTICES"])
out.write_text('\n'.join(notices),encoding='utf-8')
print(out.name, out.stat().st_size, 'bytes;', len(notices),'license sections.')
