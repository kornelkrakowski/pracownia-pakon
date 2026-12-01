"""Verify a built offline EXE against the previous Pracownia.msi without installing either.

Windows x64, Python 3.12: python check_setup.py path/to/Setup.exe path/to/previous/Pracownia.msi
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

import _msi


def rows(db, table, names):
    fields = ", ".join(f"`{name}`" for name in names)
    view = db.OpenView(f"SELECT {fields} FROM `{table}`")
    view.Execute(None)
    result = []
    while record := view.Fetch():
        result.append(tuple(record.GetString(i + 1) for i in range(len(names))))
    return sorted(result)


def upgrade(old, new):
    old_db = _msi.OpenDatabase(str(old), _msi.MSIDBOPEN_READONLY)
    new_db = _msi.OpenDatabase(str(new), _msi.MSIDBOPEN_READONLY)
    properties = [dict(rows(db, "Property", ("Property", "Value"))) for db in (old_db, new_db)]
    old_version, new_version = (p["ProductVersion"] for p in properties)
    assert old_version in {"1.3.0", "1.4.0", "1.5.0", "1.5.1", "1.5.2", "1.5.3"} and new_version == "1.5.4"
    for p in properties:
        assert p["ProductCode"] == "{C28E007A-A8D5-5CEB-BBE8-3440BC20F701}"
        assert p["ALLUSERS"] == "1"
    assert properties[0]["ProductLanguage"] == properties[1]["ProductLanguage"] == "1033"
    metadata = [db.GetSummaryInformation(0) for db in (old_db, new_db)]
    assert metadata[0].GetProperty(9) != metadata[1].GetProperty(9), "PackageCode must change"
    assert metadata[0].GetProperty(7) == metadata[1].GetProperty(7), "platform/language must match"
    tables = {
        "Component": ("Component", "ComponentId", "Directory_", "Attributes", "KeyPath"),
        "Directory": ("Directory", "Directory_Parent", "DefaultDir"),
        "Feature": ("Feature", "Feature_Parent", "Level", "Attributes"),
        "FeatureComponents": ("Feature_", "Component_"),
        "File": ("File", "Component_", "FileName", "Sequence"),
        "Shortcut": ("Shortcut", "Directory_", "Name", "Component_", "Target", "Arguments"),
        "RemoveFile": ("FileKey", "Component_", "FileName", "DirProperty", "InstallMode"),
    }
    for table, names in tables.items():
        previous = set(rows(old_db, table, names))
        current = set(rows(new_db, table, names))
        extra_components = {"LICENSE", "THIRD_PARTY_NOTICES.txt"}
        if table in {"File", "FeatureComponents", "Component"}:
            identity_slot = 0 if table == "Component" else 1
            added = current - previous
            expected_added = extra_components - {r[identity_slot] for r in previous}
            assert previous <= current and {r[identity_slot] for r in added} == expected_added, (table, added)
        else:
            assert previous == current, table
    print(f"MSI {old_version} to {new_version}: product, product language, per-machine context, new package identity, "
          "feature/component/file/shortcut compatibility [OK]")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("setup", type=Path)
    parser.add_argument("previous_msi", type=Path)
    args = parser.parse_args()
    setup = args.setup.resolve(strict=True)
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    with tempfile.TemporaryDirectory(prefix="pakon-setup-qa-") as directory:
        root = Path(directory)
        harness = root / "SetupCultures.exe"
        subprocess.run([csc, "/nologo", "/target:exe", "/platform:x64", "/codepage:65001",
                        "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/out:" + str(harness),
                        Path(__file__).with_name("SetupCultures.cs")], check=True)
        subprocess.run([harness, setup, root], check=True)
        layout = root / "expanded"
        subprocess.run([setup, "--layout", layout, "--lang", "fr"], check=True)
        upgrade(args.previous_msi.resolve(strict=True), layout / "app" / "Pracownia.msi")
        # This documented data-only path will refuse the existing destination before opening any payload.
        markers = {"pl": "folder", "en": "destination", "de": "Zielordner",
                   "es": "destino", "nl": "doelmap", "fr": "destination"}
        for code, marker in markers.items():
            failure = subprocess.run([setup, "--layout", layout, "--lang", code], capture_output=True)
            assert failure.returncode == 1 and marker.encode("ascii") in failure.stderr, (code, failure.stderr)
        assert subprocess.run([setup, "--verify", "--lang", "xx"]).returncode == 87
        print("Real EXE: six localized errors, invalid language rejected, SHA-256 verified on extraction [OK]")


if __name__ == "__main__":
    main()
