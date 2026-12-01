"""Rolls, projects and acquisition for the local darkroom."""

import copy
import io
import json
import math
import os
import re
import tempfile
import threading
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import imaging
import scanner_backend
import scanner_monitor
import scan_history
from scan_route import effective_driver, driver_problem
from film_project import DEFAULT_RECIPE, FilmProject, path_for_reading, recipe, title, write_json
from ice_support import validate_ice
from language import tr
from frame_numbering import clean_edge_name, clean_edge_number, is_dx_error
from physical_roll import assess_frames, register_segment, reindex_merge, set_first_frame, restore_indices


IMAGE_TYPES = {".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp", ".pgm", ".ppm", ".pnm", ".raw"}
PROCESSES = {"positive", "c41", "ecn2", "bw"}
LOOK_KEYS = ("exposure", "contrast", "warmth", "tint", "saturation", "shadows", "highlights", "zones")
BASE_SETTINGS = {
    "process": "positive", "exposure": 0, "contrast": 0, "warmth": 0, "tint": 0,
    "saturation": 0, "shadows": 0, "highlights": 0, "rotation": 0, "flip": False,
    "dust": 0, "ir_path": None, "flat_path": None,
    "zones": {z: {c: 0 for c in ("red", "green", "blue")} for z in ("shadows", "midtones", "highlights")},
}


def image_path(path):
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() not in IMAGE_TYPES or not path.is_file():
        raise ValueError(f"Brak pliku obrazu lub nieobsługiwany format: {path}")
    return path


def number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"Wartość musi mieścić się w zakresie {low}–{high}.")
    return value


def settings_for(changes, base=None):
    result = copy.deepcopy(base or BASE_SETTINGS)
    if not isinstance(changes, dict):
        raise ValueError("Nieprawidłowy zapis ustawień.")
    for key, value in changes.items():
        if key not in BASE_SETTINGS:
            raise ValueError(f"Nieznana korekta: {key}")
        if key == "process":
            if value not in PROCESSES:
                raise ValueError("Nieznany proces filmu.")
        elif key == "zones":
            for zone, channels in value.items():
                if zone not in BASE_SETTINGS[key]:
                    raise ValueError("Nieznana strefa tonalna.")
                for channel, amount in channels.items():
                    if channel not in BASE_SETTINGS[key][zone]:
                        raise ValueError("Nieznany kanał koloru.")
                    result[key][zone][channel] = number(amount, -100, 100)
            continue
        elif key == "rotation":
            if value not in (0, 90, 180, 270):
                raise ValueError("Nieprawidłowy kąt obrotu.")
        elif key == "flip":
            if not isinstance(value, bool):
                raise ValueError("Nieprawidłowe odbicie.")
        elif key in ("ir_path", "flat_path"):
            value = str(image_path(value)) if value else None
        else:
            low, high = (-3, 3) if key == "exposure" else (0, 100) if key == "dust" else (-100, 100)
            number(value, low, high)
        result[key] = value
    return result


def crop_for(rect, width, height):
    if rect is None:
        return [0, 0, width, height]
    if len(rect) != 4 or any(type(n) is not int for n in rect):
        raise ValueError("Obszar kadru wymaga czterech liczb całkowitych.")
    x, y, w, h = rect
    if x < 0 or y < 0 or w < 1 or h < 1 or x + w > width or y + h > height:
        raise ValueError("Obszar kadru musi mieścić się na obrazie źródłowym.")
    return list(rect)


def unique_folder(parent):
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    for i in range(1, 100000):
        folder = parent / f"Rolka-{i:04d}"
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            pass
    raise ValueError("Brak wolnego numeru rolki w tym folderze.")


def new_frame(path, dims, crop, process, name=None):
    return {
        "id": uuid.uuid4().hex, "source": str(path), "sourceName": path.name,
        "name": name or path.stem, "width": dims[0], "height": dims[1],
        "crop": crop_for(crop, *dims), "settings": settings_for({"process": process}), "revision": 0, "review": "neutral",
    }


def gather(paths, mode, frame_format, process):
    if mode not in ("frames", "strip") or frame_format not in ("auto", "full", "half", "xpan"):
        raise ValueError("Nieznany tryb importu lub format klatki.")
    if not isinstance(paths, list) or not paths or len(paths) > 4096:
        raise ValueError("Wybierz pliki do importu.")
    frames = []
    for item in paths:
        path = image_path(item)
        dims = imaging.inspect_image(path)
        boxes = imaging.detect_frames(path, frame_format) if mode == "strip" else [None]
        for i, box in enumerate(boxes, 1):
            name = f"{path.stem} · {i:02d}" if len(boxes) > 1 else path.stem
            frames.append(new_frame(path, dims, box, process, name))
    if not frames:
        raise ValueError("Nie wykryto klatek na pasku. Możesz otworzyć go jako pojedynczy obraz.")
    return frames


def safe_stem(value):
    value = re.sub(r'[^\w. -]+', "_", value, flags=re.UNICODE).strip(" .")[:72]
    return value or "Klatka"


def normalized_project(path):
    if not path or not str(path).strip():
        raise ValueError("Wybierz plik projektu.")
    path = Path(path).expanduser().resolve()
    return path if path.suffix.lower() == ".pakon" else path.with_name(path.name + ".pakon")


def clean_frame_labels(frames, offset=0):
    for index, frame in enumerate(frames, offset + 1):
        if is_dx_error(frame["name"]):
            frame["name"] = f"Klatka {index:02d}"
        dx = frame.get("dx")
        if isinstance(dx, dict):
            if "edge_name" in dx:
                dx["edge_name"] = clean_edge_name(dx["edge_name"])
            if "edge_number" in dx:
                dx["edge_number"] = clean_edge_number(dx["edge_number"])


def read_archived_dx(frames):
    """Recover edge readings when importing original OEM files from a previous scan."""
    by_folder = {}
    for frame in frames:
        folder = Path(frame["source"]).parent
        if folder not in by_folder:
            path = folder / "roll.json"
            by_folder[folder] = {}
            try:
                if path.is_file() and path.stat().st_size <= 4_000_000:
                    doc = json.loads(path.read_text(encoding="utf-8-sig"))
                    if isinstance(doc, dict) and isinstance(doc.get("frames"), list):
                        by_folder[folder] = {r["file"]: r for r in doc["frames"] if isinstance(r, dict)
                                             and isinstance(r.get("file"), str)}
            except (OSError, ValueError):
                pass
        record = by_folder[folder].get(frame["sourceName"])
        if record:
            frame["dx"] = {k: record[k] for k in ("edge_name", "edge_number", "product", "specifier") if k in record}


class Workstation:
    def __init__(self, storage):
        self.storage = Path(storage)
        if os.environ.get("PAKON_BRIDGE_PORT"):
            import scanner_link
            self.backend = scanner_link
        else:
            self.backend = scanner_backend
        self.lock = threading.RLock()
        self.render_lock = threading.Lock()
        self._export_lock = threading.Lock()
        self._export_progress_lock = threading.Lock()
        self._export_progress = None
        self.album = FilmProject()
        self.project_revision = 0
        self._scan_summary_revision = -1
        self._scan_summary = None
        self.scanning_roll = None
        self.project = None
        self.dirty = False
        self.log = []
        self.scanner = {"connected": False, "available": False, "devices": [], "message": "Gotowy do sprawdzenia połączenia."}
        self.oem_driver = scanner_monitor.desktop_provider(self.backend)
        self.oem = {"supported": self.oem_driver is not None, "checkedAt": None, "phase": "unknown",
                    "open": False, "available": False, "ready": False, "canImport": False}
        self.scanning = False
        self.scan_error = None
        self.scan_phase = "idle"
        self.scan_notice = ""
        self.stop_scan = threading.Event()
        self.hot_session = None
        self._idle_release = None
        self.keep_warm = False
        try:
            prefs = json.loads((self.storage / "scanner-settings.json").read_text(encoding="utf-8"))
            self.keep_warm = isinstance(prefs, dict) and prefs.get("keepWarm") is True
        except (OSError, ValueError):
            pass
        self.worker = None
        self.cache = OrderedDict()
        self.recent = []
        try:
            entries = json.loads((self.storage / "ostatnie-projekty.json").read_text(encoding="utf-8"))
            if isinstance(entries, list):
                self.recent = [entry for entry in entries if isinstance(entry, dict)
                               and isinstance(entry.get("path"), str) and isinstance(entry.get("name"), str)][:12]
        except (OSError, ValueError):
            pass
        self.log_event("Pracownia gotowa.")

    @property
    def dirty(self):
        return self._dirty

    @dirty.setter
    def dirty(self, value):
        # A project may change repeatedly between saves while the flag stays true.
        self._dirty = value
        self.project_revision += 1

    @property
    def name(self):
        return self.album.roll()["name"]

    @property
    def frames(self):
        return self.album.roll()["frames"]

    def remember(self):
        path = str(self.project)
        self.recent = [{"name": self.album.name, "path": path}] + [
            entry for entry in self.recent if os.path.normcase(entry["path"]) != os.path.normcase(path)][:11]
        try:
            self.storage.mkdir(parents=True, exist_ok=True)
            write_json(self.storage / "ostatnie-projekty.json", self.recent)
        except OSError as exc:
            self.log_event(f"Nie udało się zapisać listy ostatnich projektów: {exc}")

    def manage_roll(self, action, data):
        with self.lock:
            if action == "add":
                if "names" in data:
                    names = data["names"]
                    if not isinstance(names, list) or not 1 <= len(names) <= 500:
                        raise ValueError("Wpisz od 1 do 500 nazw klisz.")
                    names = [title(name) for name in names]
                    settings = recipe(data.get("scanSettings", {}))
                    first = self.album.rolls[0]
                    if (len(self.album.rolls) == 1 and first.get("defaultName") and not first["frames"]
                            and first["status"] == "queued" and first["scanSettings"] == DEFAULT_RECIPE):
                        first["name"], first["scanSettings"] = names[0], settings.copy()
                        first["defaultName"] = False
                    else:
                        first = self.album.add(names[0], settings)
                    for name in names[1:]:
                        self.album.add(name, settings)
                    self.album.active_id = first["id"]
                else:
                    self.album.add(data.get("name"), data.get("scanSettings"))
            elif action == "order":
                self.album.order(data["ids"])
            else:
                roll = self.album.roll(data["id"])
                if action == "select":
                    self.album.active_id = roll["id"]
                    return
                self.editable(roll)
                if action == "rename":
                    roll["name"] = title(data["name"])
                    roll["defaultName"] = False
                elif action == "settings":
                    roll["scanSettings"] = recipe(data["scanSettings"], roll["scanSettings"])
                elif action == "remove":
                    self.album.remove(roll["id"])
                else:
                    raise ValueError("Nieznana operacja na kliszy.")
            self.dirty = True

    def rename_project(self, name):
        with self.lock:
            self.album.name = title(name)
            self.album.auto_name = False
            self.dirty = True

    def localize_defaults(self):
        with self.lock:
            if self.project is None:
                if self.album.auto_name:
                    self.album.name = tr("Nowy projekt")
                for roll in self.album.rolls:
                    if roll.get("defaultName"):
                        roll["name"] = tr("Nowa rolka")

    def set_first_exposure(self, data):
        with self.lock:
            roll = self.album.roll(data["rollId"])
            self.editable(roll)
            set_first_frame(roll, data["frameId"])
            self.dirty = True

    def merge_rolls(self, data):
        with self.lock:
            target, source = self.album.roll(data["targetId"]), self.album.roll(data["sourceId"])
            if target is source:
                raise ValueError("Wybierz dwie różne rolki.")
            self.editable(target)
            self.editable(source)
            target["frames"] = reindex_merge(target["frames"], source["frames"])
            if target["frames"]:
                target["status"], target["lastError"] = "ready", None
            self.album.active_id = target["id"]
            self.album.remove(source["id"])
            self.dirty = True
            self.log_event(f'Dołączono „{source["name"]}” do rolki „{target["name"]}”.')

    def editable(self, roll=None):
        roll = self.album.roll() if roll is None else roll
        if self.scanning_roll == roll["id"]:
            raise ValueError("Ta klisza jest teraz skanowana. Możesz pracować nad inną kliszą w projekcie.")

    def _stock_key(self, frame):
        dx = frame.get("dx") or {}
        product, specifier = dx.get("product"), dx.get("specifier")
        if type(product) is not int or product <= 0:
            return None
        return f'{product}:{specifier}:{frame.get("captureMode", "lab")}:{frame["settings"]["process"]}'

    def _looks(self):
        path = self.storage / "profile-dx.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def bind_stock(self, data):
        with self.lock:
            self.editable()
            frame = self.frame(data["id"])
            key = self._stock_key(frame)
            if not key:
                raise ValueError("Ta klatka nie ma prawidłowego identyfikatora filmu DX.")
            name = data["name"]
            if not isinstance(name, str) or not name.strip() or len(name) > 100:
                raise ValueError("Podaj nazwę filmu (1–100 znaków).")
            looks = self._looks()
            settings = {k: frame["settings"][k] for k in LOOK_KEYS}
            looks[key] = {"name": name.strip(), "settings": settings}
            self.storage.mkdir(parents=True, exist_ok=True)
            target = self.storage / "profile-dx.json"
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.storage, delete=False) as handle:
                tmp = Path(handle.name)
            try:
                tmp.write_text(json.dumps(looks, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            frame["stockName"] = name.strip()
            self.dirty = True
            self.log_event(f"Zapisano profil DX: {name.strip()}.")

    def log_event(self, message):
        with self.lock:
            self.log.append({"time": datetime.now().strftime("%H:%M:%S"), "message": str(message)})
            self.log = self.log[-250:]

    def state(self):
        with self.lock:
            return copy.deepcopy({
                "name": self.name, "frames": self.frames, "projectPath": str(self.project) if self.project else None,
                "dirty": self.dirty, "log": self.log, "scanner": self.scanner,
                "oem": self.oem, "projectRevision": self.project_revision,
                "scanning": self.scanning, "scanError": self.scan_error, "warmSession": self.hot_session is not None,
                "keepWarm": self.keep_warm, "exportProgress": self.export_progress(),
                "scanPhase": self.scan_phase, "scanNotice": self.scan_notice,
                "projectName": self.album.name, "activeRollId": self.album.active_id, "rolls": self.album.summaries(),
                "scanningRollId": self.scanning_roll, "recentProjects": self.recent,
                "lastScan": self._last_scan(),
                "totalFrames": sum(len(r["frames"]) for r in self.album.rolls),
            })

    def _last_scan(self):
        if self._scan_summary_revision != self.project_revision:
            self._scan_summary = scan_history.last_scan(self.album.rolls)
            self._scan_summary_revision = self.project_revision
        return self._scan_summary

    def undo_last_scan(self, scan_id):
        with self.lock:
            self.ready()
            last = self._last_scan()
            if not isinstance(scan_id, str) or not last or scan_id != last["id"]:
                raise ValueError("Ostatni skan zmienił się lub nie jest dostępny. Odśwież projekt.")
            roll = self.album.roll(last["rollId"])
            replacement, removed_ids = scan_history.without_scan(roll, scan_id)
            if self.project:
                # Persist the proposed document before changing the live project. Failed writes leave both intact.
                planned = [replacement if r is roll else r for r in self.album.rolls]
                document = self.album.document(self.project.parent, planned, active_id=self.album.active_id)
                write_json(self.project, document)
            roll.update(replacement)
            self.dirty = self.project is None
            self.log_event(f"Cofnięto ostatni skan. Usunięto z projektu klatki: {len(removed_ids)}.")
            return {"removedIds": removed_ids}

    def project_frames(self):
        with self.lock:
            return {"projectRevision": self.project_revision, "rolls": [
                {"id": roll["id"], "name": roll["name"], "frames": [
                    {key: frame[key] for key in ("id", "name", "revision", "review")}
                    for frame in roll["frames"]]} for roll in self.album.rolls]}

    def review_frames(self, data):
        ids, review = data.get("ids"), data.get("review")
        if review not in ("neutral", "pick", "reject"):
            raise ValueError("Nieznany znacznik klatki.")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids) or len(ids) != len(set(ids)):
            raise ValueError("Wybierz klatki do oznaczenia.")
        with self.lock:
            rolls = [self.album.roll(data["rollId"])] if data.get("rollId") else self.album.rolls
            wanted, found = set(ids), []
            for roll in rolls:
                selection = [f for f in roll["frames"] if f["id"] in wanted]
                if selection:
                    self.editable(roll)
                    found.extend(selection)
            if len(found) != len(wanted):
                raise ValueError("Część wybranych klatek nie należy do tej rolki lub projektu.")
            if any(f["review"] != review for f in found):
                for frame in found:
                    frame["review"] = review
                self.dirty = True

    def frame(self, frame_id, entire_project=False):
        frames = (f for r in self.album.rolls for f in r["frames"]) if entire_project else self.frames
        for frame in frames:
            if frame["id"] == frame_id:
                return frame
        raise ValueError("Nie znaleziono klatki na tej rolce.")

    def refresh(self):
        result = self.backend.status()
        oem = scanner_monitor.snapshot(self.oem_driver, result)
        with self.lock:
            self.scanner = result
            self.oem = oem
        return result

    def open_oem(self):
        if not self.oem_driver:
            raise ValueError("Panel Pakona wymaga stanowiska Windows z TLXClientDemo.")
        self.oem_driver.open_controls()
        self.refresh()

    def ready(self):
        if self.scanning:
            raise ValueError("Trwa skanowanie. Poczekaj na zakończenie rolki.")

    def set_keep_warm(self, enabled):
        with self.lock:
            self.ready()
            if type(enabled) is not bool:
                raise ValueError("Nieprawidłowe ustawienie lampy.")
            if enabled and not self.scanner.get("keepWarmSupported"):
                raise ValueError("Podtrzymanie lampy wymaga skanera F-235 ze sterownikiem TLX.")
            if not enabled and self.hot_session:
                self._release_session()
            self.storage.mkdir(parents=True, exist_ok=True)
            write_json(self.storage / "scanner-settings.json", {"keepWarm": enabled})
            self.keep_warm = enabled

    def _release_session(self):
        if self._idle_release:
            self._idle_release.cancel()
            self._idle_release = None
        if self.hot_session:
            self.hot_session.close()
            self.hot_session = None

    def _release_after_pause(self):
        # A later scan can reuse the same session. Only its own timer may close it.
        def expire():
            with self.lock:
                if self._idle_release is timer and not self.scanning:
                    self._release_session()

        timer = threading.Timer(180, expire)
        timer.daemon = True
        self._idle_release = timer
        timer.start()

    def import_images(self, data):
        with self.lock:
            roll = self.album.roll(data.get("rollId"))
            self.editable(roll)
        frames = gather(data["paths"], data.get("mode", "frames"), data.get("format", "auto"), data.get("film", "positive"))
        read_archived_dx(frames)
        assess_frames(frames)
        with self.lock:
            if self.album.roll(roll["id"]) is not roll:
                raise ValueError("Projekt zmienił się w czasie importu.")
            self.editable(roll)
            clean_frame_labels(frames, len(roll["frames"]))
            register_segment(roll["frames"], frames)
            if not roll["frames"] and roll.get("defaultName"):
                first_name = Path(frames[0]["source"]).stem
                roll["name"] = tr("Rolka 01") if is_dx_error(first_name) else first_name
                roll["defaultName"] = False
            roll["frames"].extend(frames)
            roll["status"], roll["lastError"] = "ready", None
            self.dirty = True
            self.log_event(f"Zaimportowano klatki: {len(frames)}.")

    def edit(self, data):
        with self.lock:
            self.editable()
            frame = self.frame(data["id"])
            settings = settings_for(data.get("settings", {}), frame["settings"])
            crop = crop_for(data.get("crop", frame["crop"]), frame["width"], frame["height"])
            for key in ("ir_path", "flat_path"):
                path = settings[key]
                if path and path != frame["settings"][key] and tuple(imaging.inspect_image(path)) != (frame["width"], frame["height"]):
                    raise ValueError("Plik referencyjny musi mieć te same wymiary co obraz źródłowy.")
            frame.update(settings=settings, crop=crop, revision=frame["revision"] + 1)
            self.dirty = True

    def select_frames(self, ids):
        if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
            raise ValueError("Wybierz klatki z bieżącej rolki.")
        return [self.frame(frame_id) for frame_id in ids]

    def change_order(self, ids):
        with self.lock:
            self.editable()
            frames = self.select_frames(ids)
            if len(frames) != len(self.frames):
                raise ValueError("Lista musi zawierać wszystkie klatki.")
            self.frames[:] = frames
            self.dirty = True

    def remove(self, ids):
        with self.lock:
            self.editable()
            self.select_frames(ids)
            self.frames[:] = [f for f in self.frames if f["id"] not in ids]
            if not self.frames:
                self.album.roll()["status"] = "queued"
            self.dirty = True
            self.log_event(f"Usunięto z rolki: {len(ids)}.")

    def reset(self):
        with self.lock:
            self.ready()
            self.album, self.project, self.dirty = FilmProject(), None, False
            self.scan_error = None
            self.log_event("Otwarto nowy projekt.")

    def rename(self, name):
        with self.lock:
            self.manage_roll("rename", {"id": self.album.active_id, "name": name})

    def save(self, path):
        with self.lock:
            return self._save(path)

    def _save(self, path):
        target = normalized_project(path)
        write_json(target, self.album.document(target.parent))
        self.project, self.dirty = target, False
        self.remember()
        self.log_event(f"Zapisano projekt: {target.name}.")
        return str(target)

    def open(self, path):
        target = Path(path).resolve()
        if target.suffix.lower() != ".pakon" or target.stat().st_size > 32_000_000:
            raise ValueError("Wybierz projekt Pracowni Pakon (.pakon).")
        doc = json.loads(target.read_text(encoding="utf-8-sig"))
        dims = {}
        def read_frame(record):
            source = image_path(path_for_reading(record["source"], target.parent))
            if source not in dims:
                dims[source] = imaging.inspect_image(source)
            settings = dict(record["settings"])
            for key in ("ir_path", "flat_path"):
                if settings.get(key):
                    settings[key] = str(path_for_reading(settings[key], target.parent))
            frame = new_frame(source, dims[source], record["crop"], "positive", str(record["name"])[:160])
            frame["settings"] = settings_for(settings)
            for key in ("captureIndex", "readable", "filmStart"):
                if key in record:
                    frame[key] = record[key]
            if doc.get("scanHistoryVersion") == 1 and "scanId" in record and "scanOrder" in record:
                frame["scanId"], frame["scanOrder"] = record["scanId"], record["scanOrder"]
            review = record.get("review", "neutral")
            frame["review"] = review if review in ("neutral", "pick", "reject") else "neutral"
            frame["dx"] = record.get("dx", {})
            if record.get("stockName"):
                frame["stockName"] = str(record["stockName"])[:100]
            if record.get("captureMode") in ("lab", "raw16"):
                frame["captureMode"] = record["captureMode"]
            if isinstance(record.get("ice"), dict):
                frame["ice"] = record["ice"]
            return frame
        album = FilmProject.from_document(doc, read_frame)
        if "scanHistoryVersion" not in doc:
            scan_history.recover_legacy(album.rolls)
        for roll in album.rolls:
            clean_frame_labels(roll["frames"])
            restore_indices(roll["frames"])
        with self.lock:
            self.ready()
            self.album, self.project, self.dirty = album, target, False
            self.scan_error = None
            self.remember()
            self.log_event(f"Otwarto projekt: {target.name}.")

    def preview(self, frame_id, size):
        size = int(number(size, 32, 8192))
        with self.lock:
            frame = copy.deepcopy(self.frame(frame_id, entire_project=True))
        sources = [frame["source"], frame["settings"].get("ir_path"), frame["settings"].get("flat_path")]
        stamps = tuple(Path(p).stat().st_mtime_ns for p in sources if p)
        key = (frame_id, frame["revision"], size, stamps)
        with self.render_lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
            image = imaging.render_preview(frame["source"], frame["crop"], frame["settings"], max_size=size)
            with io.BytesIO() as stream:
                image.save(stream, format="PNG", compress_level=1)
                data = stream.getvalue()
            self.cache[key] = data
            while len(self.cache) > 64 or (len(self.cache) > 1 and sum(map(len, self.cache.values())) > 48_000_000):
                self.cache.popitem(last=False)
            return data

    def export_progress(self):
        with self._export_progress_lock:
            return self._export_progress.copy() if self._export_progress else None

    @contextmanager
    def _track_export(self, total):
        # One displayed count belongs to one export. Queue another request without
        # locking the project or blocking a reader of the current progress.
        with self._export_lock:
            job = {"id": uuid.uuid4().hex, "completed": 0, "total": total, "status": "running"}
            with self._export_progress_lock:
                self._export_progress = job

            def frame_rendered():
                with self._export_progress_lock:
                    job["completed"] += 1

            try:
                yield frame_rendered
            except BaseException:
                with self._export_progress_lock:
                    job["status"] = "error"
                raise
            else:
                with self._export_progress_lock:
                    job["status"] = "done"

    def export(self, data):
        from frame_numbering import export_stems, selected_ids
        numbering = data.get("numbering", "order")
        with self.lock:
            roll = self.album.roll(data.get("rollId"))
            wanted = selected_ids(data.get("ids"))
            by_id = {frame["id"]: frame for frame in roll["frames"]}
            if not wanted <= by_id.keys():
                raise ValueError("Wybrana klatka nie należy do tej kliszy.")
            stems = export_stems(roll["frames"], numbering)
            frames = [copy.deepcopy(by_id[frame_id]) for frame_id in data["ids"]]
        with self._track_export(len(frames)) as frame_rendered:
            paths = self._export(frames, None, data["directory"], data["format"], numbering, stems,
                                 frame_rendered=frame_rendered)
        self.log_event(f"Wyeksportowano klatki ({len(paths)}): {Path(paths[0]).parent}")
        return paths

    def export_project(self, data):
        from frame_numbering import export_stems, filename_key, selected_ids
        directory = Path(data["directory"]).expanduser().resolve()
        wanted = selected_ids(data["ids"]) if "ids" in data else None
        numbering = data.get("numbering", "order")
        rolls = []
        with self.lock:
            name = safe_stem(self.album.name)
            found = set()
            for index, roll in enumerate(self.album.rolls, 1):
                frames = [f for f in roll["frames"] if wanted is None or f["id"] in wanted]
                if frames:
                    rolls.append((index, roll["name"], copy.deepcopy(frames), export_stems(roll["frames"], numbering)))
                    found.update(frame["id"] for frame in frames)
            if wanted is not None and found != wanted:
                raise ValueError("Co najmniej jedna z wybranych klatek nie należy do projektu.")
        if not rolls:
            raise ValueError("Projekt nie zawiera klatek do eksportu.")
        relative = []
        total = sum(len(frames) for _, _, frames, _ in rolls)
        with self._track_export(total) as frame_rendered:
            if not data["directory"] or not directory.is_dir():
                raise ValueError("Wybierz istniejący folder docelowy.")
            with tempfile.TemporaryDirectory(dir=directory) as staging:
                stage = Path(staging) / "projekt"
                stage.mkdir()
                for index, roll_name, frames, stems in rolls:
                    folder = stage / f"{index:02d} - {safe_stem(roll_name)}"
                    folder.mkdir()
                    paths = self._export(frames, None, folder, data["format"], numbering, stems,
                                         frame_rendered=frame_rendered)
                    relative.extend(Path(p).relative_to(stage) for p in paths)
                existing = {filename_key(p.name) for p in directory.iterdir()}
                suffix = 1
                while True:
                    target = directory / (f"Eksport - {name}" if suffix == 1 else f"Eksport - {name} ({suffix})")
                    if filename_key(target.name) not in existing and not target.exists():
                        try:
                            stage.rename(target)
                            break
                        except OSError:
                            if not target.exists():
                                raise
                    suffix += 1
        self.log_event(f"Wyeksportowano projekt do {target} ({len(relative)} klatek).")
        return {"folder": str(target), "paths": [str(target / p) for p in relative]}

    def _export(self, frames, order, directory, fmt, numbering="order", stems=None, *, frame_rendered):
        from frame_numbering import export_stems, filename_key
        import shutil
        if fmt not in ("tiff", "jpeg") or not directory or not Path(directory).is_dir():
            raise ValueError("Wybierz istniejący folder docelowy i format TIFF lub JPEG.")
        ext = ".tif" if fmt == "tiff" else ".jpg"
        folder = Path(directory).resolve()
        if stems is None:  # Automatic post-scan export supplies absolute positions in its roll.
            stems = export_stems(frames, numbering, order)
        reserved = {filename_key(stem + ext) for stem in stems.values()}
        outputs = []
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            work = []
            for frame in frames:
                stage = Path(temp) / (frame["id"] + ext)
                with self.render_lock:
                    imaging.export_frame(frame["source"], stage, frame["crop"], frame["settings"])
                work.append((stems[frame["id"]], stage))
                frame_rendered()
            try:
                existing = {filename_key(p.name) for p in folder.iterdir()}
                for name, stage in work:
                    suffix = 0
                    while True:
                        suffix += 1
                        target = folder / ((name if suffix == 1 else f"{name}-{suffix}") + ext)
                        key = filename_key(target.name)
                        if key in existing or (suffix != 1 and key in reserved):
                            continue
                        try:
                            handle = target.open("xb")
                            break
                        except FileExistsError:
                            existing.add(key)
                    existing.add(key)
                    outputs.append(target)
                    with handle, stage.open("rb") as source:
                        shutil.copyfileobj(source, handle, 1024 * 1024)
            except BaseException:
                for target in outputs:
                    target.unlink(missing_ok=True)
                raise
        return [str(p) for p in outputs]

    def begin_scan(self, data, *, new_roll=False):
        with self.lock:
            self.ready()
            roll = self.album.roll(data.get("rollId"))
            if new_roll and roll["id"] != self.album.active_id:
                raise ValueError("Wybrana rolka uległa zmianie. Sprawdź bieżącą rolkę przed skanowaniem.")
            overrides = {k: v for k, v in data.items() if k in DEFAULT_RECIPE}
            options = recipe(overrides, roll["scanSettings"])
            explicit = data.get("rollId") is not None
            data = options
            batch = data.get("batchDirectory")
            driver_mode = effective_driver(options["driverMode"], self.scanner, self.oem,
                                           output=options["output"], batch=batch)
            if driver_mode not in ("tlx", "demo", "demo-existing"):
                raise ValueError("Nieznany sposób połączenia ze skanerem.")
            if driver_mode in ("demo", "demo-existing") and (batch or data.get("output", "lab") != "lab"):
                raise ValueError("TLXClientDemo obsługuje pojedynczą rolkę w trybie koloru Pakon.")
            if batch and not Path(batch).is_dir():
                raise ValueError("Wybierz istniejący folder dla skanowania seryjnego.")
            auto = data.get("autoExport")
            if auto and (not batch or auto not in ("jpeg", "tiff")):
                raise ValueError("Automatyczny eksport wymaga folderu serii i formatu obrazu.")
            issue = driver_problem(driver_mode, self.scanner, self.oem)
            if issue:
                raise ValueError(issue)
            validate_ice(data["ice"], data["film"], data["output"],
                         oem_library_present=self.scanner.get("ice", {}).get("oem_library_present"))
            previous_id = self.album.active_id
            create_roll = new_roll or (batch and not explicit and bool(roll["frames"]))
            if create_roll:
                roll = self.album.add(settings=options)
            # Keep auto in the project so the next roll or scanner can resolve it again.
            try:
                self._start_worker(roll, {**options, "driverMode": driver_mode}, session=self.oem.get("session"))
            except RuntimeError:
                if create_roll:
                    self.album.remove(roll["id"])
                    self.album.active_id = previous_id
                raise
            roll["scanSettings"] = dict(options)

    def import_oem(self, data):
        with self.lock:
            self.ready()
            roll = self.album.roll(data["rollId"])
            if not self.oem_driver or not self.oem.get("canImport"):
                raise ValueError(self.oem.get("message") or "Brak klatek w gotowym buforze zapisu Pakona.")
            options = {**roll["scanSettings"], "batchDirectory": "", "autoExport": None, "output": "lab"}
            self._start_worker(roll, options, from_buffer=True, session=self.oem.get("session"))

    def _start_worker(self, roll, options, from_buffer=False, session=None):
        # Callers hold the station lock. The worker takes it before publishing
        # results or contacting the scanner, so startup failure leaves the roll idle.
        worker = threading.Thread(target=self._scan, args=(roll, options, from_buffer, session), daemon=True)
        self.stop_scan.clear()
        worker.start()
        if self._idle_release:
            self._idle_release.cancel()
            self._idle_release = None
        self.worker = worker
        roll["status"], roll["lastError"] = "scanning", None
        self.scanning_roll, self.dirty = roll["id"], True
        self.scanning, self.scan_error = True, None
        self.scan_phase, self.scan_notice = ("saving" if from_buffer else "preparing"), ""

    def _scan(self, roll, data, from_buffer=False, session=None):
        destination = None
        log_file = None
        captured = False
        def scan_log(message):
            if isinstance(message, dict):
                with self.lock:
                    if message.get("phase") in {"preparing", "warming", "ready", "scanning", "saving"}:
                        self.scan_phase = message["phase"]
                    text = str(message.get("message") or "")
                    if message.get("notice") and text:
                        self.scan_notice = text
                message = text
                if not message:
                    return
            self.log_event(message)
            if log_file:
                try:
                    with log_file.open("a", encoding="utf-8") as out:
                        out.write(f"{datetime.now():%H:%M:%S} {message}\n")
                except OSError:
                    pass
        try:
            batch = data.get("batchDirectory")
            destination = unique_folder(batch or (self.storage / "Skany"))
            log_file = destination / "Przebieg skanowania.txt"
            scan_log(f"Rozpoczęto import bufora do: {destination}" if from_buffer else f"Rozpoczęto skanowanie do: {destination}")
            keep_warm = (not from_buffer and data.get("driverMode") == "tlx" and self.keep_warm
                         and self.scanner.get("keepWarmSupported") is True)
            with self.lock:
                if not batch and not keep_warm:
                    self._release_session()
                elif not self.hot_session:
                    self.hot_session = self.backend.ScannerSession()
                acquire = self.hot_session.scan if self.hot_session else self.backend.scan
            extra = {}
            if keep_warm:
                extra["keep_warm"] = True
            if self.oem_driver and data.get("gapFraming") and data.get("film_format") == "35mm":
                extra["gap_framing"] = True
            if data.get("driverMode") in ("demo", "demo-existing") and not from_buffer:
                if self.backend is scanner_backend:
                    import scanner_demo
                    acquire = scanner_demo.scan
                    extra["use_existing"] = data["driverMode"] == "demo-existing"
                    if data["driverMode"] == "demo-existing":
                        extra["expected_session"] = session
                else:
                    extra["driver_mode"] = data["driverMode"]
                    if data["driverMode"] == "demo-existing":
                        extra["expected_session"] = session
            film = data.get("film", "c41")
            output = data.get("output", "lab")
            if from_buffer:
                paths = self.oem_driver.import_buffer(destination, scan_log, cancel=self.stop_scan, expected_session=session)
            else:
                paths = acquire(destination, film, scan_log,
                                resolution=data.get("resolution", 16), film_format=data.get("film_format", "35mm"),
                                ice=data.get("ice", False), cancel=self.stop_scan, output=output, **extra)
            if not paths:
                raise ValueError("Skanowanie zakończone. Skaner nie przekazał żadnych klatek.")
            with self.lock:
                self.scan_phase = "saving"
            process = "positive" if output == "lab" else "bw" if film == "bw_c41" else film
            frames = gather([str(p) for p in paths], "frames", "auto", process)
            manifest = Path(paths[0]).parent / "roll.json"
            if manifest.exists():
                metadata = json.loads(manifest.read_text(encoding="utf-8-sig"))
                by_name = {f["file"]: f for f in metadata.get("frames", [])}
                try:
                    looks = self._looks()
                except (OSError, ValueError) as exc:
                    looks = {}
                    self.log_event(f"Nie udało się odczytać profili DX: {exc}")
                for frame in frames:
                    frame["dx"] = by_name.get(frame["sourceName"], {})
                    frame["captureMode"] = output
                    evidence = frame["dx"].get("ice") or metadata.get("ice")
                    if isinstance(evidence, dict):
                        frame["ice"] = copy.deepcopy(evidence)
                    look = looks.get(self._stock_key(frame))
                    if look:
                        frame["settings"] = settings_for(look["settings"], frame["settings"])
                        frame["stockName"] = look["name"]
                    infrared = frame["dx"].get("infrared")
                    if infrared:
                        ir_path = manifest.parent / Path(infrared).name
                        if ir_path.is_file():
                            frame["settings"]["ir_path"] = str(ir_path)
                            if data.get("ice") and output == "raw16":
                                frame["settings"]["dust"] = 50
            assess_frames(frames)
            with self.lock:
                clean_frame_labels(frames, len(roll["frames"]))
                register_segment(roll["frames"], frames)
                if not from_buffer:
                    scan_history.tag_scan(self.album.rolls, frames)
                if not roll["frames"] and roll.get("defaultName"):
                    roll["name"] = destination.name
                    roll["defaultName"] = False
                roll["frames"].extend(frames)
                roll["status"], self.dirty = "ready", True
                captured = True
                if data.get("autoExport"):
                    export_frames = copy.deepcopy(frames)
                    order = {f["id"]: i for i, f in enumerate(roll["frames"], 1)}
                scan_log(f"Zaimportowano klatki z bufora: {len(frames)}." if from_buffer else f"Zeskanowano klatki: {len(frames)}.")
                if self.project:
                    self._save(self.project)
                elif batch:
                    self._save(destination / (safe_stem(self.album.name) + ".pakon"))
            if data.get("autoExport"):
                export_dir = destination / "Eksport"
                with self._track_export(len(export_frames)) as frame_rendered:
                    export_dir.mkdir()
                    self._export(export_frames, order, export_dir, data["autoExport"], frame_rendered=frame_rendered)
                scan_log(f"Wyeksportowano klatki do {export_dir}.")
        except Exception as exc:
            with self.lock:
                self.scan_error = f"Klatki są w projekcie. Błąd zapisu lub eksportu: {exc}" if captured else str(exc)
                if not captured:
                    roll["status"] = "cancelled" if self.stop_scan.is_set() else "error"
                roll["lastError"], self.dirty = self.scan_error, True
                scan_log(self.scan_error)
                if destination:
                    self.log_event(f"Folder tej próby: {destination}")
            with self.lock:
                self._release_session()
        finally:
            if self.oem_driver and (from_buffer or data.get("driverMode") in {"demo", "demo-existing"}):
                try:
                    observation = scanner_monitor.snapshot(self.oem_driver, self.scanner)
                    with self.lock:
                        self.oem = observation
                except Exception as exc:
                    self.log_event(f"Sprawdzanie skanera: {exc}")
            with self.lock:
                self.scanning = False
                self.scanning_roll = None
                self.scan_phase = "error" if self.scan_error and not self.stop_scan.is_set() else "idle"
                if self.hot_session and self.stop_scan.is_set():
                    self._release_session()
                elif self.hot_session and not batch:
                    self._release_after_pause()

    def cancel(self):
        with self.lock:
            if self.scanning:
                self.stop_scan.set()
                self.log_event("Zażądano zatrzymania skanowania.")
            elif self.hot_session:
                self._release_session()
                self.log_event("Zakończono sesję skanera.")

    def close(self):
        self.stop_scan.set()
        if self.worker and self.worker.is_alive():
            self.worker.join(timeout=25)
        with self.lock:
            if not self.scanning:
                self._release_session()
