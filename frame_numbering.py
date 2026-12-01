"""Pakon edge metadata and portable, stable export names within a film roll."""
import re
import unicodedata


def is_dx_error(value):
    """Match the OEM placeholder, including names numbered by a prior export."""
    if not isinstance(value, str):
        return False
    label = unicodedata.normalize("NFKC", value).strip()
    return bool(re.fullmatch(
        r"(?:(?:\d+[\s_.-]+|klatka[\s_.-]+))*dx[\s_.-]*(?:read[\s_.-]*)?err(?:or)?"
        r"(?:[\s._()#-]*\d+[\s)]*)*", label, re.IGNORECASE))


def clean_edge_name(value):
    if not isinstance(value, str):
        return None
    label = " ".join(unicodedata.normalize("NFKC", value).split())
    if not label or len(label) > 160 or is_dx_error(label):
        return None
    if not any(ch.isalnum() for ch in label):
        return None
    token = re.sub(r"[\W_]", "", label).casefold()
    if token in {"error", "unknown", "none", "null", "na", "nodx", "dxunknown", "unreadable"}:
        return None
    if re.match(r"^[-−]\s*\d", label):
        return None
    if label.isdecimal() and (len(label) > 4 or int(label) > 1999):
        return None
    return label


def clean_edge_number(value):
    """Preserve native half-frame codes in the SDK's supported interval."""
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r"[+-]?[0-9]{1,10}", value):
            return None
        value = int(value)
    return value if type(value) is int and -6 <= value <= 1999 else None


def edge_label(dx):
    if not isinstance(dx, dict):
        return None
    label = clean_edge_name(dx.get("edge_name"))
    if label is not None:
        return label
    half_frames = clean_edge_number(dx.get("edge_number"))
    if half_frames is None or half_frames < 0:
        return None
    return str(half_frames // 2) + ("A" if half_frames % 2 else "")


def safe_stem(value):
    value = re.sub(r'[^\w. -]+', "_", value, flags=re.UNICODE)[:72].strip(" .")
    return value or "Klatka"


def filename_key(value):
    return unicodedata.normalize("NFKC", value).casefold()


def selected_ids(value):
    if (not isinstance(value, list) or not value or not all(isinstance(item, str) for item in value)
            or len(value) != len(set(value))):
        raise ValueError("Wybierz co najmniej jedną klatkę. Klatki nie mogą się powtarzać.")
    return set(value)


def export_stems(frames, numbering, order=None):
    """Assign names using the whole roll, before filtering to selected frames."""
    if numbering not in ("edge", "order"):
        raise ValueError("Nieznany sposób numerowania.")
    candidates = []
    start_index = None
    if numbering == "edge":
        from physical_roll import film_count
        start_index = film_count({"frames": frames})["startCaptureIndex"]
    for index, frame in enumerate(frames, 1):
        position = index if order is None else order[frame["id"]]
        fallback = f"n{position:02d}"
        if numbering == "edge":
            label = edge_label(frame.get("dx"))
            captured = frame.get("captureIndex")
            if not label and start_index is not None and type(captured) is int:
                fallback = (f"n{captured - start_index + 1:02d}" if captured >= start_index
                            else f"rozbieg-{captured:02d}")
            stem = "klatka-" + safe_stem(label) if label else fallback
        else:
            name = frame.get("name")
            stem = (f"{position:03d}_{safe_stem(name)}" if name and not is_dx_error(name) else fallback)
        candidates.append((frame["id"], stem))

    # A duplicate may not claim another frame's genuine label (e.g. 12-2).
    originals = {filename_key(stem) for _, stem in candidates}
    used = set()
    result = {}
    for frame_id, stem in candidates:
        candidate = stem
        serial = 1
        while filename_key(candidate) in used or (serial > 1 and filename_key(candidate) in originals):
            serial += 1
            candidate = f"{stem}-{serial}"
        used.add(filename_key(candidate))
        result[frame_id] = candidate
    return result

