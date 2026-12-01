"""Local film processing. Crop coordinates are oriented source pixels, [x, y, w, h]."""

import math
import os
from pathlib import Path
import json
import struct
import tempfile

import numpy as np
from PIL import Image, ImageCms, ImageFilter, ImageOps
import tifffile


TIFF = {".tif", ".tiff"}
PNM = {".pgm", ".ppm", ".pnm"}
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
FORMATS = {"full": 36 / 24, "half": 18 / 24, "xpan": 65 / 24}


def _sensor_capture(path):
    """OpenPakon saved F-135/F-135+ wire capture. A layout sidecar selects
    this decoder; ordinary planar RAWs have already been phase-corrected.

    Layout and first-sample marker documented by Ali Bosworth and OpenPakon:
    https://pakon-reference.alibosworth.com/image-stream/
    https://github.com/jorshhh/open-pakon/blob/main/docs/IMAGING.md
    """
    sidecar = path.with_name(path.name + ".flat.json")
    if not sidecar.is_file():
        return None
    if sidecar.stat().st_size > 4_000_000:
        raise ValueError("Opis geometrii strumienia RAW jest zbyt duży.")
    metadata = json.loads(sidecar.read_text(encoding="utf-8-sig"))
    stride = metadata.get("row_samples")
    has_ir = metadata.get("ir_lane")
    if type(stride) is not int or type(has_ir) is not bool:
        raise ValueError("W pliku .raw.flat.json brakuje parametrów row_samples lub ir_lane.")
    sensor_width, remainder = divmod(stride, 4 if has_ir else 3)
    if remainder or sensor_width not in (1000, 1500, 2000):
        raise ValueError("Nieznana geometria strumienia F-135/F-135+.")
    size = path.stat().st_size
    if size % 2 or size < stride * 2 * 24:
        raise ValueError("Niekompletny zapis strumienia RAW.")
    words = np.memmap(path, dtype="<u2", mode="r")
    lines = len(words) // stride
    rows = words[:lines * stride].reshape(lines, stride)
    # Test each sector of the strip independently so a USB discontinuity
    # cannot quietly shift channel order partway through a roll.
    phases = []
    for sector in np.array_split(np.linspace(0, lines - 1, min(lines, 240), dtype=int), 3):
        rate = (rows[sector] & 1).mean(axis=0)
        two = np.argpartition(rate, -2)[-2:]
        phase = int(two[np.argmax(rate[two])])
        if rate[phase] < .8 or min(rate[two]) > .15:
            raise ValueError("Brak jednoznacznego znacznika fazy w strumieniu RAW.")
        phases.append(phase)
    if len(set(phases)) != 1:
        raise ValueError("Strumień RAW utracił synchronizację między wierszami.")
    start = phases[0]
    green_delay = sensor_width // 250
    travel = (len(words) - start) // stride - 2 * green_delay
    if travel <= 0:
        raise ValueError("Strumień RAW jest za krótki, aby zarejestrować kanały.")
    # Work directly from disk. A CCD pixel is one RGB triplet and the
    # successive film-travel positions are a whole acquisition line apart.
    dtype = np.dtype("<u2", metadata={"pakon_marker": True})
    rgb = np.ndarray((sensor_width, travel, 3), dtype=dtype, buffer=words,
                     offset=start * 2, strides=(6, stride * 2, (green_delay * stride + 1) * 2))
    ir = None
    if has_ir:
        ir = np.ndarray((sensor_width, travel), dtype=dtype, buffer=words,
                        offset=(start + 3 * sensor_width) * 2, strides=(2, stride * 2))
    return rgb, ir


def _raw_layout(path):
    # TLXClientDemo "To Client Memory / Planar / Add File Header".
    size = path.stat().st_size
    with path.open("rb") as file:
        header = file.read(16)
    if len(header) == 16:
        offset, width, height, bits = struct.unpack("<4I", header)
        if offset == 16 and bits in (8, 16, 24, 48) and width and height:
            for depth in (1, 2):
                if size == offset + width * height * 3 * depth:
                    return width, height, offset, depth
    for width, height in ((3000, 2000), (2100, 1400), (1500, 1000)):
        if size == width * height * 6:
            return width, height, 0, 2
    raise ValueError("Nieznany układ RAW. Zapisz skan w TLXClientDemo jako Planar z nagłówkiem lub użyj TIFF.")


def _pnm_layout(path):
    # P5/P6 contain big-endian binary samples; stop at the header delimiter
    # rather than stripping whitespace that could also be the first pixel.
    with path.open("rb") as file:
        def token():
            word = bytearray()
            while file.tell() < 65536:
                byte = file.read(1)
                if byte == b"#" and not word:
                    file.readline(65536)
                elif not byte or byte.isspace():
                    if word:
                        if byte == b"\r" and file.peek(1)[:1] == b"\n":
                            file.read(1)
                        return bytes(word)
                    if not byte:
                        break
                else:
                    word.extend(byte)
            raise ValueError("Uszkodzony nagłówek PNM.")

        kind = token()
        if kind not in (b"P5", b"P6"):
            return None
        width, height, peak = (int(token()) for _ in range(3))
        if min(width, height, peak) <= 0 or peak > 65535:
            raise ValueError("Błędne wymiary lub głębia PNM.")
        channels = 3 if kind == b"P6" else 1
        offset = file.tell()
        count = width * height * channels * (2 if peak > 255 else 1)
        if path.stat().st_size < offset + count:
            raise ValueError("Plik PNM jest niekompletny.")
        return width, height, offset, peak, channels


def _oriented(array, orientation):
    if orientation in (2, 3, 4):
        return {2: array[:, ::-1], 3: array[::-1, ::-1], 4: array[::-1]}[orientation]
    if orientation in (5, 6, 7, 8):
        transpose = array.swapaxes(0, 1)
        return {5: transpose, 6: transpose[:, ::-1], 7: transpose[::-1, ::-1], 8: transpose[::-1]}[orientation]
    return array


def _tag_rgb(array, profile):
    if profile and array.ndim == 3 and array.shape[-1] >= 3:
        # A newly created sRGB profile can differ only in its timestamp.
        if profile[:24] != SRGB[:24] or profile[36:] != SRGB[36:]:
            return array.view(np.dtype(array.dtype, metadata={"icc": bytes(profile)}))
    return array


def inspect_image(path):
    """Return (width, height) in the coordinate system used by detect and crop."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".raw":
        capture = _sensor_capture(path)
        if capture is not None:
            return capture[0].shape[1], capture[0].shape[0]
        return _raw_layout(path)[:2]
    if suffix in PNM:
        layout = _pnm_layout(path)
        if layout:
            return layout[:2]
    if suffix in TIFF:
        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            width, height = page.imagewidth, page.imagelength
            orientation = page.tags.valueof("Orientation", 1)
    else:
        with Image.open(path) as image:
            width, height = image.size
            orientation = image.getexif().get(274, 1)
    return (height, width) if orientation in (5, 6, 7, 8) else (width, height)


def _load(path):
    """Return samples and white level. Uncompressed film strips stay memory mapped."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".raw":
        capture = _sensor_capture(path)
        if capture is not None:
            return capture[0], 65535
        w, h, offset, depth = _raw_layout(path)
        samples = np.memmap(path, mode="r", dtype="<u2" if depth == 2 else "u1",
                            offset=offset, shape=(3, h, w))
        return samples.transpose(1, 2, 0), 65535 if depth == 2 else 255
    if suffix in PNM:
        layout = _pnm_layout(path)
        if layout:
            w, h, offset, peak, channels = layout
            samples = np.memmap(path, mode="r", dtype=">u2" if peak > 255 else "u1",
                                offset=offset, shape=(h, w, channels))
            return samples, peak
    if suffix in TIFF:
        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            if page.photometric in (0, 1, 2) and page.dtype.kind in "ufb":
                orientation = page.tags.valueof("Orientation", 1)
                try:
                    if page.is_memmappable:
                        samples = tifffile.memmap(path, page=0, mode="r")
                    else:
                        samples = page.asarray(out="memmap" if page.nbytes > 64_000_000 else None)
                except (ValueError, RuntimeError) as exc:
                    raise ValueError(f"Nie można odczytać kompresji TIFF. {exc}") from exc
                if page.planarconfig == 2 and samples.ndim == 3:
                    samples = samples.transpose(1, 2, 0)
                if samples.ndim not in (2, 3):
                    raise ValueError("Ten układ kanałów TIFF wymaga konwersji do RGB.")
                peak = 2 ** page.bitspersample - 1 if page.dtype.kind == "u" else 1
                if page.photometric == 0:
                    samples = peak - samples
                return _oriented(_tag_rgb(samples, page.tags.valueof("InterColorProfile", None)), orientation), peak
            if page.bitspersample > 8:
                raise ValueError("Zapisz ten wielokanałowy TIFF jako 16-bitowy RGB lub w skali szarości.")
    if suffix == ".png":
        with path.open("rb") as file:
            header = file.read(29)
        if header[24:25] == b"\x10" and header[25:26] in (b"\x02", b"\x04", b"\x06"):
            try:
                import imagecodecs
            except ImportError as exc:
                raise ValueError("Odczyt 16-bitowego kolorowego PNG wymaga biblioteki imagecodecs.") from exc
            with Image.open(path) as image:
                orientation = image.getexif().get(274, 1)
                profile = image.info.get("icc_profile")
            samples = _tag_rgb(imagecodecs.png_decode(path.read_bytes()), profile)
            return _oriented(samples, orientation), 65535
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode.startswith("I;16"):
            return np.asarray(image), 65535
        profile = image.info.get("icc_profile")
        if profile and image.mode in ("RGB", "CMYK", "LAB"):
            from io import BytesIO
            try:
                image = ImageCms.profileToProfile(image, BytesIO(profile), ImageCms.createProfile("sRGB"), outputMode="RGB")
            except (ImageCms.PyCMSError, OSError):
                pass
        return np.asarray(image.convert("RGB")), 255


def _rgb(samples, peak):
    profile = (samples.dtype.metadata or {}).get("icc")
    if samples.dtype.metadata and samples.dtype.metadata.get("pakon_marker"):
        samples = samples & 0xfffe
    if samples.ndim == 2:
        samples = samples[:, :, None]
    if samples.shape[2] < 3:
        samples = np.broadcast_to(samples[:, :, :1], (*samples.shape[:2], 3))
    rgb = np.clip(samples[:, :, :3].astype(np.float32) / peak, 0, 1)
    if profile:
        try:
            import imagecodecs
        except ImportError as exc:
            raise ValueError("Konwersja profilu ICC obrazu wymaga biblioteki imagecodecs.") from exc
        rgb = imagecodecs.cms_transform(rgb, profile, SRGB, colorspace="rgb", outcolorspace="rgb")
        np.clip(rgb, 0, 1, out=rgb)
    return rgb


def _region(samples, crop):
    h, w = samples.shape[:2]
    if crop is None:
        return samples
    x, y, width, height = map(int, crop)
    if min(x, y) < 0 or min(width, height) < 1 or x + width > w or y + height > h:
        raise ValueError("Granice kadru muszą mieścić się wewnątrz obrazu.")
    return samples[y:y + height, x:x + width]


def detect_frames(path, frame_format="auto"):
    """Locate clear inter-frame gaps. A specified format can split a gapless strip."""
    width, height = inspect_image(path)
    whole = [[0, 0, width, height]]
    if frame_format == "single":
        return whole
    if frame_format not in (*FORMATS, "auto"):
        raise ValueError("Nieznany format klatki.")
    vertical = height > width
    length, cross = (height, width) if vertical else (width, height)
    if frame_format == "auto" and length < 1.9 * cross:
        return whole
    samples, peak = _load(path)
    if vertical:
        samples = samples.swapaxes(0, 1)
    along = max(1, math.ceil(length / 12000))
    across = max(1, cross // 96)
    band = _rgb(samples[cross // 5:max(cross // 5 + 1, 4 * cross // 5):across, ::along], peak)
    luminance = band @ LUMA
    low, high = np.percentile(luminance, [12, 88], axis=0)
    brightness = np.mean(luminance, axis=0)
    p1, p99 = np.percentile(brightness, [1, 99])
    tolerance = max(0.014, (p99 - p1) * 0.07)
    texture = high - low
    clear = (texture <= max(.03, np.percentile(texture, 75) * .20)) & (
        (brightness <= p1 + tolerance) | (brightness >= p99 - tolerance))
    changes = np.diff(np.r_[False, clear, False].astype(np.int8))
    gaps = []
    for a, b in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)):
        left, right = int(a) * along, min(length, int(b) * along)
        if right - left <= cross * .20 and right - left >= max(1, cross * .002):
            gaps.append((left, right))
    left = 0
    intervals = []
    for start, end in gaps:
        if start <= cross * .04 and not intervals:
            left = end
        elif start - left > .43 * cross:
            intervals.append((left, start))
            left = end
    if length - left > .43 * cross:
        intervals.append((left, length))
    if not intervals:
        intervals = [(0, length)]
    frames = []
    for a, b in intervals:
        parts = 1
        if frame_format in FORMATS:
            parts = max(1, round((b - a) / (cross * FORMATS[frame_format])))
        for i in range(parts):
            first = a + round(i * (b - a) / parts)
            last = a + round((i + 1) * (b - a) / parts)
            frames.append([0, first, width, last - first] if vertical else [first, 0, last - first, height])
    return frames or whole


def _number(settings, name, minimum=-100, maximum=100):
    value = float(settings.get(name, 0))
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"Parametr {name} musi należeć do przedziału {minimum}–{maximum}.")
    return value


def _repair_dust(rgb, infrared, strength):
    # Registered transmission IR: dust attenuates the IR beam locally. Only
    # at flagged pixels, diffuse from intact neighbours, working inward.
    gray = infrared @ LUMA
    ir8 = Image.fromarray(np.rint(gray * 255).astype("uint8"))
    baseline = np.asarray(ir8.filter(ImageFilter.GaussianBlur(4)), dtype=np.float32) / 255
    bad = (baseline - gray) > np.maximum(.025, baseline * (.44 - .0034 * strength))
    if not np.any(bad):
        return rgb
    output = rgb.copy()
    height, width = gray.shape
    for _ in range(12):
        rows, cols = np.nonzero(bad)
        if not len(rows):
            break
        values = np.zeros((len(rows), 3), dtype=np.float32)
        weights = np.zeros(len(rows), dtype=np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
            y = np.clip(rows + dy, 0, height - 1)
            x = np.clip(cols + dx, 0, width - 1)
            weight = (~bad[y, x]) * (0.7071 if dy and dx else 1)
            values += output[y, x] * weight[:, None]
            weights += weight
        valid = weights > 0
        if not valid.any():
            break
        output[rows[valid], cols[valid]] = values[valid] / weights[valid, None]
        bad[rows[valid], cols[valid]] = False
    return output


def _anchors(scene, process):
    if process == "bw":
        scene = (scene @ LUMA)[:, :, None]
    low, base = np.percentile(scene, [.5, 99.5], axis=(0, 1)).astype(np.float32)
    base = np.maximum(base, 1 / 65535)
    span = np.maximum(np.log(base / np.maximum(low, 1 / 65535)), .18)
    return base, span


def _grade_options(settings):
    process = settings.get("process", "positive")
    if process not in ("c41", "ecn2", "bw", "positive"):
        raise ValueError("Nieznany proces wywołania.")
    exposure = 2 ** _number(settings, "exposure", -3, 3)
    warmth = _number(settings, "warmth") / 160
    tint = _number(settings, "tint") / 180
    balance = np.exp2([warmth + tint / 2, -tint, -warmth + tint / 2]).astype(np.float32)
    zones = settings.get("zones", {})
    zone_colors = {}
    for zone in ("shadows", "midtones", "highlights"):
        changes = [_number(zones.get(zone, {}), ch) for ch in ("red", "green", "blue")]
        if any(changes):
            zone_colors[zone] = np.asarray(changes, dtype=np.float32) / 220
    return dict(
        process=process, exposure=exposure, balance=balance,
        contrast=2 ** (_number(settings, "contrast") / 100),
        saturation=1 + _number(settings, "saturation") / 100,
        shadows=_number(settings, "shadows") / 100,
        highlights=_number(settings, "highlights") / 100, zones=zone_colors,
    )


def _grade(rgb, anchors, options):
    process = options["process"]
    if process != "positive":
        base, span = anchors
        if process == "bw":
            rgb = (rgb @ LUMA)[:, :, None]
        # A transparency with higher optical density maps to a brighter print.
        # The upper quantile estimates the transparent base per colour channel.
        optical_density = np.log(base / np.maximum(rgb, 1 / 65535))
        rgb = np.clip(optical_density / span, 0, 1) ** (.88 if process == "ecn2" else .76)
    # Neutral positive settings preserve the original sample values exactly.
    if options["exposure"] != 1 or np.any(options["balance"] != 1):
        linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
        linear = np.maximum(0, linear * options["exposure"] * options["balance"])
        rgb = np.where(linear <= .0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - .055)
    if rgb.shape[2] == 1:
        rgb = np.broadcast_to(rgb, (*rgb.shape[:2], 3))
    if options["contrast"] != 1:
        rgb = (rgb - .46) * options["contrast"] + .46
    if options["saturation"] != 1 or options["shadows"] or options["highlights"] or options["zones"]:
        luma = np.clip(rgb @ LUMA, 0, 1)[:, :, None]
        if options["saturation"] != 1:
            rgb = luma + (rgb - luma) * options["saturation"]
        weights = {"shadows": (1 - luma) ** 2, "midtones": 4 * luma * (1 - luma), "highlights": luma ** 2}
        if options["shadows"] or options["highlights"]:
            rgb = rgb + .35 * (options["shadows"] * weights["shadows"] + options["highlights"] * weights["highlights"])
        for zone, color in options["zones"].items():
            rgb = rgb + weights[zone] * color
    return np.clip(rgb, 0, 1)


def _companion(path, shape, crop):
    source, peak = _load(path)
    if source.shape[:2] != shape:
        raise ValueError("Plik korekcji musi mieć takie same wymiary i orientację jak oryginalny skan.")
    return _region(source, crop), peak


def _render(path, crop, settings, bits, preview_size=None):
    options = _grade_options(settings)
    rotation = settings.get("rotation", 0)
    if rotation not in (0, 90, 180, 270):
        raise ValueError("Dostępny obrót to 0, 90, 180 lub 270 stopni.")
    entire, peak = _load(path)
    source = _region(entire, crop)
    h, w = source.shape[:2]
    sample_step = max(1, math.ceil(math.sqrt(h * w / 100_000)))
    flat = None
    if settings.get("flat_path"):
        flat, flat_peak = _companion(settings["flat_path"], entire.shape[:2], crop)
        flat_level = np.median(_rgb(flat[::sample_step, ::sample_step], flat_peak), axis=(0, 1))
        if min(flat_level) < .008:
            raise ValueError("Klatka referencyjna jest zbyt ciemna do korekcji oświetlenia.")
    def corrected(region):
        rgb = _rgb(source[region], peak)
        if flat is not None:
            rgb *= flat_level / np.maximum(_rgb(flat[region], flat_peak), .005)
            np.clip(rgb, 0, 1, out=rgb)
        return rgb

    anchors = None
    if options["process"] != "positive":
        anchors = _anchors(corrected(np.s_[::sample_step, ::sample_step]), options["process"])
    ir = None
    dust = _number(settings, "dust", 0, 100)
    if dust and settings.get("ir_path"):
        ir, ir_peak = _companion(settings["ir_path"], entire.shape[:2], crop)
    elif dust and Path(path).suffix.lower() == ".raw":
        capture = _sensor_capture(Path(path))
        if capture is not None and capture[1] is not None:
            ir, ir_peak = _region(capture[1], crop), 65535
    # Only unusually large, uncut strips are subsampled for a screen preview.
    # Exposure anchors always refer to the original crop regardless of zoom.
    step = 1
    if preview_size and h * w > 16_000_000 and ir is None:
        step = max(1, max(h, w) // (preview_size * 3))
    rows, cols = math.ceil(h / step), math.ceil(w / step)
    ceiling = 65535 if bits == 16 else 255
    dtype = np.uint16 if bits == 16 else np.uint8
    dest = np.empty((rows, cols, 3), dtype=dtype)
    tile_height = max(1, 480_000 // cols)
    # Neighbourhood operations see an overlap to keep tile joins invisible.
    halo = 32 if ir is not None else 0
    for y in range(0, rows, tile_height):
        end = min(rows, y + tile_height)
        start_read, end_read = max(0, y - halo), min(rows, end + halo)
        region = np.s_[start_read * step:end_read * step:step, ::step]
        block = corrected(region)
        if ir is not None:
            block = _repair_dust(block, _rgb(ir[region], ir_peak), dust)
        block = block[y - start_read:end - start_read]
        dest[y:end] = np.rint(_grade(block, anchors, options) * ceiling).astype(dtype)
    if rotation:
        dest = np.rot90(dest, k=-(rotation // 90))
    if settings.get("flip", False):
        dest = dest[:, ::-1]
    return dest


def render_preview(path, crop=None, settings=None, max_size=1200):
    """8-bit RGB proof of the export, fitted into a square without upscaling."""
    if int(max_size) <= 0:
        raise ValueError("Rozmiar podglądu musi być dodatni.")
    pixels = _render(path, crop, settings or {}, 8, int(max_size))
    image = Image.fromarray(pixels)
    image.thumbnail((int(max_size), int(max_size)), Image.Resampling.LANCZOS)
    return image


def export_frame(path, destination, crop=None, settings=None, *, quality=95):
    """Render to an adjacent temporary file before atomically publishing it."""
    destination = Path(destination)
    suffix = destination.suffix.lower()
    if suffix not in TIFF | {".jpeg", ".jpg"}:
        raise ValueError("Obsługiwane formaty eksportu to TIFF i JPEG.")
    if destination.resolve() == Path(path).resolve():
        raise ValueError("Wybierz inną nazwę eksportu, aby zachować oryginalny skan.")
    target_tiff = suffix in TIFF
    pixels = _render(path, crop, settings or {}, 16 if target_tiff else 8)
    descriptor, name = tempfile.mkstemp(dir=destination.parent, suffix=suffix)
    os.close(descriptor)
    try:
        if target_tiff:
            tifffile.imwrite(name, pixels, photometric="rgb", metadata=None, iccprofile=SRGB,
                             compression="deflate", rowsperstrip=128)
        else:
            Image.fromarray(pixels).save(name, format="JPEG", quality=max(1, min(100, int(quality))),
                                         subsampling=0, icc_profile=SRGB)
        os.replace(name, destination)
    finally:
        Path(name).unlink(missing_ok=True)
