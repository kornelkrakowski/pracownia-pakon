"""Native project, scanner and darkroom workspace. All Tk objects live on the UI thread."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from queue import SimpleQueue
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

from desktop_frames import FramesUI
from desktop_scanner import ScannerLight, ScannerUI
from workstation import IMAGE_TYPES
from language import LANGUAGES, current_language, save_preference, tr, translate_message

PAPER = "#f4f4ee"
INK = "#202d28"
GREEN = "#1e5949"
MUTED = "#58665d"
VIEWS = {"project": "Projekt", "scanner": "Skaner", "sheet": "Stykówka", "edit": "Ciemnia"}
STATUSES = {"queued": "W kolejce", "ready": "Gotowa", "scanning": "Skanowanie",
            "error": "Błąd", "cancelled": "Przerwana"}
PROCESS = {"positive": "Pozytyw / gotowy skan", "c41": "Negatyw C-41", "ecn2": "Negatyw ECN-2",
           "bw": "Negatyw czarno-biały"}
PROJECT_TYPE = [("Projekt Pracowni Pakon", "*.pakon")]


class Options(simpledialog.Dialog):
    """Small native form with named read-only choices or one multiline text field."""
    def __init__(self, parent, title, fields=(), multiline=None, literal_choices=False):
        self.literal_choices = literal_choices
        self.fields, self.multiline = fields, multiline
        super().__init__(parent, tr(title))

    def body(self, panel):
        panel.columnconfigure(0, weight=1)
        self.controls = []
        first = None
        for row, (label, choices) in enumerate(self.fields):
            ttk.Label(panel, text=tr(label)).grid(row=row * 2, column=0, sticky="w", padx=12, pady=(8, 3))
            combo = ttk.Combobox(panel, values=[v if self.literal_choices else tr(v) for v in choices.values()], state="readonly", width=39)
            combo.current(0)
            combo.grid(row=row * 2 + 1, column=0, sticky="ew", padx=12)
            self.controls.append((combo, list(choices)))
            first = first or combo
        if self.multiline:
            row = 2 * len(self.fields)
            ttk.Label(panel, text=tr(self.multiline)).grid(row=row, column=0, sticky="w", padx=12, pady=(7, 4))
            self.lines = tk.Text(panel, width=42, height=6, font="TkTextFont", wrap="none")
            self.lines.grid(row=row+1, column=0, padx=12, pady=4)
            first = self.lines
        return first

    def buttonbox(self):
        bar = ttk.Frame(self, padding=10)
        ttk.Button(bar, text=tr("Anuluj"), command=self.cancel).pack(side="right", padx=(6, 2))
        ttk.Button(bar, text=tr("Zatwierdź"), command=self.ok).pack(side="right")
        bar.pack(fill="x")
        self.bind("<Escape>", self.cancel)
        self.bind("<Control-Return>" if self.multiline else "<Return>", self.ok)

    def validate(self):
        if self.multiline and not self.lines.get("1.0", "end").strip():
            return False
        return True

    def apply(self):
        self.result = [keys[widget.current()] for widget, keys in self.controls]
        if self.multiline:
            self.result.append([line.strip() for line in self.lines.get("1.0", "end").splitlines() if line.strip()])


def setup_style(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    family = tkfont.nametofont("TkDefaultFont").actual("family")
    style.configure(".", font=(family, 10), background=PAPER, foreground=INK)
    style.configure("TFrame", background=PAPER)
    style.configure("TLabel", background=PAPER, foreground=INK)
    style.configure("Title.TLabel", font=(family, 20, "bold"), foreground=INK)
    style.configure("Section.TLabel", font=(family, 12, "bold"))
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Export.Horizontal.TProgressbar", background=GREEN, troughcolor="#dce4dc", thickness=10)
    style.configure("TButton", padding=(9, 5), background="#e8ece6", borderwidth=1)
    style.map("TButton", background=[("active", "#dce6dd"), ("pressed", "#d2ddd3")])
    style.configure("Accent.TButton", background=GREEN, foreground="white", borderwidth=0)
    style.map("Accent.TButton", background=[("disabled", "#83988c"), ("active", "#2a6d58")],
              foreground=[("disabled", "#e7ebe8"), ("!disabled", "white")])
    style.configure("Treeview", background="#ffffff", fieldbackground="#ffffff", rowheight=32, borderwidth=0)
    style.map("Treeview", background=[("selected", "#cfe5db")], foreground=[("selected", INK)])
    style.configure("Treeview.Heading", padding=(6, 6), font=(family, 10, "bold"), background="#e6ebe4")
    style.configure("TNotebook", borderwidth=0, tabmargins=(10, 4, 0, 0))
    style.configure("TNotebook.Tab", padding=(16, 8), background="#e4e9e2")
    style.map("TNotebook.Tab", background=[("selected", GREEN)], foreground=[("selected", "white")],
              padding=[("selected", (16, 8)), ("!selected", (16, 8))])


def _fit_window(work, frame_width, frame_height):
    left, top, right, bottom = work
    available_w, available_h = right - left, bottom - top
    width = max(1, min(1200, available_w - frame_width - 24))
    height = max(1, min(820, available_h - frame_height - 24))
    x = left + (available_w - width - frame_width) // 2
    y = top + (available_h - height - frame_height) // 2
    return width, height, x, y


def _initial_geometry(root):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                        ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

        user = ctypes.windll.user32
        user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user.MonitorFromWindow.restype = wintypes.HMONITOR
        user.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MonitorInfo)]
        hwnd = root.winfo_id()
        monitor = user.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        info, frame = MonitorInfo(ctypes.sizeof(MonitorInfo)), wintypes.RECT()
        # All three measurements use the Tk thread's native DPI context, including
        # the virtualized 96-DPI coordinates of the packaged Windows application.
        base_args = (ctypes.byref(frame), 0x00CF0000, True, 0)  # WS_OVERLAPPEDWINDOW and native menu
        if hasattr(user, "AdjustWindowRectExForDpi"):
            user.GetDpiForWindow.argtypes = [wintypes.HWND]
            user.AdjustWindowRectExForDpi.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD,
                                                      wintypes.BOOL, wintypes.DWORD, wintypes.UINT]
            measured = user.AdjustWindowRectExForDpi(*base_args, user.GetDpiForWindow(hwnd) or 96)
        else:
            measured = user.AdjustWindowRectEx(*base_args)
        if measured and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            r = info.work
            width, height, x, y = _fit_window((r.left, r.top, r.right, r.bottom),
                                              frame.right - frame.left, frame.bottom - frame.top)
            root.minsize(min(810, width), min(550, height))
            root.geometry(f"{width}x{height}+{x}+{y}")
            return
    width, height = min(1200, root.winfo_screenwidth()-40), min(820, root.winfo_screenheight()-90)
    root.minsize(min(810, width), min(550, height))
    root.geometry(f"{width}x{height}")


class Desktop:
    def __init__(self, root, station):
        self.root, self.station = root, station
        self.page = "project"
        self.closed = self.wait_close = False
        self.pending = 0
        self.checking = False
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Pracownia")
        self.monitor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Monitor")
        self.events = SimpleQueue()
        self.state = station.state()
        self.pending_exports = 0
        previous = self.state.get("exportProgress") or {}
        self.export_seen = (previous.get("id"), previous.get("status"))
        self.export_terminal_until = 0
        self.roll_signature = self.recent_signature = None
        self.cover_key = None
        self.cover_image = None
        self.monitor_tick = 0
        self.last_message = tk.StringVar(value=tr("Gotowe"))
        self.project_name = tk.StringVar()
        self.locale_choice = tk.StringVar(value=current_language())
        self.next_language = None
        self.shortcuts = {}
        root.title("Pracownia Pakon")
        _initial_geometry(root)
        setup_style(root)
        self._build_views()
        root.protocol("WM_DELETE_WINDOW", self.close)
        if sys.platform == "darwin":
            root.createcommand("tk::mac::Quit", self.close)
        self.refresh()
        self._timer = root.after(100, self._tick)

    def _build_views(self):
        root = self.root
        root.tk.call("package", "require", "msgcat")
        root.tk.call("::msgcat::mclocale", current_language())
        self._menu()
        self._header()
        self.notebook = ttk.Notebook(root)
        self.tabs = {key: ttk.Frame(self.notebook) for key in VIEWS}
        for key, frame in self.tabs.items():
            self.notebook.add(frame, text=tr(VIEWS[key]))
        status = ttk.Frame(root, padding=(12, 4))
        status.pack(side="bottom", fill="x")
        status.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(status, textvariable=self.last_message, style="Muted.TLabel")
        self.status_label.grid(row=0, column=0, sticky="ew")
        self.export_strip = ttk.Frame(status)
        self.export_strip.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.export_strip.grid_remove()
        self.export_label = ttk.Label(self.export_strip)
        self.export_label.pack(side="left", padx=(0, 10))
        self.export_bar = ttk.Progressbar(self.export_strip, length=180, style="Export.Horizontal.TProgressbar")
        self.export_bar.pack(side="left")
        self.export_display = None
        ttk.Button(status, text=tr("Dziennik"), command=self.show_log).grid(row=0, column=1, sticky="e")
        self.notebook.pack(fill="both", expand=True)
        self._project_page()
        self.frames = FramesUI(self, self.tabs["sheet"], self.tabs["edit"])
        self.scanner_ui = ScannerUI(self, self.tabs["scanner"])
        self.notebook.bind("<<NotebookTabChanged>>", self._tab_changed)

    def change_language(self, code):
        if code == current_language():
            self.next_language = None
            self.locale_choice.set(code)
            return
        if self.pending:
            self.next_language = code
            return
        page = self.page
        snapshot = self.frames.capture_view()
        try:
            save_preference(self.station.storage, code)
        except OSError as error:
            self.locale_choice.set(current_language())
            messagebox.showerror("Pracownia Pakon", tr("Nie udało się zapisać ustawienia języka.") + " " + str(error), parent=self.root)
            return
        self.locale_choice.set(code)
        self.station.localize_defaults()
        self.frames.close()
        for sequence, token in self.shortcuts.items():
            self.root.unbind(sequence, token)
        self.shortcuts.clear()
        self.root.configure(menu="")
        for widget in self.root.winfo_children():
            widget.destroy()
        self.roll_signature = self.recent_signature = self.cover_key = None
        self.last_message.set(tr("Gotowe"))
        self._build_views()
        self.view(page)
        self.frames.restore_view(snapshot)

    def _menu(self):
        bar = tk.Menu(self.root)
        def menu(title):
            m = tk.Menu(bar, tearoff=False)
            bar.add_cascade(label=tr(title), menu=m)
            return m
        if sys.platform == "darwin":
            apple = tk.Menu(bar, name="apple", tearoff=False)
            bar.add_cascade(menu=apple)
            apple.add_command(label=tr("Pracownia Pakon — informacje"), command=lambda: messagebox.showinfo(
                "Pracownia Pakon", "Pracownia Pakon 1.5.4", parent=self.root))
        file = menu("Plik")
        mod = "Command" if sys.platform == "darwin" else "Control"
        def action(label, command, key=None):
            accel = (("⌘" if mod == "Command" else "Ctrl+") + key.upper()) if key else ""
            file.add_command(label=tr(label), command=command, accelerator=accel)
            if key:
                sequence = "<" + mod + "-" + key + ">"
                self.shortcuts[sequence] = self.root.bind(sequence, lambda e: (command(), "break")[1])
        action("Nowy projekt", lambda: self.replace_project(), "n")
        action("Otwórz projekt…", self.open_dialog, "o")
        self.recent_menu = tk.Menu(file, tearoff=False)
        file.add_cascade(label=tr("Ostatnie projekty"), menu=self.recent_menu)
        action("Zapisz projekt", self.save, "s")
        action("Zapisz jako…", lambda: self.save(as_new=True))
        action("Zmień nazwę projektu…", self.rename_project)
        file.add_separator()
        action("Importuj do rolki…", self.import_images, "i")
        action("Eksportuj…", self.export_dialog, "e")
        file.add_separator()
        action("Zamknij", self.close, "q")
        roll = menu("Rolka")
        for label, fn in (("Dodaj rolki…", self.add_rolls), ("Zmień nazwę…", self.rename_roll),
                          ("Przesuń wyżej", lambda: self.move_roll(-1)), ("Przesuń niżej", lambda: self.move_roll(1)),
                          ("Połącz rolki…", self.merge_rolls), ("Usuń z projektu…", self.remove_roll)):
            roll.add_command(label=tr(label), command=fn)
        frame_menu = menu("Klatka")
        for label, fn in (("Poprzednia", lambda: self.frames.step(-1)), ("Następna", lambda: self.frames.step(1)),
                          ("Powiększenie 1:1", lambda: self.frames.toggle_zoom()),
                          ("Obróć w lewo", lambda: self.frames.rotate(-90)), ("Obróć w prawo", lambda: self.frames.rotate(90)),
                          ("Kadruj…", lambda: self.frames.crop()), ("Eksportuj klatkę…", lambda: self.frames.export_current())):
            frame_menu.add_command(label=tr(label), command=lambda f=fn: self._frame_command(f))
        views = menu("Widok")
        for i, (name, label) in enumerate(VIEWS.items(), 1):
            views.add_command(label=tr(label), accelerator="F" + str(i), command=lambda n=name: self.view(n))
            sequence = "<F" + str(i) + ">"
            self.shortcuts[sequence] = self.root.bind(sequence, lambda e, n=name: self.view(n))
        views.add_separator()
        views.add_command(label=tr("Dziennik pracy"), command=self.show_log)
        languages = menu(tr("Język") + (" / Language" if current_language() != "en" else ""))
        for code, name in LANGUAGES.items():
            languages.add_radiobutton(label=name, value=code, variable=self.locale_choice,
                                      command=lambda c=code: self.root.after_idle(lambda: self.change_language(c)))
        self.root.configure(menu=bar)

    def _frame_command(self, command):
        if self.state["frames"]:
            self.view("edit")
            command()
        else:
            self.message("Bieżąca rolka nie ma jeszcze klatek.")

    def _header(self):
        head = tk.Frame(self.root, background=INK, padx=15, pady=9)
        head.pack(fill="x")
        family = tkfont.nametofont("TkDefaultFont").actual("family")
        mark = Path(__file__).with_name("web") / "brand-mark.png"
        self.mark = tk.PhotoImage(file=str(mark)).subsample(3, 3)
        tk.Label(head, image=self.mark, background=INK).pack(side="left", padx=(0, 9))
        tk.Label(head, text="Pracownia Pakon", background=INK, foreground="#f2f4e9",
                 font=(family, 17, "bold")).pack(side="left")
        tk.Label(head, text=" / ", background=INK, foreground="#a1b3a5").pack(side="left", padx=5)
        tk.Label(head, textvariable=self.project_name, anchor="w", background=INK,
                 foreground="#d5e0d4", width=4).pack(side="left", fill="x", expand=True)
        self.scanner_light = ScannerLight(head, command=self.show_scanner_monitor)
        self.scanner_light.widget.pack(side="left", padx=(5, 0))
        ttk.Button(head, text=tr("Importuj…"), command=self.import_images).pack(side="left", padx=(8, 5))
        ttk.Button(head, text=tr("Eksportuj…"), style="Accent.TButton", command=self.export_dialog).pack(side="left")

    def show_scanner_monitor(self):
        self.view("scanner")
        self.scanner_ui.monitor_tabs.select(self.scanner_ui.monitor_page)

    def _project_page(self):
        pane = ttk.Frame(self.tabs["project"], padding=(20, 14))
        pane.pack(expand=True, fill="both")
        heading = ttk.Frame(pane)
        heading.pack(fill="x", pady=(0, 12))
        ttk.Label(heading, text=tr("Rolki w projekcie"), style="Title.TLabel").pack(side="left")
        ttk.Button(heading, text=tr("Dodaj rolki…"), style="Accent.TButton", command=self.add_rolls).pack(side="right")
        footer = ttk.Frame(pane, padding=(0, 5, 0, 0))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text=tr("Zapisz projekt"), command=self.save).pack(side="right")
        self.file_info = ttk.Label(footer, style="Muted.TLabel", anchor="w", width=1)
        self.file_info.pack(side="left", fill="x", expand=True)
        body = ttk.Panedwindow(pane, orient="horizontal")
        body.pack(expand=True, fill="both")
        left, right = ttk.Frame(body), ttk.Frame(body, padding=(14, 0, 0, 0))
        body.add(left, weight=3); body.add(right, weight=1)
        tree_frame = ttk.Frame(left)
        tree_frame.pack(expand=True, fill="both")
        self.rolls = ttk.Treeview(tree_frame, columns=("name", "frames", "state"), show="headings", selectmode="browse", height=7)
        for key, label, width, minimum in (("name", "Nazwa rolki", 220, 100), ("frames", "Klatki", 64, 46), ("state", "Stan", 94, 65)):
            self.rolls.heading(key, text=tr(label), anchor="w")
            self.rolls.column(key, width=width, minwidth=minimum, stretch=(key == "name"))
        scroll = ttk.Scrollbar(tree_frame, command=self.rolls.yview)
        self.rolls.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.rolls.pack(fill="both", expand=True)
        self.rolls.bind("<<TreeviewSelect>>", self._roll_selected)
        self.rolls.bind("<Double-1>", lambda e: self.view("sheet"))
        self.rolls.bind("<Return>", lambda e: self.view("sheet"))
        bar = ttk.Frame(left); bar.pack(fill="x", pady=6)
        for label, fn in (("Zmień nazwę", self.rename_roll), ("↑", lambda: self.move_roll(-1)),
                          ("↓", lambda: self.move_roll(1)), ("Połącz…", self.merge_rolls), ("Usuń…", self.remove_roll)):
            ttk.Button(bar, text=tr(label), width=3 if label in ("↑", "↓") else None, command=fn).pack(side="left", padx=(0, 3))
        self.cover = tk.Label(right, text=tr("Brak klatek"), background="#27372f", foreground="#e7eddf",
                              width=25, height=10, cursor="hand2")
        from PIL import Image, ImageOps
        picture = Path(__file__).with_name("web") / "film-cassette.webp"
        with Image.open(picture) as film, BytesIO() as data:
            ImageOps.fit(film, (260, 150), centering=(.88, .5)).save(data, "PNG")
            self.roll_art = tk.PhotoImage(data=data.getvalue(), format="png")
        self.cover.pack(fill="x", expand=False)
        self.cover.bind("<Button-1>", lambda e: self.view("sheet"))
        self.active_title = ttk.Label(right, text="", style="Section.TLabel", wraplength=230)
        self.active_title.pack(fill="x", pady=(12, 1))
        self.count_label = ttk.Label(right, style="Muted.TLabel")
        self.count_label.pack(fill="x", pady=(0, 10))
        ttk.Button(right, text=tr("Otwórz stykówkę"), command=lambda: self.view("sheet")).pack(fill="x", pady=2)
        ttk.Button(right, text=tr("Ustaw skan"), style="Accent.TButton", command=lambda: self.view("scanner")).pack(fill="x", pady=2)

    def _roll_selected(self, _event):
        selected = self.rolls.selection()
        if selected and selected[0] != self.state["activeRollId"]:
            self.select_roll(selected[0])

    def select_roll(self, roll_id, done=None):
        try:
            self.station.manage_roll("select", {"id": roll_id})
            self.refresh()
            if done:
                done(None)
        except (ValueError, KeyError) as error:
            self.message(str(error))

    def message(self, text):
        self.last_message.set(translate_message(text))

    def run(self, action, done=None, *, exporting=False):
        if self.closed or self.wait_close:
            return
        self.pending += 1
        if exporting:
            self.pending_exports += 1
            previous = self.station.export_progress() or {}
            self.export_seen = (previous.get("id"), previous.get("status"))
            self.export_terminal_until = 0
            self._show_export_progress(previous)
        kind = "export" if exporting else "action"
        self.pool.submit(action).add_done_callback(lambda future: self.events.put((kind, future, done)))

    def _show_export_progress(self, progress):
        progress = progress or {}
        status = progress.get("status")
        seen = (progress.get("id"), status)
        if seen != self.export_seen:
            self.export_seen = seen
            self.export_terminal_until = time.monotonic() + 2 if status in ("done", "error") else 0
        completed, total = progress.get("completed", 0), progress.get("total", 0)
        mode, label = "determinate", None
        if status == "running":
            label = tr("Eksport · klatki: {count}/{total}", count=completed, total=total)
            if completed == 0:
                mode = "indeterminate"
            elif completed == total:
                label, mode = tr("Zapisywanie plików eksportu…"), "indeterminate"
        elif self.pending_exports:
            label, mode = tr("Przygotowywanie eksportu…"), "indeterminate"
        elif time.monotonic() < self.export_terminal_until:
            label = tr("Eksport zakończony · {count}/{total}", count=completed, total=total) if status == "done" else tr("Błąd eksportu")
        display = (label, mode, completed, total) if label else None
        if display == self.export_display:
            return
        if self.export_display and self.export_display[1] == "indeterminate" and (not label or mode != "indeterminate"):
            self.export_bar.stop()
        if label:
            self.export_label.configure(text=label)
            self.export_bar.configure(mode=mode)
            if mode == "determinate":
                self.export_bar.configure(maximum=max(1, total), value=completed)
            elif not self.export_display or self.export_display[1] != "indeterminate":
                self.export_bar.configure(maximum=100, value=0)
                self.export_bar.start(40)
            self.status_label.grid_remove()
            self.export_strip.grid()
        else:
            self.export_strip.grid_remove()
            self.status_label.grid()
        self.export_display = display

    def _tick(self):
        if self.closed:
            return
        while not self.events.empty():
            kind, future, callback = self.events.get()
            action = kind in ("action", "export")
            if action:
                self.pending -= 1
            if kind == "export":
                self.pending_exports -= 1
            if kind == "monitor":
                self.checking = False
            try:
                value = future.result()
                if action:
                    self.refresh()
                if callback:
                    callback(value)
            except Exception as error:
                self.message(str(error))
                if action:
                    messagebox.showerror("Pracownia Pakon", translate_message(error), parent=self.root)
            if self.closed:
                return
        self._show_export_progress(self.station.export_progress())
        self.monitor_tick += 1
        if self.next_language and not self.pending:
            code, self.next_language = self.next_language, None
            self.change_language(code)
        if self.monitor_tick % 10 == 0:
            self.refresh()
        if self.wait_close and not self.station.scanning and not self.pending:
            self.wait_close = False
            self.close()
        if self.closed:
            return
        if self.monitor_tick % 50 == 1 and not self.checking and not self.wait_close:
            self.checking = True
            self.monitor.submit(self.station.refresh).add_done_callback(lambda f: self.events.put(("monitor", f, None)))
        self._timer = self.root.after(100, self._tick)

    def view(self, name):
        if name in self.tabs:
            self.page = name
            self.notebook.select(self.tabs[name])
            self.refresh()

    def _tab_changed(self, _event):
        current = self.notebook.select()
        self.page = next((name for name, widget in self.tabs.items() if str(widget) == current), "project")
        self.refresh()

    def refresh(self):
        if self.closed or not self.station.lock.acquire(blocking=False):
            return
        try:
            state = self.state = self.station.state()
        finally:
            self.station.lock.release()
        self.project_name.set(state["projectName"])
        self.root.title(("• " if state["dirty"] else "") + state["projectName"] + " — Pracownia Pakon")
        sig = [(r["id"], r["name"], r["frameCount"], r["status"]) for r in state["rolls"]]
        active = state["activeRollId"]
        if self.roll_signature != sig:
            old = set(self.rolls.get_children())
            for i, (key, name, count, status) in enumerate(sig):
                values = (name, count, tr(STATUSES.get(status, status)))
                if key in old:
                    self.rolls.item(key, values=values); self.rolls.move(key, "", i); old.remove(key)
                else:
                    self.rolls.insert("", i, iid=key, values=values)
            for key in old:
                self.rolls.delete(key)
            self.roll_signature = sig
        if self.rolls.selection() != (active,):
            self.rolls.selection_set(active); self.rolls.see(active)
        roll = next(r for r in state["rolls"] if r["id"] == active)
        self.active_title.configure(text=roll["name"])
        self.count_label.configure(text=tr("Klatki: {count}    Wybrane: {picked}", count=roll["frameCount"], picked=roll["pickedCount"]))
        self.file_info.configure(text=(tr("Niezapisane zmiany") + "   ·   " if state["dirty"] else "") + (state["projectPath"] or tr("Projekt bez pliku")))
        recent = [(item["name"], item["path"]) for item in state["recentProjects"]]
        if recent != self.recent_signature:
            self.recent_menu.delete(0, "end")
            for name, path in recent:
                self.recent_menu.add_command(label=name + "  —  " + path, command=lambda p=path: self.replace_project(p))
            if not recent:
                self.recent_menu.add_command(label=tr("Brak ostatnich projektów"), state="disabled")
            self.recent_signature = recent
        key = (roll["coverFrameId"], roll["coverRevision"])
        if self.page == "project" and key != self.cover_key:
            self.cover_key = key
            self.cover_image = None
            self.cover.configure(image=self.roll_art, text="", width=250, height=150)
            if key[0]:
                def set_cover(data):
                    if self.cover_key == key:
                        self.cover_image = tk.PhotoImage(data=data, format="png", master=self.root)
                        self.cover.configure(image=self.cover_image, text="", width=230, height=150)
                self.monitor.submit(self.station.preview, key[0], 220).add_done_callback(
                    lambda f: self.events.put(("cover", f, set_cover)))
        self.frames.refresh(state)
        self.scanner_ui.refresh(state)

    def rename_project(self):
        value = simpledialog.askstring(tr("Nazwa projektu"), tr("Nazwa projektu"), initialvalue=self.state["projectName"], parent=self.root)
        if value:
            self.run(lambda: self.station.rename_project(value))

    def _proceed(self, action):
        if self.pending:
            self.message("Poczekaj na zakończenie bieżącej operacji.")
            return
        if self.state["dirty"]:
            choice = messagebox.askyesnocancel(tr("Zmiany w projekcie"), tr("Zapisać zmiany w projekcie przed kontynuowaniem?"), parent=self.root)
            if choice is None:
                return
            if choice:
                self.save(done=lambda _path: action())
                return
        action()

    def replace_project(self, path=None):
        self._proceed(lambda: self.run(lambda: self.station.open(path) if path else self.station.reset(),
                                       lambda _: self.view("project")))

    def open_dialog(self):
        path = filedialog.askopenfilename(parent=self.root, title=tr("Otwórz projekt"), filetypes=[(tr(label), ext) for label, ext in PROJECT_TYPE])
        if path:
            self.replace_project(path)

    def save(self, as_new=False, done=None):
        path = self.state["projectPath"] if not as_new else None
        if not path:
            path = filedialog.asksaveasfilename(parent=self.root, title=tr("Zapisz projekt"), filetypes=[(tr(label), ext) for label, ext in PROJECT_TYPE],
                                                defaultextension=".pakon", initialfile=self.state["projectName"] + ".pakon")
        if path:
            self.run(lambda: self.station.save(path), done or (lambda value: self.message(tr("Zapisano {path}", path=value))))

    def add_rolls(self):
        names = Options(self.root, "Dodaj rolki", multiline="Nazwy rolek, każda w osobnym wierszu").result
        if names:
            self.run(lambda: self.station.manage_roll("add", {"names": names[0]}))

    def rename_roll(self):
        active = self.state["activeRollId"]
        name = simpledialog.askstring(tr("Nazwa rolki"), tr("Nazwa rolki"), initialvalue=self.state["name"], parent=self.root)
        if name:
            self.run(lambda: self.station.manage_roll("rename", {"id": active, "name": name}))

    def move_roll(self, direction):
        ids = [r["id"] for r in self.state["rolls"]]
        idx = ids.index(self.state["activeRollId"])
        dest = idx + direction
        if 0 <= dest < len(ids):
            ids[idx], ids[dest] = ids[dest], ids[idx]
            self.run(lambda: self.station.manage_roll("order", {"ids": ids}))

    def remove_roll(self):
        target = self.state["activeRollId"]
        if messagebox.askyesno(tr("Usuń rolkę z projektu"), tr("Usunąć rolkę „{name}” z tego projektu?", name=self.state["name"]), parent=self.root):
            self.run(lambda: self.station.manage_roll("remove", {"id": target}))

    def merge_rolls(self):
        target = self.state["activeRollId"]
        choices = {r["id"]: f'{i+1}. {r["name"]}' for i, r in enumerate(self.state["rolls"]) if r["id"] != target}
        if not choices:
            self.message("Do połączenia potrzebne są dwie rolki w projekcie.")
            return
        selected = Options(self.root, "Połącz rolki", [(tr("Dołącz do „{name}”", name=self.state["name"]), choices)], literal_choices=True).result
        if selected:
            self.run(lambda: self.station.merge_rolls({"targetId": target, "sourceId": selected[0]}))

    def import_images(self):
        active = self.state["activeRollId"]
        paths = filedialog.askopenfilenames(parent=self.root, title=tr("Importuj do rolki „{name}”", name=self.state["name"]),
            filetypes=[(tr("Obrazy i skany"), " ".join("*" + x for x in sorted(IMAGE_TYPES))), (tr("Wszystkie pliki"), "*")])
        if not paths:
            return
        choices = Options(self.root, "Importuj skany", [
            ("Rodzaj obrazów", {"frames": "Osobne klatki", "strip": "Paski do podziału"}),
            ("Format klatek na pasku", {"auto": "Wykryj automatycznie", "full": "Pełna klatka", "half": "Półklatka", "xpan": "Panorama XPan"}),
            ("Materiał", PROCESS)]).result
        if choices:
            data = dict(paths=list(paths), rollId=active, mode=choices[0], format=choices[1], film=choices[2])
            self.run(lambda: self.station.import_images(data), lambda _: self.view("sheet"))

    def export_dialog(self):
        scopes = {"project": "Cały projekt", "roll": "Aktywna rolka"}
        if self.page == "edit":
            scopes = {"frame": "Otwarta klatka", **scopes}
        elif self.page == "sheet":
            scopes = {"selection": "Zaznaczone klatki", "roll": "Aktywna rolka", "project": "Cały projekt"}
        scope = Options(self.root, "Eksport skanów", [("Zakres eksportu", scopes)]).result
        if not scope:
            return
        if scope[0] == "selection":
            self.frames.export_selected()
        elif scope[0] == "frame":
            self.frames.export_current()
        else:
            ids = None if scope[0] == "project" else [f["id"] for f in self.state["frames"]]
            self.export_frames(ids, project=scope[0] == "project")

    def export_frames(self, ids, project=False):
        if (ids is not None and not ids) or not self.state["totalFrames"]:
            self.message("Wybierz klatki do eksportu.")
            return
        active = self.state["activeRollId"]
        options = Options(self.root, "Format eksportu", [
            ("Format", {"tiff": "TIFF 16-bitowy", "jpeg": "JPEG 8-bitowy"}),
            ("Numeracja", {"order": "Kolejność w rolce", "edge": "Numer z krawędzi filmu (DX)"})]).result
        if not options:
            return
        folder = filedialog.askdirectory(parent=self.root, title=tr("Folder na wyeksportowane klatki"), mustexist=True)
        if not folder:
            return
        data = dict(directory=folder, format=options[0], numbering=options[1], rollId=active)
        if ids is not None:
            data["ids"] = list(ids)
        self.run(lambda: self.station.export_project(data) if project else self.station.export(data),
                 lambda result: self.message(tr("Wyeksportowano klatki do {path}", path=result["folder"] if project else folder)),
                 exporting=True)

    def show_log(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("Dziennik pracy")
        view = tk.Text(dlg, width=90, height=20, wrap="word")
        view.pack(fill="both", expand=True)
        view.insert("1.0", "\n".join(f'{item["time"]}   {translate_message(item["message"])}' for item in self.state["log"]))
        view.configure(state="disabled"); view.see("end")
        ttk.Button(dlg, text=tr("Zamknij"), command=dlg.destroy).pack(anchor="e", padx=8, pady=5)

    def close(self):
        if self.closed:
            return
        if self.station.scanning:
            if messagebox.askyesno(tr("Trwa skanowanie"), tr("Zatrzymać skanowanie i zamknąć okno po zakończeniu przebiegu?"), parent=self.root):
                self.station.cancel()
                self.wait_close = True
            return
        self._proceed(self._destroy)

    def _destroy(self):
        self.closed = True
        self.root.after_cancel(self._timer)
        self.frames.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.monitor.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def launch(station):
    root = tk.Tk(className="PracowniaPakon")
    root.tk.call("tk", "appname", "Pracownia Pakon")
    if sys.platform == "win32":
        icon = Path(__file__).with_name("app.ico")
        if icon.is_file():
            root.iconbitmap(str(icon))
    Desktop(root, station)
    root.mainloop()

