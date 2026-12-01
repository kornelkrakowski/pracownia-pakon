"""Build the public per-user x64 application installer. Requires 64-bit CPython 3.12 on Windows."""
import argparse
import hashlib
from pathlib import Path
import tempfile
import uuid

import msilib
from msilib import schema, sequence
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[2]
PRODUCT = "Pracownia Pakon (GitHub)"
EXE = "Pracownia Pakon.exe"
VERSION = "1.5.4"
GUID_SEED = "urn:pracownia-pakon:public-msi:"


def guid(key):
    return "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, GUID_SEED + key)).upper() + "}"


def filenames(exe, notices):
    return {
        EXE: exe, "README.md": ROOT / "README.md", "HARDWARE.md": ROOT / "HARDWARE.md",
        "ICE.md": ROOT / "ICE.md", "WINDOWS.md": Path(__file__).with_name("WINDOWS.md"),
        "LICENSE": ROOT / "LICENSE", "THIRD-PARTY-NOTICES.txt": notices,
    }


def check_inputs(exe, notices):
    if not exe.is_file() or not notices.is_file() or not notices.stat().st_size:
        raise ValueError("Supply the public executable and its matching third-party notices.")
    archive = CArchiveReader(str(exe))
    if "scan_history" not in archive.open_embedded_archive("PYZ.pyz").toc:
        raise ValueError("The release executable is missing the scan history module.")
    embedded_notices = "THIRD-PARTY-NOTICES.txt"
    if embedded_notices not in archive.toc or archive.extract(embedded_notices) != notices.read_bytes():
        raise ValueError("The notices file must match the one embedded in the public executable.")
    names = {path.replace("\\", "/").lower().split("/")[-1] for path in archive.toc}
    private = sorted(n for n in names if n.endswith((".sys", ".cat", ".inf", ".hex", ".pakon", ".log", ".tif", ".tiff"))
                     or n in {"tlx.dll", "tla.dll", "tlb.dll", "tlc.dll", "interop.tlxlib.dll", "tlxclientdemo.exe",
                              "pakonimau.dll", "dmldicelib.dll", "kodakcms.dll", "pts.exe"})
    forbidden_codecs = sorted(n for n in names if n in {"heif.dll", "libheif.dll", "libde265.dll"})
    system_runtimes = sorted(n for n in names if n.startswith(("vcruntime", "msvcp", "api-ms-win-crt")) or n == "ucrtbase.dll")
    if forbidden_codecs or system_runtimes or "Python Software Foundation" not in notices.read_text(encoding="utf-8-sig"):
        raise ValueError("Use the public codec build and its complete third-party notices.")
    if private or "scanner_tlx.cs" not in names:
        raise ValueError("Unexpected application payload: " + repr(private))


def build(target, exe, notices):
    if not msilib.AMD64:
        raise RuntimeError("Run with 64-bit CPython 3.12 on Windows.")
    check_inputs(exe, notices)
    files = filenames(exe.resolve(), notices.resolve())
    if not all(p.is_file() for p in files.values()):
        raise FileNotFoundError([str(p) for p in files.values() if not p.is_file()])
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        draft = Path(temp) / "public.msi"
        db = msilib.init_database(str(draft), schema, PRODUCT, guid("product-" + VERSION), VERSION, "Pracownia Pakon")
        summary = db.GetSummaryInformation(20)
        summary.SetProperty(msilib.PID_WORDCOUNT, 2 | 8)  # compressed, per-user without elevation
        summary.Persist()
        del summary
        upgrade = guid("family")
        msilib.add_data(db, "Property", [("UpgradeCode", upgrade), ("ARPNOMODIFY", "1"), ("ARPPRODUCTICON", "AppIcon"),
                                         ("SecureCustomProperties", "NEWERPUBLIC;OLDERPUBLIC")])
        msilib.add_data(db, "Icon", [("AppIcon", msilib.Binary(str(ROOT / "app.ico")))])
        # Version bounds exclude this package's version. Re-running the same MSI
        # uses normal repair/uninstall. A later public MSI replaces this version.
        msilib.add_data(db, "Upgrade", [(upgrade, None, VERSION, None, 0, None, "OLDERPUBLIC"),
                                         (upgrade, VERSION, None, None, 2, None, "NEWERPUBLIC")])
        msilib.add_data(db, "LaunchCondition", [("Installed OR NOT NEWERPUBLIC", "A newer public version is installed.")])
        execute = [(action, condition, {"FindRelatedProducts": 50, "RemoveExistingProducts": 1501}.get(action, order))
                   for action, condition, order in sequence.InstallExecuteSequence]
        msilib.add_data(db, "InstallExecuteSequence", execute)
        msilib.add_data(db, "AdminExecuteSequence", sequence.AdminExecuteSequence)
        cab = msilib.CAB("application.cab")
        root = msilib.Directory(db, cab, None, str(ROOT), "TARGETDIR", "SourceDir")
        local = msilib.Directory(db, cab, root, "", "LocalAppDataFolder", ".")
        programs = msilib.Directory(db, cab, local, "", "UserPrograms", "Programs")
        appdir = msilib.Directory(db, cab, programs, "", "APPDIR", "PAKONAPP|Pracownia Pakon")
        feature = msilib.Feature(db, "Application", PRODUCT, None, 1)
        # Registry key paths keep Windows Installer's component state per user.
        appdir.start_component("ApplicationFiles", feature, 4, uuid=guid("component"))
        msilib.add_data(db, "Registry", [("UserMarker", 1, r"Software\PracowniaPakon\PublicInstaller",
                                          "Version", VERSION, "ApplicationFiles")])
        query = db.OpenView("UPDATE Component SET KeyPath='UserMarker' WHERE Component='ApplicationFiles'")
        query.Execute(None)
        query.Close()
        del query
        ids = {name: appdir.add_file(name, str(source)) for name, source in files.items()}
        menu = msilib.Directory(db, cab, root, "", "ProgramMenuFolder", ".")
        entries = [("OpenApp", "PAKONGIT|Pracownia Pakon (GitHub)", None),
                   ("ScannerHost", "PAKONMAC|Skaner dla Maca (GitHub)", "--scanner-host")]
        msilib.add_data(db, "Shortcut", [(key, menu.logical, name, "ApplicationFiles", "[#" + ids[EXE] + "]",
                                         args, None, None, "AppIcon", 0, 1, appdir.logical)
                                        for key, name, args in entries])
        cab.commit(db)
        db.Commit()
        db.Close()
        draft.replace(target)
    with target.open("rb") as stream:
        print(hashlib.file_digest(stream, "sha256").hexdigest(), target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--notices", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / ("Pracownia-Pakon-" + VERSION + "-Windows-x64.msi"))
    args = parser.parse_args()
    build(args.output.resolve(), args.exe, args.notices)


if __name__ == "__main__":
    main()
