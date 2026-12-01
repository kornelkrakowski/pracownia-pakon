# Build the public package entirely outside the application source directory.
from pathlib import Path
import os
from PyInstaller.utils.hooks import collect_all, copy_metadata

audit = Path(SPECPATH)
stage = Path(os.environ["PAKON_RELEASE_SOURCE"])
notices = Path(os.environ["PAKON_RELEASE_NOTICES"])
assert notices.is_file()
datas, binaries, hidden = collect_all('imagecodecs')
for pkg in ('numpy','Pillow','tifffile'):
    datas += copy_metadata(pkg)
for src, dst in (('web','web'), ('app.ico','.'), ('scanner_tlx.cs','.'), ('file_dialog.ps1','.')):
    datas.append((str(stage / src), dst))
datas.append((str(notices), '.'))
omitted = ('imagecodecs._heif','imagecodecs._jetraw','imagecodecs._jpegxs')
a = Analysis([str(stage / 'app.py')], pathex=[str(stage)], datas=datas, binaries=binaries,
             hiddenimports=[name for name in hidden if name not in omitted], excludes=list(omitted),
             runtime_hooks=[str(audit / 'runtime_msvc.py')], hookspath=[str(audit/'hooks')], optimize=0)

def public_files(records):
    remove = {'_heif.pyd','_jetraw.pyd','_jpegxs.pyd','heif.dll','libde265.dll',
              'jetraw.dll','dpcore.dll','libjxs.dll','jxs.dll','ucrtbase.dll',
              'license-jetraw','license-heif','license-libjxs'}
    prefixes = ('api-ms-win-', 'ext-ms-win-', 'msvcp140','vcruntime140','vcomp140','concrt140')
    return [entry for entry in records if Path(entry[0]).name.lower() not in remove and
            not (Path(entry[0]).suffix.lower()=='.dll' and Path(entry[0]).name.lower().startswith(prefixes))]

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, public_files(a.binaries), public_files(a.datas), [],
          name='Pracownia Pakon', debug=False, strip=False, upx=False, console=False,
          icon=[str(stage / 'app.ico')], disable_windowed_traceback=False)
