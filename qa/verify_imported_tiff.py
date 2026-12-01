"""Build/test the x86 import-only QA. Hardware initialization requires the explicit --run-empty-track switch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np
import tifffile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import scanner_backend as sdk


def chart_correlations(image, reference):
    """Production color balance may change levels. Check the three distinct spatial patterns."""
    def samples(pixels):
        ys = ((np.arange(24) + 0.5) * pixels.shape[0] / 24).astype(int)
        xs = ((np.arange(32) + 0.5) * pixels.shape[1] / 32).astype(int)
        values = pixels[np.ix_(ys, xs)].reshape(-1, 3).astype(float)
        values -= values.mean(axis=0)
        return values / np.maximum(np.linalg.norm(values, axis=0), 1)

    pattern = samples(reference)
    scores = []
    for rotation in range(4):
        rotated = np.rot90(image, rotation)
        for oriented in (rotated, rotated[:, ::-1]):
            scores.append((pattern * samples(oriented)).sum(axis=0))
    return max(scores, key=lambda score: min(score))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-empty-track", action="store_true", help="initialize the single idle F-235 and import the generated TIFF")
    p.add_argument("--compare-lab-memory", action="store_true",
                   help="also export the same imported frame through the production lab DIB path and compare decoded pixels")
    args = p.parse_args()
    oem, interop, compiler, missing = sdk._installation()
    if missing:
        p.error(", ".join(missing))
    folder = Path(tempfile.mkdtemp(prefix="pakon-import-qa-"))
    print("QA " + str(folder), flush=True)
    binary = folder/"ImportedTiffCheck.exe"
    shutil.copyfile(interop,folder/interop.name)
    subprocess.run([compiler,"/nologo","/target:exe","/platform:x86","/optimize+","/nowin32manifest","/codepage:65001",
                    "/reference:System.Web.Extensions.dll","/reference:"+str(interop),"/main:ImportedTiffCheck",
                    "/out:"+str(binary),ROOT/"scanner_tlx.cs",Path(__file__).with_name("ImportedTiffCheck.cs")],check=True)
    subprocess.run([binary,"--check-api"],check=True)
    y,x = np.indices((480,640))
    chart = np.stack((x*255//639, y*255//479, 32+180*((x//40+y//40)%2)),axis=-1).astype("uint8")
    source = folder/"source.tif"
    tifffile.imwrite(source,chart,photometric="rgb",compression=None,metadata=None)
    original = hashlib.sha256(source.read_bytes()).digest()
    if not args.run_empty_track:
        print("Build, API and synthetic chart OK. Hardware was not opened.")
        return 0
    status = sdk.status()
    if not status.get("available") or status.get("busy_clients") or [v.get("pid") for v in status.get("devices", [])] != ["35F2"]:
        p.error(status.get("message") or "One idle F-235 is required.")
    lines = []
    invocation = [binary, "--import-only", folder, oem]
    if args.compare_lab_memory:
        invocation.append("--compare-lab-memory")
    with subprocess.Popen(invocation,cwd=oem,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          encoding="utf-8",errors="replace",creationflags=subprocess.CREATE_NO_WINDOW) as child:
        for line in child.stdout:
            print(line.rstrip(),flush=True)
            lines.append(line)
        code = child.wait()
    (folder/"test.log").write_text("".join(lines),encoding="utf-8")
    if code:
        return code
    saved = folder/"output"/"n001.tif"
    decoded = tifffile.imread(saved)
    if hashlib.sha256(source.read_bytes()).digest()!=original or decoded.ndim!=3 or decoded.shape[2]!=3 or decoded.dtype!=np.uint8 or np.ptp(decoded)<8:
        raise ValueError("Invalid source retention, image type or synthetic image contrast.")
    scores = chart_correlations(decoded, chart)
    print("Synthetic chart RGB correlations: " + ", ".join(f"{score:.3f}" for score in scores))
    if min(scores) < 0.55:
        raise ValueError("Rendered TIFF does not reproduce the three input chart patterns.")
    records=json.loads((saved.parent/"roll.json").read_text(encoding="utf-8-sig"))
    if [frame["file"] for frame in records["frames"]] != ["n001.tif"]:
        raise ValueError("Unexpected manifest.")
    used_memory=any('"code":"117"' in line for line in lines)
    if args.compare_lab_memory:
        alternate = tifffile.imread(saved.parent / "memory.tif")
        if alternate.dtype != decoded.dtype or alternate.shape != decoded.shape:
            raise ValueError(f"Different DIB geometry or depth: {alternate.shape}, {alternate.dtype}")
        if not np.array_equal(alternate, decoded):
            delta = np.abs(alternate.astype(np.int16) - decoded.astype(np.int16))
            raise ValueError(f"Lab DIB differs in {np.count_nonzero(delta)} channel samples, maximum difference {delta.max()}")
        comparison = "second memory export" if used_memory else "disk and memory exports"
        print(f"PASS identical {comparison}: {decoded.shape}")
    print(f"PASS {'SaveToClientMemory after 117' if used_memory else 'SaveToDisk'}: {saved}, {decoded.shape}, {saved.stat().st_size} B")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
