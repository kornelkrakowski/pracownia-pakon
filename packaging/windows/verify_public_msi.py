"""Verify public MSI layout and every embedded file without installing anything."""
import argparse
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import subprocess
import tempfile

import msilib

from build_public_msi import EXE, PRODUCT, VERSION, filenames, guid


def rows(db, sql, columns):
    query = db.OpenView(sql)
    try:
        query.Execute(None)
        data = []
        while record := query.Fetch():
            data.append(tuple(record.GetString(i + 1) for i in range(columns)))
        return data
    finally:
        query.Close()


def export_cab(package, target):
    api = ctypes.WinDLL("msi")
    handle = wintypes.UINT
    pointer = ctypes.POINTER(handle)
    api.MsiOpenDatabaseW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, pointer]
    api.MsiDatabaseOpenViewW.argtypes = [handle, wintypes.LPCWSTR, pointer]
    api.MsiViewExecute.argtypes = [handle, handle]
    api.MsiViewFetch.argtypes = [handle, pointer]
    api.MsiRecordReadStream.argtypes = [handle, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]

    def check(code):
        if code:
            raise OSError(code, ctypes.FormatError(code))

    with ExitStack() as stack:
        def opened(function, *args):
            value = handle()
            check(function(*args, ctypes.byref(value)))
            stack.callback(api.MsiCloseHandle, value)
            return value
        db = opened(api.MsiOpenDatabaseW, str(package), None)
        query = opened(api.MsiDatabaseOpenViewW, db, "SELECT `Data` FROM `_Streams` WHERE `Name`='application.cab'")
        check(api.MsiViewExecute(query, 0))
        item = opened(api.MsiViewFetch, query)
        buf = ctypes.create_string_buffer(1 << 20)
        with target.open("xb") as stream:
            while True:
                amount = wintypes.DWORD(len(buf))
                check(api.MsiRecordReadStream(item, 1, buf, ctypes.byref(amount)))
                if not amount.value:
                    break
                stream.write(buf.raw[:amount.value])


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(package, exe, notices):
    expected = filenames(exe, notices)
    db = msilib.OpenDatabase(str(package), msilib.MSIDBOPEN_READONLY)
    try:
        properties = dict(rows(db, "SELECT `Property`, `Value` FROM `Property`", 2))
        if (properties.get("ProductName"), properties.get("ProductVersion"),
            properties.get("UpgradeCode"), properties.get("ALLUSERS")) != (PRODUCT, VERSION, guid("family"), None):
            raise ValueError("Unexpected product identity, version or installation scope.")
        media = rows(db, "SELECT `Cabinet` FROM `Media`", 1)
        if media != [("#application.cab",)] or rows(db, "SELECT `Action` FROM `CustomAction`", 1):
            raise ValueError("Unexpected cabinet or executable custom action.")
        records = rows(db, "SELECT `File`, `FileName` FROM `File`", 2)
        content = {name.split("|")[-1]: key for key, name in records}
        if "LICENSE" not in content or set(content) != set(expected) or len(records) != len(expected):
            raise ValueError("Unexpected installed files: " + repr(content))
        shortcuts = rows(db, "SELECT `Name`, `Target`, `Arguments` FROM `Shortcut`", 3)
        target = "[#" + content[EXE] + "]"
        expected_links = {("Pracownia Pakon (GitHub)", target, ""), ("Skaner dla Maca (GitHub)", target, "--scanner-host")}
        if {(n.split("|")[-1], t, a) for n, t, a in shortcuts} != expected_links:
            raise ValueError("Unexpected Start menu shortcuts or arguments.")
    finally:
        db.Close()
    with tempfile.TemporaryDirectory() as name:
        target = Path(name)
        cab = target / "application.cab"
        export_cab(package.resolve(), cab)
        extracted = target / "files"
        extracted.mkdir()
        subprocess.run(["expand.exe", str(cab), "-F:*", str(extracted)], check=True, stdout=subprocess.DEVNULL)
        if {p.name for p in extracted.iterdir()} != set(content.values()):
            raise ValueError("The cabinet contains unexpected files.")
        for installed, logical in content.items():
            if sha256(extracted / logical) != sha256(expected[installed]):
                raise ValueError("Embedded file does not match the release build: " + installed)
    print(f"Verified {VERSION}, {len(content)} matching files, application SHA-256 {sha256(expected[EXE])}")
    print(f"MSI SHA-256 {sha256(package)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("msi", type=Path)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--notices", required=True, type=Path)
    args = parser.parse_args()
    verify(args.msi, args.exe, args.notices)
