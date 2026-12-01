"""Assemble independent macOS applications on macOS, Windows or Linux."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PurePosixPath
import plistlib
import posixpath
import shutil
import stat
import struct
import tarfile
from urllib.parse import quote
from urllib.request import Request, urlopen
import zipfile


ROOT = Path(__file__).resolve().parent
MAC = ROOT / "packaging/mac"
CACHE = ROOT / ".build/mac"
DIST = ROOT / "dist"
LOCK = json.loads((MAC / "runtime.json").read_text(encoding="utf-8"))
CONTENTS = "Pracownia Pakon.app/Contents/"
GUI_PROCESS = "MacOS/Pracownia Pakon"
ARCHITECTURES = {"arm64": ("aarch64", 0x0100000C, "Apple-Silicon"), "x86_64": ("x86_64", 0x01000007, "Intel")}


def fetch(record):
    name, expected, url = record
    target = CACHE / name
    if target.is_file():
        with target.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() == expected:
                return
    if url is None:
        package, version = name.split("-")[:2]
        with urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=30) as response:
            releases = json.load(response)["urls"]
        url = next(item["url"] for item in releases if item["filename"] == name)
    temporary = target.with_name(name + ".partial")
    print(f"Pobieranie {name}", flush=True)
    request = Request(url, headers={"User-Agent": "Pracownia-Pakon-build"})
    with urlopen(request, timeout=120) as response, temporary.open("wb") as output:
        shutil.copyfileobj(response, output)
    with temporary.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            raise ValueError(f"Niezgodny SHA-256: {name}")
    temporary.replace(target)


def assets(arch):
    release = LOCK["release"]
    machine = ARCHITECTURES[arch][0]
    runtime = f"cpython-{LOCK['python']}+{release}-{machine}-apple-darwin-install_only_stripped.tar.gz"
    url = f"https://github.com/astral-sh/python-build-standalone/releases/download/{release}/{quote(runtime)}"
    wheels = LOCK["wheels"]["common"] | LOCK["wheels"][arch]
    return [(runtime, LOCK["runtime_sha256"][arch], url)] + [(f, digest, None) for f, digest in wheels.items()]


def info(name, mode):
    if name.startswith("/") or ".." in PurePosixPath(name).parts:
        raise ValueError(f"Nieprawidłowa nazwa w archiwum: {name}")
    entry = zipfile.ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = mode << 16
    entry.compress_type = zipfile.ZIP_DEFLATED
    return entry


def add(archive, name, data, mode=0o644):
    archive.writestr(info(CONTENTS + name, mode | stat.S_IFREG), data)


def unpack_runtime(archive, path):
    # Keep the signed interpreter bytes intact. Locate the executing binary in
    # Contents/MacOS, where Cocoa can identify the application in the Dock.
    archive.writestr(info(CONTENTS + "lib", stat.S_IFLNK | 0o777), b"Resources/python/lib")
    with tarfile.open(path, "r:gz") as runtime:
        for member in runtime:
            if member.isdir():
                continue
            if not member.name.startswith("python/"):
                raise ValueError(f"Nieznany układ środowiska: {member.name}")
            name = CONTENTS + "Resources/" + member.name
            if member.name == "python/bin/python3.12":
                archive.writestr(info(name, stat.S_IFLNK | 0o777), b"../../../MacOS/Pracownia Pakon")
                name = CONTENTS + GUI_PROCESS
            if member.issym():
                dest = posixpath.normpath(posixpath.join(posixpath.dirname(member.name), member.linkname))
                if not dest.startswith("python/"):
                    raise ValueError(f"Dowiązanie poza środowiskiem: {member.name}")
                archive.writestr(info(name, stat.S_IFLNK | 0o777), member.linkname.encode())
            else:
                with runtime.extractfile(member) as source, archive.open(info(name, stat.S_IFREG | member.mode), "w") as target:
                    shutil.copyfileobj(source, target)


def unpack_wheel(archive, path):
    site = CONTENTS + "Resources/python/lib/python3.12/site-packages/"
    with zipfile.ZipFile(path) as wheel:
        for member in wheel.infolist():
            if member.is_dir():
                continue
            name = member.filename
            if ".data/" in name.split("/", 1)[0] + "/":
                base, category, name = name.split("/", 2)
                if category not in ("platlib", "purelib"):
                    raise ValueError(f"Nieobsługiwana lokalizacja wheel: {member.filename}")
            file_mode = (member.external_attr >> 16) or (stat.S_IFREG | 0o644)
            file_mode = (file_mode & 0o777) | (stat.S_IFLNK if stat.S_ISLNK(file_mode) else stat.S_IFREG)
            with wheel.open(member) as source, archive.open(info(site + name, file_mode), "w") as target:
                shutil.copyfileobj(source, target)


def bundle(arch):
    package = DIST / f"Pracownia-Pakon-Mac-{ARCHITECTURES[arch][2]}.zip"
    partial = package.with_suffix(".partial")
    materials = assets(arch)
    with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=4) as archive:
        helper = MAC / "Skaner na PC.command"
        archive.writestr(info(helper.name, stat.S_IFREG | 0o755), helper.read_bytes().replace(b"\r\n", b"\n"))
        archive.writestr(info("Instrukcja-Mac.txt", stat.S_IFREG | 0o644), (MAC / "Instrukcja-Mac.txt").read_bytes())
        for doc in ("README.md", "HARDWARE.md", "ICE.md"):
            archive.writestr(info(doc, stat.S_IFREG | 0o644), (ROOT / doc).read_bytes())
        plist = {
            "CFBundleIdentifier": "pl.pracownia.pakon", "CFBundleName": "Pracownia Pakon",
            "CFBundleDisplayName": "Pracownia Pakon", "CFBundleExecutable": "PracowniaPakon",
            "CFBundleIconFile": "AppIcon", "CFBundlePackageType": "APPL", "CFBundleVersion": "10",
            "CFBundleShortVersionString": "1.5.4", "LSMinimumSystemVersion": "12.0",
            "CFBundleLocalizations": ["pl", "en", "de", "es", "nl", "fr"],
            "LSApplicationCategoryType": "public.app-category.photography",
            "NSHighResolutionCapable": True, "NSPrincipalClass": "NSApplication",
        }
        add(archive, "Info.plist", plistlib.dumps(plist))
        add(archive, "MacOS/PracowniaPakon", (MAC / "launch").read_bytes().replace(b"\r\n", b"\n"), 0o755)
        add(archive, "Resources/AppIcon.icns", (MAC / "AppIcon.icns").read_bytes())
        add(archive, "Resources/Python-LICENSES.txt", (MAC / "Python-LICENSES.txt").read_bytes())
        modules = [f for f in ROOT.glob("*.py") if not f.name.startswith(("build_", "test_"))]
        files = modules + [MAC / "dialog.js"] + [f for f in (ROOT / "web").rglob("*") if f.is_file()]
        for file in files:
            add(archive, "Resources/pracownia/" + file.relative_to(ROOT).as_posix(), file.read_bytes())
        unpack_runtime(archive, CACHE / materials[0][0])
        for wheel, _, _ in materials[1:]:
            unpack_wheel(archive, CACHE / wheel)
    verify(partial, arch)
    partial.replace(package)
    print(f"Zapisano {package} ({package.stat().st_size / 1048576:.1f} MiB)", flush=True)


def native_commands(archive, name):
    """Read load commands from the locked single-architecture CPython binaries."""
    with archive.open(CONTENTS + name) as f:
        header = f.read(32)
        if header[:4] != b"\xcf\xfa\xed\xfe":
            raise ValueError(f"Oczekiwano 64-bitowego Mach-O: {name}")
        count, nbytes = struct.unpack_from("<II", header, 16)
        if nbytes > 1_000_000 or count > 4096:
            raise ValueError(f"Nieprawidłowy nagłówek Mach-O: {name}")
        block = f.read(nbytes)
    libs, paths = set(), set()
    minimum = None
    offset = 0
    for _ in range(count):
        command, size = struct.unpack_from("<II", block, offset)
        if size < 8 or offset + size > len(block):
            raise ValueError(f"Nieprawidłowe polecenie Mach-O: {name}")
        if command in (0x0C, 0x80000018, 0x8000001C):
            string_offset = struct.unpack_from("<I", block, offset + 8)[0]
            value = block[offset + string_offset:offset + size].split(b"\0", 1)[0].decode()
            (paths if command == 0x8000001C else libs).add(value)
        elif command in (0x32, 0x24):
            field = 12 if command == 0x32 else 8
            minimum = struct.unpack_from("<I", block, offset + field)[0]
        offset += size
    if minimum is None or minimum > (12 << 16):
        raise ValueError(f"Biblioteka wymaga nowszego wydania macOS: {name}")
    return libs, paths


def verify_gui(archive, plist):
    if (plist.get("LSUIElement") or plist.get("LSBackgroundOnly") or
            plist["CFBundleShortVersionString"] != "1.5.4" or plist["CFBundleVersion"] != "10"):
        raise ValueError("Nieprawidłowa wersja lub tryb okna aplikacji macOS.")
    lib = "Resources/python/lib/"
    tkinter = lib + "python3.12/lib-dynload/_tkinter.cpython-312-darwin.so"
    tcl, tk = "libtcl9.0.dylib", "libtcl9tk9.0.dylib"
    native_commands(archive, lib + tcl)
    tk_libraries, _ = native_commands(archive, lib + tk)
    if not any("/AppKit.framework/" in dep for dep in tk_libraries):
        raise ValueError("Brakuje powiązania Tk Aqua z natywnym AppKit.")
    linked, paths = native_commands(archive, tkinter)
    if not {"@rpath/" + tcl, "@rpath/" + tk} <= linked or "@loader_path/../.." not in paths:
        raise ValueError("Nie można rozwiązać lokalnych zależności Tcl/Tk.")
    _, paths = native_commands(archive, GUI_PROCESS)
    if "@executable_path/../lib" not in paths or archive.read(CONTENTS + "lib") != b"Resources/python/lib":
        raise ValueError("Błędna lokalizacja bibliotek interpretera macOS.")
    for resource in ("tcl9.0/init.tcl", "tk9.0/tk.tcl", "tk9.0/ttk/ttk.tcl",
                     "python3.12/tkinter/__init__.py", "python3.12/site-packages/PIL/ImageTk.py",
                     "python3.12/site-packages/PIL/_imagingtk.cpython-312-darwin.so"):
        archive.getinfo(CONTENTS + lib + resource)
    launcher = archive.read(CONTENTS + "MacOS/" + plist["CFBundleExecutable"])
    if not all(token in launcher for token in (b"TCL_LIBRARY=", b"TK_LIBRARY=", b"Resources/pracownia/app.py")):
        raise ValueError("Nieprawidłowa konfiguracja uruchamiania natywnego okna.")


def verify(package, arch):
    with zipfile.ZipFile(package) as archive:
        names = set(archive.namelist())
        if len(names) != len(archive.infolist()) or archive.testzip():
            raise ValueError(f"Niekompletne archiwum {package}")
        plist = plistlib.loads(archive.read(CONTENTS + "Info.plist"))
        verify_gui(archive, plist)
        for executable in ("MacOS/" + plist["CFBundleExecutable"], GUI_PROCESS, "Resources/python/bin/python3.12"):
            if not archive.getinfo(CONTENTS + executable).external_attr >> 16 & 0o111:
                raise ValueError(f"Brak uprawnień wykonania: {executable}")
        required = ["web/index.html", "web/app.js", "web/studio.js", "web/studio.css", "web/brand-mark.png",
                    "app.py", "imaging.py", "workstation.py", "film_project.py", "scan_history.py", "ice_support.py",
                    "scanner_backend.py", "scanner_link.py", "scanner_unix.py", "scanner_monitor.py",
                    "physical_roll.py", "frame_numbering.py", "desktop.py", "desktop_frames.py",
                    "language.py", "lang_shell.py", "lang_work.py", "lang_frames.py", "lang_imaging.py", "lang_scanner.py",
                    "scan_route.py", "scanner_notices.py",
                    "desktop_scanner.py", "packaging/mac/dialog.js"]
        if not all(CONTENTS + "Resources/pracownia/" + member in names for member in required):
            raise ValueError("Brakuje zasobów interfejsu.")
        binaries = 0
        for member in archive.infolist():
            if stat.S_ISLNK(member.external_attr >> 16):
                link = archive.read(member).decode()
                target = posixpath.normpath(posixpath.join(posixpath.dirname(member.filename), link))
                if target not in names and not any(n.startswith(target + "/") for n in names):
                    raise ValueError(f"Zerwane dowiązanie {member.filename}")
            with archive.open(member) as file:
                head = file.read(32)
                if head[:4] not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                    continue
                if head[:4] == b"\xcf\xfa\xed\xfe":
                    cpus = [struct.unpack_from("<I", head, 4)[0]]
                else:
                    count = struct.unpack_from(">I", head, 4)[0]
                    if not 1 <= count < 8:
                        continue
                    table = head[8:] + file.read(max(0, count * 20 - 24))
                    cpus = [struct.unpack_from(">I", table, i * 20)[0] for i in range(count)]
                if ARCHITECTURES[arch][1] not in cpus:
                    raise ValueError(f"Błędna architektura pliku {member.filename}: {cpus}")
                binaries += 1
        if binaries < 25:
            raise ValueError("Nie odnaleziono natywnego interpretera lub rozszerzeń.")
        print(f"{arch}: sprawdzono {binaries} plików Mach-O, dowiązania i sumy CRC.", flush=True)


def main():
    global CACHE, DIST
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=list(ARCHITECTURES), action="append")
    parser.add_argument("--download-only", action="store_true")
    parser.add_argument("--cache", type=Path, default=CACHE, help="Cache verified against the runtime SHA-256 lock.")
    parser.add_argument("--out", type=Path, default=DIST, help="Destination for generated application ZIPs.")
    args = parser.parse_args()
    CACHE, DIST = args.cache.resolve(), args.out.resolve()
    archs = args.arch or list(ARCHITECTURES)
    CACHE.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(exist_ok=True)
    records = list(dict.fromkeys(asset for arch in archs for asset in assets(arch)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch, records))
    if not args.download_only:
        with ThreadPoolExecutor(max_workers=len(archs)) as pool:
            list(pool.map(bundle, archs))


if __name__ == "__main__":
    main()
