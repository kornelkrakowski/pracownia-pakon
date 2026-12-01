"""Acquire a roll through the installed Pakon TLXClientDemo 3.1 desktop client.

This adapter uses a verified local operator window. Buffer import, fresh scans
and passive monitoring have separate entry points.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

from scanner_backend import ScannerError, _installation, status
from frame_numbering import clean_edge_name, clean_edge_number, is_dx_error
from scanner_notices import notice_kind, notice_message
from ice_support import frame_ice, validate_ice

SCAN_SCRATCH_CONTROL = 1031
SAVE_SCRATCH_CONTROL = 1015


@contextmanager
def _exclusive_session():
    """Use the same acquisition mutex as the direct 32-bit TLX bridge."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, r"Local\PakonStudio.OemAcquisition")
    if not handle:
        raise ScannerError("Nie można zarezerwować sesji Pakon.")
    try:
        if kernel.WaitForSingleObject(handle, 0) not in (0, 0x80):
            raise ScannerError("Inna sesja Pracowni korzysta ze skanera.")
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)



class _OperatorProcess:
    """Hold a verified process handle so Windows cannot recycle the selected PID."""

    def __init__(self, kernel, handle, pid, stamp):
        self.kernel, self.handle, self.pid, self.stamp = kernel, handle, pid, stamp

    def poll(self):
        return None if self.handle and self.kernel.WaitForSingleObject(self.handle, 0) == 258 else 0

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def _installed_client(binary):
    """Select exactly one local copy on this Windows session, with query-only access."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.c_void_p
    dword = wintypes.DWORD

    class Entry(ctypes.Structure):
        _fields_ = [("size", dword), ("usage", dword), ("pid", dword), ("heap", ctypes.c_size_t),
                    ("module", dword), ("threads", dword), ("parent", dword), ("priority", wintypes.LONG),
                    ("flags", dword), ("name", wintypes.WCHAR * 260)]

    for func, args, result in (
        ("CreateToolhelp32Snapshot", [dword, dword], pointer),
        ("Process32FirstW", [pointer, ctypes.POINTER(Entry)], wintypes.BOOL),
        ("Process32NextW", [pointer, ctypes.POINTER(Entry)], wintypes.BOOL),
        ("OpenProcess", [dword, wintypes.BOOL, dword], pointer),
        ("QueryFullProcessImageNameW", [pointer, dword, wintypes.LPWSTR, ctypes.POINTER(dword)], wintypes.BOOL),
        ("GetProcessTimes", [pointer] + [ctypes.POINTER(wintypes.FILETIME)] * 4, wintypes.BOOL),
        ("ProcessIdToSessionId", [dword, ctypes.POINTER(dword)], wintypes.BOOL),
        ("WaitForSingleObject", [pointer, dword], dword), ("CloseHandle", [pointer], wintypes.BOOL),
    ):
        fn = getattr(kernel, func)
        fn.argtypes, fn.restype = args, result

    own_session = dword()
    if not kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(own_session)):
        raise ScannerError("Nie można rozpoznać sesji pulpitu Windows.")
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    if snap == pointer(-1).value:
        raise ScannerError("Windows nie udostępnił listy programów.")
    result = []
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            if entry.name.casefold() == binary.name.casefold():
                session = dword()
                if kernel.ProcessIdToSessionId(entry.pid, ctypes.byref(session)) and session.value == own_session.value:
                    handle = kernel.OpenProcess(0x101000, False, entry.pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
                    if not handle:
                        raise ScannerError("Brak możliwości sprawdzenia otwartego klienta OEM. Sprawdź poziom uprawnień.")
                    try:
                        image = ctypes.create_unicode_buffer(32768)
                        size = dword(len(image))
                        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
                            raise ScannerError("Nie można zweryfikować programu operatora.")
                        if Path(image.value).resolve() != binary.resolve():
                            raise ScannerError("Otwarty TLXClientDemo pochodzi z innej instalacji.")
                        times = [wintypes.FILETIME() for _ in range(4)]
                        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                            raise ScannerError("Nie można zweryfikować czasu utworzenia sesji OEM.")
                        stamp = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                        result.append(_OperatorProcess(kernel, handle, entry.pid, stamp))
                        handle = None
                    finally:
                        if handle:
                            kernel.CloseHandle(handle)
            more = kernel.Process32NextW(snap, ctypes.byref(entry))
        if len(result) > 1:
            raise ScannerError("Otwartych jest kilka okien programu TLXClientDemo. Wybierz jedną sesję operatora.")
        return result[0] if result else None
    except Exception:
        for process in result:
            process.close()
        raise
    finally:
        kernel.CloseHandle(snap)


def _binary():
    if os.name != "nt":
        raise ScannerError("Panel Pakon wymaga pulpitu Windows.")
    binary = _installation()[0] / "TLXClientDemo.exe"
    if not binary.is_file():
        raise ScannerError("W instalacji Pakona brakuje TLXClientDemo.exe.")
    return binary


def _launch(binary):
    shortcut = Path(os.environ["ProgramData"]) / "Microsoft/Windows/Start Menu/Programs/Pakon/TLXClientDemo.lnk"
    target = shortcut if shortcut.is_file() else binary
    # Ask the user's Explorer shell to activate the OEM client in its normal
    # desktop context, where the original UAC-virtualized profile is visible.
    explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
    subprocess.Popen([str(explorer), str(target)])
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        process = _installed_client(binary)
        if process:
            return process
        time.sleep(.25)
    raise ScannerError("Nie odnaleziono okna po uruchomieniu klienta. Otwórz TLXClientDemo z menu Start.")


class _Windows:
    """Read and operate dialog controls, checking their process before every message."""

    def __init__(self, process):
        self.process = process
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.api.EnumWindows.argtypes = [self.callback, wintypes.LPARAM]
        self.api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.api.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
        self.api.GetDlgItem.restype = wintypes.HWND
        self.api.IsWindowVisible.argtypes = [wintypes.HWND]
        self.api.IsWindowEnabled.argtypes = [wintypes.HWND]
        self.api.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.api.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.api.SendMessageTimeoutW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
        ]
        self.api.SendMessageTimeoutW.restype = wintypes.LPARAM

    def owns(self, handle):
        if not handle or self.process.poll() is not None:
            return False
        pid = wintypes.DWORD()
        self.api.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        return pid.value == self.process.pid

    def windows(self):
        result = []

        @self.callback
        def visit(handle, _):
            if self.owns(handle) and self.api.IsWindowVisible(handle):
                class_name = ctypes.create_unicode_buffer(80)
                self.api.GetClassNameW(handle, class_name, len(class_name))
                if class_name.value == "#32770":
                    result.append(handle)
            return True

        self.api.EnumWindows(visit, 0)
        return result

    def message(self, handle, command, first=0, second=0):
        if not self.owns(handle):
            raise ScannerError("Okno klienta Pakon zostało zamknięte.")
        result = ctypes.c_size_t()
        if not self.api.SendMessageTimeoutW(handle, command, first, second, 2, 2000, ctypes.byref(result)):
            raise ScannerError("Okno klienta Pakon przestało odpowiadać.")
        return ctypes.c_ssize_t(result.value).value

    def text(self, handle):
        buf = ctypes.create_unicode_buffer(2048)
        self.message(handle, 0x000D, len(buf), ctypes.addressof(buf))  # WM_GETTEXT
        return buf.value

    def child(self, window, ident):
        if not self.owns(window):
            raise ScannerError("Brak okna uruchomionego przez Pracownię.")
        child = self.api.GetDlgItem(window, ident)
        if not self.owns(child):
            raise ScannerError(f"Nie znaleziono elementu {ident} w kliencie Pakon.")
        return child

    def click(self, window, ident):
        child = self.child(window, ident)
        if not self.api.IsWindowEnabled(child) or not self.api.IsWindowVisible(child):
            raise ScannerError(f"Klient Pakon zablokował polecenie {self.text(child) or ident}.")
        # Posting rather than sending allows a modal dialog to enter its own message loop.
        if not self.api.PostMessageW(child, 0x00F5, 0, 0):  # BM_CLICK
            raise ScannerError("Windows odrzucił polecenie dla klienta Pakon.")

    def checked(self, window, ident):
        return self.message(self.child(window, ident), 0x00F0) == 1  # BM_GETCHECK

    def set_checked(self, window, ident, value):
        if self.checked(window, ident) != value:
            self.click(window, ident)
            until = time.monotonic() + 3
            while self.checked(window, ident) != value:
                if time.monotonic() >= until:
                    raise ScannerError(f"Klient Pakon nie potwierdził ustawienia {ident}.")
                time.sleep(.05)

    def set_scratch(self, dialog, control, requested):
        item = self.child(dialog, control)
        if requested and (not self.api.IsWindowEnabled(item) or not self.api.IsWindowVisible(item)):
            raise ScannerError("Klient Pakon nie udostępnia opcji Scratch Removal dla wybranego trybu.")
        self.set_checked(dialog, control, requested)

    def edit(self, window, ident, value):
        handle = self.child(window, ident)
        data = ctypes.create_unicode_buffer(str(value))
        if not self.message(handle, 0x000C, 0, ctypes.addressof(data)):  # WM_SETTEXT
            raise ScannerError("Nie udało się ustawić nazwy lub katalogu pliku w kliencie Pakon.")
        if self.text(handle) != str(value):
            raise ScannerError("Klient Pakon skrócił nazwę lub ścieżkę docelową.")

    def class_name(self, hwnd):
        if not self.owns(hwnd):
            return ""
        name = ctypes.create_unicode_buffer(80)
        self.api.GetClassNameW(hwnd, name, len(name))
        return name.value

    def modal_details(self, dialog):
        """Collect text exposed by a native report. Never send input to the dialog."""
        lines = []
        self.api.EnumChildWindows.argtypes = [wintypes.HWND, self.callback, wintypes.LPARAM]

        @self.callback
        def visit(hwnd, _):
            try:
                cls = self.class_name(hwnd)
                if self.api.IsWindowVisible(hwnd):
                    if cls in ("Static", "Edit") or cls.lower().startswith("richedit"):
                        line = self.text(hwnd).strip()
                        if line and line not in lines:
                            lines.append(line)
                    elif cls == "ListBox":
                        count = self.message(hwnd, 0x018B)  # LB_GETCOUNT
                        for idx in range(min(count, 50)):
                            length = self.message(hwnd, 0x018A, idx)
                            if 0 < length < 4096:
                                buffer = ctypes.create_unicode_buffer(length + 1)
                                if self.message(hwnd, 0x0189, idx, ctypes.addressof(buffer)) >= 0:
                                    lines.append(buffer.value.strip())
            except (OSError, ScannerError):
                pass  # The OEM can dismiss a transient child as it is enumerated.
            return True

        self.api.EnumChildWindows(dialog, visit, 0)
        text = " · ".join(filter(None, lines))
        return text if len(text) <= 2000 else text[:1999] + "…"

    def native_progress(self, main, ident):
        child = self.api.GetDlgItem(main, ident)
        if self.class_name(child).casefold() != "msctls_progress32":
            return None
        # PBM_GETRANGE with a null output pointer returns the selected bound.
        lo = self.message(child, 0x0407, 1)
        hi = self.message(child, 0x0407, 0)
        pos = self.message(child, 0x0408)
        return round((pos - lo) * 100 / (hi - lo)) if lo <= pos <= hi and hi > lo else None

    def report_button(self, dialog):
        """Only select a single affirmative/dismiss button on a report already identified by its contents."""
        self.api.GetDlgCtrlID.argtypes = [wintypes.HWND]
        found = []
        @self.callback
        def visit(hwnd, _):
            if self.class_name(hwnd) == "Button" and self.api.IsWindowVisible(hwnd) and self.api.IsWindowEnabled(hwnd):
                found.append((self.api.GetDlgCtrlID(hwnd), self.text(hwnd).replace("&", "").strip().casefold()))
            return True
        self.api.EnumChildWindows(dialog, visit, 0)
        if len(found) == 1 and found[0][1] in {"ok", "close", "zamknij"} and found[0][0] > 0:
            return found[0][0]
        return None

    def foreground(self, hwnd):
        if not self.owns(hwnd):
            raise ScannerError("Okno Pakon zostało zamknięte.")
        self.api.IsIconic.argtypes = self.api.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.api.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        if self.api.IsIconic(hwnd):
            self.api.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        self.api.SetForegroundWindow(hwnd)

    def select_tiff(self, window):
        box = self.child(window, 1033)
        literal = ctypes.create_unicode_buffer("TIFF (.tif)")
        index = self.message(box, 0x0158, -1, ctypes.addressof(literal))  # CB_FINDSTRINGEXACT
        if index < 0 or self.message(box, 0x014E, index) != index:  # CB_SETCURSEL
            raise ScannerError("Klient Pakon nie udostępnia formatu TIFF.")
        self.message(window, 0x0111, 1033 | (1 << 16), box)  # CBN_SELCHANGE


class _DemoRoll:
    def __init__(self, process, folder, cancel, log):
        self.ui = _Windows(process)
        self.folder = folder
        self.cancel = cancel
        self.log = log
        self.main = None
        self.phase = "init"
        self.warnings = []
        self.gap_framing_requested = None

    def event(self, message, phase=None, notice=False):
        self.log({"message": message, "phase": phase, "notice": notice})

    def wait(self, description, predicate, seconds=30, expected_dialog=None):
        deadline = time.monotonic() + seconds
        first_blank = None
        acknowledged = set()
        while time.monotonic() < deadline:
            if self.cancel and self.cancel.is_set():
                self.cancel_operation()
                raise ScannerError("Anulowano pracę w kliencie Pakon.")
            if self.ui.process.poll() is not None:
                raise ScannerError("Klient Pakon zakończył działanie podczas oczekiwania na " + description + ".")
            transient = False
            visible_reports = set()
            for window in self.ui.windows():
                if window == self.main:
                    continue
                try:
                    title = self.ui.text(window).strip()
                except ScannerError:
                    if not self.ui.owns(window):
                        continue
                    raise
                if title and title == expected_dialog:
                    continue
                if not title:
                    transient = True
                    continue
                detail = self.ui.modal_details(window)
                kind = notice_kind(title, detail)
                if kind and (self.phase in {"scanning", "naming", "saving", "recovering"} or
                             self.phase == "connecting" and kind == "cleaning"):
                    report = (window, title, detail)
                    visible_reports.add(report)
                    if report not in acknowledged:
                        button = self.ui.report_button(window)
                        if button is None:
                            raise ScannerError("Sprawdź okno klienta Pakon: " + title + " — " + detail)
                        self.warnings.append(detail)
                        self.event(notice_message(kind), notice=True)
                        self.log(title + " — " + detail)
                        self.ui.click(window, button)
                        acknowledged.add(report)
                    transient = True
                    continue
                raise ScannerError("Sprawdź okno klienta Pakon: " + title + (" — " + detail if detail else ""))
            acknowledged.intersection_update(visible_reports)
            if not transient:
                first_blank = None
                value = predicate()
                if value:
                    return value
            elif first_blank is None:
                first_blank = time.monotonic()
            elif time.monotonic() - first_blank > 3:
                raise ScannerError("Okno klienta oczekuje na decyzję operatora. Sprawdź jego komunikat.")
            time.sleep(.15)
        raise ScannerError("Klient Pakon nie potwierdził etapu: " + description + ". Sprawdź jego okno.")

    def find(self, title, control):
        for hwnd in self.ui.windows():
            if self.ui.text(hwnd) == title and self.ui.api.GetDlgItem(hwnd, control):
                return hwnd
        return None

    def enabled(self, ident):
        return self.ui.api.IsWindowEnabled(self.main) and self.ui.api.IsWindowEnabled(self.ui.child(self.main, ident))

    def value(self, ident):
        return self.ui.text(self.ui.child(self.main, ident)).strip()

    def count(self, ident):
        text = self.value(ident)
        if not re.fullmatch(r"\d+", text):
            raise ScannerError(f"Nie można odczytać stanu licznika Pakon ({ident}): {text!r}.")
        return int(text)

    def connect(self):
        self.phase = "connecting"
        self.main = self.wait("okno główne", lambda: self.find("TLXClientDemo", 1000), 90, "TLXClientDemo")
        if self.value(3).casefold() == "connect" and self.enabled(3):
            if self.ui.checked(self.main, 1041) or self.ui.checked(self.main, 1042):
                raise ScannerError("Wyłącz opcje Load Firmware At Startup i Self Test At Startup w kliencie Pakon i połącz urządzenie ręcznie.")
            self.ui.click(self.main, 3)
        self.wait("gotowość do skanowania", lambda: self.enabled(1000), 300)
        if self.count(1055) or self.count(1048):
            raise ScannerError("Klient Pakon zawiera wcześniejszą rolkę. Zakończ jej obsługę w oknie klienta.")

    def cancel_operation(self):
        ident = {"scanning": 1001, "saving": 1004}.get(self.phase)
        if ident and self.main and self.enabled(ident):
            self.ui.click(self.main, ident)
        self.log("Zatrzymano sterowanie. Stan mechanizmu jest widoczny w oknie Pakon.")

    def capture(self, film_type, resolution, film_format, ice, gap_framing=False):
        if not isinstance(gap_framing, bool) or (gap_framing and film_format != "35mm"):
            raise ScannerError("Agresywne wyznaczanie klatek jest dostępne dla filmu 35 mm.")
        if self.count(1055) or self.count(1048) or not self.enabled(1000):
            raise ScannerError("Nowy odczyt wymaga pustych obu grup w panelu Pakon.")
        self.ui.click(self.main, 1000)
        dlg = self.wait("ustawienia skanowania", lambda: self.find("Scan Settings", 1031), expected_dialog="Scan Settings")
        self.ui.set_checked(dlg, {"35mm": 1012, "aps": 1013, "aps_cartridge": 1021}[film_format], True)
        self.ui.set_checked(dlg, {"c41": 1014, "ecn2": 1014, "positive": 1015, "bw": 1016, "bw_c41": 1017}[film_type], True)
        self.ui.set_checked(dlg, {4: 1018, 8: 1019, 16: 1020}[resolution], True)
        if film_format == "35mm":
            self.ui.set_checked(dlg, 1023, True)  # single strip / full uncut roll
            framing = self.ui.api.GetDlgItem(dlg, 1032)  # Aggressive Framing, Scan Settings dialog 130
            can_frame = self.ui.owns(framing) and self.ui.api.IsWindowEnabled(framing) and self.ui.api.IsWindowVisible(framing)
            if gap_framing and not can_frame:
                raise ScannerError("Klient Pakon nie udostępnia Aggressive Framing w wybranym trybie.")
            if can_frame:
                self.ui.set_checked(dlg, 1032, gap_framing)
                if self.ui.checked(dlg, 1032) != gap_framing:
                    raise ScannerError("Klient Pakon nie potwierdził opcji Aggressive Framing.")
            self.gap_framing_requested = gap_framing
        self.ui.set_scratch(dlg, SCAN_SCRATCH_CONTROL, ice)
        self.ui.set_checked(dlg, 1035, False)  # no diagnostic stepper exercise
        self.ui.set_checked(dlg, 1033, False)  # no film track test
        if self.cancel and self.cancel.is_set():
            raise ScannerError("Anulowano przed uruchomieniem transportu.")
        self.phase = "scanning"
        self.ui.click(dlg, 1)
        self.log("Klient Pakon rozpoczął skanowanie. Podaj film po sygnale gotowości skanera.")
        observed, idle_since, was_active = None, None, False
        def completed_groups():
            nonlocal observed, idle_since, was_active
            active = self.enabled(1001)
            label = self.value(1022).casefold()
            phase = {"initializing scanner": "preparing", "lamp warm up": "warming",
                     "ready for film": "ready", "waiting for film": "ready", "scanning": "scanning"}.get(label)
            if phase and phase != observed:
                self.event(self.value(1022), phase)
                observed = phase
            if active:
                was_active = True
            if not self.enabled(1000) or active:
                idle_since = None
                return None
            queued, saved = self.count(1055), self.count(1048)
            if queued and self.enabled(1013) or saved and self.enabled(1002):
                return (queued, saved)
            if not queued and not saved and (was_active or label == "finished scanning" or self.warnings):
                idle_since = time.monotonic() if idle_since is None else idle_since
                if time.monotonic() - idle_since >= 2:
                    raise ScannerError("Skanowanie zakończone. Skaner nie przekazał żadnych klatek.")
            return None

        total, saved = self.wait("zakończenie skanowania", completed_groups, 1800, "Scan Settings")
        self.phase = "naming"
        self.event("Przenoszenie klatek do zapisu.", "saving")
        return self.move_queued(total, saved)

    def move_queued(self, total, frames, oldest_only=False):
        if self.count(1048) != frames or self.count(1055) != total:
            raise ScannerError("Bufory Pakon zmieniły się podczas skanowania. Sprawdź rolki w panelu operatora.")
        if total > 1 and not oldest_only:
            self.log(f"Klient utworzył {total} grup podczas jednego odczytu. Zapiszę je jako jedną rolkę.")
        for remaining in range(total, 0, -1):
            if (self.count(1055) != remaining or self.count(1048) != frames or self.enabled(1001)
                    or self.enabled(1004) or not self.enabled(1013)):
                raise ScannerError("Grupy zmieniły się przed przeniesieniem. Sprawdź bufor operatora.")
            self.ui.click(self.main, 1013)

            empty_since = None
            def transferred():
                nonlocal empty_since
                if self.enabled(1001) or self.enabled(1004):
                    raise ScannerError("W kliencie rozpoczęła się inna operacja.")
                queued, saved = self.count(1055), self.count(1048)
                if queued not in (remaining, remaining - 1) or saved < frames:
                    raise ScannerError("Zmieniła się kolejka rolek po odczycie.")
                if queued == remaining - 1:
                    if saved > frames and self.enabled(1002):
                        return (saved,)
                    # The group counter can update one UI cycle before its pictures.
                    empty_since = time.monotonic() if empty_since is None else empty_since
                    if saved == frames and time.monotonic() - empty_since >= 2:
                        return (saved,)
                return None

            frames, = self.wait("przeniesienie grupy odczytu do zapisu", transferred, 180)
            if oldest_only:
                break
        if not frames:
            raise ScannerError("Skanowanie zakończone. Skaner nie przekazał żadnych klatek.")
        return frames

    def _anchor(self, count):
        """Find the OEM's first pointer. Versions display either 0..n-1 or 1..n."""
        start = here = self.count(1047)
        for _ in range(count):
            if self.count(1048) != count:
                raise ScannerError("Grupa zapisu zmieniła się podczas ustalania pierwszej klatki.")
            if here == 0 or not self.enabled(1007):
                break
            self.ui.click(self.main, 1007)
            # Some clients leave Previous enabled at the beginning but do not
            # advance the pointer. Permit that only at a possible first label.
            until = time.monotonic() + 2
            self.wait("pierwsza klatka", lambda: self.count(1047) != here or time.monotonic() >= until, 5)
            moved = self.count(1047)
            if moved == here and here == 1:
                break
            if here == 1 and moved == count and moved > 1:
                # A wrapping one-based control: return from the last to the first.
                self.ui.click(self.main, 1006)
                self.wait("powrót na początek", lambda: self.count(1047) == 1, 5)
                break
            if moved != here - 1:
                raise ScannerError("Nie można rozpoznać początku bufora Pakon.")
            here = moved
        if here not in (0, 1) or not 1 <= start - here + 1 <= count:
            raise ScannerError("Nie można zweryfikować pozycji klatki w buforze Pakon.")
        self.first_pointer = here
        return start - here + 1

    def _goto(self, index, count):
        current = self.count(1047)
        target = self.first_pointer + index - 1
        if not (1 <= index <= count and self.first_pointer <= current < self.first_pointer + count
                and self.count(1048) == count):
            raise ScannerError("Pozycja lub rozmiar grupy Pakon uległy zmianie.")
        while current != target:
            step = 1 if target > current else -1
            ident = 1006 if step == 1 else 1007
            if not self.enabled(ident):
                raise ScannerError("Klient nie udostępnia sąsiedniej klatki w buforze.")
            self.ui.click(self.main, ident)
            self.wait("zmiana klatki", lambda: self.count(1047) != current, 6)
            new = self.count(1047)
            if new != current + step or self.count(1048) != count:
                raise ScannerError("Wybór klatki w panelu operatora zmienił się podczas zapisu.")
            current = new

    def _identity(self):
        return tuple(self.value(i) for i in (1047, 1050, 1049, 1051, 1054, 1032))

    def _names(self):
        # Preserve whitespace and empty strings from the original edit controls.
        return tuple(self.ui.text(self.ui.child(self.main, i)) for i in (1031, 1053))

    def _apply_names(self, identity, names):
        if self._identity() != identity:
            raise ScannerError("Operator lub klient zmienił klatkę przed zatwierdzeniem ścieżki.")
        for ident, text in zip((1031, 1053), names):
            self.ui.edit(self.main, ident, text)
        self.ui.message(self.ui.child(self.main, 1008), 0x00F5)
        self.wait("zatwierdzenie ścieżki", lambda: self.enabled(1002) and self._names() == names)
        if self._identity() != identity:
            raise ScannerError("Klient zmienił identyfikację klatki po zatwierdzeniu ścieżki.")

    def _save_current(self, file, ice, missing_edge, original_name):
        self.ui.click(self.main, 1002)
        dlg = self.wait("ustawienia zapisu", lambda: self.find("Save Settings", 1033), expected_dialog="Save Settings")
        for ident, value in ((1055, True), (1039, True), (1005, True), (1028, False), (1029, True), (1016, True)):
            self.ui.set_checked(dlg, ident, value)
        if ice is not None:
            self.ui.set_scratch(dlg, SAVE_SCRATCH_CONTROL, ice)
        render = bool(self.ui.checked(dlg, SAVE_SCRATCH_CONTROL)
                      and self.ui.api.IsWindowEnabled(self.ui.child(dlg, SAVE_SCRATCH_CONTROL)))
        self.ui.select_tiff(dlg)
        if not self.ui.checked(dlg, 1055) or file.exists():
            raise ScannerError("Nie można zatwierdzić zapisu bieżącej klatki pod nową nazwą.")
        self.phase = "saving"
        self.ui.click(dlg, 1)
        idle_since = None
        def result_file():
            nonlocal idle_since
            if not self.enabled(1002) or self.enabled(1004) or self.find("Save Settings", 1033):
                idle_since = None
                return None
            files = list(file.parent.iterdir())
            if len(files) == 1 and files[0].is_file():
                candidate = files[0]
                fallback = is_dx_error(candidate.stem) or candidate.stem.casefold() == original_name.strip().casefold()
                if candidate == file or (missing_edge and candidate.suffix.lower() in {".tif", ".tiff"} and fallback):
                    if candidate.stat().st_size > 16:
                        return candidate
            idle_since = time.monotonic() if idle_since is None else idle_since
            if time.monotonic() - idle_since >= 3:
                raise ScannerError("Klient zakończył zapis, ale nie przekazał oczekiwanego TIFF. Grupa pozostaje w buforze.")
            return None

        generated = self.wait("zapis klatki TIFF", result_file, 1800, "Save Settings")
        # A TIFF magic number alone also matches half-written files. Validate all strips/tiles.
        import tifffile
        try:
            length = generated.stat().st_size
            with tifffile.TiffFile(generated) as tiff:
                page = tiff.pages[0]
                if (not page.imagewidth or not page.imagelength or not page.dataoffsets or
                        len(page.dataoffsets) != len(page.databytecounts) or
                        any(offset <= 0 or size <= 0 or offset + size > length
                            for offset, size in zip(page.dataoffsets, page.databytecounts))):
                    raise ValueError()
        except (IndexError, ValueError, OSError) as exc:
            raise ScannerError("Klient zapisał niekompletny TIFF. Grupa pozostaje w buforze.") from exc
        self.phase = "naming"
        return generated, render

    def export_group(self, count, ice, capture):
        """Export every frame in order; retain the buffer, original paths, raw DX and frame selection."""
        if not (count > 0 and self.count(1048) == count and self.enabled(1002)):
            raise ScannerError("Grupa zapisu Pakon jest pusta, zajęta lub zmieniła się.")
        self.folder.mkdir(parents=True, exist_ok=False)
        start = self._anchor(count)
        records, files = [], []
        manifest = {"frames": records, "output": "lab", "ice_requested": ice if capture else None,
                    "gap_framing_requested": self.gap_framing_requested,
                    "source": "scanner" if capture else "operator_buffer", "warnings": self.warnings}
        partial = self.folder / "roll.partial.json"
        self.phase = "naming"
        try:
            for index in range(1, count + 1):
                if self.cancel and self.cancel.is_set():
                    raise ScannerError("Anulowano import klatek z bufora.")
                self._goto(index, count)
                identity, original = self._identity(), self._names()
                name = f"n{index:03d}"
                file = self.folder / (name + ".tif")
                # The OEM may still emit DX_Error.tif for the current picture. A private empty
                # directory per slot makes that fallback unambiguous, even on a whole roll without DX.
                spool = self.folder / ("." + name)
                spool.mkdir()
                output = (name, str(spool) + os.sep)
                try:
                    self._apply_names(identity, output)
                    if count > 1:
                        neighbour = index - 1 if index > 1 else 2
                        self._goto(neighbour, count)
                        self._goto(index, count)
                    if self._identity() != identity or self._names() != output:
                        raise ScannerError("Klient Pakon nie zachował ścieżki docelowej klatki.")
                    self.log(f"Zapis klatki {index} z {count}.")
                    missing_edge = clean_edge_name(identity[2]) is None and clean_edge_number(identity[5]) is None
                    generated, render = self._save_current(spool / file.name, ice, missing_edge, original[0])
                    if file.exists():
                        raise ScannerError("Nie można zatwierdzić zapisu bieżącej klatki pod nową nazwą.")
                    generated.rename(file)  # On Windows rename fails if the destination appeared.
                    spool.rmdir()
                finally:
                    self._restore_frame(count, identity, original, output)
                edge, product, specifier, number = identity[2:]
                evidence = frame_ice("demo", ice if capture else render, "lab")
                if not capture:
                    evidence.update(requested=None, capture_requested=None, render_requested=render,
                                    source="operator_buffer")
                data = {"file": file.name, "edge_name": clean_edge_name(edge),
                        "edge_number": clean_edge_number(number), "product": _unsigned(product),
                        "specifier": _unsigned(specifier), "ice": evidence}
                records.append(data)
                files.append(file)
                pending = partial.with_suffix(".tmp")
                pending.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                pending.replace(partial)
        finally:
            # Even after a cancelled transfer, restore the original pointer only
            # while the original idle group is still available.
            if self.ui.process.poll() is None and self.enabled(1002) and self.count(1048) == count:
                cancelling, self.cancel = self.cancel, None
                try:
                    self._goto(start, count)
                except (ScannerError, OSError) as exc:
                    self.log("Sprawdź pozycję klatki w panelu operatora. " + str(exc))
                finally:
                    self.cancel = cancelling
        partial.replace(self.folder / "roll.json")
        self.phase = "complete"
        self.log("Zapisano klatki. Grupa pozostaje otwarta w Pakon. Po sprawdzeniu plików możesz ją zwolnić przed następną rolką.")
        return files

    def _restore_frame(self, count, identity, original, output):
        if self.ui.process.poll() is not None or not self.enabled(1002) or self.count(1048) != count:
            self.log("Sprawdź nazwy w panelu Pakon po zakończeniu bieżącej operacji.")
            return
        if self._identity() != identity:
            raise ScannerError("Zmieniono aktywną klatkę. Przywracanie nazwy wymaga sprawdzenia okna Pakon.")
        names = self._names()
        if names == original:
            return
        if any(value not in {old, new} for value, old, new in zip(names, original, output)):
            raise ScannerError("Ścieżka w panelu została zmieniona przez operatora. Sprawdź bieżącą klatkę.")
        cancelling, self.cancel = self.cancel, None
        try:
            self._apply_names(identity, original)
        finally:
            self.cancel = cancelling


def _panel_state(roll):
    info = dict(available=True, open=True, ready=False, canImport=False, bufferFrames=None, scanRolls=None,
                scanText="", saveText="", scanProgress=None, saveProgress=None, modal="", warning="", notice="", noticeKind="",
                connected=False, busy=False, phase="initializing", session=None,
                message="Klient Pakon otwiera okno operatora.")
    roll.main = roll.find("TLXClientDemo", 1000)
    if not roll.main:
        return info
    info["session"] = f"{roll.ui.process.pid}-{roll.ui.process.stamp}-{roll.main}"
    info["connected"] = roll.value(3).casefold() == "disconnect"
    info["bufferFrames"], info["scanRolls"] = _unsigned(roll.value(1048)), _unsigned(roll.value(1055))
    info["scanText"], info["saveText"] = roll.value(1022), roll.value(1023)
    for window in roll.ui.windows():
        if window == roll.main:
            continue
        if not roll.ui.owns(window):
            continue
        title = roll.ui.text(window).strip()
        info["modal"] = title or "Okno klienta Pakon"
        detail = roll.ui.modal_details(window)
        kind = notice_kind(title, detail)
        if kind and roll.ui.report_button(window) is not None:
            if len(roll.ui.windows()) == 2:
                # The modal disables the parent, so inspect the actual Cancel Scan/Save controls.
                active = any(roll.ui.api.IsWindowEnabled(roll.ui.child(roll.main, ident)) for ident in (1001, 1004))
                info.update(phase="notice", noticeKind=kind, notice=notice_message(kind), message=notice_message(kind),
                            canImport=not active and bool(info["scanRolls"] or info["bufferFrames"]), busy=True)
                return info
        info["phase"] = ("warning" if title == "Scan Warnings" else "error" if
                         re.fullmatch(r"WTO_\w*Error", title) else "unknown")
        if title == "Scan Warnings":
            info["warning"] = detail or title
        info["message"] = info["modal"] + (": " + detail if detail else "")
        info["busy"] = True
        return info
    if not roll.ui.api.IsWindowEnabled(roll.main):
        info.update(phase="unknown", busy=True, message="Klient oczekuje na zamknięcie okna.")
    elif roll.enabled(1004):
        info.update(phase="saving", busy=True, saveProgress=roll.ui.native_progress(roll.main, 1010),
                    message=info["saveText"] or "Zapisywanie zdjęć.")
    elif roll.enabled(1001):
        info.update(phase="scanning", busy=True, scanProgress=roll.ui.native_progress(roll.main, 1009),
                    message=info["scanText"] or "Trwa odczyt filmu.")
    elif info["bufferFrames"] or info["scanRolls"]:
        can_import = bool((info["bufferFrames"] and roll.enabled(1002)) or
                          (info["scanRolls"] and roll.enabled(1013)))
        if info["bufferFrames"] and roll.enabled(1002):
            message = (f'W grupie zapisu jest {info["bufferFrames"]} klatek. Po zachowaniu plików możesz '
                       "zwolnić tę grupę w panelu Pakon przed kolejną rolką.")
        else:
            message = "Rolki w grupie skanowania czekają na przeniesienie do grupy zapisu w panelu Pakon."
        info.update(phase="buffered", canImport=can_import, message=message)
    elif not info["connected"]:
        info.update(phase="offline", message="Okno jest otwarte. Połącz skaner w panelu Pakon.")
    elif info["bufferFrames"] is None or info["scanRolls"] is None:
        info.update(phase="unknown", message="Klient Pakon nie udostępnił jeszcze liczników bufora.")
    elif roll.enabled(1000):
        info.update(phase="idle", ready=True, message="Klient Pakon jest gotowy do przyjęcia nowej rolki.")
    else:
        info.update(phase="initializing", busy=True, message=info["scanText"] or "Trwa przygotowanie skanera.")
    return info


def desktop_state():
    """Passively read the verified operator window. This never starts a client or transport."""
    info = dict(available=False, open=False, ready=False, canImport=False, bufferFrames=None, scanRolls=None,
                scanText="", saveText="", scanProgress=None, saveProgress=None, modal="", warning="", notice="", noticeKind="",
                connected=False, busy=False, phase="offline", session=None, message="")
    try:
        binary = _binary()
        info.update(available=True, phase="closed", message="Panel operatora Pakon jest zamknięty.")
        process = _installed_client(binary)
        if process:
            info["open"] = True
            try:
                return _panel_state(_DemoRoll(process, None, None, lambda _: None))
            finally:
                process.close()
    except (OSError, ScannerError) as exc:
        info.update(phase="error" if info["available"] else "offline", message=str(exc))
    return info


def open_controls():
    """Focus or open the OEM operator window without clicking Connect or Scan."""
    binary = _binary()
    # Serialize the launch itself, not the lifetime of the user's OEM session.
    process = _installed_client(binary)
    if not process:
        with _exclusive_session():
            process = _installed_client(binary) or _launch(binary)
    try:
        roll = _DemoRoll(process, None, None, lambda _: None)
        deadline = time.monotonic() + 35
        while process.poll() is None and time.monotonic() < deadline:
            roll.main = roll.find("TLXClientDemo", 1000)
            windows = roll.ui.windows()
            if windows:
                active = next((hwnd for hwnd in windows if hwnd != roll.main), roll.main)
                if active:
                    roll.ui.foreground(active)
                    return _panel_state(roll)
            time.sleep(.15)
        raise ScannerError("Nie odnaleziono okna operatora na tym pulpicie.")
    finally:
        process.close()


def _unsigned(value):
    value = str(value).strip()
    return int(value) if re.fullmatch(r"\d+", value) else None


def _active(roll, expected_session):
    state = _panel_state(roll)
    if expected_session and state["session"] != expected_session:
        raise ScannerError("Sesja operatora zmieniła się. Odśwież monitor skanera.")
    return state


def import_buffer(destination, on_log=None, *, cancel=None, expected_session=None):
    """Recover completed scan/save groups on explicit import. Never start or release a roll."""
    binary = _binary()
    if cancel and cancel.is_set():
        raise ScannerError("Anulowano import bufora.")
    with _exclusive_session():
        process = _installed_client(binary)
        if not process:
            raise ScannerError("Otwórz klienta Pakon z grupą gotową do zapisu.")
        try:
            folder = Path(destination).resolve() / ("bufor-" + uuid.uuid4().hex)
            roll = _DemoRoll(process, folder, cancel, on_log or (lambda _: None))
            state = _active(roll, expected_session)
            if not state["canImport"]:
                raise ScannerError(state["message"])
            roll.phase = "recovering"
            original = state["scanRolls"], state["bufferFrames"]
            if state.get("phase") == "notice":
                roll.wait("raport zakończonego odczytu", lambda: roll.ui.api.IsWindowEnabled(roll.main), 10)
            state = _active(roll, expected_session)
            if (not state["canImport"] or state["phase"] != "buffered" or
                    (state["scanRolls"], state["bufferFrames"]) != original):
                raise ScannerError("Bufory Pakon zmieniły się podczas skanowania. Sprawdź rolki w panelu operatora.")
            roll.event("Przenoszenie klatek do zapisu.", "saving")
            # An operator's pre-existing save group may belong to another film than the still queued
            # rolls. Import that group alone, or transfer only the oldest when the save group is empty.
            count = original[1] or roll.move_queued(*original, oldest_only=True)
            return roll.export_group(count, None, capture=False)
        finally:
            process.close()


def scan(destination, film_type="c41", on_log=None, *, resolution=16, film_format="35mm",
         ice=False, cancel=None, output="lab", use_existing=True, expected_session=None, gap_framing=False):
    """Acquire one new roll. Preserve an existing operator's window and both buffer groups."""
    if os.name != "nt" or output != "lab":
        raise ScannerError("Klient TLXClientDemo wymaga Windows i zapisu laboratoryjnego TIFF.")
    if film_type not in {"c41", "ecn2", "bw", "positive", "bw_c41"} or resolution not in {4, 8, 16}:
        raise ScannerError("Nieobsługiwany proces lub rozdzielczość.")
    if film_format not in {"35mm", "aps", "aps_cartridge"} or (film_type == "positive" and film_format != "35mm"):
        raise ScannerError("Nieobsługiwany format filmu lub proces dla APS.")
    if not isinstance(gap_framing, bool) or (gap_framing and film_format != "35mm"):
        raise ScannerError("Agresywne wyznaczanie klatek wymaga filmu 35 mm.")
    if cancel and cancel.is_set():
        raise ScannerError("Anulowano przed otwarciem klienta Pakon.")
    binary = _binary()
    try:
        validate_ice(ice, film_type, output, oem_library_present=(binary.parent / "DMLDICELib.dll").is_file())
    except ValueError as exc:
        raise ScannerError(str(exc)) from exc

    with _exclusive_session():
        device = status()
        healthy = device.get("devices") or []
        if len(healthy) != 1 or not healthy[0].get("started") or healthy[0]["pid"] == "F235":
            raise ScannerError(device["message"])
        if healthy[0].get("driver", "").casefold() in {"winusb", "libusb0", "libusbk"}:
            raise ScannerError(device["message"])
        if any(name.casefold() != "tlxclientdemo.exe" for name in device.get("busy_clients", ())):
            raise ScannerError(device["message"])
        if film_format != "35mm" and not device.get("aps"):
            raise ScannerError("Format APS wymaga zgodnego skanera.")
        process = _installed_client(binary)
        attached = process is not None
        if expected_session and not attached:
            raise ScannerError("Wskazana sesja operatora nie jest już otwarta.")
        if attached and not use_existing:
            process.close()
            raise ScannerError("Klient Pakon jest już otwarty. Wybierz pracę w oknie operatora.")
        if not process and not device.get("demoAvailable"):
            raise ScannerError(device["message"])
        if not process:
            process = _launch(binary)
        try:
            log = on_log or (lambda _: None)
            folder = Path(destination).resolve() / ("TLX-" + uuid.uuid4().hex)
            roll = _DemoRoll(process, folder, cancel, log)
            if attached:
                state = _active(roll, expected_session)
                if not state["ready"]:
                    raise ScannerError(state["message"])
            else:
                roll.connect()
            count = roll.capture(film_type, resolution, film_format, ice, gap_framing=gap_framing)
            return roll.export_group(count, ice, capture=True)
        finally:
            process.close()
