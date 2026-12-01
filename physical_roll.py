"""Physical film order and conservative detection of the first photographic frame."""
from functools import lru_cache

import numpy as np
from PIL import Image

import imaging


def _positions(frames):
    """Retain physical order for old records and tolerate missing/duplicate indices."""
    valid = [f["captureIndex"] for f in frames if type(f.get("captureIndex")) is int and f["captureIndex"] > 0]
    next_position = max(valid, default=0) + 1
    used = set()
    for frame in frames:
        position = frame.get("captureIndex")
        if type(position) is not int or position < 1 or position in used:
            position = next_position
            next_position += 1
        used.add(position)
        yield position, frame


def restore_indices(frames):
    """Set missing physical indices once, before a legacy contact sheet can be reordered."""
    for position, frame in _positions(frames):
        frame["captureIndex"] = position
        if type(frame.get("readable")) is not bool:
            frame["readable"] = None
        frame["filmStart"] = frame.get("filmStart") is True


def _mean_neighbourhood(image, radius):
    size = 2 * radius + 1
    padded = np.pad(image, radius, mode="edge")
    integral = np.pad(padded, ((1, 0), (1, 0))).cumsum(0, dtype=np.float64).cumsum(1)
    return (integral[size:, size:] - integral[:-size, size:] -
            integral[size:, :-size] + integral[:-size, :-size]) / (size * size)


def _texture(image, size):
    small = np.asarray(Image.fromarray(image).resize(size, Image.Resampling.BOX), dtype=np.float32)
    # Subtract repeatable scanner rows, columns and slowly changing film-base density.
    small = small - np.median(small, axis=0, keepdims=True)
    small -= np.median(small, axis=1, keepdims=True)
    return small - _mean_neighbourhood(small, 4)


def _photographic(source, peak, crop):
    region = imaging._region(source, crop)
    h, w = region.shape[:2]
    if min(h, w) < 16:
        return None
    # Ignore the film border, perforations and the inter-frame gap. Sample a
    # bounded grid. The TIFF decoder memory-maps uncompressed full-size frames.
    my, mx = max(1, h // 10), max(1, w // 10)
    step_y = max(1, (h - 2*my + 383) // 384)
    step_x = max(1, (w - 2*mx + 383) // 384)
    sample = region[my:h-my:step_y, mx:w-mx:step_x]
    if sample.ndim == 3:
        if sample.shape[-1] >= 3:
            sample = sample[..., :3].astype(np.float32) @ imaging.LUMA
        else:
            sample = sample[..., 0]
    gray = np.clip(np.asarray(sample, dtype=np.float32) / peak, 0, 1)
    gh, gw = gray.shape
    gray = gray[:gh//2*2, :gw//2*2]
    if min(gray.shape) < 12 or not np.isfinite(gray).all():
        return None
    # Trim rare dust and pinholes before local filtering can spread their
    # bright or dark halos into an otherwise even film base.
    low, high = np.quantile(gray, (.02, .98))
    if high - low < 2 / 255:
        return False
    np.clip(gray, low, high, out=gray)
    # Two independent sets of sensor samples agree on photographic shapes,
    # whereas fine random noise on a blank frame does not survive in both.
    a = (gray[::2, ::2] + gray[1::2, 1::2]) * .5
    b = (gray[::2, 1::2] + gray[1::2, ::2]) * .5
    size = min(a.shape[1], 64), min(a.shape[0], 64)
    first, second = _texture(a, size), _texture(b, size)
    signal = (first + second) * .5
    # Ignore isolated specks. Require visible, coherent structure across
    # several areas, with an absolute lower bound in original sample values.
    limit = float(np.quantile(np.abs(signal), .95))
    if limit < 1.4 / 255:
        return False
    a = np.clip(first, -limit, limit)
    b = np.clip(second, -limit, limit)
    energy = float(np.sqrt(np.sum(a*a) * np.sum(b*b)))
    if not energy or float(np.sum(a*b)) / energy < .68:
        return False
    threshold = max(.9 / 255, .18 * limit)
    active = sum(np.mean(np.abs(tile) >= threshold) >= .12
                 for row in np.array_split(signal, 4, axis=0)
                 for tile in np.array_split(row, 4, axis=1))
    return bool(active >= 4)


def assess_frames(frames):
    """Classify original image data outside the project's mutation lock."""
    # Separate crops from a whole strip can share a single original decode.
    load = lru_cache(maxsize=1)(imaging._load)
    try:
        for frame in frames:
            if "readable" in frame:
                continue
            try:
                source, peak = load(frame["source"])
                frame["readable"] = _photographic(source, peak, frame.get("crop"))
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                frame["readable"] = None
    finally:
        load.cache_clear()


def register_segment(existing_frames, new_frames):
    """Index delivered images only. The caller appends them after registration."""
    restore_indices(existing_frames)
    next_index = max((f["captureIndex"] for f in existing_frames), default=0) + 1
    seen = {f["id"] for f in existing_frames}
    for frame in new_frames:
        if frame["id"] in seen:
            continue
        seen.add(frame["id"])
        frame["captureIndex"] = next_index
        next_index += 1
        frame["filmStart"] = False
    assess_frames(new_frames)


def _start(ordered):
    return next(((i, f) for i, f in ordered if f.get("filmStart") is True), None) or next(
        ((i, f) for i, f in ordered if f.get("readable") is True), None)


def film_count(roll):
    ordered = sorted(_positions(roll["frames"]), key=lambda item: item[0])
    start = _start(ordered)
    expected = roll.get("scanSettings", {}).get("expectedFrames", 36)
    return {
        "expected": expected, "started": start is not None, "count": ordered[-1][0] - start[0] + 1 if start else 0,
        "startFrameId": start[1]["id"] if start else None, "startCaptureIndex": start[0] if start else None,
        "manual": bool(start and start[1].get("filmStart") is True),
        "captured": len(ordered), "leading": sum(i < start[0] for i, _ in ordered) if start else len(ordered),
    }


def set_first_frame(roll, frame_id):
    if not any(frame["id"] == frame_id for frame in roll["frames"]):
        raise ValueError("Wybrana klatka nie należy do tej kliszy.")
    restore_indices(roll["frames"])
    for frame in roll["frames"]:
        frame["filmStart"] = frame["id"] == frame_id
    return film_count(roll)


def reindex_merge(target_frames, source_frames):
    """Append the second fragment physically while preserving its contact-sheet order."""
    target_ids = {f["id"] for f in target_frames}
    if target_ids.intersection(f["id"] for f in source_frames):
        raise ValueError("Ta sama klatka należy do obu łączonych odcinków.")
    restore_indices(target_frames)
    restore_indices(source_frames)
    target = sorted(_positions(target_frames), key=lambda item: item[0])
    source = sorted(_positions(source_frames), key=lambda item: item[0])
    offset = target[-1][0] if target else 0
    target_started = _start(target) is not None
    for pos, frame in source:
        frame["captureIndex"] = offset + pos
        if target_started:
            frame["filmStart"] = False
    return [*target_frames, *source_frames]

