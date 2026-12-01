"""Pracownia Pakon. Run without arguments to open the local desktop interface."""

import argparse
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parent


def choose_files(kind):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        from workstation import IMAGE_TYPES
        images = [("Obrazy i skany", " ".join("*" + ext for ext in sorted(IMAGE_TYPES))), ("Wszystkie pliki", "*.*")]
        projects = [("Projekt Pracowni Pakon", "*.pakon")]
        if kind == "images":
            return list(filedialog.askopenfilenames(parent=root, title="Otwórz skany", filetypes=images))
        if kind in ("ir", "flat"):
            value = filedialog.askopenfilename(parent=root, title="Wybierz obraz referencyjny", filetypes=images)
        elif kind == "directory":
            value = filedialog.askdirectory(parent=root, title="Wybierz folder", mustexist=True)
        elif kind == "project-open":
            value = filedialog.askopenfilename(parent=root, title="Otwórz projekt", filetypes=projects)
        elif kind == "project-save":
            value = filedialog.asksaveasfilename(parent=root, title="Zapisz projekt", defaultextension=".pakon", filetypes=projects)
        else:
            raise ValueError("Nieznany typ okna wyboru pliku.")
        return [value] if value else []
    finally:
        root.destroy()


def dialog_process(kind):
    import tempfile
    if kind not in {"images", "ir", "flat", "directory", "project-open", "project-save"}:
        raise ValueError("Nieznany typ okna wyboru.")
    if sys.platform == "darwin":
        dialog = ROOT / "packaging" / "mac" / "dialog.js"
        result = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(dialog), kind],
                                check=True, capture_output=True, encoding="utf-8")
        return json.loads(result.stdout)
    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp) / "wybor.json"
        if os.name == "nt":
            exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            command = [str(exe), "-NoProfile", "-STA", "-ExecutionPolicy", "RemoteSigned",
                       "-File", str(ROOT / "file_dialog.ps1"), "-Kind", kind, "-Result", str(output)]
        else:
            command = [sys.executable]
            if not getattr(sys, "frozen", False):
                command.append(str(Path(__file__).resolve()))
            command += ["--dialog", kind, "--result", str(output)]
        subprocess.run(command, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(output.read_text(encoding="utf-8"))


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, station, dialog=dialog_process, scanner_host=None):
        super().__init__(("127.0.0.1", port), Handler)
        self.station = station
        self.scanner_host = scanner_host
        self.dialog = dialog
        self.last_seen = time.monotonic()
        self.active = 0
        self.activity_lock = threading.Lock()
        self.actions_lock = threading.Lock()
        self.refresh_lock = threading.Lock()
        self.url = f"http://127.0.0.1:{self.server_port}"

    def service_actions(self):
        if self.scanner_host:
            self.scanner_host.tick()

    def has_client(self):
        with self.activity_lock:
            return self.active > 0 or time.monotonic() - self.last_seen < 180


class Handler(BaseHTTPRequestHandler):
    server_version = "PracowniaPakon"

    def log_message(self, fmt, *args):
        pass

    def send_data(self, body, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, data, status=200):
        self.send_data(json.dumps(data, ensure_ascii=False, allow_nan=False).encode(), "application/json; charset=utf-8", status)

    def handle_request(self, write):
        if self.headers.get("Host") != self.server.url.removeprefix("http://"):
            self.json({"error": "Dozwolony jest wyłącznie lokalny adres aplikacji."}, 403)
            return
        if self.headers.get("Origin") not in (None, self.server.url) or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.json({"error": "Żądanie spoza aplikacji."}, 403)
            return
        with self.server.activity_lock:
            self.server.active += 1
            self.server.last_seen = time.monotonic()
        try:
            url = urlsplit(self.path)
            if write:
                if self.headers.get_content_type() != "application/json":
                    self.json({"error": "Wymagany jest format JSON."}, 415)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 2_000_000:
                    self.json({"error": "Zbyt duże żądanie."}, 413)
                    return
                data = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(data, dict):
                    raise ValueError("Nieprawidłowe parametry.")
                self.post_action(url.path, data)
            else:
                self.get_resource(url.path, parse_qs(url.query))
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass
        except (KeyError, TypeError, IndexError, AttributeError):
            self.json({"error": "Nieprawidłowe lub brakujące dane."}, 400)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.json({"error": str(exc)}, 400)
        except Exception as exc:
            traceback.print_exc()
            self.json({"error": f"Nie udało się wykonać operacji: {exc}"}, 500)
        finally:
            with self.server.activity_lock:
                self.server.active -= 1
                self.server.last_seen = time.monotonic()

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        self.handle_request(True)

    def web_state(self):
        from scan_route import driver_problem
        from scanner_monitor import scanner_light_state, scanner_notices
        state = self.server.station.state()
        state["scannerLight"] = scanner_light_state(state)
        state["scannerNotices"] = scanner_notices(state)
        state["driverProblems"] = {mode: driver_problem(mode, state["scanner"], state["oem"])
                                   for mode in ("tlx", "demo", "demo-existing")}
        return state

    def get_resource(self, path, query):
        if self.server.scanner_host:
            host = self.server.scanner_host
            parts = path.strip("/").split("/")
            if path == "/device/status":
                self.json(host.backend.status())
            elif path == "/device/oem":
                self.json(host.desktop_state())
            elif len(parts) == 3 and parts[:2] == ["device", "job"]:
                self.json(host.snapshot(parts[2]))
            elif len(parts) == 4 and parts[:2] == ["device", "file"]:
                asset = host.asset(parts[2], int(parts[3]))
                with asset.open("rb") as source:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(asset.stat().st_size))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    shutil.copyfileobj(source, self.wfile, 1024 * 1024)
            else:
                self.json({"error": "Nieznane polecenie stanowiska skanowania."}, 404)
            return
        station = self.server.station
        if path == "/api/state":
            self.json(self.web_state())
        elif path == "/api/project-frames":
            self.json(station.project_frames())
        elif path == "/api/export-progress":
            self.json({"exportProgress": station.export_progress()})
        elif path == "/api/health":
            self.json({"application": "Pracownia Pakon", "ok": True})
        elif path.startswith("/api/preview/"):
            size = int(query.get("size", [1200])[0])
            self.send_data(station.preview(path.split("/")[-1], size), "image/png")
        else:
            web = ROOT / "web"
            target = (web / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
            if not target.is_relative_to(web) or not target.is_file():
                self.json({"error": "Brak zasobu."}, 404)
                return
            mime = {".js": "text/javascript", ".css": "text/css"}.get(target.suffix) or mimetypes.guess_type(target)[0] or "application/octet-stream"
            self.send_data(target.read_bytes(), mime)

    def post_action(self, path, data):
        if self.server.scanner_host:
            if path == "/device/oem-open":
                self.server.scanner_host.open_controls()
                self.json({"ok": True})
                return
            if path not in ("/device/start", "/device/cancel", "/device/release"):
                self.json({"error": "Nieznane polecenie stanowiska skanowania."}, 404)
                return
            self.server.scanner_host.command(path.split("/")[-1], data)
            self.json({"ok": True})
            return
        station = self.server.station
        if path == "/api/dialog":
            self.json({"paths": self.server.dialog(data["kind"])})
            return
        if path == "/api/heartbeat":
            self.json({"ok": True})
            return
        extra = {}
        if path in ("/api/scanner", "/api/oem-status"):
            with self.server.refresh_lock:
                station.refresh()
        elif path == "/api/cancel":
            station.cancel()
        else:
            with self.server.actions_lock:
                if path == "/api/import":
                    station.import_images(data)
                elif path == "/api/oem-open":
                    station.open_oem()
                elif path == "/api/keep-warm":
                    station.set_keep_warm(data.get("enabled"))
                elif path == "/api/oem-import":
                    station.import_oem(data)
                elif path == "/api/frame-review":
                    station.review_frames(data)
                elif path == "/api/roll-start":
                    station.set_first_exposure(data)
                elif path == "/api/roll-merge":
                    station.merge_rolls(data)
                elif path == "/api/update":
                    station.edit(data)
                elif path == "/api/order":
                    station.change_order(data["ids"])
                elif path == "/api/remove":
                    station.remove(data["ids"])
                elif path == "/api/rename":
                    station.rename(data["name"])
                elif path == "/api/project-rename":
                    station.rename_project(data["name"])
                elif path in {"/api/roll-add", "/api/roll-select", "/api/roll-rename", "/api/roll-settings",
                              "/api/roll-order", "/api/roll-remove"}:
                    station.manage_roll(path.removeprefix("/api/roll-"), data)
                elif path == "/api/bind-stock":
                    station.bind_stock(data)
                elif path == "/api/new":
                    station.reset()
                elif path == "/api/open":
                    station.open(data["path"])
                elif path == "/api/save":
                    extra["path"] = station.save(data.get("path") or station.project)
                elif path == "/api/export":
                    extra["paths"] = station.export(data)
                elif path == "/api/export-project":
                    extra = station.export_project(data)
                elif path in ("/api/scan", "/api/scan-new-roll"):
                    station.begin_scan(data, new_roll=path == "/api/scan-new-roll")
                elif path == "/api/undo-last-scan":
                    extra.update(station.undo_last_scan(data.get("scanId")))
                else:
                    self.json({"error": "Nieznane polecenie."}, 404)
                    return
        self.json({"state": self.web_state(), **extra})


def main():
    parser = argparse.ArgumentParser(description="Pracownia Pakon")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--storage", type=Path)
    parser.add_argument("--check-scanner-runtime", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--scanner-host", action="store_true", help="Udostępnij skaner lokalnie dla tunelu SSH")
    parser.add_argument("--dialog", help=argparse.SUPPRESS)
    parser.add_argument("--result", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.check_scanner_runtime:
        import scanner_backend
        result = scanner_backend.check_runtime()
        if sys.stdout:
            print(result)
        return
    if args.dialog:
        args.result.write_text(json.dumps(choose_files(args.dialog), ensure_ascii=False), encoding="utf-8")
        return
    from workstation import Workstation
    storage = args.storage or Path.home() / "Pictures" / "Pracownia Pakon"
    from language import load_preference, tr
    load_preference(storage)
    if args.scanner_host:
        import scanner_backend
        import scanner_link
        host = scanner_link.Host(storage / "Zdalne rolki", scanner_backend)
        server = LocalServer(args.port or 49738, None, scanner_host=host)
        if sys.stdout:
            print(f"Stanowisko skanowania: {server.url}", flush=True)
        if os.name == "nt" and not args.no_browser:
            import ctypes
            def display_host():
                ctypes.windll.user32.MessageBoxW(0, tr("Mac może teraz skorzystać ze skanera przez tunel SSH. "
                    "Po skończonej pracy kliknij OK, aby wyłączyć udostępnianie."), "Pracownia Pakon · " + tr("Skaner dla Maca"), 0x40)
                server.shutdown()
            threading.Thread(target=display_host, daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            host.close()
            server.server_close()
        return
    station = Workstation(storage)
    if not args.no_browser:
        from desktop import launch
        try:
            launch(station)
        finally:
            station.close()
        return
    server = LocalServer(args.port, station)
    def initial_refresh():
        try:
            with server.refresh_lock:
                station.refresh()
        except Exception as exc:
            station.log_event(f"Sprawdzanie skanera: {exc}")
    threading.Thread(target=initial_refresh, daemon=True).start()
    if sys.stdout:
        print(f"Pracownia Pakon: {server.url}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        station.close()
        server.server_close()


if __name__ == "__main__":
    main()
