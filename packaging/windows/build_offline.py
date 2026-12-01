"""Build the private offline Windows x64 setup. Build host: Windows, Python 3.12 x64."""
import argparse
import hashlib
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
import zipfile

import msilib
from msilib import schema, sequence

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent
PRODUCT = "Pracownia Pakon"
VERSION = "1.5.2"
# 1.3.0 did not publish an UpgradeCode. Keep the product identity, file component
# keys, language and feature tree for its Windows Installer minor update.
PRODUCT_CODE = "{C28E007A-A8D5-5CEB-BBE8-3440BC20F701}"
USB_CATALOGS = {
    "F135": "081833fadbe81cf7309c52b6dfb0bfec688523241d6d7a56d4ae402167770df4",
    "F235": "ae2a968881ca89985b041790f20c4c5ceeed49301220387817de5b8c08430ea6",
    "F335": "a13ea7bc046b1abdca52c3e31092f7edff734bca0e1dcdab43409f8ea8273b70",
}
FX35_MODULES = {
    "TLA.dll": "49ca04f97355f39f35167642fdb8f58be26a1734e4c16a5d383b90f1f3dd73d2",
    "TLB.dll": "2bfecc69725c466a9483ca9580104d68038b6b9043926c1c1180127c3431741b",
    "TLC.dll": "05fbe9dbc2a39577bb1cec02d75baf581283ffb69d1d1a3cbb255dc170a14e92",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def component_id(name):
    return "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, "urn:pracownia-pakon:windows:" + name)).upper() + "}"


def check_oem(directory):
    manifest = directory / "oem-files.sha256"
    expected = {}
    for line in manifest.read_text(encoding="utf-8-sig").splitlines():
        checksum, name = line.split("  ", 1)
        if name in expected:
            raise ValueError("Powtórzony plik OEM: " + name)
        expected[name] = checksum.lower()
    present = {p.relative_to(directory).as_posix() for p in directory.rglob("*")
               if p.is_file() and p != manifest}
    if present != set(expected):
        raise ValueError("Zestaw plików OEM różni się od spisu: " + repr(present ^ set(expected)))
    for name in sorted(present):
        if digest(directory / name) != expected[name]:
            raise ValueError("Niepoprawna suma pliku OEM: " + name)
    for name, checksum in FX35_MODULES.items():
        if expected["F-X35 COM SERVER/" + name] != checksum:
            raise ValueError("Niezgodny moduł FX35: " + name)


def private_notices(target):
    """Collect license texts for the standard private build environment."""
    import sys
    runtime = Path(sys.base_prefix)
    content = ["Pracownia Pakon " + VERSION + " — private Windows package",
               "Application license: MIT (LICENSE). The OEM software and its documentation are subject "
               "to the separate Pakon end-user license displayed by Setup. This private package "
               "also contains the Microsoft and codec runtime components from the build environment. "
               "This is the scanner owner's local distribution.",
               "Image libraries include work by the Independent JPEG Group."]
    def append(label, file):
        text = file.read_text(encoding="utf-8-sig", errors="replace").strip()
        if text:
            content.extend((label, text))
    append("Python and incorporated software", runtime / "LICENSE.txt")
    append("Tcl/Tk", runtime / "tcl" / "tk8.6" / "license.terms")
    for package in ("PyInstaller", "numpy", "Pillow", "tifffile", "imagecodecs"):
        installed = distribution(package)
        for file in sorted(installed.files or (), key=str):
            name = file.as_posix()
            if ".dist-info/licenses/" in name or name.startswith("imagecodecs/licenses/"):
                append(package + " " + installed.version + " / " + name, file.locate())
    target.write_text(chr(10).join(content) + chr(10), encoding="utf-8")


def application_msi(project, target, readme):
    app = project / "dist" / (PRODUCT + ".exe")
    db = msilib.init_database(str(target), schema, PRODUCT, PRODUCT_CODE, VERSION, PRODUCT)
    msilib.add_data(db, "Property", [("ALLUSERS", "1"), ("ARPNOMODIFY", "1"), ("ARPPRODUCTICON", "AppIcon")])
    msilib.add_data(db, "Icon", [("AppIcon", msilib.Binary(str(project / "app.ico")))])
    for table in ("InstallExecuteSequence", "AdminExecuteSequence"):
        msilib.add_data(db, table, getattr(sequence, table))
    cab = msilib.CAB("application.cab")
    root = msilib.Directory(db, cab, None, str(project), "TARGETDIR", "SourceDir")
    programs = msilib.Directory(db, cab, root, "", "ProgramFiles64Folder", ".")
    folder = msilib.Directory(db, cab, programs, "", "APPDIR", "PAKONAPP|Pracownia Pakon")
    feature = msilib.Feature(db, "Application", PRODUCT, None, 1)
    notices = target.parent / "THIRD-PARTY-NOTICES.txt"
    private_notices(notices)
    for source in (app, readme, readme.parent / "HARDWARE.md", project / "ICE.md", project / "LICENSE", notices):
        component = msilib.make_id(source.name)
        folder.start_component(component, feature, 0, source.name, component_id(source.name))
        file_id = folder.add_file(source.name, str(source))
        if source == app:
            exe_component, exe_id = component, file_id
    menu = msilib.Directory(db, cab, root, "", "ProgramMenuFolder", ".")
    menu_folder = msilib.Directory(db, cab, menu, "", "ProgramMenuPakon", "PAKONAPP|Pracownia Pakon")
    msilib.add_data(db, "RemoveFile", [("RemoveMenu", exe_component, None, menu_folder.logical, 2)])
    shortcuts = [("StartApp", "PAKON|Pracownia Pakon", None),
                 ("ScannerHost", "PAKONMAC|Skaner dla Maca", "--scanner-host")]
    for key, name, args in shortcuts:
        msilib.add_data(db, "Shortcut", [(key, menu_folder.logical, name, exe_component, "[#" + exe_id + "]",
                                         args, None, None, "AppIcon", 0, 1, folder.logical)])
    cab.commit(db)
    db.Commit()
    db = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=PROJECT)
    parser.add_argument("--media", type=Path, default=PROJECT / ".build" / "windows-offline-media")
    parser.add_argument("--readme", type=Path)
    parser.add_argument("--output", type=Path, default=PROJECT / "dist" / "Pracownia-Pakon-Setup-x64.exe")
    args = parser.parse_args()
    args.output = args.output.resolve()
    if not msilib.AMD64 or not (args.media / "oem").is_dir():
        parser.error("Wymagany 64-bitowy Python 3.12 na Windows i prywatny nośnik OEM.")
    check_oem(args.media / "oem")
    for model, checksum in USB_CATALOGS.items():
        directory = args.media / "usb" / model
        if digest(directory / (model + "USB.cat")) != checksum:
            raise ValueError("Niezgodny katalog podpisów " + model)
        for filename in (model + ".inf", model + "USB3.sys", "FX35Loader.sys", "PknInit.hex"):
            if not (directory / filename).is_file():
                raise FileNotFoundError(directory / filename)
    subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File",
                    str(HERE / "verify_usb.ps1"), str((args.media / "usb").resolve())], check=True)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent, prefix="build-pakon-") as work:
        scratch = Path(work)
        msi = scratch / "Pracownia.msi"
        application_msi(args.project.resolve(), msi, (args.readme or args.project / "README.md").resolve())
        entries = {"app/Pracownia.msi": msi}
        for source in sorted(args.media.rglob("*")):
            if source.is_file():
                name = source.relative_to(args.media).as_posix()
                if name.split("/")[0] not in {"usb", "oem"}:
                    raise ValueError("Nieoczekiwany plik na nośniku: " + name)
                entries[name] = source
        payload = scratch / "payload.zip"
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            inventory = []
            for name, source in entries.items():
                archive.write(source, name)
                inventory.append(digest(source) + "  " + name)
            archive.writestr("SHA256SUMS", "\n".join(inventory) + "\n")
        csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        setup = scratch / "Setup.exe"
        product = scratch / "AppProduct.cs"
        product.write_text('internal static class AppProduct { internal const string Code = "' +
                           PRODUCT_CODE + '"; internal const string Version = "' + VERSION + '"; }', encoding="ascii")
        license_file = args.media / "oem" / "License.rtf"
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
                        "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:System.IO.Compression.dll",
                        "/r:System.IO.Compression.FileSystem.dll", "/win32manifest:" + str(HERE / "setup.manifest"),
                        "/win32icon:" + str(args.project / "app.ico"), "/resource:" + str(payload) + ",Pakon.Payload",
                        "/resource:" + str(license_file.resolve()) + ",Pakon.License",
                        "/resource:" + str(HERE / "setup-languages.tsv") + ",Pakon.Languages",
                        "/out:" + str(setup), str(product), str(HERE / "Setup.cs"), str(HERE / "Payload.cs"),
                        str(HERE / "Oem.cs"), str(HERE / "Lang.cs")], check=True)
        subprocess.run([str(setup), "--verify"], check=True)
        # A Windows tempfile directory grants access only to the build account.
        # Create the published file beside its target so it inherits the distribution directory's ACL.
        with tempfile.NamedTemporaryFile(dir=args.output.parent, delete=False, suffix=".partial") as output:
            pending = Path(output.name)
        try:
            shutil.copyfile(setup, pending)
            os.replace(pending, args.output)
        finally:
            pending.unlink(missing_ok=True)
    print(f"{args.output} | {args.output.stat().st_size} B | SHA256 {digest(args.output)}")


if __name__ == "__main__":
    main()
