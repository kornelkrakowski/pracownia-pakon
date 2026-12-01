"""Exercise the actual native shell with synthetic frames. No scanner, network or user project."""
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tkinter as tk
from PIL import Image, ImageChops
from desktop import Desktop
from workstation import Workstation


def wait(root, check, timeout=12):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        root.update()
        if check():
            return
        time.sleep(.025)
    raise AssertionError("Native UI did not reach the expected state")


def main():
    with tempfile.TemporaryDirectory(prefix="pakon-desktop-") as tmp:
        folder = Path(tmp)
        station = Workstation(folder)
        station.refresh = lambda: None
        image = folder / "test.png"
        ImageChops.offset(Image.linear_gradient("L").convert("RGB"), 8, 24).save(image)
        errors = []
        root = tk.Tk()
        root.report_callback_exception = lambda kind, error, trace: errors.append(str(error))
        root.withdraw()
        with patch("desktop.messagebox.showerror", side_effect=lambda *a, **k: errors.append(str(a))):
            ui = Desktop(root, station)
            ui.root.update_idletasks()
            with patch("desktop.Options") as options:
                options.return_value.result = [["Film A", "Film B"]]
                ui.add_rolls()
            wait(root, lambda: ui.pending == 0 and len(ui.state["rolls"]) == 2)
            roll_a, roll_b = [r["id"] for r in ui.state["rolls"]]
            with patch("desktop.filedialog.askopenfilenames", return_value=(str(image),)), patch("desktop.Options") as options:
                options.return_value.result = ["frames", "auto", "positive"]
                ui.import_images()
            wait(root, lambda: ui.page == "sheet" and len(ui.state["frames"]) == 1)
            frame = ui.state["frames"][0]["id"]
            ui.view("project")
            wait(root, lambda: ui.cover_image is not None)
            ui.frames.open_frame(frame,roll_a)
            wait(root, lambda: ui.page == "edit")
            ui.frames.rotate(90)
            wait(root, lambda: ui.state["frames"][0]["settings"]["rotation"] == 90)
            ui.select_roll(roll_b)
            ui.view("scanner")
            assert ui.state["activeRollId"] == roll_b and ui.state["scanning"] is False
            ui.view("project")
            target = folder / "okno.pakon"
            with patch("desktop.filedialog.asksaveasfilename", return_value=str(target)):
                ui.save()
            wait(root, lambda: ui.pending == 0 and target.is_file() and not ui.state["dirty"])
            ui.replace_project()
            try:
                wait(root, lambda: ui.pending == 0 and len(ui.state["rolls"]) == 1)
            except AssertionError:
                raise AssertionError((errors, ui.last_message.get(), ui.pending, ui.state["rolls"])) from None
            ui.replace_project(str(target))
            wait(root, lambda: ui.pending == 0 and len(ui.state["rolls"]) == 2)
            ui.select_roll(roll_a)
            with patch("desktop.Options") as options, patch("desktop.filedialog.askdirectory", return_value=str(folder)):
                options.return_value.result = ["tiff", "order"]
                ui.export_frames([ui.state["frames"][0]["id"]])
            wait(root, lambda: ui.pending == 0 and bool(list(folder.glob("*.tif"))))
            assert not errors, errors
            ui.close()
            assert ui.closed
        station.close()
        print("PASS: native tabs, two rolls, import, preview, rotate, save, reopen, export and close.")


if __name__ == "__main__":
    main()
