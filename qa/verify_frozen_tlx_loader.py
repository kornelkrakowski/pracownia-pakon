"""Reproduce the Windows OEM loader context without creating COM objects or opening a device.

Run with a 64-bit Windows Python with PyInstaller and the normal build dependencies:
    python qa/verify_frozen_tlx_loader.py --application "dist/Pracownia Pakon.exe" --report qa/frozen-loader.json

The diagnostic parent runs inside a real one-file bootloader. Its DLL directory includes all
root-level DLLs from the given Pracownia package. Both x86 children run with cwd set to the
installed OEM directory, matching the workstation. All generated executables are temporary.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


PARENT = r'''
import ctypes
import json
from pathlib import Path
import subprocess
import sys

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.GetDllDirectoryW.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p]
kernel.GetDllDirectoryW.restype = ctypes.c_ulong
kernel.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
kernel.SetDllDirectoryW.restype = ctypes.c_int

def directory():
    buf = ctypes.create_unicode_buffer(32768)
    kernel.GetDllDirectoryW(len(buf), buf)
    return buf.value

def run(args, cwd):
    proc = subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace",
                          creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    return {"exit": proc.returncode, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}

if __name__ == "__main__":
    import hashlib
    baseline, bridge, interop, oem, manifest, output = sys.argv[1:]
    target = str(Path(oem) / "PakonIMAu.dll")
    frozen = getattr(sys, "frozen", False)
    paths = json.loads(Path(manifest).read_text(encoding="utf-8"))
    report = {"frozen": frozen, "parent_bits": ctypes.sizeof(ctypes.c_void_p)*8, "parent_dll_directory": directory()}
    if frozen:
        folder = Path(sys._MEIPASS)
        report["same_as_meipass"] = folder == Path(directory())
        report["different_package_libraries"] = [name for name, digest in paths.items() if not (folder/name).is_file()
            or hashlib.sha256((folder/name).read_bytes()).hexdigest() != digest]
    report["legacy_load"] = run([baseline, target], oem)
    report["corrected_bridge"] = run([bridge, interop, "--check-runtime", oem], oem)
    if frozen:
        # Comparison only: the production fix lives inside the x86 helper and leaves the parent alone.
        if not kernel.SetDllDirectoryW(None):
            raise ctypes.WinError(ctypes.get_last_error())
        report["legacy_after_parent_reset"] = run([baseline, target], oem)
    Path(output).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
'''


BASELINE = r'''
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;

class LegacyLoad {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true, SetLastError=true)]
    static extern IntPtr LoadLibraryW(string filename);
    [DllImport("kernel32.dll", ExactSpelling=true)] static extern bool FreeLibrary(IntPtr module);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true)]
    static extern uint GetDllDirectoryW(uint count, StringBuilder value);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true)]
    static extern uint GetModuleFileNameW(IntPtr module, StringBuilder value, uint count);

    static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        var directory = new StringBuilder(32768);
        GetDllDirectoryW((uint)directory.Capacity, directory);
        IntPtr module = LoadLibraryW(args[0]);
        int error = module == IntPtr.Zero ? Marshal.GetLastWin32Error() : 0;
        var path = new StringBuilder(32768);
        if (module != IntPtr.Zero) {
            GetModuleFileNameW(module, path, (uint)path.Capacity);
            FreeLibrary(module);
        }
        Console.WriteLine(new JavaScriptSerializer().Serialize(new {
            bits=IntPtr.Size*8, dll_directory=directory.ToString(), cwd=Directory.GetCurrentDirectory(),
            target=args[0], loaded=path.ToString(), win32=error
        }));
        return error;
    }
}
'''


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--application", type=Path, required=True, help="Existing one-file Pracownia distribution")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if os.name != "nt" or struct.calcsize("P") != 8:
        parser.error("Use a 64-bit Python on Windows.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PyInstaller import __version__ as pyi
    from PyInstaller.archive.readers import CArchiveReader
    import scanner_backend
    oem, interop, compiler, missing = scanner_backend._installation()
    if missing:
        raise RuntimeError("Missing installed OEM components: " + ", ".join(missing))
    source = Path(scanner_backend.__file__).with_name("scanner_tlx.cs")
    if '"--check-runtime"' not in source.read_text(encoding="utf-8"):
        raise ValueError("The bridge source must support offline --check-runtime.")
    application = args.application.resolve(strict=True)
    package = CArchiveReader(str(application))
    archive_dlls = [name for name in package.toc if Path(name).name == name and name.lower().endswith(".dll")]
    if not archive_dlls or "scanner_tlx.cs" not in package.toc:
        raise ValueError("Expected a one-file Pracownia Pakon release archive.")
    with tempfile.TemporaryDirectory(prefix="pakon-loader-qa-") as work:
        temp = Path(work)
        build = temp / "child"
        build.mkdir()
        bridge, _ = scanner_backend._build(build)
        baseline_source = temp / "LegacyLoad.cs"
        baseline = build / "LegacyLoad.exe"
        baseline_source.write_text(BASELINE, encoding="utf-8-sig")
        subprocess.run([compiler, "/nologo", "/target:exe", "/platform:x86", "/optimize+", "/nowin32manifest",
                        "/reference:System.Web.Extensions.dll", "/out:"+str(baseline), baseline_source],
                       check=True, cwd=temp, timeout=60)
        parent_source = temp / "parent.py"
        parent_source.write_text(PARENT, encoding="utf-8")
        dlls = temp / "application_dlls"
        dlls.mkdir()
        checksums = {}
        for name in archive_dlls:
            data = package.extract(name)
            (dlls / name).write_bytes(data)
            checksums[name] = hashlib.sha256(data).hexdigest()
        manifest = temp / "contents.json"
        manifest.write_text(json.dumps(checksums), encoding="utf-8")
        freeze = subprocess.run([sys.executable, "-m", "PyInstaller", "--onefile", "--noconfirm", "--log-level", "WARN",
                                 "--add-data", str(dlls) + ":.", "--name", "PakonLoaderParent", parent_source],
                                cwd=temp, capture_output=True, timeout=180)
        if freeze.returncode:
            raise RuntimeError((freeze.stdout + freeze.stderr).decode(errors="replace"))
        report = {"pyinstaller": pyi, "application": str(application), "application_sha256": digest(application),
                  "archive_root_dlls": len(checksums), "bridge_source_sha256": digest(source),
                  "installed_oem_sha256": digest(oem / "PakonIMAu.dll")}
        for label, runner in (("normal", [sys.executable, parent_source]),
                              ("onefile", [temp / "dist" / "PakonLoaderParent.exe"])):
            out = temp / (label + ".json")
            subprocess.run([*runner, baseline, bridge, interop, oem, manifest, out], cwd=temp, timeout=90, check=True)
            data = json.loads(out.read_text(encoding="utf-8"))
            for key in ("legacy_load", "legacy_after_parent_reset"):
                if key in data:
                    data[key]["measurement"] = json.loads(data[key].pop("stdout"))
            report[label] = data
    text = json.dumps(report, indent=2, ensure_ascii=True)
    print(text)
    if args.report:
        args.report.write_text(text + "\n", encoding="utf-8")
    assert report["onefile"]["frozen"] and report["onefile"]["same_as_meipass"]
    assert not report["onefile"]["different_package_libraries"], "The diagnostic DLL directory differs from the release."
    for label in ("normal", "onefile"):
        measurement = report[label]["legacy_load"]["measurement"]
        assert measurement["bits"] == 32 and Path(measurement["cwd"]) == oem
        assert report[label]["corrected_bridge"]["exit"] == 0, "Offline production bridge test failed."
        actual = json.loads(report[label]["corrected_bridge"]["stdout"])
        assert actual["type"] == "log" and Path(actual["message"]) == oem / "PakonIMAu.dll"
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
