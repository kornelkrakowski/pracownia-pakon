"""Windows Pakon acquisition through the user's own 32-bit OEM installation."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time
import uuid
from ice_support import frame_ice, validate_ice


class ScannerError(RuntimeError):
    pass


MODELS = {"F135": "F-135 / F-135 Plus", "35F2": "F-235", "F335": "F-335", "F235": "Pakon (rozruch)"}
ENGINES = {"F135": "TLB.dll", "35F2": "TLA.dll", "F335": "TLC.dll"}
FILMS = {"c41", "ecn2", "bw", "bw_c41", "positive"}


def _reg_value(hive, key, name=None):
    import winreg
    try:
        with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_32KEY) as opened:
            return winreg.QueryValueEx(opened, name)[0]
    except OSError:
        return None


def _installation():
    import winreg
    clsid = _reg_value(winreg.HKEY_CLASSES_ROOT, r"Tlx.iTLXMain\CLSID")
    server = _reg_value(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\InprocServer32") if clsid else None
    folder = Path(server).parent if server else Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Pakon" / "F-X35 COM SERVER"
    interop = folder.parent / "PTS" / "Interop.TLXLib.dll"
    compiler = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    missing = [path.name for path in (interop, compiler, folder / "tlx.dll", folder / "PakonIMAu.dll") if not path.is_file()]
    if not server:
        missing.append("rejestracja 32-bitowego serwera TLX")
    return folder, interop, compiler, missing


def _present_devices():
    """Read the PnP tree only. The cold USB identity is shared across models."""
    import winreg
    cfg = ctypes.WinDLL("cfgmgr32")
    size = ctypes.c_ulong()
    flags = 0x100 | 1  # CM_GETIDLIST_FILTER_PRESENT | CM_GETIDLIST_FILTER_ENUMERATOR
    for _ in range(3):
        if cfg.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "USB", flags):
            raise ScannerError("Windows nie udostępnił listy urządzeń USB.")
        ids = ctypes.create_unicode_buffer(size.value)
        result = cfg.CM_Get_Device_ID_ListW("USB", ids, size, flags)
        if result == 0:
            break
    else:
        raise ScannerError("Lista urządzeń USB zmieniła się podczas odczytu. Odśwież wykrywanie.")
    devices = []
    for instance in ids[:].split("\0"):
        matched = re.fullmatch(r"USB\\VID_0F05&PID_([A-F0-9]{4})\\[^\\]+", instance.upper())
        if not matched or matched[1] not in MODELS:
            continue
        node, state, issue = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
        ok = cfg.CM_Locate_DevNodeW(ctypes.byref(node), instance, 0) == 0
        ok = ok and cfg.CM_Get_DevNode_Status(ctypes.byref(state), ctypes.byref(issue), node, 0) == 0
        service = _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum" + "\\" + instance, "Service")
        devices.append(dict(model=MODELS[matched[1]], pid=matched[1], driver=service or "",
                            started=bool(ok and state.value & 8 and not state.value & 0x400)))
    return devices


def _other_clients(engine):
    """Check processes that loaded this model's OEM acquisition DLL."""
    from ctypes import wintypes as w
    ptr = ctypes.c_size_t

    class Process(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ptr),
                    ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD),
                    ("priority", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * 260)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.restype = w.HANDLE
    kernel.OpenProcess.restype = w.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    def entries(flags, pid, shape, first, following):
        handle = snapshot(flags, pid)
        if handle == ctypes.c_void_p(-1).value:
            return
        handle = w.HANDLE(handle)
        try:
            record = shape()
            record.size = ctypes.sizeof(record)
            ok = first(handle, ctypes.byref(record))
            while ok:
                yield record
                ok = following(handle, ctypes.byref(record))
        finally:
            kernel.CloseHandle(handle)

    busy = []
    for proc in entries(0x2, 0, Process, kernel.Process32FirstW, kernel.Process32NextW):
        if proc.name.casefold() not in {"tlxclientdemo.exe", "psi.exe", "pts.exe", "pakonclient.exe"}:
            continue
        handle = kernel.OpenProcess(0x410, False, proc.pid)  # QueryInformation | VMRead
        if not handle:
            continue
        try:
            modules = (w.HMODULE * 1024)()
            used = w.DWORD()
            if psapi.EnumProcessModulesEx(w.HANDLE(handle), modules, ctypes.sizeof(modules), ctypes.byref(used), 3):
                name = ctypes.create_unicode_buffer(260)
                for module in modules[:used.value // ctypes.sizeof(w.HMODULE)]:
                    if psapi.GetModuleBaseNameW(w.HANDLE(handle), w.HMODULE(module), name, len(name)) and name.value.casefold() == engine.casefold():
                        busy.append(proc.name)
                        break
        finally:
            kernel.CloseHandle(w.HANDLE(handle))
    return busy


def _film_table(path):
    """Read product-family labels and assigned ISO speeds from the local OEM table."""
    entries = {}
    try:
        rows = path.read_text(encoding="latin-1").splitlines()
    except OSError:
        return entries
    product = None
    for line in rows:
        label = re.fullmatch(r"#\s*(?:ProdCode\s+)?(\d{1,3})\s*(.*?)\s*", line)
        if label:
            product, family = int(label[1]), " ".join(label[2].split())
            continue
        values = line.split()
        if product is None or len(values) != 16 or not all(v.isdecimal() for v in values):
            continue
        for generation, value in enumerate(values):
            if int(value):
                entries[(product, generation)] = {"iso": int(value), "film_family": family}
        product = None
    return entries


def status():
    state = dict(backend="Pakon OEM TLX", devices=[], connected=False, available=False, aps=False, busy_clients=[],
                 demoInstalled=False, demoAvailable=False, demoAttachAvailable=False, keepWarmSupported=False)
    if os.name != "nt":
        return dict(state, message="Obsługa skanera przez Pakon TLX wymaga Windows. Możesz otworzyć pliki skanów.")
    folder, _, _, missing = _installation()
    state["demoInstalled"] = (folder / "TLXClientDemo.exe").is_file()
    state["ice"] = {"backend": "tlx", "oem_library_present": (folder / "DMLDICELib.dll").is_file()}
    try:
        devices = _present_devices()
    except (OSError, ScannerError) as exc:
        return dict(state, message=str(exc))
    state.update(devices=devices, connected=bool(devices))
    if not devices:
        message = "Podłącz skaner Pakon do USB i włącz zasilanie."
    elif len(devices) > 1:
        message = "Podłącz jeden skaner Pakon. Sterownik TLX sam wybiera urządzenie."
    else:
        device = devices[0]
        pid = device["pid"]
        state["aps"] = pid == "35F2"
        if pid == "F235":
            message = "Skaner jest w trybie rozruchowym. Poczekaj na systemowy loader firmware Pakon."
        elif not device["started"]:
            message = "Windows wykrył skaner, ale nie uruchomił urządzenia. Sprawdź sterownik w Menedżerze urządzeń."
        elif device["driver"].casefold() in {"winusb", "libusbk", "libusb0"}:
            message = "Urządzenie używa " + device["driver"] + ". Most TLX wymaga zgodnego sterownika Pakon."
        else:
            busy = _other_clients(ENGINES[pid])
            state["busy_clients"] = busy
            state["demoAvailable"] = state["demoInstalled"] and not busy
            if state["demoInstalled"] and len(busy) == 1 and busy[0].casefold() == "tlxclientdemo.exe":
                from scanner_demo import desktop_state
                state["demoAttachAvailable"] = desktop_state()["ready"]
            if not (folder / ENGINES[pid]).is_file():
                missing.append(ENGINES[pid])
            if missing:
                message = "Brak składników lokalnej instalacji Pakon: " + ", ".join(missing) + "."
            else:
                state["available"] = not busy
                state["keepWarmSupported"] = pid == "35F2" and not busy
                message = "Wykryto Pakon " + device["model"] + " oraz sterownik " + device["driver"] + "."
                if busy:
                    message += " Skaner jest otwarty w " + ", ".join(busy) + ". Stan dostępnych operacji znajdziesz w monitorze skanera."
    return dict(state, message=message)


def _build(folder):
    _, interop, compiler, missing = _installation()
    if missing:
        raise ScannerError("Brak składników Pakon: " + ", ".join(missing))
    source = Path(__file__).with_name("scanner_tlx.cs")
    binary = Path(folder) / "scanner_tlx.exe"
    # Match TLXClientDemo's per-user Windows VirtualStore for the legacy OEM
    # components, which read configuration and write logs under Program Files.
    args = [str(compiler), "/nologo", "/target:exe", "/platform:x86", "/optimize+", "/nowin32manifest",
            "/utf8output", "/reference:System.Web.Extensions.dll", "/reference:" + str(interop),
            "/out:" + str(binary), str(source)]
    build = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", timeout=60,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    if build.returncode:
        raise ScannerError("Nie udało się zbudować mostu TLX. " + (build.stderr or build.stdout).strip())
    return binary, interop


def check_runtime():
    """Load the scanner's imaging DLL in the actual helper without opening a device."""
    with tempfile.TemporaryDirectory(prefix="pakon-runtime-") as work:
        binary, interop = _build(work)
        oem = _installation()[0]
        result = subprocess.run([str(binary), str(interop), "--check-runtime", str(oem)], cwd=oem,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=30,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ScannerError((result.stdout or result.stderr).strip())
        return result.stdout.strip()


class ScannerSession:
    """Reuses an initialized OEM scanner between separate operator-initiated rolls."""

    def __init__(self):
        self.process = None
        self._work = None
        self._events = None
        self._lock = threading.Lock()
        self._on_log = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _start(self):
        self._work = tempfile.TemporaryDirectory(prefix="pakon-tlx-")
        binary, interop = _build(self._work.name)
        oem = _installation()[0]
        self.process = subprocess.Popen([str(binary), str(interop), "--serve", str(oem)], cwd=oem, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                                        errors="replace", bufsize=1, creationflags=subprocess.CREATE_NO_WINDOW)
        self._events = queue.Queue()
        process, events = self.process, self._events

        def read():
            completed_log = None
            try:
                for line in process.stdout:
                    # The idle worker can dim the lamp after the roll's "done"
                    # response. Deliver that event to the roll that requested it.
                    try:
                        event = json.loads(line)
                    except ValueError:
                        event = {}
                    if completed_log and event.get("code") in ("lamp_standby", "lamp_standby_failed"):
                        completed_log(event)
                        continue
                    completed_log = self._on_log if event.get("type") == "done" else None
                    events.put(line)
            finally:
                events.put(None)

        threading.Thread(target=read, daemon=True).start()

    def close(self):
        with self._lock:
            self._stop()

    def _stop(self):
        if self.process:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
            self.process.stdout.close()
            self.process = None
        if self._work:
            self._work.cleanup()
            self._work = None

    def scan(self, destination, film_type="c41", on_log=None, *, resolution=16, film_format="35mm",
             ice=False, cancel=None, output="lab", gap_framing=False, keep_warm=False):
        """Write a roll to a new subdirectory; return ordered TIFF paths."""
        if not self._lock.acquire(blocking=False):
            raise ScannerError("Ta sesja skanera już pracuje.")
        try:
            if film_type not in FILMS or resolution not in (4, 8, 16) or output not in {"lab", "raw16"}:
                raise ScannerError("Nieprawidłowe ustawienia skanowania.")
            if film_format not in {"35mm", "aps", "aps_cartridge"}:
                raise ScannerError("Nieznany format filmu.")
            try:
                validate_ice(ice, film_type, output)
            except ValueError as exc:
                raise ScannerError(str(exc)) from exc
            if film_format != "35mm" and film_type == "positive":
                raise ScannerError("TLX nie obsługuje slajdów APS.")
            if cancel and cancel.is_set():
                raise ScannerError("Anulowano skanowanie.")
            device = status()
            if not device["available"]:
                raise ScannerError(device["message"])
            try:
                validate_ice(ice, film_type, output, oem_library_present=device.get("ice", {}).get("oem_library_present"))
            except ValueError as exc:
                raise ScannerError(str(exc)) from exc
            if film_format != "35mm" and not device["aps"]:
                raise ScannerError("APS wymaga skanera F-235.")
            dest = Path(destination).resolve()
            dest.mkdir(parents=True, exist_ok=True)
            if not self.process or self.process.poll() is not None:
                self._stop()
                self._start()
            # Never let the OEM worker overwrite an existing frame, even after retry.
            roll = dest / ("scan-" + uuid.uuid4().hex[:12])
            roll.mkdir()
            marker = Path(self._work.name) / ("stop-" + roll.name)
            request = dict(folder=str(roll), cancel=str(marker), film_type=film_type,
                           resolution=resolution, film_format=film_format, ice=bool(ice), output=output,
                           gap_framing=bool(gap_framing),
                           keep_warm=keep_warm is True and device.get("keepWarmSupported") is True)
            try:
                self._on_log = on_log
                self.process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
                self.process.stdin.flush()
                paths = self._wait_for_roll(roll, marker, cancel, on_log)
            except Exception:
                self._stop()
                if not any(roll.iterdir()):
                    roll.rmdir()
                raise
            return paths
        finally:
            self._lock.release()

    def _wait_for_roll(self, roll, marker, cancel, on_log):
        deadline = time.monotonic() + 60 * 60
        interrupted = False
        while True:
            if not interrupted and ((cancel and cancel.is_set()) or time.monotonic() >= deadline):
                marker.touch()
                interrupted = True
                deadline = time.monotonic() + 75
            if interrupted and time.monotonic() >= deadline:
                raise ScannerError("Sterownik TLX nie potwierdził zatrzymania. Sprawdź stan skanera.")
            try:
                line = self._events.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                raise ScannerError("Proces Pakon TLX zakończył się przed zapisaniem rolki.")
            try:
                event = json.loads(line)
            except ValueError:
                if on_log:
                    on_log(line.strip())
                continue
            if event["type"] == "log" and on_log:
                on_log(event["message"])
            if event["type"] == "status" and on_log:
                on_log({key: event[key] for key in ("message", "phase", "notice", "code") if event.get(key) is not None})
            if event["type"] == "error":
                raise ScannerError(event["message"])
            if event["type"] == "done":
                metadata = roll / "roll.json"
                manifest = json.loads(metadata.read_text(encoding="utf-8-sig"))
                frames = [roll / item["file"] for item in manifest["frames"]]
                if not frames or not all(f.parent == roll and f.is_file() and f.stat().st_size for f in frames):
                    raise ScannerError("Sterownik nie zwrócił kompletu klatek.")
                table = _film_table(_installation()[0] / "anselinstalldir/dataPathItems/common/common-ProdCodeTable.dpi")
                for frame in manifest["frames"]:
                    frame.update(table.get((frame["product"], frame["specifier"]), {}))
                    infrared = frame.get("infrared")
                    ir_path = roll / infrared if infrared and Path(infrared).name == infrared else None
                    ir_saved = bool(ir_path and ir_path.is_file() and ir_path.stat().st_size)
                    frame["ice"] = frame_ice("tlx", manifest["ice_requested"], manifest["output"], ir_file=ir_saved)
                pending = metadata.with_suffix(".pending")
                pending.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                pending.replace(metadata)
                return frames


def scan(destination, film_type="c41", on_log=None, **options):
    with ScannerSession() as session:
        return session.scan(destination, film_type, on_log, **options)


if os.name != "nt":
    from scanner_unix import ScannerSession, status
