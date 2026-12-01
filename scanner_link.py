"""Transfer a real scanner roll over a user-established loopback SSH forward."""

from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import shutil
import threading
import time
import uuid


def _port():
    port = int(os.environ["PAKON_BRIDGE_PORT"])
    if not 1 <= port <= 65535:
        raise ValueError("Niepoprawny port połączenia z PC.")
    return port


@contextmanager
def _request(route, data=None, timeout=20):
    conn = http.client.HTTPConnection("127.0.0.1", _port(), timeout=timeout)
    try:
        body = None if data is None else json.dumps(data).encode()
        conn.request("GET" if data is None else "POST", "/device/" + route, body=body,
                     headers={"Content-Type": "application/json"})
        reply = conn.getresponse()
        if reply.status != 200:
            try:
                msg = json.loads(reply.read(8192)).get("error")
            except (ValueError, AttributeError):
                msg = None
            raise RuntimeError(msg or "Komputer ze skanerem odrzucił żądanie.")
        yield reply
    except (OSError, http.client.HTTPException) as exc:
        raise RuntimeError(f"Utracono połączenie z PC. Sprawdź tunel SSH. {exc}") from exc
    finally:
        conn.close()


def _json(route, data=None, timeout=20):
    with _request(route, data, timeout) as reply:
        return json.load(reply)


def status():
    try:
        state = _json("status", timeout=3)
        state["message"] = "Skaner na PC. " + state["message"]
        state["backend"] = "PC · " + state["backend"]
        return state
    except (ValueError, RuntimeError, KeyError) as exc:
        return dict(backend="Skaner na PC", devices=[], connected=False, available=False,
                    aps=False, message=str(exc))


def desktop_state():
    return _json("oem", timeout=5)


def open_controls():
    return _json("oem-open", {})


def import_buffer(destination, on_log=None, *, cancel=None, expected_session=None):
    return scan(destination, on_log=on_log, cancel=cancel, driver_mode="buffer", expected_session=expected_session)


class ScannerSession:
    def __init__(self):
        self.token = uuid.uuid4().hex
        self.active = False

    def scan(self, destination, film_type="c41", on_log=None, *, resolution=16, film_format="35mm",
             ice=False, cancel=None, output="lab", driver_mode="tlx", expected_session=None, gap_framing=False,
             keep_warm=False):
        job = uuid.uuid4().hex
        args = {"session": self.token, "job": job, "film": film_type, "resolution": resolution,
                "film_format": film_format, "ice": ice, "output": output, "driverMode": driver_mode,
                "structuredLog": True}
        if expected_session is not None:
            args["expectedSession"] = expected_session
        if gap_framing:
            args["gapFraming"] = True
        if keep_warm is True and driver_mode == "tlx":
            args["keepWarm"] = True
        self.active = True
        _json("start", args)
        cursor, stopped = 0, False
        while True:
            if cancel and cancel.is_set() and not stopped:
                _json("cancel", {"session": self.token, "job": job})
                stopped = True
            state = _json(f"job/{job}")
            for line in state["log"][cursor:]:
                if on_log:
                    on_log(line)
            cursor = len(state["log"])
            if state["error"]:
                raise RuntimeError(state["error"])
            if not state["running"]:
                break
            time.sleep(.5)
        folder = Path(destination) / ("PC-" + job[:12])
        folder.mkdir(parents=True)
        paths = []
        for index, asset in enumerate(state["assets"]):
            name = asset["name"]
            if not name or Path(name).name != name or "/" in name or "\\" in name or ":" in name or name in (".", ".."):
                raise ValueError("Nieprawidłowa nazwa pliku rolki.")
            target = folder / name
            stage = target.with_suffix(target.suffix + ".partial")
            try:
                with _request(f"file/{job}/{index}", timeout=120) as reply, stage.open("xb") as out:
                    shutil.copyfileobj(reply, out, length=1024 * 1024)
                if stage.stat().st_size != asset["size"]:
                    raise OSError("Transfer pliku rolki został przerwany.")
                stage.replace(target)
            finally:
                stage.unlink(missing_ok=True)
            if asset["kind"] == "frame":
                paths.append(target)
        if not paths:
            raise RuntimeError("Komputer ze skanerem nie dostarczył żadnej klatki.")
        return paths

    def close(self):
        if self.active:
            try:
                _json("release", {"session": self.token}, timeout=6)
            except RuntimeError:
                pass
            self.active = False


def scan(destination, film_type="c41", on_log=None, **options):
    session = ScannerSession()
    try:
        return session.scan(destination, film_type, on_log, **options)
    finally:
        session.close()


class Host:
    """Expose only acquisition and files produced by that acquisition."""
    def __init__(self, storage, backend):
        self.storage = Path(storage)
        self.backend = backend
        self.lock = threading.RLock()
        self.session = self.owner = self.job = None
        self.running = False
        self.cancel = threading.Event()
        self.thread = None
        self.last = time.monotonic()
        self.log, self.assets = [], []
        self.structured_log = False
        self.error = None

    def desktop_state(self):
        import scanner_demo
        return scanner_demo.desktop_state()

    def open_controls(self):
        import scanner_demo
        return scanner_demo.open_controls()

    @staticmethod
    def valid(token):
        if not isinstance(token, str) or len(token) != 32 or uuid.UUID(hex=token).hex != token:
            raise ValueError("Nieprawidłowy identyfikator sesji skanera.")

    def _expire(self):
        if self.session and not self.running and time.monotonic() - self.last > 180:
            self.session.close()
            self.session = self.owner = None

    def tick(self):
        with self.lock:
            if self.running and time.monotonic() - self.last > 90:
                self.cancel.set()
            self._expire()

    def start(self, arg):
        owner, job = arg["session"], arg["job"]
        self.valid(owner)
        self.valid(job)
        with self.lock:
            self._expire()
            if self.owner == owner and self.job == job:
                return
            if self.running or (self.owner and self.owner != owner):
                raise ValueError("Skaner jest używany przez inną sesję.")
            if not self.session:
                self.session = self.backend.ScannerSession()
            self.owner, self.job = owner, job
            self.running, self.error, self.log, self.assets = True, None, [], []
            self.structured_log = arg.get("structuredLog") is True
            self.cancel.clear()
            self.last = time.monotonic()
            self.thread = threading.Thread(target=self._run, args=(dict(arg),), daemon=True)
            self.thread.start()

    def _record(self, event):
        if isinstance(event, dict):
            message = event.get("message", "")
            if not isinstance(message, str):
                return
            if self.structured_log:
                event = {key: event[key] for key in ("message", "phase", "notice", "code") if key in event}
            else:
                event = message
        if event:
            with self.lock:
                self.log.append(event)

    def _run(self, arg):
        try:
            dest = self.storage / self.job
            dest.mkdir(parents=True, exist_ok=False)
            kwargs = dict(resolution=arg["resolution"], film_format=arg["film_format"], ice=arg["ice"],
                          output=arg["output"], cancel=self.cancel)
            acquire = self.session.scan
            if arg.get("gapFraming") is True and arg["film_format"] == "35mm":
                kwargs["gap_framing"] = True
            mode = arg.get("driverMode", "tlx")
            if mode == "tlx" and arg.get("keepWarm") is True:
                kwargs["keep_warm"] = True
            if mode not in ("tlx", "demo", "demo-existing", "buffer"):
                raise ValueError("Nieznany tryb stanowiska skanowania.")
            if mode in ("demo", "demo-existing", "buffer"):
                import scanner_demo
                acquire = scanner_demo.scan
                kwargs["use_existing"] = mode == "demo-existing"
            if mode == "demo-existing":
                kwargs["expected_session"] = arg.get("expectedSession")
            if mode == "buffer":
                frames = scanner_demo.import_buffer(dest, self._record, cancel=self.cancel,
                                                   expected_session=arg.get("expectedSession"))
            else:
                frames = acquire(dest, arg["film"], self._record, **kwargs)
            if not frames:
                raise RuntimeError("Skaner nie zapisał klatek.")
            folder = Path(frames[0]).parent
            files = [(Path(f), "frame") for f in frames]
            manifest = folder / "roll.json"
            if manifest.is_file():
                records = json.loads(manifest.read_text(encoding="utf-8-sig")).get("frames", [])
                for rec in records:
                    sidecar = rec.get("infrared")
                    if sidecar:
                        files.append((folder / Path(sidecar).name, "ir"))
                files.append((manifest, "manifest"))
            if any(not f.resolve().is_relative_to(dest.resolve()) or not f.is_file() for f, _ in files):
                raise RuntimeError("Niekompletny lub niepoprawny zestaw plików skanera.")
            with self.lock:
                self.assets = files
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
        finally:
            with self.lock:
                self.running = False
                self.last = time.monotonic()

    def snapshot(self, job):
        with self.lock:
            if self.job != job:
                raise ValueError("Nie znaleziono rolki z tej sesji.")
            self.last = time.monotonic()
            return {"running": self.running, "error": self.error, "log": list(self.log),
                    "assets": [{"name": p.name, "size": p.stat().st_size, "kind": k} for p, k in self.assets]}

    def asset(self, job, index):
        with self.lock:
            if self.job != job or self.running or not 0 <= index < len(self.assets):
                raise ValueError("Nie znaleziono pliku tej rolki.")
            self.last = time.monotonic()
            return self.assets[index][0]

    def command(self, name, arg):
        if name == "start":
            self.start(arg)
            return
        with self.lock:
            if not self.owner or self.owner != arg.get("session"):
                raise ValueError("Nieprawidłowa sesja sterownika.")
            if name == "cancel" and arg.get("job") == self.job:
                self.cancel.set()
            elif name == "release" and not self.running:
                self.session.close()
                self.owner = self.session = None
            else:
                raise ValueError("Nie można wykonać tej operacji w aktualnym stanie.")

    def close(self):
        self.cancel.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=85)
        if self.session and not self.running:
            self.session.close()
