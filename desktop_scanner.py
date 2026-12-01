"""Native Pakon acquisition controls. Only explicit button actions start a scanner operation."""
import re
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from film_project import DEFAULT_RECIPE
from language import tr, translate_message
from scan_route import effective_driver, driver_problem
from scanner_monitor import scanner_light_state, scanner_notices


CHOICES = {
    "driverMode": {"auto": "Automatyczny wybór sterownika", "tlx": "Bezpośrednio przez sterownik",
                   "demo": "TLXClientDemo · nowa sesja", "demo-existing": "TLXClientDemo · otwarta sesja"},
    "film": {"c41": "Negatyw kolorowy C-41", "ecn2": "Negatyw kinowy ECN-2",
             "bw": "Czarno-biały srebrowy", "bw_c41": "Czarno-biały C-41", "positive": "Pozytyw"},
    "film_format": {"35mm": "35 mm", "aps": "APS · pasek", "aps_cartridge": "Kaseta APS"},
    "resolution": {base: f"{base}Base" for base in (16, 8, 4)},
    "output": {"lab": "Kolor laboratoryjny · 8-bit", "raw16": "Dane liniowe · 16-bit"},
    "expectedFrames": {0: "Automatycznie", **{n: str(n) for n in (12, 24, 36, *range(1, 73))}},
    "autoExport": {None: "Wyłączony", "jpeg": "JPEG · 8-bit", "tiff": "TIFF · 16-bit"},
}
STATUS = {"queued": "Do skanowania", "ready": "Gotowa", "error": "Błąd", "cancelled": "Przerwana",
          "scanning": "Skanowanie"}
LIGHTS = {
    "offline": ("Brak połączenia", "#737d79"),
    "unknown": ("Stan nieznany", "#737d79"),
    "preparing": ("Przygotowywanie", "#e7ae29"),
    "cold": ("Czeka na uruchomienie", "#e7ae29"),
    "warming": ("Rozgrzewanie", "#e7ae29"),
    "ready": ("Gotowy", "#29925b"),
    "scanning": ("Skanowanie", "#277ed2"),
    "saving": ("Zapisywanie", "#277ed2"),
    "processing": ("Przetwarzanie", "#277ed2"),
    "buffered": ("Klatki do odbioru", "#e7ae29"),
    "warning": ("Wymaga uwagi", "#e7ae29"),
    "error": ("Błąd", "#ce4440"),
}


class ScannerLight:
    def __init__(self, parent, command=None):
        self.images = {}
        self.code = None
        self.command = command
        if command:
            self.widget = ttk.Button(parent, compound="left", command=command, takefocus=True)
        else:
            self.widget = ttk.Label(parent, compound="left", style="Section.TLabel")
        self.set("unknown")

    def set(self, code):
        if code == self.code:
            return
        self.code = code
        label, color = LIGHTS[code]
        if color not in self.images:
            image = tk.PhotoImage(master=self.widget, width=17, height=14)
            for y, inset in enumerate((5, 3, 2, 1, 1, 0, 0, 0, 0, 1, 1, 2, 3, 5)):
                image.put(color, to=(inset, y, 14-inset, y+1))
            self.images[color] = image
        title = tr("Skaner · {state}", state=tr(label)) if self.command else tr(label)
        self.widget.configure(image=self.images[color], text=title)


def clean_monitor(text):
    text = re.sub(r"\b\d+(?:[.,]\d+)?\s*%", "", str(text or ""))
    return re.sub(r"\(\s*\)", "", text).strip()


def operator_message(value):
    text = str(value or "")
    if re.fullmatch(r"Zapis klatek:\s*\d+(?:[.,]\d+)?%\.", text):
        return tr("Zapisywanie zdjęć.")
    clean = clean_monitor(text)
    native = {"scanning": "Skanowanie", "saving": "Zapisywanie", "ready": "Gotowy", "idle": "Bezczynny",
              "scan warnings": "Ostrzeżenia skanowania", "initializing": "Inicjalizacja",
              "lamp warm up": "Rozgrzewanie", "initializing scanner": "Przygotowywanie"}
    return tr(native[clean.casefold()]) if clean.casefold() in native else translate_message(clean)


def monitor(state):
    device, oem = state.get("scanner", {}), state.get("oem", {})
    connected = device.get("connected") or oem.get("connected")
    model = ", ".join(filter(None, (d.get("model") or d.get("name") for d in device.get("devices", []))))
    phase = scanner_light_state(state)
    rows = [("Połączenie USB", model or tr("Połączono" if connected else "Brak urządzenia"))]
    if oem.get("open"):
        for title, field, unit, status in (("Grupa skanowania", "scanRolls", "Rolki", "scanText"),
                                          ("Grupa zapisu", "bufferFrames", "Klatki", "saveText")):
            count = oem.get(field)
            parts = [f"{tr(unit)}: {count}"] if type(count) is int and count >= 0 else []
            parts.append(operator_message(oem.get(status)))
            rows.append((title, " · ".join(filter(None, parts)) or "—"))
    if state.get("warmSession"):
        rows.append(("Sesja skanera", tr("Otwarta")))
    notice = "\n".join(operator_message(value) for value in scanner_notices(state))
    for title, value in (("Sterownik", device.get("message")), ("Informacja", notice), ("Ostrzeżenie", oem.get("warning")),
                         ("Panel producenta", oem.get("message")), ("Ostatni błąd operacji", state.get("scanError"))):
        value = operator_message(value)
        if value and not any(existing == value for _, existing in rows):
            rows.append((title, value))
    return tr(LIGHTS[phase][0]), "\n\n".join(f"{tr(k)}\n{v}" for k, v in rows)


def enable(widget, allowed):
    widget.state(["!disabled" if allowed else "disabled"])


def scroll_text(parent):
    box = ttk.Frame(parent)
    text = tk.Text(box, width=17, height=3, relief="flat", wrap="word", padx=8, pady=6,
                   background="#f7f8f5", foreground="#24372d", font="TkDefaultFont", state="disabled")
    bar = ttk.Scrollbar(box, command=text.yview)
    text.configure(yscrollcommand=bar.set)
    text.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")
    box.pack(fill="both", expand=True, pady=4)
    return text


def display(widget, value, tail=False):
    if getattr(widget, "_last_content", None) == value:
        return
    position = widget.yview()
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", value)
    widget.configure(state="disabled")
    widget._last_content = value
    if tail and position[1] >= 0.99:
        widget.see("end")
    else:
        widget.yview_moveto(position[0])


class ScannerUI:
    def __init__(self, app, parent):
        self.app, self.state, self.roll = app, {}, {}
        self.variables, self.controls = {}, {}
        self.roll_ids, self.pending = [], {}
        self.recipe_key = None
        self.queue_rows = None
        self.starting = False
        self.undoing = False
        self.saving_keep_warm = False
        self.start_error = None
        self.log_mark = ()
        view = ttk.Frame(parent, padding=(12, 6))
        view.pack(fill="both", expand=True)
        view.columnconfigure(0, weight=3, uniform="area")
        view.columnconfigure(1, weight=2, uniform="area")
        view.rowconfigure(2, weight=1)
        header = ttk.Frame(view)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        header.columnconfigure(0, weight=1)
        self.header_title = ttk.Label(header, text=tr("Skaner"), style="Title.TLabel")
        self.header_title.grid(row=0, column=0, sticky="w")
        self.undo = ttk.Button(header, text=tr("Cofnij ostatni skan"), command=self._undo_scan)
        self.undo.grid(row=0, column=1, sticky="e", padx=(0, 6))
        self.reconnect = ttk.Button(header, text=tr("Odśwież połączenie"), command=lambda: app.run(app.station.refresh))
        self.reconnect.grid(row=0, column=2, sticky="e")
        header.bind("<Configure>", lambda event: self._layout_header(event.width))
        strip = ttk.Frame(view)
        strip.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 7))
        ttk.Label(strip, text=tr("Rolka docelowa")).pack(side="left", padx=(0, 9))
        self.target = ttk.Combobox(strip, state="readonly", width=28)
        self.target.pack(side="left", fill="x", expand=True)
        self.target.bind("<<ComboboxSelected>>", self._target_selected)
        self.next_button = ttk.Button(strip, text=tr("Następna klisza"), command=self._next_roll)
        self.next_button.pack(side="left", padx=(6, 0))

        left = ttk.Notebook(view)
        left.grid(row=2, column=0, sticky="nsew", padx=(0, 6))
        basic = ttk.Frame(left, padding=8)
        advanced = ttk.Frame(left, padding=(8, 4))
        left.add(basic, text=tr("Skan"))
        left.add(advanced, text=tr("Ustawienia zaawansowane"))
        basic.columnconfigure(1, weight=1)
        advanced.columnconfigure(1, weight=1)
        self._choice(basic, 0, "Materiał", "film")
        self._choice(basic, 1, "Format", "film_format")
        self._choice(basic, 2, "Rozdzielczość", "resolution")
        self._choice(basic, 3, "Zapis klatek", "output")
        self._choice(basic, 4, "Plan klatek", "expectedFrames")
        self._check(basic, 5, "Zażądaj korekcji podczerwienią (IR / ICE)", "ice")
        self.help = ttk.Label(basic, style="Muted.TLabel", wraplength=415, justify="left")
        self.help.grid(row=6, column=0, columnspan=2, sticky="ew", pady=5)
        self.count_note = ttk.Label(basic, wraplength=415, justify="left")
        self.count_note.grid(row=7, column=0, columnspan=2, sticky="ew", pady=5)
        self._choice(advanced, 0, "Obsługa skanera", "driverMode")
        self.transport = ttk.Label(advanced, wraplength=415, style="Muted.TLabel", justify="left")
        self.transport.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(1, 3))
        self.keep_warm_value = tk.BooleanVar(advanced)
        self.keep_warm = ttk.Checkbutton(advanced, text=tr("Podtrzymuj rozgrzanie między rolkami"),
                                         variable=self.keep_warm_value, command=self._save_keep_warm)
        self.keep_warm.grid(row=2, column=0, columnspan=2, sticky="w")
        self.keep_warm_note = ttk.Label(advanced, wraplength=415, style="Muted.TLabel", justify="left")
        self.keep_warm_note.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 2))
        self._check(advanced, 4, "Przewiduj ramki w pustych odcinkach (35 mm)", "gapFraming")
        self._check(advanced, 5, "Zapis seryjny do folderu", "batch")
        folder_row = ttk.Frame(advanced)
        folder_row.grid(row=6, column=0, columnspan=2, sticky="ew", pady=2)
        self.variables["batchDirectory"] = tk.StringVar(advanced)
        self.folder = ttk.Entry(folder_row, width=18, textvariable=self.variables["batchDirectory"])
        self.folder.pack(side="left", fill="x", expand=True)
        self.folder.bind("<FocusOut>", lambda _: self._changed() if self.variables["batch"].get() else None)
        self.folder.bind("<Return>", lambda _: self._changed())
        self.browse = ttk.Button(folder_row, text=tr("Wybierz folder…"), command=self._browse)
        self.browse.pack(side="left", padx=(4, 0))
        self._choice(advanced, 7, "Eksport po skanie", "autoExport")

        right = self.monitor_tabs = ttk.Notebook(view)
        right.grid(row=2, column=1, sticky="nsew")
        status = self.monitor_page = ttk.Frame(right, padding=6)
        queue = ttk.Frame(right, padding=4)
        journal = ttk.Frame(right, padding=4)
        technical = ttk.Frame(right, padding=8)
        for panel, name in [(status, "Monitor"), (queue, "Kolejka"), (journal, "Dziennik"), (technical, "Serwis")]:
            right.add(panel, text=tr(name))
        self.light = ScannerLight(status)
        self.phase = self.light.widget
        self.phase.pack(anchor="w", pady=3)
        explanation = ttk.Label(technical, text=tr("Panel TLXClientDemo służy do diagnostyki i obsługi bufora producenta."),
                                wraplength=250, justify="left")
        explanation.pack(anchor="w", fill="x", pady=(1, 6))
        technical.bind("<Configure>", lambda event: explanation.configure(wraplength=max(120, event.width-20)))
        self.oem_button = ttk.Button(technical, command=lambda: app.run(app.station.open_oem))
        self.oem_button.pack(fill="x", pady=2)
        self.import_area = ttk.Frame(status)
        self.import_area.pack(side="bottom", fill="x")
        self.import_button = ttk.Button(self.import_area, text=tr("Odbierz klatki z bufora"), command=self._import)
        self.readout = scroll_text(status)
        self.journal = scroll_text(journal)
        self.queue = ttk.Treeview(queue, columns=("state",), height=3, selectmode="browse", show="tree headings")
        self.queue.heading("#0", text=tr("Klisza"))
        self.queue.column("#0", width=100, minwidth=40)
        self.queue.heading("state", text=tr("Stan"))
        self.queue.column("state", width=96, minwidth=55)
        qscroll = ttk.Scrollbar(queue, command=self.queue.yview)
        self.queue.configure(yscrollcommand=qscroll.set)
        self.queue.pack(side="left", fill="both", expand=True)
        qscroll.pack(side="right", fill="y")
        self.queue.bind("<Double-1>", self._choose_queue)
        self.queue.bind("<Return>", self._choose_queue)

        actions = ttk.Frame(view)
        actions.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        actions.columnconfigure(3, weight=1)
        self.feedback = tk.StringVar(actions)
        self.notice = ttk.Label(actions, textvariable=self.feedback, wraplength=680, justify="left")
        self.notice.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 4))
        self.mode_button = ttk.Button(technical, command=self._use_oem)
        self.start = ttk.Button(actions, style="Accent.TButton", text=tr("Skanuj rolkę"), command=self._scan)
        self.start.grid(row=1, column=0, sticky="w")
        self.start_new = ttk.Button(actions, text=tr("Skanuj nową rolkę"), command=lambda: self._scan(new_roll=True))
        self.start_new.grid(row=1, column=1, sticky="w", padx=(5, 0))
        self.start_new.bind("<Double-Button-1>", lambda event: "break")
        self.cancel = ttk.Button(actions, text=tr("Przerwij"), command=self._cancel)
        self.cancel.grid(row=1, column=2, sticky="w", padx=5)
        self.sheet = ttk.Button(actions, text=tr("Stykówka"), command=lambda: app.view("sheet"))
        self.sheet.grid(row=1, column=3, sticky="e")
        actions.bind("<Configure>", lambda event: self._layout_actions(event.width))
        for pane, labels in ((basic, (self.help, self.count_note)), (advanced, (self.transport, self.keep_warm_note))):
            pane.bind("<Configure>", lambda event, labels=labels:
                      [label.configure(wraplength=max(140, event.width - 18)) for label in labels])

    def _layout_header(self, width):
        needed = 12 + sum(button.winfo_reqwidth() for button in (self.header_title, self.undo, self.reconnect))
        compact = width < needed
        self.undo.grid_configure(row=1 if compact else 0, column=0 if compact else 1,
                                 columnspan=3 if compact else 1, sticky="w" if compact else "e")

    def _layout_actions(self, width):
        self.notice.configure(wraplength=max(200, width - 16))
        needed = 15 + sum(button.winfo_reqwidth() for button in (self.start, self.start_new, self.cancel, self.sheet))
        compact = width < needed
        self.cancel.grid_configure(row=2 if compact else 1, column=0 if compact else 2,
                                   padx=0 if compact else 5, pady=(4, 0) if compact else 0)
        self.sheet.grid_configure(row=2 if compact else 1, pady=(4, 0) if compact else 0)

    def _choice(self, parent, row, label, name):
        ttk.Label(parent, text=tr(label)).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
        var = self.variables[name] = tk.StringVar(parent)
        widget = self.controls[name] = ttk.Combobox(parent, textvariable=var, values=[tr(value) for value in CHOICES[name].values()],
                                                    state="readonly", width=18)
        widget.grid(row=row, column=1, sticky="ew", pady=3)
        widget.bind("<<ComboboxSelected>>", lambda _: self._changed())

    def _check(self, parent, row, label, name):
        var = self.variables[name] = tk.BooleanVar(parent)
        widget = self.controls[name] = ttk.Checkbutton(parent, text=tr(label), variable=var, command=self._changed)
        widget.grid(row=row, column=0, columnspan=2, sticky="w", pady=3)

    def _target_selected(self, _):
        index = self.target.current()
        if not self.state.get("scanning") and 0 <= index < len(self.roll_ids):
            self.app.select_roll(self.roll_ids[index])

    def _choose_queue(self, _):
        choice = self.queue.selection()
        if choice and not self.state.get("scanning"):
            self.app.select_roll(choice[0])

    def _next_roll(self):
        rolls = self.state.get("rolls", [])
        index = next((i for i, r in enumerate(rolls) if r["id"] == self.roll.get("id")), -1)
        next_roll = next((r for r in (rolls[index + 1:] + rolls[:index + 1])
                          if r["id"] != self.roll.get("id") and r["status"] == "queued"), None)
        if next_roll and not self.state.get("scanning"):
            self.app.select_roll(next_roll["id"])

    def _browse(self):
        path = filedialog.askdirectory(parent=self.app.root, mustexist=True, title=tr("Folder na rolki i eksport"))
        if path:
            self.variables["batchDirectory"].set(path)
            self._changed()

    def _get(self, key):
        selected = self.variables[key].get()
        return next(value for value, label in CHOICES[key].items() if tr(label) == selected)

    def _set(self, key, value):
        self.variables[key].set(tr(CHOICES[key][value]))

    def _load(self, recipe):
        for key in CHOICES:
            value = recipe[key]
            self._set(key, None if key == "autoExport" and not value else value)
        for key in ("ice", "gapFraming", "batchDirectory"):
            self.variables[key].set(recipe[key])
        self.variables["batch"].set(bool(recipe["batchDirectory"]))

    def _payload(self):
        recipe = {key: self._get(key) for key in CHOICES}
        batch = self.variables["batch"].get()
        recipe.update(ice=self.variables["ice"].get(), gapFraming=self.variables["gapFraming"].get(),
                      batchDirectory=self.variables["batchDirectory"].get().strip() if batch else "")
        if not recipe["batchDirectory"]:
            recipe["autoExport"] = None
        return recipe

    def _changed(self):
        if not self.roll or self.state.get("scanning"):
            return
        self._rules()
        options = self._payload()
        roll_id = self.roll["id"]
        if self.pending.get(roll_id) == options or (roll_id not in self.pending
                and options == {**DEFAULT_RECIPE, **self.roll.get("scanSettings", {})}):
            return
        self.pending[roll_id] = options
        def persisted(_):
            if self.pending.get(roll_id) is options:
                self.pending.pop(roll_id, None)
        self.app.run(lambda: self.app.station.manage_roll("settings", {"id": roll_id, "scanSettings": options}), persisted)

    def _save_keep_warm(self):
        if self.keep_warm.instate(["disabled"]):
            return
        requested = self.keep_warm_value.get()
        self.saving_keep_warm = True
        self._rules()

        def persist():
            try:
                self.app.station.set_keep_warm(requested)
            except Exception as exc:
                return str(exc)
            return None

        def finished(error):
            self.saving_keep_warm = False
            self._rules()
            if error:
                self.app.message(translate_message(error))

        self.app.run(persist, finished)

    def _rules(self):
        device, oem = self.state.get("scanner", {}), self.state.get("oem", {})
        locked = bool(self.state.get("scanning"))
        editable = not locked and bool(self.roll)
        driver = self._get("driverMode")
        demo = driver in ("demo", "demo-existing")
        native = "openpakon" not in str(device.get("backend", "")).lower() and device.get("ice", {}).get("backend") != "openpakon"
        has_demo = bool(device.get("demoInstalled") or oem.get("available") or oem.get("open"))
        formats = list(CHOICES["film_format"]) if device.get("aps") or not device.get("connected") else ["35mm"]
        non35 = self._get("film_format") != "35mm"
        films = [key for key in CHOICES["film"] if not (non35 and key == "positive")]
        if self._get("film") not in films:
            self._set("film", "c41")
        choices = {"driverMode": list(CHOICES["driverMode"]) if has_demo else ["auto", "tlx"],
                   "film": films, "film_format": formats,
                   "resolution": [v for v in (device.get("resolutions") or [16, 8, 4]) if v in CHOICES["resolution"]]}
        for key, values in choices.items():
            labels = tuple(tr(CHOICES[key][v]) for v in values)
            if tuple(self.controls[key].cget("values")) != labels:
                self.controls[key].configure(values=labels)
        for control in self.controls.values():
            enable(control, editable)
        if demo:
            self.variables["batch"].set(False)
            self._set("output", "lab")
        gap = native and not non35
        if not gap:
            self.variables["gapFraming"].set(False)
        enable(self.controls["gapFraming"], editable and gap)
        enable(self.controls["batch"], editable and not demo)
        enable(self.controls["output"], editable and not demo)
        raw, silver = self._get("output") == "raw16", self._get("film") == "bw"
        missing = native and not raw and device.get("ice", {}).get("oem_library_present") is False
        if silver or missing:
            self.variables["ice"].set(False)
        enable(self.controls["ice"], editable and not (silver or missing))
        note = ("Film srebrowy blokuje odczyt podczerwieni." if silver else
                "Na stanowisku brakuje biblioteki producenta do Digital ICE." if missing else
                "RAW16 może zawierać osobny kanał podczerwieni do obróbki po skanie." if raw and native else
                "Informacje o żądaniu korekcji i dostępnych danych IR znajdziesz przy klatce.")
        self.help.configure(text=tr(note))
        if driver == "demo-existing":
            transport = "Pełna rolka w otwartym panelu. Nowy skan wymaga pustych grup skanowania i zapisu."
        elif driver == "demo":
            transport = "Pełna rolka w nowej sesji TLXClientDemo. Klient zapisze kolor laboratoryjny."
        else:
            transport = "Transport pełnej rolki trwa do końca filmu." if native else "Transport filmu kontroluje OpenPakon."
        self.transport.configure(text=tr(transport) + " " + tr("Plan klatek służy do liczenia od pierwszego zdjęcia."))
        batch_edit = editable and not demo and self.variables["batch"].get()
        for control in (self.folder, self.browse, self.controls["autoExport"]):
            enable(control, batch_edit)
        actual = effective_driver(driver, device, oem, output=self._get("output"), batch=self.variables["batch"].get())
        available = not driver_problem(actual, device, oem)
        valid = all(self._get(key) in values for key, values in choices.items())
        self.valid_settings = valid
        request_pending = self.starting or self.undoing or self.saving_keep_warm
        keep_warm = self.state.get("keepWarm", False)
        supported = actual == "tlx" and device.get("connected") and device.get("keepWarmSupported")
        if not self.saving_keep_warm:
            self.keep_warm_value.set(keep_warm)
        enable(self.keep_warm, not locked and not request_pending and (keep_warm or supported))
        warning = tr("Do 3 minut po skanie. Dłuższa praca lampy może skrócić jej żywotność.")
        if not supported:
            warning += " " + tr("Włączenie wymaga skanera i sterownika obsługujących tę funkcję.")
        elif self.keep_warm_value.get():
            warning += " " + tr("Aby zakończyć wcześniej, wybierz „Zakończ sesję”.")
        self.keep_warm_note.configure(text=warning)
        can_start = editable and not request_pending and available and device.get("connected") and valid
        enable(self.start, can_start)
        enable(self.start_new, can_start)
        last_scan = self.state.get("lastScan") or {}
        enable(self.undo, not locked and not request_pending and last_scan.get("id") and last_scan.get("frameCount", 0) > 0)
        enable(self.cancel, not self.undoing and not self.saving_keep_warm and (locked or self.state.get("warmSession")))
        self.cancel.configure(text=tr("Przerwij skanowanie" if locked else "Zakończ sesję"))
        self.oem_button.configure(text=tr("Pokaż okno producenta" if oem.get("open") else "Otwórz panel TLXClientDemo"))
        enable(self.oem_button, not locked and (oem.get("available") or oem.get("open")))
        enable(self.import_button, editable and not request_pending and oem.get("canImport"))
        if oem.get("canImport"):
            self.import_button.pack(fill="x", pady=2)
        else:
            self.import_button.pack_forget()
        enable(self.target, not locked and bool(self.roll_ids))
        enable(self.next_button, not locked and any(r["id"] != self.roll.get("id") and r["status"] == "queued"
                                                   for r in self.state.get("rolls", [])))
        enable(self.sheet, bool(self.roll.get("frameCount")))

    def _alternative(self):
        info, oem = self.state.get("scanner", {}), self.state.get("oem", {})
        route = effective_driver(self._get("driverMode"), info, oem, output=self._get("output"), batch=self.variables["batch"].get())
        if self.state.get("scanning") or self.starting or not self.roll or route != "tlx":
            return None
        if not info.get("connected") or self.variables["batch"].get() or self._get("output") != "lab":
            return None
        if oem.get("open"):
            return "demo-existing" if oem.get("ready") and not oem.get("bufferFrames") and not oem.get("scanRolls") else None
        if self.start_error or self.state.get("scanError") or self.roll.get("lastError") or not info.get("available"):
            return "demo" if info.get("demoAvailable") else None
        return None

    def _use_oem(self):
        mode = self._alternative()
        if mode:
            self._set("driverMode", mode)
            self._changed()
            self.refresh(self.state)

    def _feedback(self):
        info, oem = self.state.get("scanner", {}), self.state.get("oem", {})
        mode = self._alternative()
        if mode:
            label = "Użyj otwartego panelu Pakon" if mode == "demo-existing" else "Użyj TLXClientDemo"
            self.mode_button.configure(text=tr(label))
            self.mode_button.pack(fill="x", pady=2)
        else:
            self.mode_button.pack_forget()
        refused = self.start_error[1] if self.start_error and self.start_error[0] == self.roll.get("id") else None
        error = self.roll.get("lastError") if self.roll.get("status") == "error" else None
        if self.state.get("scanPhase") == "error":
            error = error or self.state.get("scanError")
        light = scanner_light_state(self.state, self.starting)
        self.light.set(light)
        if hasattr(self.app, "scanner_light"):
            self.app.scanner_light.set(light)
        notices = [operator_message(value) for value in scanner_notices(self.state)]
        issue = None
        if self.starting and not self.state.get("scanning"):
            text = tr("Przekazuję polecenie skanowania…")
        elif self.state.get("scanning"):
            logs = self.state.get("log") or []
            last = logs[-1] if logs else {}
            key = (last.get("time"), last.get("message"))
            msg = operator_message(last.get("message", "")) if key != self.log_mark else ""
            if notices and last.get("message") == self.state.get("scanNotice"):
                msg = ""
            if self.state.get("scanPhase") == "ready":
                text = tr("Skaner gotowy. Podaj film zgodnie z sygnalizacją skanera.")
            else:
                text = msg or tr(LIGHTS[light][0])
        elif refused:
            text = tr("Nie rozpoczęto skanowania: {detail}", detail=operator_message(refused))
        elif error:
            lines = [clean_monitor(translate_message(line)) for line in str(error).splitlines() if line.strip()]
            detail = next((line for line in lines if "LoadLibrary" in line), (lines or [str(error)])[0])
            text = tr("Skan nie powiódł się: {detail}", detail=detail[:230])
        elif not info.get("connected"):
            text = translate_message(info.get("message") or tr("Podłącz skaner i odśwież połączenie."))
        elif oem.get("open") and self._get("driverMode") != "demo" and (oem.get("canImport") or oem.get("bufferFrames") or oem.get("scanRolls")):
            text = tr("W panelu Pakon są klatki lub rolki. Odbierz bufor przed nowym skanem.")
        elif not self.valid_settings:
            text = tr("Wybranych ustawień nie obsługuje podłączony skaner.")
        elif self._get("driverMode") == "auto":
            mode = effective_driver("auto", info, oem, output=self._get("output"), batch=self.variables["batch"].get())
            issue = driver_problem(mode, info, oem)
            if issue:
                text = translate_message(issue)
            else:
                text = tr("Gotowy do rozpoczęcia skanu.")
        elif self._get("driverMode") == "demo-existing":
            text = (tr("Gotowy do skanu w otwartym panelu Pakon.") if oem.get("ready")
                    else translate_message(oem.get("message") or tr("Otwórz klienta Pakon z pustym buforem.")))
        elif self._get("driverMode") == "demo" and info.get("demoAvailable"):
            text = tr("Gotowy do skanu przez TLXClientDemo.")
        elif self.start.instate(["disabled"]):
            text = translate_message(info.get("message") or tr("Sprawdź połączenie i ustawienia skanu."))
        else:
            text = tr("Gotowy do rozpoczęcia skanu.")
        for notice in notices:
            if notice not in text:
                text += "\n" + tr("Informacja: {detail}", detail=notice)
        self.feedback.set(text)
        if error and not (self.starting or self.state.get("scanning")):
            color = "#9b332c"
        elif refused or issue:
            color = "#785614"
        else:
            color = "#274a39"
        self.notice.configure(foreground=color)

    def _scan(self, new_roll=False):
        if self.starting or self.start.instate(["disabled"]):
            return
        options = self._payload()
        if self.variables["batch"].get() and not options["batchDirectory"]:
            self.app.message(tr("Wybierz folder do zapisu serii."))
            return
        data = {"rollId": self.roll["id"], **options}
        self.starting, self.start_error = True, None
        last = (self.state.get("log") or [{}])[-1]
        self.log_mark = last.get("time"), last.get("message")
        self._rules()
        self._feedback()
        self.app.message(tr("Przekazuję polecenie skanowania…"))

        def submit():
            try:
                if new_roll:
                    self.app.station.begin_scan(data, new_roll=True)
                else:
                    self.app.station.begin_scan(data)
            except Exception as exc:
                return str(exc)
            return None

        def submitted(error):
            self.starting = False
            if error:
                self.start_error = (data["rollId"], error)
                self.app.message(translate_message(error))
            self.refresh(self.state)

        self.app.run(submit, submitted)

    def _undo_scan(self):
        if self.undo.instate(["disabled"]):
            return
        last = self.state["lastScan"]
        scan_id, name, count = last["id"], last["rollName"], last["frameCount"]
        title = tr("Cofnij ostatni skan")
        question = tr("Cofnąć ostatni skan rolki „{name}”? Liczba klatek usuwanych z projektu: {count}.",
                      name=name, count=count)
        self.undoing = True
        self._rules()
        if not messagebox.askyesno(title, question, detail=tr("Pozostałe klatki w projekcie i pliki na dysku zostaną zachowane."),
                                   default=messagebox.NO, parent=self.app.root):
            self.undoing = False
            self._rules()
            return

        def undo():
            try:
                return self.app.station.undo_last_scan(scan_id), None
            except Exception as exc:
                return None, str(exc)

        def finished(outcome):
            result, error = outcome
            self.undoing = False
            self._rules()
            if error:
                self.app.message(translate_message(error))
                return
            self.app.frames.forget_frames(result["removedIds"])
            self.app.message(tr("Cofnięto ostatni skan. Usunięto z projektu klatki: {count}.", count=len(result["removedIds"])))

        self.app.run(undo, finished)

    def _cancel(self):
        if self.state.get("scanning") and not messagebox.askyesno(tr("Przerwać odczyt?"), tr("Zażądać zatrzymania bieżącego odczytu?"),
                                                                 parent=self.app.root):
            return
        self.app.run(self.app.station.cancel)

    def _import(self):
        if self.import_button.instate(["disabled"]):
            return
        roll_id, name = self.roll["id"], self.roll["name"]
        count = self.state["oem"].get("bufferFrames")
        detail = " " + tr("({count} kl.)", count=count) if type(count) is int else ""
        if messagebox.askyesno(tr("Import grupy zapisu"), tr("Dołączyć klatki z bufora{detail} do rolki „{name}”?", detail=detail, name=name),
                               parent=self.app.root):
            self.app.run(lambda: self.app.station.import_oem({"rollId": roll_id}))

    def refresh(self, state):
        self.state = state
        rolls = state.get("rolls", [])
        active = state.get("scanningRollId") or state.get("activeRollId")
        self.roll = next((r for r in rolls if r["id"] == active), {})
        self.roll_ids = [r["id"] for r in rolls]
        rows = [(r["id"], r["name"], tr(STATUS.get(r["status"], r["status"]))) for r in rolls]
        if rows != self.queue_rows:
            self.queue_rows = rows
            for key in self.queue.get_children():
                self.queue.delete(key)
            for key, name, status in rows:
                self.queue.insert("", "end", iid=key, text=name, values=(status,))
            self.target.configure(values=[f"{i} · {name}" for i, (_, name, _) in enumerate(rows, 1)])
        if active in self.roll_ids:
            self.target.current(self.roll_ids.index(active))
            if self.queue.selection() != (active,) and self.queue.focus_get() is not self.queue:
                self.queue.selection_set(active)
                self.queue.see(active)
        else:
            self.target.set("")
        recipe = {**DEFAULT_RECIPE, **self.roll.get("scanSettings", {})}
        signature = active, dict(self.pending.get(active, recipe))
        if self.recipe_key != signature:
            self._load(signature[1])
            self.recipe_key = signature
        self._rules()
        count = self.roll.get("filmCount", {})
        expected = self._get("expectedFrames")
        count_text = (tr("Pozycje od pierwszego zdjęcia: {count}", count=count.get("count", 0)) if count.get("started")
                      else tr("Pierwsze zdjęcie jeszcze niewyznaczone"))
        if expected:
            count_text += "  ·  " + tr("Plan: {expected}", expected=expected)
        self.count_note.configure(text=count_text + "\n" + tr("Licznik obejmuje także puste pozycje po pierwszym zdjęciu."))
        self.start.configure(text=tr("Skanuj dalszy odcinek" if self.roll.get("frameCount") else
                             "Ponów skan rolki" if self.roll.get("status") in ("error", "cancelled") else "Skanuj rolkę"))
        _, details = monitor(state)
        self._feedback()
        display(self.readout, details)
        events = state.get("log", [])
        display(self.journal, "\n".join(f"{item.get('time', '')}  {operator_message(item.get('message', ''))}" for item in events), tail=True)
