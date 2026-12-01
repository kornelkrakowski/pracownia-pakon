"""Native contact sheet and darkroom for the Pakon workstation."""
from collections import OrderedDict
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from queue import Empty, PriorityQueue, Queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk

from language import tr, translate_message


DARK, TILE, LINE = "#191b19", "#2a2e28", "#494c40"
PAPER, DIM, GOLD = "#eeeae0", "#b6b6a4", "#e7ae60"
MARKS = {"neutral": "Bez oceny", "pick": "Wybrana", "reject": "Odrzucona"}
PROCESSES = {"positive": "Pozytyw", "c41": "Negatyw C-41", "ecn2": "Negatyw ECN-2", "bw": "Negatyw czarno-biały"}
ZONES = {"shadows": "Cienie", "midtones": "Półtony", "highlights": "Światła"}
LEVELS = {"exposure": "Ekspozycja (EV)", "contrast": "Kontrast", "shadows": "Cienie", "highlights": "Światła",
          "warmth": "Temperatura", "tint": "Odcień", "saturation": "Nasycenie", "dust": "Usuwanie pyłu"}
SCOPE_ROLL, SCOPE_PROJECT = "roll", "project"
SCOPES = {SCOPE_ROLL: "Aktywna rolka", SCOPE_PROJECT: "Cały projekt"}
FILTERS = {"all": "Wszystkie", "pick": "Wybrane", "reject": "Odrzucone", "neutral": "Bez oceny"}
SIZES = {"small": "Małe", "medium": "Średnie", "large": "Duże"}


def title_of(frame, i=0):
    name = frame.get("name") or frame.get("sourceName") or ""
    if not name or "DX_ERROR" in name.upper():
        return f"n{i + 1:02d}"
    return name


def canvas(parent, **kw):
    return tk.Canvas(parent, bg=DARK, highlightthickness=0, borderwidth=0, **kw)


def button(parent, text, cmd, accent=False):
    return ttk.Button(parent, text=tr(text), command=cmd, style="Accent.TButton" if accent else "TButton")


def choice(parent, variable, options, changed, width=15):
    """Keep translated display labels separate from stored option codes."""
    codes = tuple(options)
    labels = [tr(options[code]) for code in codes]
    box = ttk.Combobox(parent, values=labels, width=max(width, max(map(len, labels))), state="readonly")

    def sync(*_):
        code = variable.get()
        if code in options:
            box.current(codes.index(code))

    def select(_):
        index = box.current()
        if index >= 0:
            variable.set(codes[index])
            changed()

    trace = variable.trace_add("write", sync)
    box.bind("<Destroy>", lambda _: variable.trace_remove("write", trace))
    box.bind("<<ComboboxSelected>>", select)
    sync()
    return box


def wrap_actions(parent, widgets):
    """Wrap a localized toolbar when its buttons would be clipped."""
    previous = None

    def layout(event):
        nonlocal previous
        row = column = used = 0
        positions = []
        for widget in widgets:
            width = widget.winfo_reqwidth() + 4
            if column and used + width > event.width - 24:
                row += 1
                column = used = 0
            positions.append((row, column))
            column += 1
            used += width
        if positions != previous:
            for widget, (row, column) in zip(widgets, positions):
                widget.grid(row=row, column=column, padx=(0, 4), pady=1, sticky="w")
            previous = positions

    for column, widget in enumerate(widgets):
        widget.grid(row=0, column=column, padx=(0, 4), sticky="w")
    parent.bind("<Configure>", layout, add="+")


class FramesUI:
    def __init__(self, app, sheet_parent, darkroom_parent):
        self.app, self.root, self.station = app, app.root, app.station
        self.sheet_parent, self.editor_parent = sheet_parent, darkroom_parent
        self.state = {"frames": [], "rolls": []}
        self.current_id = None
        self.selection = set()
        self.focus_id = self.anchor = None
        self.items, self.tiles = [], []
        self.rows_by_id = {}
        self.strip_hits = []
        self.sheet_key = self.edit_key = None
        self.roll_id = self.scope_key = self.catalog_key = self.last_page = None
        self.roll_labels = ()
        self.drag_origin = None
        self.catalog = []
        self.roll_choices, self.roll_selectors = [], []
        self.zoom = False
        self.jobs, self.results = PriorityQueue(), Queue()
        self.pending, self.wanted = set(), frozenset()
        self.cache, self.failures = OrderedDict(), OrderedDict()
        self.closed = False
        self.serial = 0
        self.pump_id = self.draw_id = None
        self.vars, self.readouts, self.scales, self.editor_buttons = {}, {}, {}, []
        self.scope = tk.StringVar(value=SCOPE_ROLL)
        self.review_filter = tk.StringVar(value="all")
        self.tile_size = tk.StringVar(value="medium")
        self.zone = tk.StringVar(value="midtones")
        self.process_code = tk.StringVar(value="positive")
        self.pending_view = None
        self._sheet()
        self._editor()
        self.key_binding = self.root.bind("<KeyPress>", self._key, add="+")
        threading.Thread(target=self._worker, name="Pakon thumbnails", daemon=True).start()
        self.pump_id = self.root.after(70, self._drain)

    def capture_view(self):
        return {
            "frame": self.current_id, "scope": self.scope.get(), "filter": self.review_filter.get(),
            "size": self.tile_size.get(), "zone": self.zone.get(), "zoom": self.zoom,
            "selection": tuple(self.selection), "focus": self.focus_id, "anchor": self.anchor,
            "sheet_y": self.grid.yview()[0], "tab": self.inspector.index("current"),
        }

    def restore_view(self, snapshot):
        """Apply transient navigation state when the rebuilt views receive project data."""
        if snapshot:
            self.pending_view = dict(snapshot)
            if self.state.get("activeRollId"):
                self.refresh(self.state)

    def _restore_pending_view(self):
        saved, self.pending_view = self.pending_view, None
        for key, var, options in (("scope", self.scope, SCOPES), ("filter", self.review_filter, FILTERS),
                                  ("size", self.tile_size, SIZES), ("zone", self.zone, ZONES)):
            if saved.get(key) in options:
                var.set(saved[key])
        self.scope_key = (self.scope.get() == SCOPE_PROJECT, None if self.scope.get() == SCOPE_PROJECT else self.roll_id)
        self.current_id = saved.get("frame")
        self.focus_id, self.anchor = saved.get("focus"), saved.get("anchor")
        self.selection = set(saved.get("selection", ()))
        self.zoom = bool(saved.get("zoom"))
        self._restore_sheet_y = saved.get("sheet_y", 0)
        self._strip_reveal = True
        self.sheet_key = self.edit_key = None
        self.inspector.select(saved.get("tab", 0))

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.root.unbind("<KeyPress>", self.key_binding)
        self.wanted = frozenset()
        self.jobs.put((-1, -1, None))
        for token in (self.pump_id, self.draw_id):
            if token:
                try:
                    self.root.after_cancel(token)
                except tk.TclError:
                    pass

    def _worker(self):
        while True:
            _, _, key = self.jobs.get()
            if key is None:
                return
            if key not in self.wanted:
                self.results.put((key, None, None, None))
                continue
            frame_id, _, size, box, kind = key
            try:
                raw = self.station.preview(frame_id, size)
                with Image.open(BytesIO(raw)) as source:
                    image = source.convert("RGB")
                image.thumbnail(box, Image.Resampling.LANCZOS)
                hist = image.histogram() if kind == "editor" else None
                self.results.put((key, image, hist, None))
            except Exception as exc:
                self.results.put((key, None, None, str(exc)))

    def _drain(self):
        if self.closed:
            return
        changed = False
        for _ in range(12):
            try:
                key, image, hist, error = self.results.get_nowait()
            except Empty:
                break
            self.pending.discard(key)
            if key not in self.wanted:
                continue
            if error:
                self.failures[key] = error
                while len(self.failures) > 160:
                    self.failures.popitem(last=False)
            elif image is not None:
                if key[-1] == "editor":
                    for old in [old for old in self.cache if old[-1] == "editor" and old != key]:
                        del self.cache[old]
                self.cache[key] = (ImageTk.PhotoImage(image, master=self.root), hist)
                while len(self.cache) > 160:
                    self.cache.popitem(last=False)
            changed = True
        if changed:
            self._schedule()
        self.pump_id = self.root.after(55, self._drain)

    def _schedule(self, *args):
        if not self.closed and self.draw_id is None:
            self.draw_id = self.root.after_idle(self._draw)

    def _request(self, f, size, box, kind):
        k = (f["id"], f.get("revision", 0), int(size), tuple(box), kind)
        self._next_wanted.add(k)
        if k not in self.cache and k not in self.failures:
            self._next_jobs.append(k)
        if k in self.cache:
            self.cache.move_to_end(k)
            return self.cache[k]
        return None, None

    def _draw(self):
        self.draw_id = None
        if self.closed:
            return
        self._next_wanted, self._next_jobs = set(), []
        if self.app.page == "sheet":
            self._draw_sheet()
        elif self.app.page == "edit":
            self._draw_editor()
            self._draw_strip()
        self.wanted = frozenset(self._next_wanted)
        for k in self._next_jobs:
            if k not in self.pending:
                self.serial += 1
                self.pending.add(k)
                self.jobs.put((0 if k[-1] == "editor" else 1, self.serial, k))

    def _roll_picker(self, parent):
        selector = ttk.Combobox(parent, width=21, state="readonly")
        selector.bind("<<ComboboxSelected>>", lambda e: self._select_roll(selector.current()))
        self.roll_selectors.append(selector)
        return selector

    def _select_roll(self, index):
        if 0 <= index < len(self.roll_choices):
            self.scope.set(SCOPE_ROLL)
            self.selection.clear()
            self.app.select_roll(self.roll_choices[index]["id"])

    def _sheet(self):
        p = self.sheet_parent
        p.columnconfigure(0, weight=1)
        p.rowconfigure(3, weight=1)
        heading = ttk.Frame(p, padding=(12, 9, 12, 3))
        heading.grid(row=0, column=0, sticky="ew")
        ttk.Label(heading, text=tr("Stykówka"), style="Title.TLabel").pack(side="left")
        self.sheet_status = ttk.Label(heading, style="Muted.TLabel")
        self.sheet_status.pack(side="right")
        filters = ttk.Frame(p, padding=(12, 2, 12, 3))
        filters.grid(row=1, column=0, sticky="ew")
        self.sheet_roll = self._roll_picker(filters)
        self.sheet_roll.pack(side="left", padx=(0, 5))
        for title, variable, options, width in (("Zakres", self.scope, SCOPES, 13),
                                               ("Ocena", self.review_filter, FILTERS, 12),
                                               ("Miniatury", self.tile_size, SIZES, 9)):
            ttk.Label(filters, text=tr(title), style="Muted.TLabel").pack(side="left", padx=(3, 2))
            selector = choice(filters, variable, options, lambda: self.refresh(self.state), width)
            selector.pack(side="left", padx=(0, 5))
        actions = ttk.Frame(p, padding=(12, 2, 12, 6))
        actions.grid(row=2, column=0, sticky="ew")
        self.sheet_actions = []
        for label, fn in [("Zaznacz widoczne", self.select_all), ("Odznacz", self.clear_selection),
                          ("Wybierz", lambda: self.mark("pick")), ("Odrzuć", lambda: self.mark("reject")),
                          ("Bez oceny", lambda: self.mark("neutral")), ("Eksportuj zaznaczone", self.export_selected)]:
            b = button(actions, label, fn, label.startswith("Eksportuj"))
            self.sheet_actions.append(b)
        wrap_actions(actions, self.sheet_actions)
        table = ttk.Frame(p)
        table.grid(row=3, column=0, sticky="nsew")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        self.grid = canvas(table, takefocus=1)
        self.grid.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, orient="vertical", command=lambda *a: self._scroll(self.grid, "y", *a))
        scroll.grid(row=0, column=1, sticky="ns")
        self.grid.configure(yscrollcommand=scroll.set)
        self.grid.bind("<Configure>", self._schedule)
        self.grid.bind("<Button-1>", self._click)
        self.grid.bind("<Double-Button-1>", self._open_tile)
        self.grid.bind("<B1-Motion>", self._drag_tile)
        self.grid.bind("<ButtonRelease-1>", self._drop_tile)
        self._wheel(self.grid, "y")
        foot = ttk.Frame(p, padding=(12, 4))
        foot.grid(row=4, column=0, sticky="ew")
        self.hint = ttk.Label(foot, text=tr("Dwuklik otwiera ciemnię. Ctrl/⌘ lub Shift pozwala zaznaczyć więcej klatek."), style="Muted.TLabel")
        foot.columnconfigure(0, weight=1)
        self.hint.grid(row=0, column=0, sticky="w")
        self.hint.bind("<Configure>", lambda e: self.hint.configure(wraplength=max(200, foot.winfo_width()-160)))
        button(foot, "Otwórz klatkę", lambda: self.open_frame(self.focus_id)).grid(row=0, column=1, sticky="e")

    def _editor(self):
        p = self.editor_parent
        p.columnconfigure(0, weight=1)
        p.rowconfigure(1, weight=1)
        top = ttk.Frame(p, padding=(12, 8, 12, 4))
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text=tr("Ciemnia"), style="Title.TLabel").pack(side="left")
        self._roll_picker(top).pack(side="left", padx=12)
        self.edit_caption = ttk.Label(top, style="Muted.TLabel")
        self.edit_caption.pack(side="left")
        button(top, "Stykówka", lambda: self.app.view("sheet")).pack(side="right")
        panes = ttk.Panedwindow(p, orient="horizontal")
        panes.grid(row=1, column=0, sticky="nsew")
        left, tools = ttk.Frame(panes), ttk.Frame(panes, padding=(6, 2, 7, 4))
        panes.add(left, weight=4)
        panes.add(tools, weight=1)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        self.stage = canvas(left, width=230, height=160)
        self.stage.grid(row=0, column=0, sticky="nsew")
        sy = ttk.Scrollbar(left, orient="vertical", command=self.stage.yview)
        sx = ttk.Scrollbar(left, orient="horizontal", command=self.stage.xview)
        sy.grid(row=0,column=1,sticky="ns")
        sx.grid(row=1,column=0,sticky="ew")
        self.stage.configure(xscrollcommand=sx.set, yscrollcommand=sy.set)
        self.stage.bind("<Configure>", self._schedule)
        self.stage.bind("<Double-Button-1>", lambda e:self.toggle_zoom())
        self.stage.bind("<ButtonPress-1>", lambda e:self.stage.scan_mark(e.x,e.y))
        self.stage.bind("<B1-Motion>", lambda e:self.stage.scan_dragto(e.x,e.y,gain=1) if self.zoom else None)
        bar = ttk.Frame(left, padding=(5,3))
        bar.grid(row=2,column=0,columnspan=2,sticky="ew")
        for label, fn in [("‹",lambda:self.step(-1)),("›",lambda:self.step(1))]:
            button(bar, label, fn).pack(side="left")
        self.zoom_button = button(bar,"1:1",self.toggle_zoom)
        self.zoom_button.pack(side="left",padx=3)
        button(bar,"Eksportuj klatkę",self.export_current).pack(side="right")
        self.strip = canvas(left, height=73, takefocus=1)
        self.strip.grid(row=3,column=0,columnspan=2,sticky="ew")
        sb = ttk.Scrollbar(left,orient="horizontal",command=lambda *a:self._scroll(self.strip,"x",*a))
        sb.grid(row=4,column=0,columnspan=2,sticky="ew")
        self.strip.configure(xscrollcommand=sb.set)
        self.strip.bind("<Configure>", self._schedule)
        self.strip.bind("<Button-1>", self._strip_click)
        self._wheel(self.strip,"x")
        ttk.Label(tools,text=tr("Wywoływanie")).pack(anchor="w", pady=3)
        self.hist = canvas(tools,height=66,width=230)
        self.hist.pack(fill="x",pady=(0,4))
        self.hist.bind("<Configure>",self._schedule)
        self.process = choice(tools, self.process_code, PROCESSES, lambda: self._edit({"process": self.process_code.get()}))
        self.process.pack(fill="x", pady=(0, 4))
        book = self.inspector = ttk.Notebook(tools)
        book.pack(fill="both",expand=True)
        sections=[]
        for label in ("Światło","Kolor","Kadr","Skan"):
            outer=ttk.Frame(book)
            book.add(outer,text=tr(label))
            clip=tk.Canvas(outer, bg=ttk.Style(self.root).lookup("TFrame","background") or self.root.cget("bg"),
                           highlightthickness=0, borderwidth=0, width=254, height=2, yscrollincrement=16)
            scroll=ttk.Scrollbar(outer, orient="vertical", command=clip.yview)
            scroll.pack(side="right",fill="y")
            clip.pack(side="left",fill="both",expand=True)
            clip.configure(yscrollcommand=scroll.set)
            content=ttk.Frame(clip,padding=6)
            item=clip.create_window(0,0,anchor="nw",window=content)
            clip.bind("<Configure>",lambda e,c=clip,i=item:c.itemconfigure(i,width=e.width))
            content.bind("<Configure>",lambda e,c=clip:c.configure(scrollregion=c.bbox("all")))
            sections.append((content,clip))
        light,color,geom,scan=[content for content,_ in sections]
        for name in ("exposure","contrast","shadows","highlights"):
            self._slider(light,name,LEVELS[name])
        for name in ("warmth","tint","saturation"):
            self._slider(color,name,LEVELS[name])
        zones = choice(color, self.zone, ZONES, self._sync_controls)
        zones.pack(fill="x",pady=(6,1))
        for name,label in (("red","Czerwony"),("green","Zielony"),("blue","Niebieski")):
            self._slider(color,name,label)
        for tab,label,fn in [(geom,"Obróć w lewo",lambda:self.rotate(-90)),(geom,"Obróć w prawo",lambda:self.rotate(90)),
                             (geom,"Odbij poziomo",self.flip),(geom,"Przytnij kadr…",self.crop),
                             (geom,"Ustaw jako pierwsze zdjęcie",self.first_frame),
                             (geom,"Przesuń klatkę wcześniej",lambda:self.move(-1)),(geom,"Przesuń klatkę później",lambda:self.move(1)),
                             (geom,"Odwróć kolejność rolki",self.reverse),(geom,"Usuń klatkę z projektu",self.remove_frame),
                             (light,"Przywróć ustawienia…",self.reset)]:
            b=button(tab,label,fn)
            b.pack(fill="x",pady=2)
            self.editor_buttons.append(b)
        self._slider(scan,"dust",LEVELS["dust"])
        self.file_labels={}
        for key,label in (("ir_path","Kanał podczerwieni…"),("flat_path","Klatka referencyjna…")):
            row=ttk.Frame(scan)
            row.pack(fill="x",pady=(5,0))
            b=button(row,label,lambda k=key:self._reference(k))
            b.pack(side="left")
            clear=button(row,"Usuń",lambda k=key:self._edit({k:None}))
            clear.pack(side="right")
            self.editor_buttons.extend((b,clear))
            self.file_labels[key]=ttk.Label(scan,style="Muted.TLabel",wraplength=235)
            self.file_labels[key].pack(anchor="w")
        self.metadata=ttk.Label(scan,style="Muted.TLabel",wraplength=245,justify="left")
        self.metadata.pack(anchor="w",pady=4)
        self.stock=button(scan,"Zapisz ustawienia dla filmu DX…",self._stock)
        self.stock.pack(fill="x")
        for content,clip in sections:
            self._inspector_wheel(content,clip)
        self.mark_status=ttk.Label(tools,style="Muted.TLabel")
        self.mark_status.pack(anchor="w",pady=(4,0))
        ratings=ttk.Frame(tools)
        ratings.pack(fill="x")
        for mark,label in (("pick","Wybierz"),("reject","Odrzuć"),("neutral","Bez oceny")):
            b=button(ratings,label,lambda v=mark:self.mark(v))
            b.pack(side="left")
            self.editor_buttons.append(b)


    def _inspector_wheel(self, widget, clip):
        def wheel(event):
            if clip.yview() == (0.0,1.0):
                return
            delta = event.delta if getattr(event,"delta",0) else (1 if event.num==4 else -1)
            clip.yview_scroll(-max(1,abs(delta)//120) if delta>0 else max(1,abs(delta)//120),"units")
            return "break"
        for pattern in ("<MouseWheel>","<Button-4>","<Button-5>"):
            widget.bind(pattern,wheel,add="+")
        for child in widget.winfo_children():
            self._inspector_wheel(child,clip)

    def _slider(self, parent, key, label):
        row=ttk.Frame(parent)
        row.pack(fill="x",pady=(3,0))
        ttk.Label(row,text=tr(label)).pack(side="left")
        value=tk.DoubleVar(value=0)
        readout=ttk.Label(row,width=7,anchor="e",style="Muted.TLabel")
        readout.pack(side="right")
        lower,upper=(-3,3) if key=="exposure" else (0,100) if key=="dust" else (-100,100)
        control=ttk.Scale(parent,from_=lower,to=upper,variable=value,
                          command=lambda v:self._scale_text(key, float(v)))
        control.pack(fill="x")
        control.bind("<ButtonRelease-1>",lambda e,k=key:self._commit_scale(k))
        control.bind("<KeyRelease>",lambda e,k=key:self._commit_scale(k) if e.keysym in ("Left","Right","Up","Down","Home","End") else None)
        control.bind("<Double-Button-1>",lambda e,k=key:self._zero_scale(k))
        self.vars[key]=value
        self.readouts[key]=readout
        self.scales[key]=control
        self.editor_buttons.append(control)

    def _scale_text(self,key,value):
        if key in self.readouts:
            self.readouts[key].configure(text=f"{value:.2f}" if key=="exposure" else str(round(value)))

    def _zero_scale(self,key):
        self.vars[key].set(0)
        self._commit_scale(key)
        return "break"

    def _commit_scale(self,key):
        f=self._frame()
        if not f:
            return
        value=round(self.vars[key].get(),2) if key=="exposure" else round(self.vars[key].get())
        self._scale_text(key,value)
        st=f.get("settings",{})
        if key in ("red","green","blue"):
            zones=deepcopy(st.get("zones",{}))
            zone=zones.setdefault(self.zone.get(),{})
            if zone.get(key,0)==value:
                return
            zone[key]=value
            self._edit({"zones":zones})
        elif value!=st.get(key,0):
            self._edit({key:value})

    def _frame(self):
        return next((f for f in self.state.get("frames",[]) if f["id"]==self.current_id),None)

    def _roll(self,roll_id=None):
        target=roll_id or self.state.get("activeRollId")
        return next((r for r in self.state.get("rolls",[]) if r["id"]==target),{})

    def _sync_controls(self):
        f=self._frame() or {}
        st=f.get("settings",{})
        enabled=bool(f) and not self._locked()
        self.process.configure(state="readonly" if enabled else "disabled")
        self.process_code.set(st.get("process") if st.get("process") in PROCESSES else "positive")
        for key,var in self.vars.items():
            value=st.get("zones",{}).get(self.zone.get(),{}).get(key,0) if key in ("red","green","blue") else st.get(key,0)
            var.set(value)
            self._scale_text(key,value)
        for b in self.editor_buttons:
            b.state(["!disabled"] if enabled else ["disabled"])
        if not (st.get("ir_path") or str(f.get("source","")).lower().endswith(".raw")):
            self.scales["dust"].state(["disabled"])
        self.file_labels["ir_path"].configure(text=Path(st["ir_path"]).name if st.get("ir_path") else tr("Brak osobnego pliku IR"))
        self.file_labels["flat_path"].configure(text=Path(st["flat_path"]).name if st.get("flat_path") else tr("Brak klatki referencyjnej"))
        dx=f.get("dx") or {}
        meta=[]
        stock=f.get("stockName") or dx.get("film_family")
        if stock:
            meta.append(str(stock))
        for key,label in (("iso","ISO"),("edge_name","Krawędź"),("edge_number","Numer krawędzi"),("product","Produkt"),("specifier","Wariant")):
            item=dx.get(key)
            if item is not None and str(item).strip() and "DX_ERROR" not in str(item).upper():
                meta.append(f"{tr(label)} · {item}")
        ir=f.get("ice") or dx.get("ice") or {}
        if ir:
            evidence={"separate_plane":"Zapisano osobny kanał IR.","service_reported":"Sterownik zgłosił dane IR.","none_reported":"Brak potwierdzenia kanału IR."}
            meta.append(tr(evidence.get(ir.get("ir_evidence"),"")))
            if ir.get("correction")=="requested_unverified":
                meta.append(tr("Zlecono korekcję IR. Sterownik nie potwierdził wyniku."))
        self.metadata.configure(text="\n".join(filter(None,meta)))
        self.stock.state(["!disabled"] if enabled and str(dx.get("product","")).isdigit() and int(dx["product"])>0 else ["disabled"])
        self.mark_status.configure(text=tr("Ocena · {rating}", rating=tr(MARKS.get(f.get("review"), "Bez oceny"))) if f else "")

    def _locked(self, roll_id=None):
        return bool(self.state.get("scanning") and self.state.get("scanningRollId")==(roll_id or self.roll_id))

    def refresh(self,state):
        self.state=state
        self.roll_id=state.get("activeRollId")
        if self.pending_view and self.roll_id:
            self._restore_pending_view()
        self.roll_choices=state.get("rolls",[])
        labels=[f"{i+1:02d} · {r['name']}" for i,r in enumerate(self.roll_choices)]
        index=next((i for i,r in enumerate(self.roll_choices) if r["id"]==self.roll_id),-1)
        new_labels = tuple(labels)
        for combo in self.roll_selectors:
            if new_labels != self.roll_labels: combo.configure(values=labels)
            if index>=0 and combo.current()!=index: combo.current(index)
            elif index<0 and combo.get(): combo.set("")
        self.roll_labels = new_labels
        view_changed = self.last_page != self.app.page
        self.last_page = self.app.page
        frames=state.get("frames",[])
        if not self._frame():
            self.current_id=frames[0]["id"] if frames else None
            self.zoom=False
            self._strip_reveal=True
        if self.app.page=="sheet":
            key=(state.get("projectRevision"),self.roll_id,self.scope.get(),self.review_filter.get(),self.tile_size.get(),state.get("scanningRollId"))
            if key==self.sheet_key and not view_changed: return
            self.sheet_key=key
            project=self.scope.get()==SCOPE_PROJECT
            context=(project, None if project else self.roll_id)
            if context!=self.scope_key:
                self.selection.clear()
                self.focus_id=self.anchor=None
                self.scope_key=context
                self.grid.yview_moveto(0)
            rev=state.get("projectRevision")
            if project and (rev!=self.catalog_key or not self.catalog):
                self.catalog=self.station.project_frames().get("rolls",[])
                self.catalog_key=rev
            groups=self.catalog if project else [{"id":self.roll_id,"name":state.get("name",""),"frames":frames}]
            mark=self.review_filter.get()
            self.items=[]
            self.groups=[]
            self.rows_by_id={}
            for group in groups:
                visible=[]
                for i,f in enumerate(group["frames"]):
                    record=(group["id"],f,i)
                    self.rows_by_id[f["id"]]=record
                    if mark=="all" or f.get("review","neutral")==mark:
                        self.items.append(record)
                        visible.append(record)
                if visible:
                    self.groups.append((group,visible))
            self.selection.intersection_update(self.rows_by_id)
            if self.focus_id not in self.rows_by_id:
                self.focus_id=self.items[0][1]["id"] if self.items else None
            self._sheet_status()
        elif self.app.page=="edit":
            f=self._frame()
            key=(self.roll_id,self.current_id,(f or {}).get("revision"),(f or {}).get("review"),self._locked())
            if key==self.edit_key and not view_changed: return
            if key!=self.edit_key or view_changed:
                self.edit_key=key
                self._sync_controls()
            self.edit_caption.configure(text=title_of(f)+"  ·  "+state.get("name","") if f else tr("Brak klatek w rolce"))
        self._schedule()

    def _sheet_status(self):
        count=self._roll().get("filmCount") or {}
        text=tr("Widoczne: {count}   ·   Zaznaczone: {selected}", count=len(self.items), selected=len(self.selection))
        if self.scope.get()==SCOPE_ROLL and count.get("started"):
            text+="   ·   " + tr("Pozycje od pierwszego zdjęcia: {count}", count=count["count"])
            if count.get("expected"):
                text+=f" / {count['expected']}"
        self.sheet_status.configure(text=text)
        self.sheet_actions[0].state(["!disabled"] if self.items else ["disabled"])
        for b in self.sheet_actions[1:]:
            b.state(["!disabled"] if self.selection else ["disabled"])

    def _draw_sheet(self):
        c=self.grid
        c.delete("all")
        width=max(100,c.winfo_width())
        height=max(40,c.winfo_height())
        target={"small":126,"medium":180,"large":252}[self.tile_size.get()]
        columns=max(1,(width-8)//(target+8))
        self._columns=columns
        tile_w=max(72,min(int((width-10)/columns)-8,int(target*1.25)))
        photo_h=int(tile_w*0.66)
        tile_h=photo_h+45
        top=c.canvasy(0)-15
        bottom=top+height+40
        self.tiles={}
        y=10
        for group,records in getattr(self,"groups",[]):
            if self.scope.get()==SCOPE_PROJECT:
                if y+23>=top and y<=bottom:
                    c.create_text(12,y+4,anchor="nw",fill=PAPER,text=tr("{roll}   ·   {count} kl.", roll=group["name"], count=len(group["frames"])),font=("TkDefaultFont",11,"bold"))
                y+=28
            for i,(_,f,pos) in enumerate(records):
                x=9+(i%columns)*(tile_w+8)
                yy=y+(i//columns)*(tile_h+8)
                self.tiles[f["id"]]=(x,yy,x+tile_w,yy+tile_h)
                if yy+tile_h<top or yy>bottom:
                    continue
                chosen=f["id"] in self.selection
                focused=f["id"]==self.focus_id
                mark=f.get("review","neutral")
                c.create_rectangle(x,yy,x+tile_w,yy+tile_h,fill=TILE,outline=GOLD if chosen else "#a5a491" if focused else LINE,width=2 if chosen else 1)
                c.create_text(x+6,yy+10,anchor="w",fill=GOLD if chosen else DIM,text=("✓ " if chosen else "")+f"{pos+1:02d}")
                if mark!="neutral":
                    c.create_text(x+tile_w-5,yy+10,anchor="e",text=tr(MARKS.get(mark,"")),fill=GOLD if mark=="pick" else "#e2a39a")
                cy=yy+20+photo_h/2
                c.create_rectangle(x+2,yy+19,x+tile_w-2,yy+20+photo_h,fill="#0e100e",outline="")
                photo,_=self._request(f,min(520,tile_w+64),(tile_w-5,photo_h),"thumb")
                if photo: c.create_image(x+tile_w/2,cy,image=photo)
                else: c.create_text(x+tile_w/2,cy,text=self._pending_text(f),fill=DIM)
                label=title_of(f,pos)
                if len(label)>tile_w//7:
                    label=label[:max(5,tile_w//7-1)]+"…"
                c.create_text(x+6,yy+tile_h-11,anchor="w",fill=PAPER,text=label)
            y+=((len(records)+columns-1)//columns)*(tile_h+8)+6
        if not self.items:
            c.create_text(width/2,max(60,height/2),text=tr("Brak klatek z tą oceną") if self.rows_by_id else tr("Brak klatek. Wczytaj pliki lub zeskanuj rolkę."),fill=DIM,width=max(80,width-30))
        c.configure(scrollregion=(0,0,width-2,max(y+4,height)))
        if hasattr(self, "_restore_sheet_y"):
            c.yview_moveto(self._restore_sheet_y)
            del self._restore_sheet_y
            self._schedule()

    def _pending_text(self,f):
        return tr("Podgląd niedostępny") if any(k[0]==f["id"] and k[1]==f.get("revision",0) for k in self.failures) else "…"

    def _draw_editor(self):
        stage=self.stage
        stage.delete("all")
        self.hist.delete("all")
        f=self._frame()
        w,h=max(32,stage.winfo_width()),max(32,stage.winfo_height())
        if not f:
            self.zoom_button.configure(text="1:1")
            stage.create_text(w/2,h/2,text=tr("Wczytaj rolkę, aby otworzyć klatkę."),fill=DIM)
            stage.configure(scrollregion=(0,0,w,h))
            return
        crop=f.get("crop") or [0,0,f["width"],f["height"]]
        dimensions=(crop[2],crop[3]) if f["settings"].get("rotation",0)%180==0 else (crop[3],crop[2])
        size=min(8192,max(dimensions)) if self.zoom else min(2400,max(w,h))
        box=(8192,8192) if self.zoom else (max(30,w-12),max(30,h-12))
        photo,hist=self._request(f,max(32,size),box,"editor")
        self.zoom_button.configure(text=tr("Dopasuj") if self.zoom else "1:1" if max(dimensions)<=8192 else tr("Powiększ"))
        if photo:
            area=(max(w,photo.width()),max(h,photo.height()))
            stage.configure(scrollregion=(0,0,*area))
            stage.create_image(area[0]/2,area[1]/2,image=photo)
            self._histogram(hist)
        else:
            stage.configure(scrollregion=(0,0,w,h))
            error=next((msg for key,msg in self.failures.items() if key[0]==f["id"] and key[-1]=="editor" and key[1]==f.get("revision",0)),None)
            stage.create_text(w/2,h/2,fill=DIM,width=max(25,w-30),text=translate_message(error) if error else self._pending_text(f))
        if not self.zoom:
            stage.xview_moveto(0)
            stage.yview_moveto(0)

    def _histogram(self,hist):
        if not hist:
            return
        w,h=max(3,self.hist.winfo_width()),max(3,self.hist.winfo_height())
        peak=max(hist) or 1
        for channel,color in enumerate(("#e99883","#a7c98e","#9ebbdc")):
            coords=[]
            for i in range(256):
                coords.extend((i*(w-1)/255,h-3-(hist[channel*256+i]/peak)*(h-6)))
            self.hist.create_line(*coords,fill=color,width=1)

    def _draw_strip(self):
        c=self.strip
        c.delete("all")
        frames=self.state.get("frames",[])
        step=91
        width=max(32,c.winfo_width())
        extent=max(width,len(frames)*step)
        c.configure(scrollregion=(0,0,extent,73))
        current=next((i for i,f in enumerate(frames) if f["id"]==self.current_id),0)
        if getattr(self,"_strip_reveal",False):
            x=current*step
            if x<c.canvasx(0) or x+step>c.canvasx(width): c.xview_moveto(max(0,(x-width/3)/extent))
            self._strip_reveal=False
        start=max(0,int(c.canvasx(0)//step))
        end=min(len(frames),int(c.canvasx(width)//step)+2)
        for i in range(start,end):
            f=frames[i]; x=i*step+2
            c.create_rectangle(x,2,x+87,69,fill=TILE,outline=GOLD if f["id"]==self.current_id else LINE,width=2)
            photo,_=self._request(f,128,(82,46),"strip")
            if photo: c.create_image(x+43,27,image=photo)
            mark={"pick":" ⚑","reject":" ×"}.get(f.get("review"),"")
            c.create_text(x+5,59,text=f"{i+1:02d}{mark}",fill=GOLD if mark else PAPER,anchor="w")

    def _wheel(self,widget,axis):
        def wheel(e):
            amount= -max(1,abs(e.delta)//120) if getattr(e,"delta",0)>0 or getattr(e,"num",0)==4 else max(1,abs(getattr(e,"delta",0))//120)
            self._scroll(widget,axis,"scroll",amount*2,"units")
            return "break"
        widget.bind("<MouseWheel>",wheel)
        widget.bind("<Button-4>",wheel)
        widget.bind("<Button-5>",wheel)

    def _scroll(self,widget,axis,*args):
        (widget.yview if axis=="y" else widget.xview)(*args)
        self._schedule()


    def _tile_at(self,e):
        x,y=self.grid.canvasx(e.x),self.grid.canvasy(e.y)
        return next((fid for fid,(x0,y0,x1,y1) in self.tiles.items() if x0<=x<=x1 and y0<=y<=y1),None)

    def _click(self,e):
        self.grid.focus_set()
        fid=self._tile_at(e)
        self.drag_origin=(fid,e.x,e.y) if fid and self.scope.get()==SCOPE_ROLL and not self._locked() else None
        if not fid: return
        ids=[f["id"] for _,f,_ in self.items]
        self.focus_id=fid
        if e.state&1 and self.anchor in ids:
            a,b=sorted((ids.index(self.anchor),ids.index(fid)))
            self.selection.update(ids[a:b+1])
        elif e.state&0x0c:
            if fid in self.selection: self.selection.remove(fid)
            else: self.selection.add(fid)
            self.anchor=fid
        else:
            self.selection={fid}
            self.anchor=fid
        self._sheet_status()
        self._schedule()

    def _drag_tile(self,e):
        if not self.drag_origin: return
        fid,x,y=self.drag_origin
        if abs(e.x-x)+abs(e.y-y)<8: return
        self.grid.delete("insertion")
        target=self._tile_at(e)
        if target and target!=fid:
            x0,y0,_,y1=self.tiles[target]
            self.grid.create_line(x0-2,y0,x0-2,y1,fill=GOLD,width=3,tags="insertion")
        if e.y<12: self._scroll(self.grid,"y","scroll",-1,"units")
        elif e.y>self.grid.winfo_height()-12: self._scroll(self.grid,"y","scroll",1,"units")

    def _drop_tile(self,e):
        origin=self.drag_origin
        self.drag_origin=None
        self.grid.delete("insertion")
        if not origin or abs(e.x-origin[1])+abs(e.y-origin[2])<8: return
        target=self._tile_at(e)
        if target and target!=origin[0]:
            ids=[f["id"] for f in self.state.get("frames",[])]
            if origin[0] in ids and target in ids:
                pos=ids.index(target)
                ids.remove(origin[0])
                ids.insert(pos,origin[0])
                self._active_work(lambda:self.station.change_order(ids))

    def _open_tile(self,e):
        fid=self._tile_at(e)
        if fid: self.open_frame(fid)
        return "break"

    def _strip_click(self,e):
        i=int(self.strip.canvasx(e.x)//91)
        frames=self.state.get("frames",[])
        if 0<=i<len(frames): self.open_frame(frames[i]["id"])

    def open_frame(self,frame_id,roll_id=None):
        if not frame_id: return
        if not roll_id and frame_id in self.rows_by_id:
            roll_id=self.rows_by_id[frame_id][0]
        if roll_id and roll_id!=self.roll_id:
            self.app.select_roll(roll_id)
        self.current_id=frame_id
        self.zoom=False
        self._strip_reveal=True
        self.app.view("edit")

    def step(self,delta):
        fs=self.state.get("frames",[])
        i=next((i for i,f in enumerate(fs) if f["id"]==self.current_id),-1)
        if 0<=i+delta<len(fs):
            self.open_frame(fs[i+delta]["id"],self.roll_id)

    def toggle_zoom(self):
        if self._frame():
            self.zoom=not self.zoom
            self.stage.xview_moveto(0)
            self.stage.yview_moveto(0)
            self._schedule()

    def select_all(self):
        if self.app.page!="sheet": return
        self.selection.update(f["id"] for _,f,_ in self.items)
        self._sheet_status()
        self._schedule()

    def forget_frames(self, ids):
        removed = set(ids)
        self.selection.difference_update(removed)
        if self.focus_id in removed:
            self.focus_id = None
        if self.anchor in removed:
            self.anchor = None
        if self.app.page == "sheet":
            self.sheet_key = None
            self.refresh(self.state)

    def clear_selection(self):
        self.selection.clear()
        if self.app.page=="sheet": self._sheet_status()
        self._schedule()

    def selected_ids(self):
        return [fid for fid in self.rows_by_id if fid in self.selection]

    def mark(self,review):
        if review not in MARKS: return
        if self.app.page=="edit" and self.current_id:
            ids=[self.current_id]; roll_ids={self.roll_id}
        elif self.app.page=="sheet":
            ids=self.selected_ids()
            if not ids: return
            roll_ids={self.rows_by_id[fid][0] for fid in ids}
        else: return
        if any(self._locked(r) for r in roll_ids):
            self.app.message(tr("Poczekaj na zakończenie pracy z wybraną rolką."))
            return
        data={"ids":ids,"review":review}
        if len(roll_ids)==1: data["rollId"]=next(iter(roll_ids))
        self.app.run(lambda:self.station.review_frames(data))

    def export_selected(self):
        ids=self.selected_ids()
        if ids:
            self.app.export_frames(ids,project=any(self.rows_by_id[fid][0]!=self.roll_id for fid in ids))

    def export_current(self):
        if self.current_id:
            self.app.export_frames([self.current_id],project=False)

    def _active_work(self,fn):
        target=self.roll_id
        if self._locked(target):
            self.app.message(tr("Poczekaj na zakończenie pracy z rolką."))
            return
        def guarded():
            with self.station.lock:
                if self.station.album.active_id!=target:
                    raise ValueError(tr("Aktywna rolka uległa zmianie. Powtórz operację dla wybranej klatki."))
                return fn()
        self.app.run(guarded)

    def _edit(self,settings=None,crop=None):
        if not self._frame(): return
        payload={"id":self.current_id}
        if settings is not None: payload["settings"]=settings
        if crop is not None: payload["crop"]=crop
        self._active_work(lambda:self.station.edit(payload))

    def rotate(self,degrees):
        f=self._frame()
        if f: self._edit({"rotation":(int(f["settings"].get("rotation",0))+degrees)%360})

    def flip(self):
        f=self._frame()
        if f: self._edit({"flip":not f["settings"].get("flip",False)})

    def reset(self):
        f=self._frame()
        if not f or not messagebox.askyesno(tr("Przywrócić ustawienia?"), tr("Przywrócić światło, kolor, obrót i pliki referencyjne tej klatki? Zachowasz proces i wybrany kadr."),parent=self.root):
            return
        values={key:0 for key in (*LEVELS,"rotation")}
        values.update(flip=False,ir_path=None,flat_path=None,zones={k:{c:0 for c in ("red","green","blue")} for k in ZONES})
        self._edit(values)

    def move(self,delta):
        frames=self.state.get("frames",[])
        ids=[f["id"] for f in frames]
        if self.current_id not in ids: return
        i=ids.index(self.current_id); j=i+delta
        if 0<=j<len(ids):
            ids[i],ids[j]=ids[j],ids[i]
            self._active_work(lambda:self.station.change_order(ids))

    def reverse(self):
        ids=[f["id"] for f in reversed(self.state.get("frames",[]))]
        if len(ids)>1:
            self._active_work(lambda:self.station.change_order(ids))

    def remove_frame(self):
        f=self._frame()
        if not f or self._locked(): return
        if messagebox.askyesno(tr("Usunąć klatkę z projektu?"),tr("Usunąć „{name}” z rolki? Plik źródłowy pozostanie na dysku.", name=title_of(f)),parent=self.root):
            self._active_work(lambda:self.station.remove([f["id"]]))

    def first_frame(self):
        f=self._frame()
        if not f or self._locked(): return
        data={"rollId":self.roll_id,"frameId":f["id"]}
        if messagebox.askyesno(tr("Pierwsze zdjęcie"),tr("Rozpocząć liczenie pozycji od klatki „{name}”? Wcześniejsze klatki pozostaną na stykówce.", name=title_of(f)),parent=self.root):
            self.app.run(lambda:self.station.set_first_exposure(data))

    def _reference(self,key):
        if not self._frame() or self._locked(): return
        name=filedialog.askopenfilename(parent=self.root,title=tr("Wybierz obraz referencyjny"),filetypes=[(tr("Obrazy"),"*.tif *.tiff *.png *.pnm *.ppm *.pgm *.raw *.jpg *.jpeg *.bmp"),(tr("Wszystkie pliki"),"*")])
        if name: self._edit({key:name})

    def _stock(self):
        f=self._frame()
        if not f or self._locked(): return
        name=simpledialog.askstring(tr("Materiał DX"),tr("Nazwa materiału dla ustawień światła i koloru:"),initialvalue=f.get("stockName") or (f.get("dx") or {}).get("film_family") or "",parent=self.root)
        if name and name.strip():
            data={"id":f["id"],"name":name.strip()}
            self._active_work(lambda:self.station.bind_stock(data))

    def _key(self,e):
        if self.app.page not in ("sheet","edit") or e.widget.winfo_toplevel()!=self.root: return
        if e.widget.winfo_class() in ("Entry","TEntry","Text","TCombobox","TSpinbox","Spinbox","TScale"): return
        name=e.keysym.lower()
        if e.state&0x0c:
            if name=="a" and self.app.page=="sheet":
                self.select_all(); return "break"
            return
        if name in ("p","x","u"):
            self.mark({"p":"pick","x":"reject","u":"neutral"}[name]); return "break"
        if self.app.page=="edit":
            if name in ("left","right"):
                self.step(-1 if name=="left" else 1); return "break"
            return
        ids=[f["id"] for _,f,_ in self.items]
        if not ids: return
        if name in ("left","right","up","down","home","end"):
            position=ids.index(self.focus_id) if self.focus_id in ids else 0
            columns=max(1,getattr(self,"_columns",1))
            delta={"left":-1,"right":1,"up":-columns,"down":columns,"home":-len(ids),"end":len(ids)}[name]
            pos=max(0,min(len(ids)-1,position+delta))
            self.focus_id=ids[pos]
            if e.state&1 and self.anchor in ids:
                a,b=sorted((ids.index(self.anchor),pos))
                self.selection.update(ids[a:b+1])
            else:
                self.selection={ids[pos]}; self.anchor=ids[pos]
            box=self.tiles.get(ids[pos])
            if box:
                top=self.grid.canvasy(0); h=self.grid.winfo_height()
                extent=max(float(self.grid.cget("scrollregion").split()[-1]),1)
                if box[1]<top: self.grid.yview_moveto(box[1]/extent)
                elif box[3]>top+h: self.grid.yview_moveto(max(0,(box[3]-h+5)/extent))
            self._sheet_status(); self._schedule(); return "break"
        if name in ("return","kp_enter") and self.focus_id:
            self.open_frame(self.focus_id); return "break"
        if name=="space" and self.focus_id:
            if self.focus_id in self.selection: self.selection.remove(self.focus_id)
            else: self.selection.add(self.focus_id)
            self._sheet_status(); self._schedule(); return "break"

    def crop(self):
        f=self._frame()
        if not f or self._locked(): return
        width,height=f["width"],f["height"]
        old=f.get("crop") or [0,0,width,height]
        dialog=tk.Toplevel(self.root)
        dialog.title(tr("Kadrowanie · {name}", name=title_of(f)))
        dialog.transient(self.root)
        dialog.geometry(f"{min(790,self.root.winfo_screenwidth()-40)}x{min(590,self.root.winfo_screenheight()-70)}")
        dialog.minsize(360,285)
        dialog.columnconfigure(0,weight=1); dialog.rowconfigure(1,weight=1)
        ttk.Label(dialog,text=tr("Przeciągnij kadr na obrazie źródłowym lub wpisz współrzędne w pikselach."),wraplength=690,padding=8).grid(row=0,column=0,sticky="w")
        pic=canvas(dialog); pic.grid(row=1,column=0,sticky="nsew",padx=8)
        row=ttk.Frame(dialog,padding=8); row.grid(row=2,column=0,sticky="ew")
        vars_=[tk.StringVar(dialog,value=str(x)) for x in old]
        for var,label in zip(vars_,("X","Y","Szer.","Wys.")):
            ttk.Label(row,text=tr(label)).pack(side="left")
            ttk.Entry(row,textvariable=var,width=7).pack(side="left",padx=(2,7))
        footer=ttk.Frame(dialog,padding=(8,0,8,7));footer.grid(row=3,column=0,sticky="ew")
        warning=ttk.Label(footer,style="Muted.TLabel")
        warning.pack(side="left")
        assets={"source":None,"origin":None,"start":None,"photo":None}
        def values():
            x,y,w,h=(int(v.get()) for v in vars_)
            if min(x,y)<0 or min(w,h)<1 or x+w>width or y+h>height:
                raise ValueError(tr("Kadr musi mieścić się w obrazie."))
            return x,y,w,h
        def outline(*args):
            pic.delete("outline")
            if not assets["origin"]: return
            try: x,y,w,h=values()
            except ValueError: return
            ox,oy,sx,sy=assets["origin"]
            pic.create_rectangle(ox+x*sx,oy+y*sy,ox+(x+w)*sx,oy+(y+h)*sy,outline=GOLD,width=2,tags="outline")
        def background(*args):
            if not dialog.winfo_exists(): return
            W,H=max(2,pic.winfo_width()),max(2,pic.winfo_height())
            pic.delete("all")
            if assets["source"] is None:
                pic.create_text(W/2,H/2,text=tr("Wczytywanie obrazu źródłowego…"),fill=DIM)
                return
            img=assets["source"].copy()
            img.thumbnail((W,H),Image.Resampling.LANCZOS)
            assets["photo"]=ImageTk.PhotoImage(img,master=dialog)
            ox,oy=(W-img.width)/2,(H-img.height)/2
            assets["origin"]=(ox,oy,img.width/width,img.height/height)
            pic.create_image(ox,oy,anchor="nw",image=assets["photo"])
            outline()
        def point(e):
            ox,oy,sx,sy=assets["origin"]
            return min(width,max(0,round((e.x-ox)/sx))),min(height,max(0,round((e.y-oy)/sy)))
        def drag(e):
            if not assets["start"]: return
            ax,ay=assets["start"]; bx,by=point(e)
            if ax==bx or ay==by: return
            for v,value in zip(vars_,(min(ax,bx),min(ay,by),abs(bx-ax),abs(by-ay))): v.set(str(value))
        def save():
            try: rect=list(values())
            except ValueError:
                warning.configure(text=tr("Sprawdź położenie i rozmiar."));return
            dialog.destroy()
            self._edit(crop=rect)
        def ready(img):
            if dialog.winfo_exists():
                assets["source"]=img; background()
        for v in vars_: v.trace_add("write",outline)
        pic.bind("<Configure>",background)
        pic.bind("<ButtonPress-1>",lambda e:assets.update(start=point(e)) if assets["origin"] else None)
        pic.bind("<B1-Motion>",drag)
        button(footer,"Zastosuj",save,True).pack(side="right")
        button(footer,"Anuluj",dialog.destroy).pack(side="right",padx=5)
        button(footer,"Cały obraz",lambda:[v.set(str(a)) for v,a in zip(vars_,(0,0,width,height))]).pack(side="right")
        dialog.bind("<Escape>",lambda e:dialog.destroy())
        dialog.bind("<Return>",lambda e:save())
        dialog.grab_set()
        import imaging
        settings=dict(f["settings"],rotation=0,flip=False)
        self.app.run(lambda:imaging.render_preview(f["source"],settings=settings,max_size=1050),ready)
