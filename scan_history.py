"""Physical scan operations attached to project frames. Source files are always retained."""
from bisect import bisect_left
from collections import defaultdict
import json
from pathlib import Path
import re
import uuid


def _group(frame):
    token, order = frame.get("scanId"), frame.get("scanOrder")
    if isinstance(token, str) and re.fullmatch(r"[a-f0-9]{32}", token) and type(order) is int and order > 0:
        return order, token
    return None


def last_scan(rolls):
    groups = {}
    latest = 0
    for roll in rolls:
        for frame in roll["frames"]:
            group = _group(frame)
            if group is None:
                if "scanId" in frame or "scanOrder" in frame:
                    return None
                continue
            order, token = group
            if token not in groups:
                groups[token] = {"id": token, "rollId": roll["id"], "rollName": roll["name"],
                                 "frameCount": 0, "order": order}
            entry = groups[token]
            if roll["id"] != entry["rollId"] or order != entry["order"]:
                return None
            entry["frameCount"] += 1
            latest = max(latest, order)
    candidates = [entry for entry in groups.values() if entry["order"] == latest]
    if len(candidates) == 1:
        entry = candidates[0]
        del entry["order"]
        return entry
    return None


def tag_scan(rolls, frames):
    order = max((group[0] for roll in rolls for frame in roll["frames"]
                 if (group := _group(frame)) is not None), default=0) + 1
    token = uuid.uuid4().hex
    for frame in frames:
        frame.update(scanId=token, scanOrder=order)


def without_scan(roll, token):
    """Make a prospective roll so a failed project write has no in-memory effects."""
    removed = [frame for frame in roll["frames"] if frame.get("scanId") == token]
    positions = sorted(f["captureIndex"] for f in removed if type(f.get("captureIndex")) is int)
    keep = []
    for frame in roll["frames"]:
        if frame.get("scanId") == token:
            continue
        index = frame.get("captureIndex")
        shift = bisect_left(positions, index) if type(index) is int else 0
        keep.append({**frame, "captureIndex": index - shift} if shift else frame)
    result = {**roll, "frames": keep}
    if not keep:
        result.update(status="queued", lastError=None)
    return result, [f["id"] for f in removed]


def _read(path):
    with path.open("rb") as file:
        data = file.read(4_000_001)
    if len(data) > 4_000_000:
        raise ValueError("File too large")
    return data.decode("utf-8-sig")


def _legacy_segment(folder, frames):
    run = folder.parent
    if not re.fullmatch(r"scan-[0-9a-f]{12}", folder.name) or not re.fullmatch(r"Rolka-\d{4,5}", run.name):
        raise ValueError("Unknown acquisition directory")
    manifest = json.loads(_read(folder / "roll.json"))
    names = [entry["file"] for entry in manifest["frames"]]
    files = [Path(f["source"]).name for f in frames]
    if (not names or not all(isinstance(name, str) for name in names) or len(set(names)) != len(names)
            or sorted(names) != sorted(files) or not all((folder / name).is_file() for name in files)):
        raise ValueError("Incomplete or duplicated capture group")
    for f in frames:
        if type(f.get("captureIndex")) is not int or f["captureIndex"] < 1:
            raise ValueError("Missing physical positions")
    ordered = sorted(frames, key=lambda f: f["captureIndex"])
    start = ordered[0]["captureIndex"]
    if ([f["captureIndex"] for f in ordered] != list(range(start, start + len(frames)))
            or [Path(f["source"]).name for f in ordered] != names):
        raise ValueError("Ambiguous physical order")
    lines = _read(run / "Przebieg skanowania.txt").splitlines()
    begin = re.fullmatch(r"\d{2}:\d{2}:\d{2} Rozpoczęto (skanowanie|import bufora) do: (.+)", lines[0]) if lines else None
    if not begin or begin.group(2).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] != run.name:
        raise ValueError("Missing capture log")
    buffer = begin.group(1) == "import bufora"
    final = "Zaimportowano klatki z bufora" if buffer else "Zeskanowano klatki"
    success = rf"\d{{2}}:\d{{2}}:\d{{2}} {final}: {len(frames)}\."
    completions = [line for line in lines if re.match(r"\d{2}:\d{2}:\d{2} (?:Zeskanowano klatki|Zaimportowano klatki z bufora):", line)]
    if len(completions) != 1 or not re.fullmatch(success, completions[0]):
        raise ValueError("Missing completion count")
    return None if buffer else (start, int(run.name.split("-")[-1]))


def recover_legacy(rolls):
    """Accept an unambiguous single-roll capture timeline with independent manifest and log evidence."""
    candidates = []
    for roll in rolls:
        by_source = defaultdict(list)
        for frame in roll["frames"]:
            if frame.get("captureMode") in ("lab", "raw16"):
                by_source[Path(frame["source"]).parent].append(frame)
        if not by_source:
            continue
        try:
            for folder, frames in by_source.items():
                sequence = _legacy_segment(folder, frames)
                if sequence:
                    candidates.append((sequence, roll["id"], folder, frames))
        except (OSError, ValueError, UnicodeError, KeyError, TypeError):
            return
    if not candidates or len({(roll_id, folder.parent.parent) for _, roll_id, folder, _ in candidates}) != 1:
        return
    candidates.sort(key=lambda c: c[0][0])
    folder_numbers = [sequence[1] for sequence, _, _, _ in candidates]
    if folder_numbers != sorted(set(folder_numbers)):
        return
    previous_end = 0
    for (start, _), _, _, frames in candidates:
        if start <= previous_end:
            return
        previous_end = start + len(frames) - 1
    for order, (_, roll_id, folder, frames) in enumerate(candidates, 1):
        identity = f'{roll_id}/{folder.parent.name}/{folder.name}'
        token = uuid.uuid5(uuid.NAMESPACE_URL, identity).hex
        for frame in frames:
            frame.update(scanId=token, scanOrder=order)
