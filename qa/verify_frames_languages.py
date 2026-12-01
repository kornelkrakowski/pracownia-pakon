"""Exercise six languages in the actual native workspaces, entirely on temporary scans."""
import sys
import tempfile
import time
import tkinter as tk
import traceback
from pathlib import Path
from string import Formatter
from tkinter import ttk
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import language
from desktop_frames import FramesUI
from lang_frames import ROWS
from workstation import Workstation


def children(widget):
    for child in widget.winfo_children():
        yield child
        yield from children(child)


def widgets_named(widget, name, kind):
    return [child for child in children(widget) if isinstance(child, kind) and str(child.cget("text")) == name]


def select_choice(widget, display_value):
    choice = next(child for child in children(widget) if isinstance(child, ttk.Combobox)
                  and display_value in child.cget("values"))
    choice.current(choice.cget("values").index(display_value))
    choice.event_generate("<<ComboboxSelected>>")
    return choice


def canvas_text(canvas):
    return [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]


def wait_for(root, predicate):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Native preview timed out")


class TestWindow:
    def __init__(self, root, station, export_dir):
        self.root, self.station, self.export_dir = root, station, export_dir
        self.page = "sheet"
        self.last_export = []
        self.sheet = ttk.Frame(root)
        self.edit = ttk.Frame(root)

    def construct(self, saved=None):
        self.frames = FramesUI(self, self.sheet, self.edit)
        self.frames.restore_view(saved)
        self.view(self.page)

    def rebuild(self):
        old = self.frames
        saved = old.capture_view()
        old.close()
        assert old.key_binding not in self.root.bind("<KeyPress>")
        for page in (self.sheet, self.edit):
            for widget in page.winfo_children():
                widget.destroy()
        return saved

    def view(self, name):
        self.page = name
        shown, hidden = (self.sheet, self.edit) if name == "sheet" else (self.edit, self.sheet)
        hidden.pack_forget()
        shown.pack(fill="both", expand=True)
        self.frames.refresh(self.station.state())
        self.root.update_idletasks()

    def select_roll(self, roll):
        self.station.manage_roll("select", {"id": roll})
        self.view(self.page)

    def run(self, fn, done=None):
        result = fn()
        if done:
            done(result)
        self.frames.refresh(self.station.state())

    def export_frames(self, ids, project=False):
        data = {"ids": ids, "directory": str(self.export_dir), "format": "tiff"}
        if project:
            self.last_export = self.station.export_project(data)["paths"]
        else:
            self.last_export = self.station.export(data)

    def message(self, text):
        raise AssertionError(text)


def run():
    for row in ROWS:
        assert len(row) == 6 and all(item.strip() for item in row)
        fields = lambda value: {key for _, key, _, _ in Formatter().parse(value) if key is not None}
        assert all(fields(item) == fields(row[0]) for item in row[1:]), row[0]

    root = tk.Tk()
    root.geometry("825x565+16000+16000")
    callback_errors = []
    root.report_callback_exception = lambda *exc: callback_errors.append("".join(traceback.format_exception(*exc)))
    independent = root.bind("<KeyPress>", lambda _: None, add="+")
    try:
        with tempfile.TemporaryDirectory(prefix="pakon-frame-lang-") as directory:
            tmp = Path(directory)
            with patch("workstation.scanner_monitor.desktop_provider", return_value=None):
                station = Workstation(tmp)
            custom = "Stykówka {København}"
            station.manage_roll("add", {"names": [custom, "Río – ów"]})
            rolls = station.album.rolls
            for i, roll in enumerate(rolls):
                path = tmp / f"Obrazy_{i}.png"
                Image.new("RGB", (78, 64), (201, 140 + i, 77)).save(path)
                station.import_images({"rollId": roll["id"], "paths": [str(path)], "mode": "frames", "film": "positive"})
            station.manage_roll("select", {"id": rolls[0]["id"]})
            name = station.state()["frames"][0]["name"]
            app = TestWindow(root, station, tmp / "export")
            app.export_dir.mkdir()
            saved = None
            for code in language.LANGUAGES:
                language.set_language(code)
                tr = language.tr
                app.construct(saved)
                ui = app.frames
                if saved:
                    assert ui.current_id == saved["frame"] and ui.selection == set(saved["selection"])
                    assert ui.zoom == saved["zoom"] and ui.zone.get() == saved["zone"]
                    assert ui.scope.get() == saved["scope"] and ui.tile_size.get() == saved["size"]
                    assert ui.review_filter.get() == saved["filter"] and ui.inspector.index("current") == saved["tab"]
                assert independent in root.bind("<KeyPress>")
                app.view("sheet")
                assert widgets_named(app.sheet, tr("Stykówka"), ttk.Label)
                select_choice(app.sheet, tr("Cały projekt"))
                select_choice(app.sheet, tr("Wszystkie"))
                select_choice(app.sheet, tr("Małe"))
                assert ui.scope.get() == "project" and ui.tile_size.get() == "small"
                wait_for(root, lambda: sum(ui.grid.type(i) == "image" for i in ui.grid.find_all()) == 2)
                assert any(custom in text for text in canvas_text(ui.grid))
                widgets_named(app.sheet, tr("Zaznacz widoczne"), ttk.Button)[0].invoke()
                widgets_named(app.sheet, tr("Wybierz"), ttk.Button)[0].invoke()
                select_choice(app.sheet, tr("Wybrane"))
                assert ui.review_filter.get() == "pick" and len(ui.selected_ids()) == 2
                assert tr("Wybrana") in canvas_text_after_update(root, ui.grid)
                assert tr("Widoczne: {count}   ·   Zaznaczone: {selected}", count=2, selected=2) in ui.sheet_status.cget("text")
                widgets_named(app.sheet, tr("Eksportuj zaznaczone"), ttk.Button)[0].invoke()
                assert len(app.last_export) == 2 and all(Path(file).is_file() for file in app.last_export)
                for widget in ui.sheet_actions:
                    last_x = widget.winfo_rootx() + widget.winfo_width()
                    assert last_x <= root.winfo_rootx() + root.winfo_width(), (code, widget.cget("text"))
                ui.open_frame(rolls[0]["frames"][0]["id"], rolls[0]["id"])
                assert widgets_named(app.edit, tr("Ciemnia"), ttk.Label)
                assert name in ui.edit_caption.cget("text") and custom in ui.edit_caption.cget("text")
                assert ui.mark_status.cget("text") == tr("Ocena · {rating}", rating=tr("Wybrana"))
                select_choice(app.edit, tr("Negatyw C-41"))
                assert station.state()["frames"][0]["settings"]["process"] == "c41"
                assert ui.process.get() == tr("Negatyw C-41")
                ui.inspector.select(1)
                select_choice(app.edit, tr("Cienie"))
                ui.vars["red"].set(13)
                ui._commit_scale("red")
                assert station.state()["frames"][0]["settings"]["zones"]["shadows"]["red"] == 13
                wait_for(root, lambda: len(ui.hist.find_all()) == 3)
                assert ui.file_labels["ir_path"].cget("text") == tr("Brak osobnego pliku IR")
                ui.crop()
                dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                assert dialog.title() == tr("Kadrowanie · {name}", name=name)
                assert widgets_named(dialog, tr("Zastosuj"), ttk.Button)
                widgets_named(dialog, tr("Anuluj"), ttk.Button)[0].invoke()
                ui.zoom = True
                saved = app.rebuild()
                assert not callback_errors, callback_errors
                print(f"{code}: passed")
    finally:
        root.destroy()


def canvas_text_after_update(root, canvas):
    root.update_idletasks()
    return canvas_text(canvas)


if __name__ == "__main__":
    run()
