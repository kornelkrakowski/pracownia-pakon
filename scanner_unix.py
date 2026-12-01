"""Optional F-135/F-135+ bridge to the operator's local OpenPakon service.

Start a dedicated pakon_web --host 127.0.0.1 --port 8000. The port may be
overridden using PAKON_OPENPAKON_PORT. The upstream API has one current roll.
https://github.com/jorshhh/open-pakon/blob/main/docs/TECHNICAL.md
"""

from contextlib import contextmanager
import http.client
import json
import os
from ice_support import frame_ice, validate_ice
from pathlib import Path
import shutil
import threading
import uuid


class BridgeError(RuntimeError):
    pass


def _port():
    try:
        port = int(os.environ.get("PAKON_OPENPAKON_PORT", "8000"))
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise BridgeError("Podaj poprawny lokalny port w PAKON_OPENPAKON_PORT.")
    return port


@contextmanager
def _response(route, body=None, timeout=5):
    connection = http.client.HTTPConnection("127.0.0.1", _port(), timeout=timeout)
    try:
        payload = None if body is None else json.dumps(body).encode("utf-8")
        connection.request("GET" if body is None else "POST", "/api/" + route, payload,
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            detail = response.read(16384).decode(errors="replace")
            raise BridgeError(f"OpenPakon ({response.status}): {detail}")
        yield response
    except (OSError, http.client.HTTPException) as exc:
        raise BridgeError(f"Brak połączenia z lokalną usługą OpenPakon na porcie {_port()}. {exc}") from exc
    finally:
        connection.close()


def _json(route, body=None):
    with _response(route, body) as response:
        value = json.loads(response.read(2_000_000))
        if not isinstance(value, dict):
            raise BridgeError("Nieoczekiwana odpowiedź lokalnej usługi OpenPakon.")
        return value


def _state():
    state = _json("status")
    if state.get("state") not in ("cold", "warm", "disconnected", "unknown") or not state.get("work_dir"):
        raise BridgeError("Lokalny serwer nie udostępnia obsługiwanego API OpenPakon.")
    return state


def status():
    result = dict(backend="OpenPakon", aps=False, connected=False, available=False, devices=[], busy_clients=[],
                  ice={"backend": "openpakon", "oem_library_present": None})
    try:
        current = _state()
    except (BridgeError, ValueError) as exc:
        return dict(result, message=f"{exc} Uruchom pakon_web --host 127.0.0.1 na wybranym porcie.")
    state = current["state"]
    result.update(serviceState=state, processing=bool(current.get("processing")))
    if state in ("warm", "cold"):
        model = (current.get("eeprom_unit") or {}).get("model") or "F-135 / F-135+"
        result.update(connected=True, available=not current.get("processing"),
                      devices=[{"model": model, "driver": "OpenPakon", "started": state == "warm"}])
    message = {"warm": "OpenPakon jest gotowy. Włóż film po komunikacie skanera.",
               "cold": "OpenPakon wykrył skaner. Rozpoczęcie skanu uruchomi jego firmware.",
               "disconnected": "Uruchomiono OpenPakon. Podłącz i włącz skaner F-135 lub F-135+.",
               "unknown": str(current.get("state_error") or "Nie udało się odczytać stanu portu USB.")}[state]
    return dict(result, message="OpenPakon przetwarza poprzednią rolkę." if current.get("processing") else message)


def _stream(route, body, on_log, on_event=None):
    with _response(route, body, timeout=240) as response:
        if "text/event-stream" not in (response.getheader("Content-Type") or ""):
            raise BridgeError("Ta wersja OpenPakon nie zwróciła strumienia zdarzeń.")
        for raw in response:
            if not raw.startswith(b"data:"):
                continue
            event = json.loads(raw[5:])
            kind = event.get("type")
            if on_event:
                on_event(event)
            if kind in ("log", "feed") and event.get("message") and on_log:
                on_log({"message": event["message"], "phase": "ready"} if kind == "feed" else event["message"])
            if kind == "error":
                raise BridgeError(event.get("message") or "Błąd zadania OpenPakon.")
            if kind == "done":
                return event
    raise BridgeError("OpenPakon zakończył połączenie bez potwierdzenia wykonania zadania.")


class ScannerSession:
    def __init__(self):
        self.closed = threading.Event()
        self.lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.closed.set()

    def scan(self, destination, film_type="c41", on_log=None, *, resolution=16,
             film_format="35mm", ice=False, cancel=None, output="lab"):
        if not self.lock.acquire(blocking=False):
            raise BridgeError("Ta sesja skanera już pracuje.")
        try:
            return self._scan(destination, film_type, on_log, resolution, film_format, ice, cancel, output)
        finally:
            self.lock.release()

    def _scan(self, destination, film_type, on_log, resolution, film_format, ice, cancel, output):
        films = {"c41": "c41", "ecn2": "c41", "bw": "bw", "bw_c41": "bwc41", "positive": "slide"}
        if film_type not in films or film_format != "35mm" or resolution not in (4, 8, 16):
            raise BridgeError("Most OpenPakon obsługuje film 35 mm w F-135/F-135+ i rozdzielczości Base 4, 8, 16.")
        if output not in ("raw16", "lab"):
            raise BridgeError("Wybrany tryb zapisu jest niedostępny.")
        try:
            validate_ice(ice, film_type, output)
        except ValueError as exc:
            raise BridgeError(str(exc)) from exc
        if film_type == "ecn2" and output == "lab":
            raise BridgeError("Dla ECN-2 wybierz RAW 16-bit. Profil ECN-2 zostanie zastosowany w pracowni.")
        def cancelled():
            return self.closed.is_set() or (cancel is not None and cancel.is_set())

        def check():
            if cancelled():
                raise BridgeError("Anulowano pracę z OpenPakon.")

        check()
        initial = _state()
        if initial.get("processing") or initial["state"] not in ("warm", "cold"):
            raise BridgeError("OpenPakon nie zgłasza gotowego urządzenia.")
        log = on_log or (lambda message: None)
        if initial["state"] == "cold":
            log({"phase": "preparing", "message": "Przygotowywanie"})
            _stream("firmware", {}, on_log)
            check()
        order = "Pracownia-" + uuid.uuid4().hex[:16]
        expected = Path(initial["work_dir"]).resolve() / order
        log({"phase": "warming", "message": "Kalibracja. Pozostaw tor filmu pusty, aż skaner poprosi o włożenie taśmy."})
        last_bytes, waiting_for_data = 0, False
        own_scan, finished = threading.Event(), threading.Event()
        def watch_stop():
            while not finished.wait(.2):
                if cancelled() and own_scan.is_set():
                    try:
                        with _response("scan/stop", {}) as reply:
                            reply.read(2048)
                    except BridgeError as exc:
                        log(str(exc))
                    return

        def observe(event):
            nonlocal last_bytes, waiting_for_data
            if event["type"] == "feed":
                waiting_for_data = True
            elif event["type"] == "progress":
                transferred = event.get("bytes")
                if isinstance(transferred, int):
                    if waiting_for_data and transferred > last_bytes:
                        log({"phase": "scanning", "message": "Skanowanie"})
                        waiting_for_data = False
                    last_bytes = transferred
            elif event["type"] == "order":
                if event.get("order") != order:
                    raise BridgeError("OpenPakon przydzielił inny numer rolki.")
                own_scan.set()
            elif event["type"] in ("done", "error"):
                finished.set()
        watcher = threading.Thread(target=watch_stop, daemon=True)
        watcher.start()
        film = films[film_type]
        try:
            captured = _stream("scan", {"film": film, "base": resolution, "strips": False, "order": order}, log, observe)
        finally:
            finished.set()
            watcher.join(timeout=6)
        check()
        raw = Path(captured["path"]).resolve()
        if raw.parent != expected or not raw.is_file():
            raise BridgeError("Usługa OpenPakon nie zapisała przechwyconej rolki w oczekiwanym folderze.")
        log({"phase": "saving", "message": f"Surowy zapis rolki: {raw}"})

        def check_order():
            check()
            if Path(_json("frames").get("folder") or ".").resolve() != expected:
                raise BridgeError("Inny klient zmienił aktywną rolkę OpenPakon. Surowy zapis pozostał na dysku.")
        check_order()
        processed = _stream("process", {"film": film}, log)
        check_order()
        boxes = _json("autoframe", {"format": "full"})
        centres = boxes.get("centres")
        if not centres:
            raise BridgeError(f"Nie wykryto klatek. Możesz otworzyć surowy pasek ręcznie: {raw}")
        check_order()
        service_ir = processed.get("ice") is True
        if ice and not service_ir:
            raise BridgeError(f"Ta rolka nie zawiera dostępnego kanału IR. Zapisano ją w {raw}.")
        exported = _stream("export_frames", {"centres": centres, "widths": [boxes["frame_w"]] * len(centres),
                                             "ice": bool(ice), "sharpen": "off"}, log)
        check_order()
        fmt = "tiff" if output == "lab" else "raw"
        saved = _stream("save", {"fmt": fmt}, log)
        folder = Path(saved["folder"]).resolve()
        if folder != expected / fmt or saved["count"] != len(centres) or exported["count"] != len(centres):
            raise BridgeError("Niepełna lub niezgodna lista klatek OpenPakon.")
        files = sorted(folder.glob("frame_*.tif"), key=lambda file: int(file.stem.removeprefix("frame_")))
        if len(files) != len(centres) or any(f.resolve().parent != folder or not f.stat().st_size for f in files):
            raise BridgeError("Nie odnaleziono wszystkich plików TIFF danej rolki.")
        check()
        dest = Path(destination).resolve() / order
        dest.mkdir(parents=True)
        dx = captured.get("dx") or {}
        records, paths = [], []
        for i, frame in enumerate(files, 1):
            check()
            target = dest / f"n{i:03d}.tif"
            shutil.copyfile(frame, target)
            paths.append(target)
            records.append({"file": target.name, "ice": frame_ice("openpakon", ice, output, service_ir=service_ir),
                            "product": dx.get("product"), "specifier": dx.get("generation"),
                            "film_family": dx.get("name"), "iso": dx.get("iso")})
        (dest / "roll.json").write_text(json.dumps({"raw": str(raw), "frames": records, "output": output,
                                                  "ice_requested": ice}, ensure_ascii=False), encoding="utf-8")
        return paths
