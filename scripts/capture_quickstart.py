"""Render the README quickstart screenshots from fixture data (simulated scanner).

    xvfb-run -a -s "-screen 0 1700x1200x24" venv/bin/python scripts/capture_quickstart.py

Nothing here touches the real scanner: PERF4000_FAKE=1 selects the simulator and
all scratch output goes to /tmp/p4; only the two PNGs are written into docs/.

Grabbing notes: the window is sized ONCE, before it is shown, and the grab waits
until the main loop has nothing pending - resizing an already-mapped GTK window
and grabbing straight away captures half-repainted regions as black or striped
blocks.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ["PERF4000_FAKE"] = "1"
TMP = Path("/tmp/perf4000-quickstart")
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True)
XDG = Path(tempfile.mkdtemp(prefix="p4x-"))
os.environ["XDG_CONFIG_HOME"] = str(XDG / "cfg")
os.environ["XDG_STATE_HOME"] = str(XDG / "state")
os.environ["PERF4000_PROGRESS"] = str(TMP / "progress.json")
# a real scan running on the host must not paint its canvas into these shots
os.environ["PERF4000_LIVE"] = str(TMP / "live.bin")
os.environ["PERF4000_ROLLS_DB"] = str(TMP / "rolls.db")
os.environ["PERF4000_LOG"] = str(TMP / "log.txt")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import numpy as np  # noqa: E402
import tifffile  # noqa: E402

from perf4000 import api, gui, progress as prog  # noqa: E402

W, H = 1640, 1060


def pump(seconds=1.0):
    """Run the main loop for a while, then drain it completely."""
    end = time.time() + seconds
    ctx = GLib.MainContext.default()
    while time.time() < end:
        while ctx.pending():
            ctx.iteration(False)
        Gtk.main_iteration_do(False)
        time.sleep(0.02)
    while ctx.pending():
        ctx.iteration(False)


def park_pointer():
    """Move the X pointer out of the window.

    Left over the window it hovers a widget for half a second and GTK pops a
    tooltip, which lands in the grab as an unexplained white box on the picture.
    """
    try:
        screen = Gdk.Screen.get_default()
        seat = Gdk.Display.get_default().get_default_seat()
        seat.get_pointer().warp(screen, screen.get_width() - 4,
                                screen.get_height() - 4)
    except Exception as exc:  # noqa: BLE001
        print("pointer park failed:", exc)
    pump(0.6)


def grab(win, path):
    park_pointer()
    gdkwin = win.get_window()
    if gdkwin is None:
        raise SystemExit("no window")
    pump(1.5)                      # let every queued redraw finish first
    w, h = gdkwin.get_width(), gdkwin.get_height()
    pb = Gdk.pixbuf_get_from_window(gdkwin, 0, 0, w, h)
    if pb is None:
        raise SystemExit("pixbuf grab failed")
    pb.savev(str(path), "png", [], [])
    print(f"wrote {path}  {w}x{h}")


out = TMP / "roll01"
out.mkdir(parents=True)
rc, text = api.preview(out, "negative", "135", True, 8.0, None)
print("preview rc", rc)
plan = json.loads((out / "plan.json").read_text())
print("frames", len(plan["frames"]))

win = gui.NKFilmWindow()
win.set_default_size(W, H)
win.resize(W, H)
win.show_all()
pump(1.5)
park_pointer()

# ---- shot 1: preview with the boxes drawn and the frame list populated
win.roll_entry.set_text("roll01")
win._show_plan_dir(out)
win.set_status(f"{len(plan['frames'])} frames found")
pump(1.5)
grab(win, REPO / "docs" / "quickstart-preview.png")

# ---- shot 2: mid-scan, the previous frame still on screen, activity line live
win.busy = True
win._begin_progress()
# a plausible negative for the 'previous frame' preview (a soft orange frame
# with a darker subject and fine grain) - white noise reads as a broken picture
frame1 = TMP / "roll01_s1_f02.tif"
rng = np.random.default_rng(7)
h, w = 800, 1200
yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
img = np.empty((h, w, 3), np.float32)
img[...] = (30000.0, 19000.0, 9500.0)
head = (((xx - w * 0.50) / (w * 0.10)) ** 2 + ((yy - h * 0.52) / (h * 0.19)) ** 2) < 1
body = (((xx - w * 0.50) / (w * 0.30)) ** 2 + ((yy - h * 1.05) / (h * 0.38)) ** 2) < 1
img[head | body] *= 0.55
img += rng.normal(0, 420, img.shape)
img *= (1.0 - 0.35 * (((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2))[..., None]
tifffile.imwrite(frame1, np.clip(img, 0, 65535).astype(np.uint16))
n = len(plan["frames"])
prog.write(op="scan", phase="scan", frame=3, frames_total=n, frames_done=2, percent=45)
prog.write_writer(step="ice", frame=2, frames_total=n, frames_done=2, percent=60)
prog.write_last(output=str(frame1), frame=2, frames_total=n, frames_done=2)
win.preview.set_preview(gui._load_frame_view(frame1), [])
win._tick_progress()
win.set_status("scanning")
pump(1.5)
print("caption", repr(win.preview.caption))
lab = win.activity_label
print("activity label", lab.get_visible(), repr(lab.get_text()),
      lab.get_allocation().width)
grab(win, REPO / "docs" / "quickstart-scan.png")
win.destroy()
shutil.rmtree(XDG, ignore_errors=True)
print("scratch:", TMP)
