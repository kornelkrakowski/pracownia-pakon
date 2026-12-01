"""Compare the Pakon MSI oracle with production registry builders in a private hive (Windows, Python 3.12)."""
import argparse
from collections import Counter
import os
from pathlib import Path
import subprocess
import tempfile
import msilib

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = {"tlx.dll", "tla.dll", "tlb.dll", "tlc.dll", "firmwareloadercom.dll"}
DEST = r"Z:\OfflineQA\Program Files (x86)\Pakon"


def query(database, sql, columns):
    cursor = database.OpenView(sql)
    try:
        cursor.Execute(None)
        while record := cursor.Fetch():
            yield tuple(record.GetString(i) for i in range(1, columns + 1))
    finally:
        cursor.Close()


def inspect(msi, media, scratch):
    db = msilib.OpenDatabase(str(msi.resolve()), msilib.MSIDBOPEN_READONLY)
    assert db.GetSummaryInformation(0).GetProperty(7).split(b";")[0] == b"Intel"
    props = dict(query(db, "SELECT `Property`, `Value` FROM `Property`", 2))
    assert props["ProductCode"] == "{08114232-B555-4FE1-89EA-14C887A7BDC3}" and props["ProductVersion"] == "3.1.0.28"
    rows = list(query(db, "SELECT `Root`,`Key`,`Name`,`Value`,`Component_` FROM `Registry`", 5))
    com = [(k,n,v) for root,k,n,v,c in rows if root == "0" and c.lower() in COMPONENTS]
    machine = [(k,n,v) for root,k,n,v,c in rows if root == "2" and (c.lower() in COMPONENTS or c in {"PTS.exe","TLXClientDemo.exe2"})]
    assert len(com) == 208 and len(machine) == 9
    tsv = media / "com-defaults.tsv"
    assert Counter(tuple(s.split("\t")) for s in tsv.read_text(encoding="utf-8-sig").splitlines()) == Counter(com), "Factory TSV differs from original MSI"
    dirs = dict((d,(parent,name)) for d,parent,name in query(db,"SELECT `Directory`,`Directory_Parent`,`DefaultDir` FROM `Directory`",3))
    assert dirs["PakonFolder"][0] == "ProgramFilesFolder" and dirs["F_X35_COM_SERVER"][0] == "INSTALLDIR"
    assert dirs["F_X35_COM_SERVER"][1].split("|")[-1] == "F-X35 COM SERVER"
    assert dirs["NEW_DIRECTORY6"] == ("INSTALLDIR","PTS") and dirs["NEW_DIRECTORY7"][1].split("|")[-1] == "FirmwareLoader"
    for component in ("TLA","TLB","TLC","TLX"):
        assert (media/"F-X35 COM SERVER"/(component+".dll")).is_file()
    assert (media/"FirmwareLoader"/"FirmwareLoaderCom.dll").is_file()
    expected = {}
    for key, name, value in com:
        expected.setdefault((key,name),set()).add(value)
    conflicts = {k for k,values in expected.items() if len(values)>1}
    assert conflicts == {(r"Interface\{DF4B1020-FFC5-482E-ABA9-735B49ED04B9}\TypeLib","")}
    # TLA and TLB share this interface; one registry value can refer to either factory type library.
    oracle = [["0",k,n,"|".join(sorted(values))] for (k,n), values in expected.items()]
    paths={"[INSTALLDIR]":DEST+"\\","[F_X35_COM_SERVER]":DEST+"\\F-X35 COM SERVER\\","[NEW_DIRECTORY6]":DEST+"\\PTS\\"}
    for key,name,value in machine:
        for var,path in paths.items():
            value=value.replace(var,path)
        assert "[" not in value, value
        if key.endswith(r"App Paths\PTS.exe"):
            # The port intentionally uses its x86 CLR4 launcher and DLL search paths.
            assert (media/"PTS"/"PTS-x86.exe").is_file() and (media/"PTS"/"PTS.exe").is_file()
            value = DEST + (r"\PTS\PTS-x86.exe" if not name else r"\PTS;" + DEST + r"\F-X35 COM SERVER")
        oracle.append(["2",key,name,value])
    truth = scratch/"factory.tsv"
    truth.write_text("\n".join("\t".join(row) for row in oracle)+"\n", encoding="utf-8")
    com_sources = ROOT/"packaging/windows/Oem.cs"
    src=com_sources.read_text(encoding="utf-8-sig")
    for marker in ["RegistryHive.LocalMachine, RegistryView.Registry32", "SpecialFolder.ProgramFilesX86", '"SysWOW64", "regsvr32.exe"']:
        assert marker in src, "Recheck x86 install contract: "+marker
    exe = scratch/"OemRegistryProbe.exe"
    compiler = Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([compiler, "/nologo", "/target:exe", "/platform:x64", "/codepage:65001", "/out:"+str(exe),
                    ROOT/"qa/OemRegistryProbe.cs", com_sources], check=True)
    subprocess.run([exe, scratch/"private.hiv", tsv, truth],check=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--msi", type=Path, required=True, help="Oryginalny (lub cache Windows Installer) Pakon F-X35 3.1.0.28.")
    parser.add_argument("--oem", type=Path, default=ROOT/"media/oem")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pakon-registry-qa-") as work:
        inspect(args.msi, args.oem, Path(work))
