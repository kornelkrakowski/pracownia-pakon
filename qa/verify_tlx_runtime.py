"""Verify the offline TLX payload without installing or starting scanner software on Windows."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
OEM_ARCHIVE_SHA = "e2107c5eefac69934a37560ae777a9d56fcf71ad1254b0477fee9687f8e629ec"
# From installer/InstallationFiles in ktkaufman03/FX35 release 3.0.0.0.
COMPATIBILITY = {
    "F-X35 COM SERVER/TLA.dll": "49ca04f97355f39f35167642fdb8f58be26a1734e4c16a5d383b90f1f3dd73d2",
    "F-X35 COM SERVER/TLB.dll": "2bfecc69725c466a9483ca9580104d68038b6b9043926c1c1180127c3431741b",
    "F-X35 COM SERVER/TLC.dll": "05fbe9dbc2a39577bb1cec02d75baf581283ffb69d1d1a3cbb255dc170a14e92",
}
# Exact UTF-8 bytes from the SDK MSI Control table, LicenseAgreement / Memo / Text.
LICENSE_SHA = "4db6d8f04c58cc9cd5574856d71475775da0eab43bc340178c52b254134c5b1f"


# Published offline launcher, separate from the OEM PTS.exe preserved in the payload.
PTS_LAUNCHER_SHA = "f238b5804ff8e623f4221d576c65632312cad1b1a2185fa34c4ecfabd4285df9"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_payload(root, archive):
    require(digest(archive) == OEM_ARCHIVE_SHA, "Unexpected PakonUpdate.zip hash")
    manifest = root / "oem-files.sha256"
    files = {f.relative_to(root).as_posix(): f for f in root.rglob("*") if f.is_file() and f != manifest}
    expected = {}
    for line in manifest.read_text("utf-8-sig").splitlines():
        checksum, name = line.split("  ", 1)
        require(name not in expected, "Duplicate entry: " + name)
        expected[name] = checksum
    require(files.keys() == expected.keys(), "Manifest and package file lists differ")
    originals = set()
    with zipfile.ZipFile(archive) as source:
        for record in source.infolist():
            if record.filename.startswith("Pakon Update/fx35install/") and not record.is_dir():
                name = Path(record.filename).name.casefold()
                originals.add((name, hashlib.sha256(source.read(record)).hexdigest()))
    counts = {"factoryFiles": 0, "fx35CompatibilityModules": 0, "factoryLicense": 0, "clr4Configuration": 0, "ptsX86Launcher": 0, "msiComDefaults": 0}
    for rel, file in files.items():
        checksum = digest(file)
        require(expected[rel] == checksum, "Manifest mismatch: " + rel)
        if rel in COMPATIBILITY:
            require(checksum == COMPATIBILITY[rel], "FX35 compatibility module mismatch: " + rel)
            counts["fx35CompatibilityModules"] += 1
        elif rel == "com-defaults.tsv":
            require(checksum == "2ae6d4396254f3f801c44f3eddf66a91ebe3e2550aa242d95ec8c3a882f5118d", "Unexpected OEM COM defaults")
            counts["msiComDefaults"] += 1
        elif rel == "License.rtf":
            require(checksum == LICENSE_SHA, "Factory EULA differs from MSI")
            counts["factoryLicense"] += 1
        elif rel == "PTS/PTS-x86.exe":
            require(checksum == PTS_LAUNCHER_SHA, "Unexpected PTS x86 launcher binary")
            counts["ptsX86Launcher"] += 1
        elif rel in {"PTS/PTS.exe.config", "PTS/PTS-x86.exe.config"}:
            startup = ET.parse(file).find("./startup")
            if startup is None or startup.get("useLegacyV2RuntimeActivationPolicy") != "true":
                raise ValueError("Invalid CLR4 startup configuration")
            require(startup.find("./supportedRuntime[@version='v4.0']") is not None, "Missing CLR4 target")
            counts["clr4Configuration"] += 1
        else:
            require((file.name.casefold(), checksum) in originals, "File differs from factory source: " + rel)
            counts["factoryFiles"] += 1
    require(counts["fx35CompatibilityModules"] == 3 and counts["factoryLicense"] == counts["ptsX86Launcher"] == counts["msiComDefaults"] == 1
            and counts["clr4Configuration"] == 2,
            "Required compatibility module, license or application configuration missing")
    return {"manifestFiles": len(files), "sha256Manifest": digest(manifest), **counts}


def compile_probe(temp):
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    executable = temp / "TlxRuntimeProbe.exe"
    subprocess.run([str(compiler), "/noconfig", "/nologo", "/platform:x86", "/target:exe",
                    "/reference:System.dll", "/reference:System.Core.dll", "/out:" + str(executable),
                    str(HERE / "TlxRuntimeProbe.cs")], cwd=temp, check=True, timeout=60)
    return executable


def invoke(executable, root):
    env = dict(os.environ)
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    return subprocess.run([str(executable), str(root)], cwd=executable.parent, env=env, capture_output=True,
                          text=True, errors="replace", timeout=60, check=False)


def positive_control(executable, root):
    result = invoke(executable, root)
    require(result.returncode == 0, result.stderr or result.stdout)
    rows = [line.split("\t") for line in result.stdout.splitlines()]
    interop = next(row for row in rows if row[0] == "Interop")
    launcher = next(row for row in rows if row[0] == "Launcher")
    factories = [{"module": row[1], "class": row[2], "clsid": row[3]} for row in rows if row[0] == "Factory"]
    paths = [row[1] for row in rows if row[0] == "Module"]
    require(len(factories) == 4, "Expected four manufacturer COM class factories")
    require(all(Path(path).resolve().is_relative_to(root) for path in paths), "External OEM module detected")
    return {"architecture": "x86", "assembly": interop[2], "interopPath": interop[1], "typeCount": int(interop[3]),
            "classFactories": factories, "loadedOemModules": sorted(paths),
            "launcherPeKind": launcher[2], "launcherMachine": launcher[3],
            "otherNonSystemModules": [row[1] for row in rows if row[0] == "OtherModule"]}


def check_pts(root, cwd, runtime):
    launcher = (root / "PTS/PTS-x86.exe").resolve(strict=True)
    env = dict(os.environ)
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    result = subprocess.run([str(launcher), "--check"], cwd=cwd, env=env, capture_output=True,
                            text=True, errors="replace", timeout=30, check=False)
    require(result.returncode == 0, "PTS --check returned " + str(result.returncode) + ": " + (result.stderr or result.stdout))
    return {"file": str(launcher), "sha256": digest(launcher), "argument": "--check", "exitCode": result.returncode,
            "peKind": runtime["launcherPeKind"], "machine": runtime["launcherMachine"], "output": result.stdout.strip()}


def negative_control(executable, root):
    # A private copy deliberately lacks TLX.DLL. A machine-wide installation must not satisfy this probe.
    incomplete = executable.parent / "incomplete"
    engine = incomplete / "F-X35 COM SERVER"
    engine.mkdir(parents=True)
    (incomplete / "PTS").mkdir()
    shutil.copyfile(root / "PTS/Interop.TLXLib.dll", incomplete / "PTS/Interop.TLXLib.dll")
    for dll in (root / "F-X35 COM SERVER").glob("*.dll"):
        if dll.name.casefold() != "tlx.dll":
            shutil.copyfile(dll, engine / dll.name)
    result = invoke(executable, incomplete)
    require(result.returncode != 0 and str(engine / "tlx.dll").casefold() in result.stderr.casefold(),
            "Missing-TLX negative control did not fail at the expected file")
    return "Missing bundled tlx.dll failed at its explicit path"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oem", type=Path, default=HERE.parent / "media/oem")
    parser.add_argument("--pakon-archive", type=Path, default=HERE / "PakonUpdate.zip")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    require(os.name == "nt", "This runtime test requires Windows and .NET Framework 4.x")
    root = args.oem.resolve(strict=True)
    result = {"sourceArchive": args.pakon_archive.name, "sourceSha256": OEM_ARCHIVE_SHA, "root": str(root),
              "payload": verify_payload(root, args.pakon_archive)}
    with tempfile.TemporaryDirectory(prefix="tlx-runtime-") as work:
        executable = compile_probe(Path(work))
        result["runtime"] = positive_control(executable, root)
        result["ptsLauncher"] = check_pts(root, Path(work), result["runtime"])
        result["negativeControl"] = negative_control(executable, root)
    encoded = json.dumps(result, indent=2, ensure_ascii=False)
    if args.report:
        args.report.write_text(encoded + "\n", "utf-8")
    print(encoded)


if __name__ == "__main__":
    main()
