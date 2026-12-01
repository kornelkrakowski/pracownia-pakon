"""Switch the live desktop with an unsaved project, verify preferences, and preserve operator data."""
import tempfile
import tkinter as tk
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from desktop import Desktop
from language import LANGUAGES, current_language, load_preference, save_preference, tr
from workstation import Workstation


def main():
    with tempfile.TemporaryDirectory() as work:
        storage = Path(work)
        save_preference(storage, "pl")
        station = Workstation(storage)
        station.refresh = lambda: None
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(str(error))
        app = Desktop(root, station)
        app.change_language("en")
        assert app.project_name.get() == "New project" and app.active_title.cget("text") == "New roll"
        station.rename_project("Projekt")
        station.manage_roll("rename", {"id": station.album.active_id, "name": "Widok"})
        app.refresh()
        old_id = station.album.active_id
        for code in LANGUAGES:
            app.view("scanner")
            # Invoke the actual menu command (including its idle callback).
            bar = root.nametowidget(root["menu"])
            submenu = root.nametowidget(bar.entrycget(bar.index("end"), "menu"))
            submenu.invoke(list(LANGUAGES).index(code))
            root.update()
            assert current_language() == code and app.page == "scanner", (code, app.page)
            assert app.notebook.tab(app.tabs["sheet"], "text") == tr("Stykówka")
            assert app.project_name.get() == "Projekt" and app.active_title.cget("text") == "Widok"
            assert station.dirty and station.album.active_id == old_id
            load_preference(storage)
            assert current_language() == code
        assert not errors, errors
        app._destroy()
        station.close()
        print("PASS: live menu, six locales, preference reload, unsaved project, names, active tab and roll")


if __name__ == "__main__":
    main()

