"""Project-level roll order, selection, scanner recipes and portable JSON files."""

import copy
import json
import os
from pathlib import Path
import tempfile
import uuid
from physical_roll import film_count
from language import tr


DEFAULT_RECIPE = {
    "film": "c41", "film_format": "35mm", "resolution": 16, "output": "lab",
    "ice": False, "driverMode": "auto", "batchDirectory": "", "autoExport": None, "expectedFrames": 36,
    "gapFraming": False,
}
OPTIONS = {
    "film": {"positive", "c41", "ecn2", "bw", "bw_c41"},
    "film_format": {"35mm", "aps", "aps_cartridge"},
    "resolution": {4, 8, 16}, "output": {"lab", "raw16"}, "driverMode": {"auto", "tlx", "demo", "demo-existing"},
    "autoExport": {None, "", "jpeg", "tiff"},
}
ROLL_STATUSES = {"queued", "ready", "scanning", "cancelled", "error"}


def title(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 150:
        raise ValueError("Podaj nazwę o długości od 1 do 150 znaków.")
    return value.strip()


def recipe(changes, base=None):
    if not isinstance(changes, dict) or changes.keys() - DEFAULT_RECIPE.keys():
        raise ValueError("Nieprawidłowy zestaw ustawień skanowania.")
    result = {**(base or DEFAULT_RECIPE), **changes}
    if type(result["resolution"]) is not int or type(result["ice"]) is not bool:
        raise ValueError("Nieprawidłowa rozdzielczość lub ustawienie podczerwieni.")
    if type(result["expectedFrames"]) is not int or not 0 <= result["expectedFrames"] <= 72:
        raise ValueError("Podaj liczbę pozycji od 1 do 72 albo wybierz tryb automatyczny (0).")
    if type(result["gapFraming"]) is not bool:
        raise ValueError("Nieprawidłowe ustawienie wykrywania granic klatek.")
    for key, choices in OPTIONS.items():
        if result[key] not in choices:
            raise ValueError(f"Nieobsługiwane ustawienie skanowania: {key}.")
    if not isinstance(result["batchDirectory"], str):
        raise ValueError("Nieprawidłowy folder serii.")
    return result


def make_roll(name, settings=None):
    return {"id": uuid.uuid4().hex, "name": title(name), "defaultName": False, "frames": [],
            "status": "queued", "lastError": None, "scanSettings": recipe(settings or {})}


def write_json(target, doc):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(doc, handle, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(temporary, target)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def path_for_storage(value, folder):
    try:
        return Path(os.path.relpath(value, folder)).as_posix()
    except ValueError:  # A Windows project may refer to an image on another volume.
        return str(value)


def path_for_reading(value, folder):
    candidate = folder / value
    if not candidate.exists() and os.name != "nt" and "\\" in value:
        return folder / value.replace("\\", "/")
    return candidate


class FilmProject:
    def __init__(self):
        self.auto_name = True
        self.name = tr("Nowy projekt")
        self.rolls = [self.empty_roll()]
        self.active_id = self.rolls[0]["id"]

    @staticmethod
    def empty_roll():
        return {**make_roll(tr("Nowa rolka")), "defaultName": True}

    def roll(self, roll_id=None):
        wanted = self.active_id if roll_id is None else roll_id
        for roll in self.rolls:
            if roll["id"] == wanted:
                return roll
        raise ValueError("Nie znaleziono kliszy w tym projekcie.")

    def add(self, name=None, settings=None):
        if name is None:
            names = {r["name"] for r in self.rolls}
            n = len(self.rolls) + 1
            while tr("Klisza {number}", number=f"{n:02d}") in names:
                n += 1
            name = tr("Klisza {number}", number=f"{n:02d}")
        roll = make_roll(name, settings)
        self.rolls.append(roll)
        self.active_id = roll["id"]
        return roll

    def remove(self, roll_id):
        roll = self.roll(roll_id)
        index = self.rolls.index(roll)
        self.rolls.pop(index)
        if not self.rolls:
            self.rolls.append(self.empty_roll())
        if self.active_id == roll_id:
            self.active_id = self.rolls[min(index, len(self.rolls) - 1)]["id"]

    def order(self, ids):
        if not isinstance(ids, list) or len(ids) != len(self.rolls) or set(ids) != {r["id"] for r in self.rolls}:
            raise ValueError("Kolejność musi zawierać każdą kliszę dokładnie raz.")
        by_id = {r["id"]: r for r in self.rolls}
        self.rolls = [by_id[item] for item in ids]

    def summaries(self):
        return [{k: r[k] for k in ("id", "name", "status", "lastError", "scanSettings")} | {
            "frameCount": len(r["frames"]), "coverFrameId": r["frames"][0]["id"] if r["frames"] else None,
            "pickedCount": sum(f.get("review") == "pick" for f in r["frames"]),
            "filmCount": film_count(r),
            "coverRevision": r["frames"][0]["revision"] if r["frames"] else 0,
        } for r in self.rolls]

    def document(self, folder, rolls=None, *, active_id=None):
        records = copy.deepcopy(self.rolls if rolls is None else rolls)
        for record in records:
            for frame in record["frames"]:
                frame["source"] = path_for_storage(frame["source"], folder)
                for key in ("ir_path", "flat_path"):
                    value = frame["settings"].get(key)
                    if value:
                        frame["settings"][key] = path_for_storage(value, folder)
        return {"type": "pracownia-pakon", "version": 2, "name": self.name, "rolls": records,
                "scanHistoryVersion": 1,
                "activeRollId": active_id or (self.active_id if rolls is None else records[0]["id"])}

    @classmethod
    def from_document(cls, doc, read_frame):
        if doc.get("type") != "pracownia-pakon" or doc.get("version") not in (1, 2):
            raise ValueError("Nieobsługiwana wersja lub format projektu.")
        project = cls()
        project.auto_name = False
        project.name = title(doc["name"])
        if doc["version"] == 1:
            records = [{"id": project.active_id, "name": project.name, "frames": doc["frames"]}]
        else:
            records = doc["rolls"]
        if not isinstance(records, list) or not records:
            raise ValueError("Projekt musi zawierać listę klisz.")
        seen = set()
        project.rolls = []
        for record in records:
            roll = make_roll(record["name"], record.get("scanSettings"))
            if record.get("defaultName") is True or ("defaultName" not in record and record["name"] == "Nowa rolka" and not record["frames"]):
                roll["defaultName"] = True
            roll_id = uuid.UUID(hex=record["id"]).hex
            if roll_id in seen:
                raise ValueError("Powtarzający się identyfikator kliszy.")
            seen.add(roll_id)
            roll["id"] = roll_id
            roll["frames"] = [read_frame(frame) for frame in record["frames"]]
            status = record.get("status", "ready" if roll["frames"] else "queued")
            if status not in ROLL_STATUSES:
                raise ValueError("Nieznany stan kliszy w projekcie.")
            roll["status"] = "error" if status == "scanning" else status
            roll["lastError"] = ("Projekt zapisano przed zakończeniem skanowania."
                                 if status == "scanning" else record.get("lastError"))
            project.rolls.append(roll)
        project.active_id = doc.get("activeRollId", project.rolls[0]["id"])
        project.roll(project.active_id)
        return project
