"""Build public Windows or Mac ZIPs using original application source and open dependency distributions."""
import argparse
import concurrent.futures
import copy
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
DOCS = ('README.md','HARDWARE.md','ICE.md','LICENSE')
MACS = ('Apple-Silicon','Intel')
NOTICE = 'THIRD-PARTY-NOTICES.txt'


def mac_notice(archive, lock):
    p = 'Pracownia Pakon.app/Contents/Resources/'
    site = 'python/lib/python3.12/site-packages/'
    records = ['Pracownia Pakon 1.5.4 — third-party notices for macOS\n',
               'The runtime and software bundled here retain their original licenses.',
               'This software includes work of the Independent JPEG Group.',
               'Scanner drivers, OpenPakon, Kodak/Pakon TLX, firmware and Digital ICE are separate products.',
               'This package contains the unmodified upstream CPython runtime and Python wheels.',
               'The launcher uses the relocated interpreter; its executable bytes are unchanged.',
               f'https://github.com/astral-sh/python-build-standalone/releases/tag/{lock["release"]}',
               'https://github.com/astral-sh/python-build-standalone/tree/48d61fcd7d85d7013b95576f62f779008c316a63',
               'The exact dependency source archive URLs and build inputs are pinned in that upstream revision.',
               'Application source is included in Pracownia Pakon.app/Contents/Resources/pracownia/.',
               f'https://github.com/python/cpython/tree/v{lock["python"]}',
               'https://pypi.org/project/pip/26.3/#files',
               'https://pypi.org/project/certifi/2026.10.23/#files',
               'https://pypi.org/project/numpy/2.5.5/#files',
               'https://pypi.org/project/pillow/13.0.0/#files',
               'https://pypi.org/project/tifffile/2026.11.26/#files',
               'https://pypi.org/project/imagecodecs/2026.11.11/#files',
               'All copyright notices and license texts also remain in the original runtime and wheel locations.']
    names = [name for name in archive.namelist() if name == p+'Python-LICENSES.txt' or
             (name.startswith(p+site) and ('.dist-info/licenses/' in name or '/imagecodecs/licenses/' in name))]
    for name in sorted(names):
        body = archive.read(name).decode('utf-8-sig','replace').strip()
        if body:
            records.extend(['',name.removeprefix(p),body])
    return ('\n'.join(records)+'\n').encode()


def mac_arch(package, output, docs, lock):
    temp = output.with_suffix('.partial')
    with zipfile.ZipFile(package) as src,zipfile.ZipFile(temp,'w') as dst:
        info=plistlib.loads(src.read('Pracownia Pakon.app/Contents/Info.plist'))
        if (info["CFBundleShortVersionString"], info["CFBundleVersion"]) != ("1.5.4", "10"):
            raise ValueError('Expected macOS application 1.5.4, build 10.')
        embedded='Pracownia Pakon.app/Contents/Resources/'
        overrides={name:(docs/name).read_bytes() for name in DOCS}
        overrides[NOTICE]=mac_notice(src,lock)
        overrides[embedded+'LICENSE']=overrides['LICENSE']
        overrides[embedded+NOTICE]=overrides[NOTICE]
        for info in src.infolist():
            if info.filename in DOCS:
                dst.writestr(copy.copy(info), overrides.pop(info.filename))
            elif info.filename not in overrides:
                with src.open(info) as r, dst.open(copy.copy(info),'w') as w:
                    shutil.copyfileobj(r,w)
        for name, body in overrides.items():
            info=zipfile.ZipInfo(name)
            info.create_system=3
            info.external_attr=(stat.S_IFREG | 0o644)<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            dst.writestr(info, body)
    with zipfile.ZipFile(temp) as checked:
        assert checked.testzip() is None
    temp.replace(output)


def windows(args):
    if sys.platform != 'win32' or sys.maxsize < 2**32 or sys.version_info[:3] != (3,12,10):
        raise SystemExit('Use Windows x64 and the official CPython 3.12.10 x64 with Tk.')
    versions = (line.split('==') for line in (HERE/'requirements-build.txt').read_text().splitlines() if '==' in line)
    if any(importlib.metadata.version(name)!=version for name,version in versions):
        raise SystemExit('Install packaging/public/requirements-build.txt first.')
    parts = args.components or args.out/'public-windows-components'
    parts.mkdir(parents=True,exist_ok=True)
    notice = parts/NOTICE
    env = dict(os.environ,PAKON_RELEASE_SOURCE=str(args.source),PAKON_RELEASE_NOTICES=str(notice))
    if not args.use_built_exe:
        subprocess.run([sys.executable,HERE/'notices.py'],env=env,check=True)
        with tempfile.TemporaryDirectory() as work:
            subprocess.run([sys.executable,'-m','PyInstaller','--noconfirm','--distpath',parts,'--workpath',work,
                            HERE/'portable.spec'],env=env,check=True)
    exe = parts/'Pracownia Pakon.exe'
    from PyInstaller.archive.readers import CArchiveReader
    reader = CArchiveReader(str(exe))
    required = {'_tkinter.pyd','tcl86t.dll','tk86t.dll','_tcl_data\\init.tcl','_tk_data\\tk.tcl','PYZ.pyz'}
    missing=required-set(reader.toc)
    if missing:
        raise ValueError(f'Portable lacks Tk or Python components: {sorted(missing)}')
    pyz=reader.open_embedded_archive('PYZ.pyz')
    if not {'tkinter','tkinter.ttk','scan_history','desktop','desktop_frames','desktop_scanner'} <= set(pyz.toc):
        raise ValueError('Portable lacks native UI modules.')
    if reader.extract(NOTICE)!=notice.read_bytes():
        raise ValueError('EXE and companion notices differ.')
    target=args.out/'Pracownia-Pakon-Windows-x64.zip'
    temp=target.with_suffix('.partial')
    with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for path in [exe,notice,args.source/'Skaner dla Maca.cmd',*(args.docs/name for name in DOCS)]:
            z.write(path,path.name)
    with zipfile.ZipFile(temp) as checked:
        assert checked.testzip() is None
    temp.replace(target)
    return [target]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('platform',choices=('windows','mac'))
    p.add_argument('--source',type=Path,default=HERE.parents[1])
    p.add_argument('--docs',type=Path)
    p.add_argument('--out',type=Path)
    p.add_argument('--components',type=Path,help='Windows executable and notices also suitable for MSI.')
    p.add_argument('--use-built-exe',action='store_true',help='Pack an already built public executable and matching notices.')
    p.add_argument('--prepared-mac',type=Path,help='Already built lock-verified Mac packages.')
    p.add_argument('--mac-cache',type=Path,help='Use a pre-existing runtime and wheels cache verified by SHA-256.')
    args=p.parse_args()
    args.source=args.source.resolve()
    args.docs=(args.docs or args.source).resolve()
    args.out=(args.out or args.source/'dist').resolve()
    if args.components:
        args.components=args.components.resolve()
    args.out.mkdir(parents=True,exist_ok=True)
    if args.platform=='windows':
        outputs=windows(args)
    else:
        outputs=[args.out/f'Pracownia-Pakon-Mac-{arch}.zip' for arch in MACS]
        lock=json.loads((args.source/'packaging/mac/runtime.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory(dir=args.out) as temp:
            built=args.prepared_mac or Path(temp)
            if args.prepared_mac is None:
                options=['--cache',str(args.mac_cache.resolve())] if args.mac_cache else []
                subprocess.run([sys.executable,args.source/'build_mac.py','--out',built,*options],check=True)
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                list(pool.map(lambda dst:mac_arch(built/dst.name,dst,args.docs,lock), outputs))
    for path in outputs:
        with path.open('rb') as f:
            print(hashlib.file_digest(f,'sha256').hexdigest(),path.name)


if __name__=='__main__':
    main()
