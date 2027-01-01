"""Perf4000 - a GTK 3 desktop application for the Nikon Coolscan LS-4000.

One window, the strip on screen: Preview discovers the frames and draws the
six rectangles over the thumbnail; each frame has an offset you can nudge in
millimetres; Scan runs the strip into a roll; Eject hands the strip back.
All work goes through perf4000.api - the same functions the CLI uses - so the
scanner stays under one owner.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
try:  # Gtk 4 typelib is not installed on M90q; the app targets 3.0
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango
except (ValueError, ImportError) as exc:  # pragma: no cover
    raise SystemExit(f"GTK 3 is required: {exc}")

from . import api, cli, debuglog, env, exposure, liveframe, measure, outputs, presets

APP_ID = "au.homelab.perf4000"

# Stop now: the red destructive-action colour toned down ~50% toward white, so
# the one button that drops the frame in the scanner reads as "stop", not as an
# alarm.  Dark text on pink, a shade deeper on hover and press.
STOP_NOW_CSS = b"""
button.nk-stop-now {
    background-image: none;
    background-color: #f1989c;
    border-color: #d38388;
    color: #3d1519;
    text-shadow: none;
}
button.nk-stop-now:hover {
    background-image: none;
    background-color: #e78388;
    border-color: #c87379;
    color: #3d1519;
}
button.nk-stop-now:active,
button.nk-stop-now:checked {
    background-image: none;
    background-color: #da6e74;
    border-color: #b9646a;
    color: #2e0f12;
}
button.nk-stop-now:disabled {
    background-image: none;
    background-color: #e8d6d7;
    border-color: #cfc0c1;
    color: #8a7a7b;
}
"""



# The window theme: flat surfaces, soft 1px borders, rounded corners.  One
# screen-wide provider applied in main(); it changes only the look - no widget
# is added, moved or resized by it.
APP_CSS = b"""
window, .background {
    background-color: #eceff3;
    color: #1d2127;
}
button {
    background-image: none;
    background-color: #ffffff;
    border: 1px solid #d3d8df;
    border-radius: 6px;
    box-shadow: none;
    text-shadow: none;
    padding: 4px 10px;
    color: #1d2127;
}
button:hover {
    background-image: none;
    background-color: #eef1f5;
    border-color: #c2c9d3;
}
button:active, button:checked {
    background-image: none;
    background-color: #e2e7ef;
    border-color: #b6bec9;
    box-shadow: none;
}
button:disabled {
    background-image: none;
    background-color: #f1f2f5;
    border-color: #e0e3e8;
    color: #9aa1ac;
}
button:focus {
    box-shadow: none;
    outline-color: rgba(59,130,246,0.35);
}
entry {
    background-image: none;
    background-color: #f4f6f9;
    border: 1px solid #dfe3e9;
    border-radius: 6px;
    box-shadow: none;
    color: #1d2127;
}
entry:focus {
    background-color: #ffffff;
    border-color: #7ba6f5;
    box-shadow: none;
}
spinbutton entry {
    border-radius: 6px 0 0 6px;
}
spinbutton button {
    border-radius: 0;
    padding: 2px 6px;
}
combobox button {
    background-color: #f4f6f9;
    border: 1px solid #dfe3e9;
    padding: 3px 8px;
}
combobox button:hover {
    background-color: #ffffff;
}
frame {
    background-color: #ffffff;
    border-radius: 8px;
}
frame > border {
    border: 1px solid #e1e5ea;
    border-radius: 8px;
    background-color: #ffffff;
}
frame > label {
    color: #5c6672;
    font-weight: 600;
}
listbox {
    background-color: #ffffff;
}
listbox row {
    border-radius: 5px;
    padding: 1px 2px;
}
listbox row:selected {
    background-color: #e6eefc;
}
textview {
    background-color: #fbfcfd;
    color: #2b3138;
}
textview text {
    background-color: #fbfcfd;
    color: #2b3138;
}
progressbar trough {
    background-color: #e3e7ed;
    border: none;
    border-radius: 4px;
    min-height: 6px;
}
progressbar progress {
    background-image: none;
    background-color: #3b82f6;
    border-radius: 4px;
    min-height: 6px;
}
/* the progress panel's own bars: tall enough to read at a glance */
progressbar.nk-prog trough, progressbar.nk-prog progress {
    min-height: 12px;
}
.nk-prog-name {
    font-weight: 600;
    color: #2b3138;
}
.nk-prog-pct {
    color: #2b3138;
}
.nk-bad {
    border-color: #c0392b;
    box-shadow: 0 0 0 1px #c0392b inset;
}

scrollbar {
    background-color: transparent;
    border: none;
}
scrollbar trough {
    background-color: transparent;
    border: none;
}
scrollbar slider {
    background-color: #aab2be;
    border: none;
    border-radius: 4px;
    min-width: 9px;
    min-height: 9px;
}
scrollbar slider:hover {
    background-color: #7f8996;
}
scrollbar slider:active {
    background-color: #5f6874;
}
/* tooltips: fully opaque and square - a rounded/bordered RGBA tooltip window
   drops subpixel antialiasing and the text looks fuzzy */
tooltip, tooltip.background {
    background-color: #ffffff;
    color: #1d2127;
    border: none;
    border-radius: 0;
    box-shadow: none;
}
tooltip label {
    color: #1d2127;
}
checkbutton check:checked {
    background-image: none;
    background-color: #3b82f6;
    border-color: #3b82f6;
}
"""


def _style_app():
    """Apply APP_CSS to the screen; returns the provider (kept alive)."""
    try:
        screen = Gdk.Screen.get_default()
        if screen is None:
            return None
        prov = Gtk.CssProvider()
        prov.load_from_data(APP_CSS)
        Gtk.StyleContext.add_provider_for_screen(
            screen, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        return prov
    except Exception:  # noqa: BLE001  (a theme must never stop the app)
        return None


def _style_stop_now(btn):
    """Pink Stop now button: class + widget-level CSS (no screen-wide provider)."""
    ctx = btn.get_style_context()
    ctx.add_class("nk-stop-now")
    provider = Gtk.CssProvider()
    provider.load_from_data(STOP_NOW_CSS)
    ctx.add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return provider
DEFAULT_ROOT = env.default_scan_root()

# ---------------------------------------------------------------------------
# Hover tips, in plain words. Keys are the visible text of a label or button;
# _apply_tips() walks the window at the end of __init__ and only fills in a
# tip that is not already set, so anything written where the widget is made
# wins over this table.
# ---------------------------------------------------------------------------
# Strip-pane zoom: 1.0x is fit-to-pane, 5.0x the closest look.
ZOOM_MIN = 1.0
ZOOM_MAX = 5.0
ZOOM_STEP = 0.25


def _zoom_text(z):
    z = float(z)
    return f"{z:.1f}x" if abs(z - round(z)) < 1e-9 else f"{z:g}x"


PLAIN_TIPS = {
    # labels
    "Roll": "What to call this film roll. It becomes the start of every file "
            "name, and the notes and the roll log go in a folder of the same "
            "name.",
    "Strip (0 auto)": "Which strip of frames on the film you are scanning. "
                      "Leave it at 0 and the app finds the strips itself. "
                      "A strip number that is already on disk puts the new "
                      "frames after the existing ones instead of overwriting them.",
    "Target": "Which program opens the saved files - it also decides their "
              "names and what is saved beside them.\n"
              "negpy - Perf4000's own editor: an RGB TIFF plus a matching "
              "_IR.tif infrared file. Dust removal and nkscan ICE are greyed "
              "out here, because negpy does its own cleaning from that IR "
              "file. negpy is the usual choice.\n"
              "nlp - Negative Lab Pro inside Lightroom: an RGB TIFF only; "
              "the infrared pass is used to make it and then not kept.\n"
              "dng - a Camera Raw style file for Lightroom / Photoshop: the "
              "infrared goes inside the one file.",
    "DPI": "How finely the scanner samples the film.\n"
           "4000 is full resolution for this scanner; lower is quicker and "
           "smaller.",
    "Samples": "How many times the scanner reads each line as the film moves.\n"
               "More means less electronic fizz, and a slower scan.",
    "Measure dpi": "How carefully the quick Measure pass looks for the frame "
                   "edges.\n250 is fast and usually enough; 1000 is slower "
                   "and picks up fainter edges.",
    "Out dpi": "Size of the saved picture.\n"
               "4000 keeps every pixel the scanner captured; 3000 saves "
               "smaller.",
    "Compress": "How the picture is packed into the TIFF. Every option is "
                "lossless.\n"
                "jxl - default, smallest | lzma - previous default | "
                "deflate - most widely readable | zstd | none",
    "GEM": "Our own rebuild of Nikon Digital GEM grain reduction.\n"
           "off (default) to 4 (strongest); applied after dust removal, on the "
           "grain only, on the way to the TIFF.",
    "ROC": "Digital ROC for faded film - the DRAGNKL1.dll chain ported "\
           "(records, stat, inlut, crosstalk, level LUT).\n"
           "off (default) to 10 (Nikon's default is 5); applied after GEM, on "
           "the way to the TIFF.",
    "Exposure": "Brightness multiplier on top of what the scanner measured.\n"
                "1.00 is the scanner's own choice; 0.50 one stop darker, 2.00 "
                "one stop brighter.\n"
                "A negative's shadows sit at the top of the raw range: when the "
                "box is red or orange they are clipping. Lower Exposure (or let "
                "Clip guard do it per frame) - HDR cannot bring clipped pixels back.\n"
                "This field applies to every frame; a frame's own x... box in the "
                "frame list overrides it for that frame.",
    "Passes": "How many times each frame is scanned and the results averaged.\n"
              "More passes means less noise, and a scan that takes that many "
              "times longer.",
    "HDR": "Also scan a darker and a brighter copy of each frame and merge "
           "them, so highlights and shadows both keep detail. Slow.\n"
           "It helps the dense end (the bright pass). A frame already clipped at "
           "the ceiling is not recovered by it: lower Exposure instead.",
    "Frames": "Which frames to scan, by their number on the strip.\n"
              "Empty or all means every frame; otherwise one (3), a list (1,4), "
              "a range (1-3) or any mix (1, 3-4, 6). Spaces are fine.\n"
              "A number the strip does not have is refused. The rest are left alone.",
    "WB": "How the three colours are metered (this is scanner gain, not a "
          "colour correction).\n"
          "default - what the film type wants: negatives meter each colour "
          "separately, so the film base comes up at one common level (that is "
          "what removes an orange base); slides share one exposure\n"
          "lock - one shared exposure for all three colours, so whatever the "
          "base or a haze carries stays in the scan (more range, cast kept)\n"
          "unlock - forces the colours apart.\n"
          "A cast that is not the base - a blue haze on a clear-base film like "
          "Aerocolor - is best levelled in the editor (NegPy's WB picker), on "
          "the positive, not here.",
    "Film stock": "The film make and type. Only a label: written into the note "
                  "beside the image and into the file's own details. It does "
                  "not change how the scan is made.",
    "Frames (offset in mm)": "One line for each frame the scanner found. The "
                             "number is how far the frame sits along the "
                             "strip, in millimetres, from where it was "
                             "expected.",
    "Strip": "The picture of the strip as it sits in the scanner. A box is "
             "drawn round each frame - drag a box to move that frame's "
             "position.",
    "Log": "What the app has been doing, newest at the bottom.",
    "1.0x": "How much the strip picture is magnified.",
    "(drag a box along the strip to set its offset)":
        "Drag a box along the strip to move that frame's position; the number "
        "on the right is the shift in millimetres.",
    "Zoom in - drag a box to move that frame's offset":
        "Make the preview bigger. Drag a frame's box to move it.",
    # buttons
    "Status": "Ask the scanner how it is doing: switched on, film loaded, "
              "holder in place.",
    "Preview strip": "Take a quick, low-resolution picture of the film in the "
                     "scanner so the app can show you where the frames are.",
    "Load plan": "Open a plan saved by an earlier preview, so you can scan "
                 "without previewing the strip again.",
    "Measure": "Find the exact edges of every frame with a few quick passes, "
               "and work out where each frame sits along the strip.",
    "Scan strip": "Scan the frames listed on the right and save them to disk. "
                  "Needs a preview and a measure first.",
    "Full auto": "Do the whole job in one go: preview, measure, scan every "
                 "frame, then eject the film.",
    "Eject": "Send the film back to where you can take the strip out.",
    "Stop after frame": "Let the frame being scanned finish, then stop. Frames "
                        "already saved are skipped when you run again.",
}

# Tips for the controls themselves (the dropdown box and the number box), by
# attribute name, used when the widget has no tip of its own.
CONTROL_TIPS = {
    "roll_entry": PLAIN_TIPS["Roll"],
    "strip_spin": PLAIN_TIPS["Strip (0 auto)"],
    "target_combo": PLAIN_TIPS["Target"],
    "dpi_combo": PLAIN_TIPS["DPI"],
    "measure_dpi": PLAIN_TIPS["Measure dpi"],
    "out_dpi_combo": PLAIN_TIPS["Out dpi"],
    "compress_combo": PLAIN_TIPS["Compress"],
    "frames_entry": PLAIN_TIPS["Frames"],
    "exposure_spin": PLAIN_TIPS["Exposure"],
    "passes_spin": PLAIN_TIPS["Passes"],
    "hdr_combo": PLAIN_TIPS["HDR"],
    "gem_combo": PLAIN_TIPS["GEM"],
    "roc_combo": PLAIN_TIPS["ROC"],
    "wb_combo": PLAIN_TIPS["WB"],
    "stock_entry": PLAIN_TIPS["Film stock"],
    "progress_bar": "Scanner row: how far through the whole run the scanner is - the frames \
already saved plus the part of the frame it is scanning now.",
    "progress_save": "Saving row: how far through cleaning up and saving one frame the \
app is - dust removal, GEM, ROC, the encode, the margins and the checksum. It \
shows while a frame is being written, which carries on after the scanner has \
moved to the next frame.",
    "preview": "The strip as the scanner sees it.",
}



def _load_thumbnail(path):
    """Thumbnail TIFF -> PIL image, stretched to a usable 8-bit range."""
    import numpy as np
    import tifffile
    from PIL import Image

    a = tifffile.imread(path)
    if a.ndim == 3 and a.shape[2] >= 3:
        a = a[..., :3]
    a = a.astype(np.float32)
    hi = float(np.percentile(a[::2, ::2], 99.5)) or 1.0
    a = np.clip(a / hi * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(a)


def _load_frame_view(path, target_w=1100):
    """A scanned 16-bit frame, subsampled for display; no tone curve, raw negative."""
    import numpy as np
    import tifffile
    from PIL import Image

    a = tifffile.imread(path)
    if a.ndim == 3 and a.shape[2] >= 3:
        a = a[..., :3]
    step = max(1, int(np.ceil(max(a.shape[0], a.shape[1]) / target_w)))
    a = a[::step, ::step].astype(np.float32)
    hi = float(np.percentile(a[::2, ::2], 99.5)) or 1.0
    a = np.clip(a / hi * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(a)


def _live_caption(p):
    """One line of live text for the strip pane while an operation runs.

    The same words as the scanner row of the progress panel, in capitals:
    'SCANNER   frame 3 of 6   45 %'.  The pane and the panel must not tell
    the story with different words.
    """
    from . import progress as prog
    row = prog.scan_row(p)
    if not row:
        return ""
    name, text, pct = row
    bits = [name.upper()]
    if text:
        bits.append(text)
    if pct is not None:
        bits.append(f"{pct} %")
    return "   ".join(bits)


def frame_summary(sidecar):
    """One short line for a frame row, read from the frame's own sidecar.

    e.g. 'cleaned 0.7 % - GEM 1 - ROC off'.  Absent parts are left out.
    """
    if not isinstance(sidecar, dict):
        return ""
    bits = []
    try:
        off = float(sidecar.get("offset_mm") or 0.0)
    except (TypeError, ValueError):
        off = 0.0
    if abs(off) >= 0.005:
        bits.append(f"window {off:+.2f} mm")
    try:
        ef = float(sidecar.get("exposure_factor") or 1.0)
    except (TypeError, ValueError):
        ef = 1.0
    if abs(ef - 1.0) > 1e-6:
        bits.append(f"exposed x{ef:g}")
        src = sidecar.get("exposure_source")
        if src == "manual":
            bits[-1] += " (by hand)"
    ice = sidecar.get("ice") or {}
    mf = ice.get("masked_fraction")
    if mf is not None:
        try:
            bits.append(f"cleaned {float(mf) * 100.0:.1f} %")
        except (TypeError, ValueError):
            pass
    gem = sidecar.get("gem") or {}
    lvl = gem.get("level")
    if lvl is not None:
        try:
            if float(lvl) > 0:
                bits.append(f"GEM {float(lvl):g}")
        except (TypeError, ValueError):
            pass
    roc = sidecar.get("roc") or {}
    rl = roc.get("level") if isinstance(roc, dict) else None
    try:
        rl = int(rl) if rl is not None else 0
    except (TypeError, ValueError):
        rl = 0
    bits.append(f"ROC {rl}" if rl > 0 else "ROC off")
    return " - ".join(bits)


def saved_frame_files(text):
    """The RGB TIFFs a scan printed as saved, in the order it printed them.

    The paths are printed indented, one per line, and a roll name may contain
    spaces ("2609 - XA2 - Aerocolor 100 (3)"), so the line is split on the
    indent only: a line counts when its stripped form is an absolute .tif path.
    The infrared sidecars are dropped - they are not frames.
    """
    out = []
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("/") and s.endswith(".tif") and not s.endswith("_IR.tif"):
            out.append(s)
    return out


def saved_frame_count(text, files=None):
    """How many frames a finished scan saved.

    Prefers the CLI's own count ("frames saved: N"), readable whatever the
    roll name looks like, and falls back to counting the printed paths.
    """
    import re
    m = re.search(r"^frames saved:\s*(\d+)\s*$", text or "", re.M)
    if m:
        return int(m.group(1))
    return len(saved_frame_files(text) if files is None else files)


def collapsible_frame(title, content, tip=None, expanded=True):
    """A titled frame whose content folds away when its title is clicked.

    Returns (frame, toggle). The title is a flat toggle button showing a
    small triangle: DOWN while the content is shown, RIGHT when it is hidden.
    `expanded` False starts it folded away.
    """
    frame = Gtk.Frame()
    btn = Gtk.ToggleButton()
    btn.set_relief(Gtk.ReliefStyle.NONE)
    btn.set_active(bool(expanded))
    # show the children first: a widget with no_show_all set is skipped by
    # gtk_widget_show_all() INCLUDING its children, so show them before the
    # flag goes on.  After that the window's show_all() must not force the
    # hidden content back on, and sync() alone decides whether it is shown.
    content.show_all()
    content.set_no_show_all(True)

    def sync(*_):
        on = btn.get_active()
        arrow = "\u25be" if on else "\u25b8"
        btn.set_label(f"{title}  {arrow}")
        content.set_visible(on)

    btn.connect("toggled", sync)
    sync()
    btn.set_tooltip_text(tip or f"Click to hide or show the {title.lower()} panel.")
    frame.set_label_widget(btn)
    frame.add(content)
    return frame, btn


def notify_argv(n_frames):
    """The notify-send command line for a finished strip (None if none saved)."""
    if not n_frames:
        return None
    return ["notify-send", "Perf4000",
            f"Strip complete - {int(n_frames)} frame{'s' if int(n_frames) != 1 else ''} saved"]


def _previous_caption(p, frame=None, total=None):
    """The live line, prefixed so the picture is plainly the PREVIOUS frame.

    While frame N+1 is being scanned the pane deliberately keeps frame N on
    screen.  The line must say so and name it, then carry the live statistics
    of the frame the scanner is on now.
    """
    label = "SHOWING PREVIOUS FRAME"
    if frame is not None:
        label += f" {frame}" + (f" of {total}" if total else "")
    live = _live_caption(p)
    return f"{label}   {live}" if live else label


def kept_offsets_note(text):
    """Status sentence from a measure run that left user offsets alone.

    Measure no longer moves a frame whose offset was dragged or typed by hand;
    it prints a line beginning "kept N offset(s) you set yourself".  Return a
    short sentence for the status line, or None when nothing was kept.
    """
    m = re.search(r"^kept (\d+) offset\(s\) you set yourself", text or "",
                  re.M)
    if not m:
        return None
    n = int(m.group(1))
    return f"kept {n} offset{'s' if n != 1 else ''} you set yourself"


def _offset_set(e):
    """Has this frame's offset been set - by a drag or by the measuring pass?

    `offset_source` says so explicitly ("drag" / "measure" / "manual").  A plan written
    before that field existed is inferred: a suggestion that is already the
    offset, or any non-zero offset, counts as set.
    """
    src = e.get("offset_source")
    if src in ("measure", "drag", "manual"):
        return True
    if "offset_source" in e:
        return False
    s = e.get("suggest_mm")
    if s is not None and abs(float(e.get("offset_mm", 0.0)) - float(s)) < 1e-6:
        return True
    return float(e.get("offset_mm") or 0.0) != 0.0


def _pil_to_pixbuf(img):
    img = img.convert("RGB")
    w, h = img.size
    data = img.tobytes()
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, w, h, w * 3
    )


class PreviewArea(Gtk.DrawingArea):
    """The thumbnail with one box per discovered frame.

    Zoomable, and a box can be dragged along the strip: that sets the frame's
    capture offset by eye, for the frames the margin measurement refused.
    """

    def __init__(self):
        super().__init__()
        self.pixbuf = None
        self.boxes = []  # dicts: cols [c0,c1], rows [r0,r1], blank
        self.zoom = 1.0
        self.mm_per_col = None   # set from the plan by the window
        self.on_moved = None     # callback(box index, delta_mm)
        self.locked = False      # True while a scan/preview is running
        self._drag = None        # (box index, x_start, cols0)
        self._pan = None         # (x, y, hadj value, vadj value): scrolling drag
        self._scroll_acc = 0.0   # wheel travel accumulated for smooth scrolling
        self._cursor = None
        self.caption = None      # overlay text over the image (live progress)
        self.busy_text = None    # shown instead of any image while an op runs
        self.positive = False    # display only: invert the picture (Show as positive)
        self.rotation = 0        # display only: 0/90/180/270 degrees clockwise
        self.src = None          # the last picture handed in, before display flags
        self.highlight = None    # box index briefly lit when its row is clicked
        self.set_size_request(760, 190)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK
                        | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK
                        | Gdk.EventMask.SCROLL_MASK
                        | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.connect("draw", self._on_draw)
        self.connect("button-press-event", self._on_press)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("button-release-event", self._on_release)
        self.connect("scroll-event", self._on_scroll)

    @staticmethod
    def empty_hint():
        """The grey hint shown while there is no picture at all."""
        return "Press Preview strip to find the frames"

    def focus_box(self, i):
        """Light box `i` briefly and scroll the pane so it is centred."""
        if self.pixbuf is None or not (0 <= i < len(self.boxes)):
            return
        self.highlight = i
        sw = getattr(self, "sw", None)
        if sw is not None:
            sc = self._scale()
            x0, y0 = self._origin()
            b = self.boxes[i]
            c0, c1 = b["cols"]
            r0, r1 = b["rows"]
            cx = x0 + (c0 + c1) / 2.0 * sc
            cy = y0 + (r0 + r1) / 2.0 * sc
            for adj, want, view in ((sw.get_hadjustment(), cx,
                                     sw.get_allocated_width()),
                                    (sw.get_vadjustment(), cy,
                                     sw.get_allocated_height())):
                if adj is None:
                    continue
                lo, hi = adj.get_lower(), adj.get_upper() - adj.get_page_size()
                adj.set_value(max(lo, min(hi, want - view / 2.0)))
        self.queue_draw()
        GLib.timeout_add(700, self._clear_highlight)

    def _clear_highlight(self):
        self.highlight = None
        self.queue_draw()
        return False

    # ------------------------------------------------------------- geometry
    def _fit_scale(self):
        """Scale at which 1.0x is shown: the image fitted to the visible pane.

        Follows the scrolled window's allocated size so the strip fills the grey
        pane as the window is resized; falls back to the base 760x190 box before
        the widget is realised.
        """
        if self.pixbuf is None:
            return 1.0
        pw, ph = self.pixbuf.get_width(), self.pixbuf.get_height()
        w, h = 760.0, 190.0
        # the VIEWPORT, not the scrolled window: with scrollbars showing, the
        # window's allocation includes the bars, and fitting to it drew the
        # picture 10-15 px taller than the pane, cut off at the bottom
        _vx, _vy, vw, vh = self._viewport()
        if vw > 60 and vh > 60:
            # leave room for the scrollbars' border so no bar shows at 1.0x
            w, h = vw - 4.0, vh - 4.0
        return min(w / pw, h / ph)

    def _viewport(self):
        """(x, y, w, h) of the part of the widget the scrolled pane shows.

        The widget can be larger than the viewport (zoomed, or a picture taller
        than the pane); anything drawn at its foot is then scrolled out of sight
        or sits under the scrollbars.  With no scrolled window (a bare widget in
        a test) the whole allocation is the viewport.
        """
        sw = getattr(self, "sw", None)
        if sw is not None:
            hadj, vadj = sw.get_hadjustment(), sw.get_vadjustment()
            if hadj is not None and vadj is not None:
                w, h = hadj.get_page_size(), vadj.get_page_size()
                if w > 0 and h > 0:
                    return hadj.get_value(), vadj.get_value(), w, h
        return 0.0, 0.0, self.get_allocated_width(), self.get_allocated_height()

    def _scale(self):
        """Pixels per thumbnail pixel: 1.0x is fit-to-pane, zoom multiplies it."""
        return self._fit_scale() * self.zoom

    def _origin(self):
        """Top-left of the image inside the widget: it is centred, as in _on_draw."""
        pw, ph = self.pixbuf.get_width(), self.pixbuf.get_height()
        s = self._scale()
        return (self.get_allocated_width() - pw * s) / 2.0, \
               (self.get_allocated_height() - ph * s) / 2.0

    def _box_at(self, x, y):
        if self.pixbuf is None:
            return None
        s = self._scale()
        x0, y0 = self._origin()
        for i, b in enumerate(self.boxes):
            c0, c1 = b["cols"]
            r0, r1 = b["rows"]
            if (x0 + c0 * s - 6) <= x <= (x0 + c1 * s + 6) and \
               (y0 + r0 * s - 6) <= y <= (y0 + r1 * s + 6):
                return i
        return None

    def _resize(self):
        if self.pixbuf is None:
            return
        pw, ph = self.pixbuf.get_width(), self.pixbuf.get_height()
        s = self._scale()
        w, h = int(round(pw * s)), int(round(ph * s))
        cur_w, cur_h = self.get_size_request()
        if (cur_w, cur_h) != (w, h):
            self.set_size_request(w, h)

    def refit(self, _w=None, _alloc=None):
        """Re-fit to the pane after a window resize (only while at 1.0x)."""
        if self.zoom <= 1.0 and self.pixbuf is not None:
            self._resize()
            self.queue_draw()

    def reset_view(self):
        """Back to 1.0x, scrolled to the top-left: every new view starts fitted.

        Without this a zoomed view carries over to the next view, and the busy
        text or the new thumbnail ends up drawn off-screen inside a large
        scrolled widget.
        """
        self.zoom = 1.0
        self._drag = None
        sw = getattr(self, "sw", None)
        if self.pixbuf is None:
            # no picture: make the widget fill the pane so text is centred in
            # the visible area, not in a leftover zoomed canvas
            if sw is not None:
                aw, ah = sw.get_allocated_width(), sw.get_allocated_height()
                if aw > 60 and ah > 60:
                    self.set_size_request(max(1, aw - 22), max(1, ah - 22))
            else:
                self.set_size_request(760, 190)
        self._resize()
        if sw is not None:
            for adj in (sw.get_hadjustment(), sw.get_vadjustment()):
                if adj is not None:
                    adj.set_value(adj.get_lower())
        cb = getattr(self, "on_view_reset", None)
        if cb:
            cb()
        self.queue_draw()

    def _display(self, img, boxes=None):
        """The picture as it is shown: rotated and/or inverted, for display only.

        Neither flag ever reaches a saved file.  `boxes` are drawn in the
        picture's own coordinates, so the rotation is applied only to a picture
        with none on it (the live canvas, a saved frame); the invert leaves the
        coordinates alone and so works on the boxed thumbnail too.
        """
        import numpy as np
        from PIL import Image
        out = img
        if self.rotation and not boxes:
            out = out.rotate(-self.rotation, expand=True)
        if self.positive:
            out = Image.fromarray(255 - np.asarray(out))
        return out

    def redisplay(self):
        """Redraw the picture on screen under the current display flags."""
        if self.src is None:
            return
        self.pixbuf = _pil_to_pixbuf(self._display(self.src, self.boxes))
        self._resize()
        self.queue_draw()

    def set_preview(self, img, boxes, caption=None):
        if img is not None:
            self.src = img
            self.pixbuf = _pil_to_pixbuf(self._display(img, boxes))
        self.boxes = boxes or []
        self.caption = caption
        self.busy_text = None
        self._drag = None
        self.reset_view()
        self.queue_draw()

    def set_live(self, img, caption=None):
        """The frame being scanned, as far as it has filled so far.

        Unlike set_preview the view is left alone: the canvas is the same size
        every tick, so the zoom and pan the user set stay put while it fills.
        The widget's size request still follows the picture: the first live
        tick (or one after a differently sized previous-frame view) would
        otherwise keep the old request while the fit is computed from the pane.
        """
        self.src = img
        self.pixbuf = _pil_to_pixbuf(self._display(img))
        self._resize()
        self.boxes = []
        self.busy_text = None
        self.caption = caption
        self.queue_draw()

    def set_caption(self, text):
        """Replace only the caption line: the picture and zoom stay put.

        Used while a scan runs and the pane deliberately keeps the previous
        frame up: the label has to follow the frame the scanner is on without
        reloading (and so redrawing) the picture that is already there.
        """
        self.caption = text
        self.queue_draw()

    def set_busy(self, text):
        """Blank the strip pane while the scanner is working.

        The previous thumbnail and boxes describe a *different* moment (an
        earlier preview, another strip); leaving them up while a scan runs is
        misleading. Nothing of the old picture survives: only the live line.
        """
        self.pixbuf = None
        self.boxes = []
        self.caption = None
        self.busy_text = text
        self._drag = None
        self.reset_view()
        self.queue_draw()

    def set_locked(self, locked):
        """Refuse drags while the scanner is busy (offsets are being read)."""
        self.locked = bool(locked)
        if self.locked:
            self._drag = None

    def set_zoom(self, zoom):
        self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, float(zoom)))
        self._drag = None
        # once zoomed past fit-to-pane the image is larger than the pane, so
        # the scrollbars are needed: show them always rather than letting the
        # overlay policy fade them out
        sw = getattr(self, "sw", None)
        if sw is not None:
            pol = Gtk.PolicyType.ALWAYS
            sw.set_policy(pol, pol)
            if hasattr(sw, "set_overlay_scrolling"):
                # overlay scrollbars fade out; a classic bar reserves space so
                # it is always visible at every zoom level
                sw.set_overlay_scrolling(False)
        self._resize()
        self.queue_draw()

    # --------------------------------------------------------------- events
    def _pannable(self):
        """True when the picture is bigger than the pane, so dragging scrolls it."""
        sw = getattr(self, "sw", None)
        if sw is None or self.pixbuf is None:
            return False
        h, v = sw.get_hadjustment(), sw.get_vadjustment()
        if h is None or v is None:
            return False
        return (h.get_upper() - h.get_lower()) > h.get_page_size() + 1 or \
               (v.get_upper() - v.get_lower()) > v.get_page_size() + 1

    def _on_press(self, _w, ev):
        if ev.button != 1 or self.pixbuf is None or self.locked:
            return False
        idx = self._box_at(ev.x, ev.y)
        if idx is not None:
            self._drag = (idx, ev.x, list(self.boxes[idx]["cols"]))
            return True
        if self._pannable():
            sw = getattr(self, "sw", None)
            h, v = sw.get_hadjustment(), sw.get_vadjustment()
            self._pan = (ev.x_root, ev.y_root, h.get_value(), v.get_value())
            win = self.get_window()
            if win is not None:
                win.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "grabbing"))
                self._cursor = "grabbing"
            return True
        return False

    def _on_motion(self, _w, ev):
        win = self.get_window()
        if self._pan is not None:
            sw = getattr(self, "sw", None)
            if sw is not None:
                x0, y0, hv, vv = self._pan
                sw.get_hadjustment().set_value(hv - (ev.x_root - x0))
                sw.get_vadjustment().set_value(vv - (ev.y_root - y0))
            return True
        if self._drag is None:
            if win is not None:
                hot = (not self.locked) and self._box_at(ev.x, ev.y) is not None
                if hot:
                    name = "ew-resize"
                elif self._pannable():
                    name = "grab"
                else:
                    name = "default"
                if name != self._cursor:
                    self._cursor = name
                    win.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), name))
            return False
        idx, x0, cols0 = self._drag
        dcol = (ev.x - x0) / self._scale()
        self.boxes[idx]["cols"] = [cols0[0] + dcol, cols0[1] + dcol]
        self.queue_draw()
        return True

    def _on_release(self, _w, ev):
        if self._pan is not None:
            self._pan = None
            win = self.get_window()
            if win is not None:
                self._cursor = None
                win.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "grab"))
            return True
        if self._drag is None:
            return False
        idx, x0, cols0 = self._drag
        self._drag = None
        dcol = (ev.x - x0) / self._scale()
        if abs(dcol) < 0.5:
            self.queue_draw()
            return True
        if self.mm_per_col and self.on_moved:
            self.on_moved(idx, dcol * self.mm_per_col)
        self.queue_draw()
        return True

    def zoom_about(self, zoom, cx, cy):
        """Zoom keeping the picture point under widget position (cx, cy) put.

        The wheel zooms about the pointer, not about the pane's corner: the
        detail you were looking at stays where it was.
        """
        sw = getattr(self, "sw", None)
        anchor = None
        if sw is not None and self.pixbuf is not None:
            hadj, vadj = sw.get_hadjustment(), sw.get_vadjustment()
            s_old = self._scale()
            x0, y0 = self._origin()
            anchor = ((cx - x0) / s_old, (cy - y0) / s_old,
                      cx - hadj.get_value(), cy - vadj.get_value())
        self.set_zoom(zoom)
        if anchor is not None:
            self._apply_anchor(anchor)
            GLib.idle_add(self._apply_anchor, anchor)

    def _apply_anchor(self, anchor):
        sw = getattr(self, "sw", None)
        if sw is None or self.pixbuf is None:
            return False
        tx, ty, vpx, vpy = anchor
        s_new = self._scale()
        nx, ny = self._origin()
        h, v = sw.get_hadjustment(), sw.get_vadjustment()
        h.set_value(tx * s_new + nx - vpx)
        v.set_value(ty * s_new + ny - vpy)
        return False

    def _on_scroll(self, _w, ev):
        """Mouse wheel zooms the strip picture in 0.25x steps (1.0x .. 5.0x)."""
        if self.pixbuf is None:
            return False
        dy = 0.0
        if ev.direction == Gdk.ScrollDirection.SMOOTH:
            _ok, _dx, dy = ev.get_scroll_deltas()
        elif ev.direction == Gdk.ScrollDirection.UP:
            dy = -1.0
        elif ev.direction == Gdk.ScrollDirection.DOWN:
            dy = 1.0
        else:
            return False        # left/right: leave to the scrolled window
        self._scroll_acc += dy
        step = 0
        while self._scroll_acc <= -1.0:
            step += 1
            self._scroll_acc += 1.0
        while self._scroll_acc >= 1.0:
            step -= 1
            self._scroll_acc -= 1.0
        if step:
            z = max(ZOOM_MIN, min(ZOOM_MAX, round(self.zoom + ZOOM_STEP * step, 2)))
            self.zoom_about(z, ev.x, ev.y)
            cb = getattr(self, "on_zoom", None)
            if cb:
                cb(z)
        return True

    # --------------------------------------------------------------- drawing
    def _on_draw(self, _widget, cr):
        w = self.get_allocated_width()
        h = self.get_allocated_height()
        cr.set_source_rgb(0.1, 0.1, 0.1)
        cr.paint()
        if self.pixbuf is None:
            if self.busy_text:
                cr.set_source_rgb(0.85, 0.85, 0.85)
                cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL,
                                    cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(18)
                ext = cr.text_extents(self.busy_text)
                cr.move_to((w - ext.width) / 2.0 - ext.x_bearing,
                           (h + ext.height) / 2.0)
                cr.show_text(self.busy_text)
            elif not self.caption:
                # empty-state hint: nothing has been previewed yet
                hint = self.empty_hint()
                cr.set_source_rgb(0.55, 0.55, 0.55)
                cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL,
                                    cairo.FONT_WEIGHT_NORMAL)
                cr.set_font_size(16)
                ext = cr.text_extents(hint)
                cr.move_to((w - ext.width) / 2.0 - ext.x_bearing,
                           (h + ext.height) / 2.0)
                cr.show_text(hint)
            return False
        pw, ph = self.pixbuf.get_width(), self.pixbuf.get_height()
        scale = self._scale()
        dw, dh = int(pw * scale), int(ph * scale)
        x0 = (w - dw) // 2
        y0 = (h - dh) // 2
        # draw the pixbuf THROUGH the cairo transform, otherwise set_source_pixbuf
        # paints it at 1:1 and only the clip rectangle is scaled (boxes then drift).
        cr.save()
        cr.translate(x0, y0)
        cr.scale(dw / pw, dh / ph)
        Gdk.cairo_set_source_pixbuf(cr, self.pixbuf, 0, 0)
        pat = cr.get_source()
        try:
            pat.set_filter(cairo.FILTER_GOOD)
        except Exception:
            pass
        cr.rectangle(0, 0, pw, ph)
        cr.fill()
        cr.restore()
        # frame boxes
        for i, b in enumerate(self.boxes, 1):
            c0, c1 = b["cols"]
            r0, r1 = b["rows"]
            bx, by = x0 + c0 * scale, y0 + r0 * scale
            bw, bh = (c1 - c0) * scale, (r1 - r0) * scale
            if self.highlight == i - 1:
                # briefly lit: the frame whose row was just clicked
                cr.set_line_width(4)
                cr.set_source_rgb(0.35, 0.65, 1.0)
            else:
                cr.set_line_width(2)
                level = b.get("clip")
                if b.get("blank"):
                    cr.set_source_rgb(0.9, 0.75, 0.1)
                elif level == "high":
                    cr.set_source_rgb(0.92, 0.2, 0.2)
                elif level == "low":
                    cr.set_source_rgb(0.95, 0.55, 0.1)
                else:
                    cr.set_source_rgb(0.1, 0.85, 0.4)
            cr.rectangle(bx, by, bw, bh)
            cr.stroke()
            cr.set_source_rgb(0.95, 0.95, 0.95)
            cr.move_to(bx + 4, by + 16)
            cr.show_text(str(i))
        if self.caption:
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL,
                                cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(15)
            ext = cr.text_extents(self.caption)
            # pinned to the bottom-left of what the pane SHOWS, not of the whole
            # drawing area: zoomed in (or a picture taller than the pane) the
            # widget is larger than the viewport and a bar at its foot is scrolled
            # out of sight, or cut by the horizontal scrollbar
            vx, vy, vw, vh = self._viewport()
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.62)
            cr.rectangle(vx, vy + vh - 34, ext.width + 16, 26)
            cr.fill()
            cr.set_source_rgb(0.95, 0.95, 0.95)
            cr.move_to(vx + 8, vy + vh - 16)
            cr.show_text(self.caption)
        return False


class NKFilmWindow(Gtk.Window):
    def __init__(self, application=None):
        from . import __version__
        super().__init__(application=application,
                         title=f"Perf4000 {__version__} - Coolscan LS-4000")
        self.set_default_size(1150, 850)
        self.plan_path = None
        self.plan = None
        self.offset_spins = {}
        self.exposure_combos = {}
        self.busy = False
        self._frames_blank = False     # offset panel cleared while preview/measure run
        self._frame_summaries = {}     # frame index -> grey summary from its sidecar
        self._status_text = "idle"      # the dot's word when nothing runs
        self._scanner_media = None      # True/False once probed, else None
        self._scanner_probe_at = 0.0
        self._scanner_probe_running = False
        self.live_reader = liveframe.Reader()
        self.lab_win = None              # the Lab Mode window, once opened
        self.debug_active = True        # Debug tick box: verbose trace
        self._debug_cmd_source = None   # GLib id of the command poll
        self._live_arr = None           # the last live canvas shown
        self._live_caption = ""
        self._build()
        # always poll the progress file: a scan started from the CLI (or any
        # other client) still shows here while it runs
        self._progress_source = GLib.timeout_add(500, self._tick_progress)
        self.connect("delete-event", self._on_delete_event)
        # the log file: prune old ones now and once a day while the window runs
        from . import logfile
        logfile.prune()
        self._prune_source = GLib.timeout_add_seconds(24 * 60 * 60, self._tick_prune_log)
        self.log(f"log file: {logfile.LOG_PATH}")
        # debug mode: the tick box's current state, and its wiring
        self.debug_active = bool(self.debug_check.get_active())
        if self.debug_active:
            try:
                debuglog.prune()
            except Exception:  # noqa: BLE001
                pass
            self._install_click_logger(self)
            self._start_debug_commands()
            self._debug_action("action", name="debug_on")

    def _tick_prune_log(self):
        from . import logfile
        logfile.prune()
        return True

    # --------------------------------------------------- last session
    def _save_last_session(self):
        """Remember the settings, roll and scan folder for next launch."""
        try:
            from . import appconfig
            data = self._settings_from_widgets()
            data["roll"] = self.roll_entry.get_text().strip()
            data["scan_root"] = str(self._scan_root())
            appconfig.save_last_session(data)
        except Exception as exc:  # noqa: BLE001
            self.log(f"last session not saved: {exc}")

    @staticmethod
    def last_session_text(session):
        """One line naming a saved session: roll, target and dpi."""
        roll = session.get("roll") or "-"
        target = session.get("target") or "-"
        dpi = session.get("dpi") or "-"
        return f"roll {roll}, target {target}, {dpi} dpi"

    def apply_last_session(self, session):
        """Put a saved session's settings, roll and scan folder back in place."""
        self._apply_settings(session)
        if session.get("roll"):
            self.roll_entry.set_text(str(session["roll"]))
        root = session.get("scan_root")
        if root:
            try:
                from . import appconfig
                self._restoring_session = True
                try:
                    btn = getattr(self, "scan_root_btn", None)
                    if btn is not None and Path(str(root)).is_dir():
                        btn.set_current_folder(str(root))
                finally:
                    self._restoring_session = False
                appconfig.set_scan_root(root)
            except Exception as exc:  # noqa: BLE001
                self.log(f"scan folder not restored: {exc}")
        self._apply_target_rules(self.target_combo.get_active_text() or "negpy")
        self.log(f"restored the last session: {self.last_session_text(session)}")

    def _restore_last_session_prompt(self):
        """Ask whether to restore the last session (nothing saved: no dialog)."""
        from . import appconfig
        session = appconfig.last_session()
        if not session:
            return False
        dlg = Gtk.MessageDialog(transient_for=self, modal=True,
                                message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.NONE,
                                text="Restore the settings from your last session?")
        dlg.format_secondary_text(self.last_session_text(session))
        dlg.add_button("Start fresh", Gtk.ResponseType.CANCEL)
        dlg.add_button("Restore", Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.OK)
        resp = dlg.run()
        dlg.destroy()
        if resp == Gtk.ResponseType.OK:
            self.apply_last_session(session)
            return True
        return False          # Start fresh: the file stays for next time

    def _on_delete_event(self, *_):
        """Refuse to close the window while a frame is still being written.

        The writer drains in the worker thread of the scan job; letting the
        window close would take the process down mid-encode and leave a broken
        file where the frame should be.  Refuse, say so, and let the user close
        again when the save bar is gone.
        """
        from . import progress as prog
        p = prog.read()
        if self.busy or prog.writer_of(p):
            self.log("still saving a frame - the window closes when the write has finished")
            self.set_status("saving: wait for the save bar to finish")
            return True   # stop the close
        self._save_last_session()
        return False

    # ------------------------------------------------------------- layout
    def _build(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_border_width(8)
        self.add(outer)

        # menu bar: Lab Mode works on pre-scanned TIFFs, scanner not involved
        menubar = Gtk.MenuBar()
        lab_item = Gtk.MenuItem(label="Lab Mode")
        lab_menu = Gtk.Menu()
        self.lab_open_item = Gtk.MenuItem(label="Open pre-scanned TIFF...")
        self.lab_open_item.set_tooltip_text(
            "Open a TIFF that is already on disk and adjust GEM, ROC, dust "
            "removal and rotation live, without the scanner")
        self.lab_open_item.connect("activate", self.on_lab_open)
        lab_menu.append(self.lab_open_item)
        self.lab_show_item = Gtk.MenuItem(label="Show Lab window")
        self.lab_show_item.connect("activate", self.on_lab_show)
        self.lab_show_item.set_sensitive(False)
        lab_menu.append(self.lab_show_item)
        lab_item.set_submenu(lab_menu)
        menubar.append(lab_item)
        # Debug tick box: verbose trace of every click, and backend commands
        self.debug_check = Gtk.CheckMenuItem(label="Debug")
        self.debug_check.set_tooltip_text(
            "Debug mode: log every click and action to "
            f"{debuglog.log_path()} (kept 48 hours), and accept commands "
            "from 'perf4000 debug send'")
        try:
            from . import appconfig
            self.debug_check.set_active(bool(appconfig.load().get("debug", True)))
        except Exception:  # noqa: BLE001
            self.debug_check.set_active(True)
        self.debug_check.connect("toggled", self._on_debug_toggled)
        menubar.append(self.debug_check)
        outer.pack_start(menubar, False, False, 0)

        # toolbar
        bar = Gtk.Box(spacing=6)
        self.btn_status = Gtk.Button(label="Status")
        self.btn_preview = Gtk.Button(label="Preview strip")
        self.btn_load = Gtk.Button(label="Load plan")
        self.btn_load.set_tooltip_text("Open a plan.json written by an earlier preview")
        self.btn_process = Gtk.Button(label="Process TIFF...")
        self.btn_process.set_tooltip_text(
            "Apply the Cleanup and ROC settings to saved TIFFs, with no scanner: "
            "dust removal from the <stem>_IR.tif beside the frame, then GEM, then ROC. "
            "Writes <stem>_proc.tif beside each file.")
        self.btn_measure = Gtk.Button(label="Measure")
        self.btn_measure.set_tooltip_text(
            "Low-dpi pass over the strip: real margins and per-frame offsets")
        self.btn_scan = Gtk.Button(label="Scan strip")
        self.btn_auto = Gtk.Button(label="Full auto")
        self.btn_auto.set_tooltip_text(
            "Preview, measure, scan with the measured offsets and eject - no steps in between")
        self.btn_eject = Gtk.Button(label="Eject")
        self.btn_eject.set_tooltip_text(
            "hand the film back to you; stays live while the last frame is still being saved")
        # Recover: eject and take the film back in - the way out of a media
        # error (SA-21/SA-30 nonstandard film, a mis-seated strip) without
        # restarting the app.
        self.btn_recover = Gtk.Button(label="Recover")
        self.btn_recover.set_tooltip_text(
            "Eject the film and take it back in, to clear a scanner error such as "
            "nonstandard film without restarting")
        self.btn_stop = Gtk.Button(label="Stop after frame")
        self.btn_stop.set_tooltip_text(
            "let the frame in the scanner finish, then stop; the frames already "
            "recorded are skipped when you run again")
        self.btn_stop.set_sensitive(False)
        # Stop now: the hard stop.  It cancels the pass in the scanner at once
        # (nkscan's designed mid-pass cancel) and never touches the writer.
        self.btn_stop_now = Gtk.Button(label="Stop now")
        self._stop_now_css = _style_stop_now(self.btn_stop_now)
        self.btn_stop_now.set_tooltip_text(
            "stop the scanner at once, even in the middle of a frame: the frame "
            "in the scanner is discarded, the frames already scanned are still "
            "saved")
        self.btn_stop_now.set_sensitive(False)
        for b in (self.btn_status, self.btn_preview, self.btn_load, self.btn_process,
                  self.btn_measure, self.btn_scan, self.btn_auto, self.btn_stop,
                  self.btn_stop_now, self.btn_eject, self.btn_recover):
            bar.pack_start(b, False, False, 0)
        self.scanner_label = Gtk.Label()
        self.scanner_label.set_halign(Gtk.Align.END)
        self.scanner_label.set_tooltip_text(
            "Which scanner is on the bus and what it is doing: green = idle, "
            "yellow = working, red = not found on the machine")
        bar.pack_end(self.scanner_label, False, False, 6)
        outer.pack_start(bar, False, False, 0)
        # the progress panel: two named rows, each with its own bar and its
        # own figure, so which bar is the scanner and which is the save is
        # never a guess
        outer.pack_start(self._build_progress_panel(), False, False, 0)

        # ---- right-hand sidebar: every option, grouped by what it changes
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.set_size_request(self.SIDEBAR_MIN, -1)
        self.side_panel = side
        # the column is its own scroller so a tall panel never pushes the
        # bottom settings off the window
        side_sw = Gtk.ScrolledWindow()
        side_sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # the controls inside the column hexpand to fill it, and that flag
        # propagates up to this scroller: without clearing it here the box
        # would share the spare width between the two columns and leave the
        # settings stranded in the middle of the window
        side_sw.set_hexpand(False)
        side_sw.add(side)
        self.side_scroll = side_sw

        # presets: five slots at the top of the column, one click loads one
        self._preset_data = presets.load()
        self._preset_active = 1          # 1..5, the slot a click or Save acts on
        self._build_presets(side)

        f_scan = Gtk.Frame(label="The scan")
        opts = Gtk.Grid(column_spacing=8, row_spacing=4)
        opts.set_margin_top(2)
        opts.set_border_width(4)
        row = 0
        opts.attach(Gtk.Label(label="Roll"), 0, row, 1, 1)
        self.roll_entry = Gtk.Entry()
        self.roll_entry.set_text("roll01")
        self.roll_entry.set_width_chars(10)
        self.roll_entry.set_tooltip_text(
            "The roll this strip belongs to. Type a new name, or pick one "
            "already on disk to add another strip to that roll.")
        self._roll_store = Gtk.ListStore(str)
        comp = Gtk.EntryCompletion()
        comp.set_model(self._roll_store)
        comp.set_text_column(0)
        comp.set_minimum_key_length(1)
        comp.set_popup_single_match(True)
        self.roll_entry.set_completion(comp)
        self.roll_entry.connect("focus-in-event", lambda *_: self._refresh_roll_names())
        self._refresh_roll_names()
        opts.attach(self.roll_entry, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Scan folder"), 0, row, 1, 1)
        self.scan_root_btn = Gtk.FileChooserButton.new(
            "Scan folder", Gtk.FileChooserAction.SELECT_FOLDER)
        self.scan_root_btn.set_width_chars(10)
        self.scan_root_btn.set_size_request(150, -1)
        self.scan_root_btn.set_hexpand(True)
        root_now = self._scan_root()
        try:
            if root_now.is_dir():
                self.scan_root_btn.set_current_folder(str(root_now))
        except Exception:  # noqa: BLE001  (an unreadable folder must not break the GUI)
            pass
        self.scan_root_btn.set_tooltip_text(f"Rolls are saved in {root_now}")
        self.scan_root_btn.connect("file-set", self._on_scan_root_changed)
        opts.attach(self.scan_root_btn, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Strip (0 auto)"), 0, row, 1, 1)
        self.strip_spin = Gtk.SpinButton.new_with_range(0, 99, 1)
        opts.attach(self.strip_spin, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Target"), 0, row, 1, 1)
        self.target_combo = Gtk.ComboBoxText()
        for t in outputs.TARGETS:
            self.target_combo.append_text(t)
        self.target_combo.set_active(1 if "negpy" in outputs.TARGETS else 0)
        opts.attach(self.target_combo, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="DPI"), 0, row, 1, 1)
        self.dpi_combo = Gtk.ComboBoxText()
        for d in ("4000", "2000", "1333", "1000"):
            self.dpi_combo.append_text(d)
        self.dpi_combo.set_active(0)
        opts.attach(self.dpi_combo, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Samples"), 0, row, 1, 1)
        self.samples_spin = Gtk.SpinButton.new_with_range(1, 16, 1)
        self.samples_spin.set_value(1)
        self.samples_spin.set_tooltip_text(
            "How many times the scanner reads each line as the film moves past. "
            "More samples means less electronic fizz, and a slower scan.\n"
            "Lab measurement on colour negative: 2 and 4 samples gave no measurable "
            "noise gain - film grain dominates, so this may be useless.")
        opts.attach(self.samples_spin, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Measure dpi"), 0, row, 1, 1)
        self.measure_dpi = Gtk.ComboBoxText()
        for d in ("250", "100 (fast)", "1000"):
            self.measure_dpi.append_text(d)
        self.measure_dpi.set_active(0)
        opts.attach(self.measure_dpi, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Out dpi"), 0, row, 1, 1)
        self.out_dpi_combo = Gtk.ComboBoxText()
        for d in outputs.OUT_DPIS:
            self.out_dpi_combo.append_text(str(d))
        self.out_dpi_combo.set_active(0)
        self.out_dpi_combo.set_tooltip_text(
            "Size of the saved picture. 4000 keeps every pixel the scanner captured; "
            "3000 shrinks the saved file to three quarters on the way out.")
        opts.attach(self.out_dpi_combo, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Compress"), 0, row, 1, 1)
        self.compress_combo = Gtk.ComboBoxText()
        for c in outputs.COMPRESSIONS:
            self.compress_combo.append_text(c)
        self.compress_combo.set_active(
            list(outputs.COMPRESSIONS).index(outputs.DEFAULT_COMPRESS))
        self.compress_combo.set_tooltip_text(
            "How the picture is packed into the TIFF on disk. Everything here is lossless - "
            "the picture itself is unchanged.\n"
            "jxl - default: JPEG XL, about 14% smaller than lzma, about 10 seconds a frame "
            "(not offered with the nlp target, which falls back to lzma)\n"
            "lzma - the previous default, about 7 seconds a frame\n"
            "deflate - plain zip-style, the most widely readable\n"
            "zstd - about the same size as deflate, faster\n"
            "none - the bare pixels, biggest file.")
        opts.attach(self.compress_combo, 1, row, 1, 1)
        row += 1
        opts.attach(Gtk.Label(label="Frames"), 0, row, 1, 1)
        self.frames_entry = Gtk.Entry()
        self.frames_entry.set_width_chars(10)
        self.frames_entry.set_placeholder_text("all")
        self.frames_entry.set_tooltip_text(
            "Which frames to scan, as their numbers on the strip. Leave it empty "
            "for every frame, or type one frame (3), a list (1,4) or a range "
            "with a dash (1-2,4). Frames you leave out are not touched.")
        opts.attach(self.frames_entry, 1, row, 1, 1)
        self._expand_column(opts)
        f_scan.add(opts)
        side.pack_start(f_scan, False, False, 0)

        # exposure and scan quality
        g_exp = Gtk.Grid(column_spacing=8, row_spacing=4)
        g_exp.set_border_width(4)
        row = 0
        g_exp.attach(Gtk.Label(label="Exposure"), 0, row, 1, 1)
        self.exposure_spin = Gtk.SpinButton.new_with_range(0.1, 4.0, 0.05)
        self.exposure_spin.set_digits(2)
        self.exposure_spin.set_value(1.0)
        self.exposure_spin.set_tooltip_text(
            "Brightness multiplier on top of what the scanner measured. 1.00 is the "
            "scanner's own choice; 0.50 is one stop darker, 2.00 is one stop brighter.")
        g_exp.attach(self.exposure_spin, 1, row, 1, 1)
        row += 1
        self.clip_guard_check = Gtk.CheckButton(label="Clip guard")
        self.clip_guard_check.set_active(True)
        self.clip_guard_check.set_tooltip_text(
            "Automatically scan a frame a little darker when the quick look showed its "
            "brightest parts were burnt out.")
        g_exp.attach(self.clip_guard_check, 0, row, 2, 1)
        row += 1
        g_exp.attach(Gtk.Label(label="HDR"), 0, row, 1, 1)
        self.hdr_combo = Gtk.ComboBoxText()
        # PyGObject: append(id, text) - the first argument is the id
        for stops, label in ((0.0, "off"), (1.0, "\u00b11 EV"), (1.5, "\u00b11.5 EV"),
                             (2.0, "\u00b12 EV")):
            self.hdr_combo.append(str(stops), label)
        self.hdr_combo.set_active(0)
        self.hdr_combo.set_tooltip_text(
            "Also scan a darker and a brighter copy of each frame and merge them, so the "
            "brightest and darkest parts of the negative both keep their detail. Slow.")
        g_exp.attach(self.hdr_combo, 1, row, 1, 1)
        self._expand_column(g_exp)
        f_exp = Gtk.Frame(label="Exposure and scan")
        f_exp.add(g_exp)
        side.pack_start(f_exp, False, False, 0)

        # cleanup: IR plane, dust, nkscan ICE, GEM
        g_clean = Gtk.Grid(column_spacing=8, row_spacing=4)
        g_clean.set_border_width(4)
        row = 0
        # IR plane: the infrared pass, saved as <stem>_IR.tif beside the RGB.
        # negpy's own dust slider reads it, so the RGB can be left clean.
        self.ir_check = Gtk.CheckButton(label="IR plane")
        self.ir_check.set_active(True)
        self.ir_check.set_tooltip_text(
            "The scanner takes the infrared pass and saves <stem>_IR.tif beside the "
            "RGB; negpy's dust slider reads it. Forced on for targets that need it "
            "(negpy, nlp, dng). Can be ticked for a positive too - it only makes a "
            "larger file.")
        g_clean.attach(self.ir_check, 0, row, 3, 1)
        row += 1
        self.dust_check = Gtk.CheckButton(label="Dust removal")
        self.dust_check.set_active(True)
        self.dust_check.set_tooltip_text(
            "Our own dust removal, from the infrared picture: only the dust pixels are "
            "rebuilt, everything else is untouched. On by default; skipped for black-and-"
            "white film and when nkscan ICE is ticked.")
        g_clean.attach(self.dust_check, 0, row, 1, 1)
        self.dust_combo = Gtk.ComboBoxText()
        for val, label in (("0.25", "gentle (0.25)"), ("0.32", "light (0.32)"),
                           ("0.40", "default (0.40)"), ("0.45", "stronger (0.45)"),
                           ("0.50", "max - takes grain (0.50)")):
            self.dust_combo.append(val, label)
        self.dust_combo.set_active_id("0.40")
        self.dust_combo.set_tooltip_text(
            "How much infrared darkness counts as dust, as a fraction of the clean "
            "film level. 0.40 is the default: 2.5x the dust of 0.25 with no grain "
            "taken. Above 0.45 the mask starts to catch grain; 0.50 is the limit.\n"
            "Only the dust pixels are rebuilt - the rest of the picture is untouched.")
        g_clean.attach(self.dust_combo, 1, row, 2, 1)
        row += 1
        self.hwice_check = Gtk.CheckButton(label="nkscan ICE")
        self.hwice_check.set_tooltip_text(
            "nkscan's own infrared dust removal (its --clean, following the openICE "
            "project - not Nikon's Digital ICE in the scanner hardware). Off by "
            "default: measured, it rewrites the whole frame and costs about 40% of "
            "fine detail - dust removal above does the job without that.")
        g_clean.attach(self.hwice_check, 0, row, 3, 1)
        row += 1
        g_clean.attach(Gtk.Label(label="GEM"), 0, row, 1, 1)
        self.gem_combo = Gtk.ComboBoxText()
        for val, label in (("0", "off"), ("1", "1 - lightest"), ("2", "2"),
                           ("3", "3"), ("4", "4 - strongest")):
            self.gem_combo.append(val, label)
        self.gem_combo.set_active(0)
        self.gem_combo.set_tooltip_text(PLAIN_TIPS["GEM"])
        g_clean.attach(self.gem_combo, 1, row, 2, 1)
        row += 1
        g_clean.attach(Gtk.Label(label="ROC"), 0, row, 1, 1)
        self.roc_combo = Gtk.ComboBoxText()
        for val, label in (("0", "off"), ("1", "1 - lightest"), ("3", "3"),
                           ("5", "5 - Nikon default"), ("7", "7"),
                           ("10", "10 - strongest")):
            self.roc_combo.append(val, label)
        self.roc_combo.set_active(0)
        self.roc_combo.set_tooltip_text(PLAIN_TIPS["ROC"])
        g_clean.attach(self.roc_combo, 1, row, 2, 1)
        self._expand_column(g_clean)
        f_clean = Gtk.Frame(label="Cleanup")
        f_clean.add(g_clean)
        side.pack_start(f_clean, False, False, 0)

        # output labels
        g_lab = Gtk.Grid(column_spacing=8, row_spacing=4)
        g_lab.set_border_width(4)
        row = 0
        g_lab.attach(Gtk.Label(label="WB"), 0, row, 1, 1)
        self.wb_combo = Gtk.ComboBoxText()
        for val, label in (("default", "default"), ("lock", "lock"), ("unlock", "unlock")):
            self.wb_combo.append(val, label)
        self.wb_combo.set_active(0)
        self.wb_combo.set_tooltip_text(PLAIN_TIPS["WB"])
        g_lab.attach(self.wb_combo, 1, row, 1, 1)
        row += 1
        g_lab.attach(Gtk.Label(label="Film stock"), 0, row, 1, 1)
        self.stock_entry = Gtk.Entry()
        self.stock_entry.set_width_chars(16)
        self.stock_entry.set_text("Aerocolor 100")
        self.stock_entry.set_tooltip_text(
            "The film make and type. Only a label: it is written into the note beside "
            "the image and into the file's own details. It does not change the scan.")
        g_lab.attach(self.stock_entry, 1, row, 1, 1)
        row += 1
        self.overwrite_check = Gtk.CheckButton(label="Overwrite")
        self.overwrite_check.set_tooltip_text(
            "Let a new scan replace a file of the same name. Off by default: the app "
            "stops instead of quietly overwriting a picture you already have.")
        g_lab.attach(self.overwrite_check, 0, row, 2, 1)
        self._expand_column(g_lab)
        f_lab = Gtk.Frame(label="Labels and files")
        f_lab.add(g_lab)
        side.pack_start(f_lab, False, False, 0)


        # preview + frame offset + log on the left, the option panels on the right
        body = Gtk.Box(spacing=8)
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.preview = PreviewArea()
        self.preview.on_moved = self._on_box_moved
        frame = Gtk.Frame(label="Strip")
        hdr = Gtk.Box(spacing=4)
        hdr.pack_start(Gtk.Label(label="Strip"), False, False, 0)
        self.zoom_out = Gtk.Button(label="\u2212")
        self.zoom_out.set_tooltip_text("Make the strip picture smaller.")
        self.zoom_in = Gtk.Button(label="+")
        self.zoom_in.set_tooltip_text(
            "Make the strip picture bigger. You can also drag a frame's box to move it.")
        self.zoom_label = Gtk.Label(label="1.0x")
        hdr.pack_start(self.zoom_out, False, False, 6)
        hdr.pack_start(self.zoom_label, False, False, 0)
        hdr.pack_start(self.zoom_in, False, False, 0)
        self.drag_hint = Gtk.Label(label="(drag a box along the strip to set its offset)")
        hdr.pack_start(self.drag_hint, False, False, 8)
        self.positive_check = Gtk.CheckButton(label="Show as positive")
        self.positive_check.set_active(False)
        self.positive_check.set_tooltip_text(
            "Invert the live picture while a frame is scanned, for a rough look at "
            "how the negative will come out. Display only: it changes no saved file.")
        self.positive_check.connect("toggled", self._on_positive_toggled)
        hdr.pack_start(self.positive_check, False, False, 8)
        self.rotate_deg = 0
        self.rotate_btn = Gtk.Button(label="Rotate 0\u00b0")
        self.rotate_btn.set_tooltip_text(
            "Turn the live picture on screen a quarter turn at a time "
            "(0, 90, 180, 270 degrees). Display only: the saved file is never "
            "rotated. Greyed while the preview or measure view is shown.")
        self.rotate_btn.connect("clicked", self._on_rotate)
        hdr.pack_start(self.rotate_btn, False, False, 4)
        hdr.show_all()
        frame.set_label_widget(hdr)
        sw_prev = Gtk.ScrolledWindow()
        sw_prev.set_policy(Gtk.PolicyType.ALWAYS, Gtk.PolicyType.ALWAYS)
        if hasattr(sw_prev, "set_overlay_scrolling"):
            sw_prev.set_overlay_scrolling(False)
        sw_prev.add(self.preview)
        self.preview.sw = sw_prev
        self.preview.on_view_reset = lambda: self.zoom_label.set_text("1.0x")
        self.preview.on_zoom = lambda z: self.zoom_label.set_text(_zoom_text(z))
        sw_prev.connect("size-allocate", self.preview.refit)
        frame.add(sw_prev)
        pane.pack_start(frame, True, True, 0)
        self.zoom_out.connect("clicked", lambda *_: self._zoom_by(-1))
        self.zoom_in.connect("clicked", lambda *_: self._zoom_by(+1))

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        # Per-frame control: the one place the values that differ frame to frame
        # live.  The settings column is the default for every frame; this list
        # overrides per frame.  Measure fills the list in; the Edit switch lets
        # the values be changed by hand before the scan.
        bar = Gtk.Box(spacing=6)
        self.edit_frames_check = Gtk.CheckButton(label="Edit per frame")
        self.edit_frames_check.set_tooltip_text(
            "Off: this list only shows what Measure set for each frame.\n"
            "On: the offset and the exposure of every frame can be changed "
            "here before the scan.")
        self.edit_frames_check.set_active(False)
        self.edit_frames_check.connect("toggled", self._on_edit_frames_toggled)
        bar.pack_start(self.edit_frames_check, False, False, 0)
        self.frames_summary = Gtk.Label()
        self.frames_summary.set_halign(Gtk.Align.START)
        self.frames_summary.set_ellipsize(Pango.EllipsizeMode.END)
        bar.pack_start(self.frames_summary, True, True, 0)
        self.btn_apply_all = Gtk.Button(label="Reset all to measured")
        self.btn_apply_all.set_tooltip_text(
            "Put every frame's offset back to the value Measure worked out "
            "(the lead and trail difference).  Lit only when an offset "
            "differs from it.")
        self.btn_apply_all.set_sensitive(False)
        self.btn_apply_all.connect("clicked", self.on_apply_all_suggestions)
        bar.pack_end(self.btn_apply_all, False, False, 0)
        right.pack_start(bar, False, False, 0)

        # Column headers share a size group with the row widgets below, so a
        # header sits over its column at any window width (maximised included).
        # Groups are rebuilt in populate_frames, one per column.
        hdr_box = Gtk.Box(spacing=6)
        self.frames_hdr = Gtk.Label()
        self.frames_hdr.set_markup("<small>Frame / measured value</small>")
        self.frames_hdr.set_halign(Gtk.Align.START)
        hdr_box.pack_start(self.frames_hdr, True, True, 0)
        self._hdr_labels = {}
        for key, text in (("exposure", "Exposure"), ("offset", "Offset (mm)"),
                          ("from", "From"), ("reset", "\u21ba")):
            hl = Gtk.Label()
            hl.set_markup(f"<small>{text}</small>")
            hl.set_halign(Gtk.Align.CENTER)
            hdr_box.pack_start(hl, False, False, 0)
            self._hdr_labels[key] = hl
        self._col_groups = {}
        self._make_col_groups()
        # the header is the list's first (non-selectable) row, so it picks up
        # the same row insets as the data rows and the columns line up
        self._hdr_box = hdr_box

        self.frame_list = Gtk.ListBox()
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(-1, 170)
        sw.add(self.frame_list)
        self.frame_list.connect("row-activated", self._on_frame_row_activated)
        right.pack_start(sw, True, True, 0)

        self.legend = Gtk.Label()
        self.legend.set_markup(
            "<small><span foreground='#666666'>Box: green fine \u00b7 orange "
            "clips \u22651% \u00b7 red \u22655% \u00b7 yellow blank.\n"
            "Offset = where the scan window lands along the film, in mm "
            "(auto = centred by Measure).\n"
            "Exposure = a multiplier for that frame only; auto follows the "
            "Exposure field and the clip guard.</span></small>")
        self.legend.set_halign(Gtk.Align.START)
        self.legend.set_line_wrap(True)
        right.pack_start(self.legend, False, False, 0)

        self.offsets_frame, self.offsets_toggle = collapsible_frame(
            "Per-frame control", right,
            "Per-frame values: each frame's offset and exposure.  Measure "
            "sets them from the low-dpi pass; tick Edit per frame to change "
            "one by hand before the scan.  The settings column is the default "
            "for every frame.",
            expanded=False)
        pane.pack_start(self.offsets_frame, False, False, 0)

        # log
        from . import logfile as _lf
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_monospace(True)
        sw2 = Gtk.ScrolledWindow()
        sw2.set_size_request(-1, 170)
        sw2.add(self.log_view)
        self.log_frame, self.log_toggle = collapsible_frame(
            "Log", sw2,
            f"Click to hide or show the log.  What the app is doing, and every "
            f"error.  Also written to {_lf.LOG_PATH}",
            expanded=False)
        pane.pack_start(self.log_frame, False, False, 0)

        body.pack_start(pane, True, True, 0)
        body.pack_start(side_sw, False, False, 0)
        outer.pack_start(body, True, True, 0)
        body.connect("size-allocate", self._on_body_allocated)

        self.btn_status.connect("clicked", self.on_status)
        self.btn_preview.connect("clicked", self.on_preview)
        self.btn_load.connect("clicked", self.on_load)
        self.btn_process.connect("clicked", self.on_process)
        self.btn_measure.connect("clicked", self.on_measure)
        self.btn_scan.connect("clicked", self.on_scan)
        self.btn_auto.connect("clicked", self.on_auto)
        self.btn_eject.connect("clicked", self.on_eject)
        self.btn_recover.connect("clicked", self.on_recover)
        self.btn_stop.connect("clicked", self.on_stop_after_frame)
        self.btn_stop_now.connect("clicked", self.on_stop_now)
        # the cleanup controls follow the target: negpy / nlp / dng need the IR
        # plane, negpy does its own cleaning
        self.target_combo.connect("changed", self._on_target_changed)
        self._apply_tips()
        self._apply_target_rules()

    def _on_target_changed(self, *_):
        self._apply_target_rules()


    # -------------------------------------------------------------- progress
    def _build_progress_panel(self):
        """The two named progress rows: what is running, how far, and how much.

        Scanner   frame 3 of 6                     [######......]  45 %
        Saving    frame 2 of 6 - cleaning dust     [##..........]  22 %

        The panel is hidden as a block while nothing runs; a row is hidden
        when its half of the job is idle (the scanner is finished while the
        writer is still saving the last frame, or the reverse).
        """
        panel = Gtk.Grid(column_spacing=12, row_spacing=4)
        panel.set_no_show_all(True)     # shown and hidden by _sync_progress_panel
        panel.set_margin_top(2)
        self.progress_panel = panel

        def name_label(text):
            lab = Gtk.Label(label=text)
            lab.set_xalign(0.0)
            lab.set_size_request(70, -1)
            lab.get_style_context().add_class("nk-prog-name")
            return lab

        def text_label():
            lab = Gtk.Label(label="")
            lab.set_xalign(0.0)
            lab.set_ellipsize(Pango.EllipsizeMode.END)
            lab.set_width_chars(30)
            lab.set_max_width_chars(30)
            return lab

        def bar():
            b = Gtk.ProgressBar()
            b.set_size_request(260, -1)
            b.set_valign(Gtk.Align.CENTER)
            b.get_style_context().add_class("nk-prog")
            return b

        def pct_label():
            lab = Gtk.Label(label="")
            lab.set_xalign(1.0)
            lab.set_halign(Gtk.Align.END)
            lab.set_size_request(52, -1)
            lab.get_style_context().add_class("nk-prog-pct")
            return lab

        self.prog_scan_name = name_label("Scanner")
        self.prog_scan_text = text_label()
        self.progress_bar = bar()
        self.progress_bar.set_tooltip_text(CONTROL_TIPS["progress_bar"])
        self.prog_scan_pct = pct_label()

        self.prog_save_name = name_label("Saving")
        self.activity_label = text_label()
        self.activity_label.set_tooltip_text(CONTROL_TIPS["progress_save"])
        self.progress_save = bar()
        self.progress_save.set_tooltip_text(CONTROL_TIPS["progress_save"])
        self.prog_save_pct = pct_label()

        for y, cells in (
            (0, (self.prog_scan_name, self.prog_scan_text, self.progress_bar,
                 self.prog_scan_pct)),
            (1, (self.prog_save_name, self.activity_label, self.progress_save,
                 self.prog_save_pct)),
        ):
            for x, w in enumerate(cells):
                panel.attach(w, x, y, 1, 1)
                w.show()        # the panel itself stays hidden until a tick
        self._set_scan_row_visible(False)
        self._set_save_row_visible(False)
        return panel

    def _set_scan_row_visible(self, on):
        for w in (self.prog_scan_name, self.prog_scan_text, self.progress_bar,
                  self.prog_scan_pct):
            w.set_visible(bool(on))

    def _set_save_row_visible(self, on):
        for w in (self.prog_save_name, self.activity_label, self.progress_save,
                  self.prog_save_pct):
            w.set_visible(bool(on))

    def _sync_progress_panel(self):
        """The panel shows while either row is on, and not otherwise."""
        any_on = (self.prog_scan_name.get_visible()
                  or self.prog_save_name.get_visible())
        if any_on and not self.progress_panel.get_visible():
            self.progress_panel.show()
        elif not any_on and self.progress_panel.get_visible():
            self.progress_panel.hide()

    @staticmethod
    def _set_row(row, name_lab, text_lab, bar, pct_lab):
        """Fill one progress row: name, plain words, bar, figure."""
        name, text, pct = row
        name_lab.set_text(name)
        text_lab.set_text(text)
        pct_lab.set_text(f"{pct} %" if pct is not None else "")
        if pct is None:
            bar.pulse()
        else:
            bar.set_fraction(max(0.0, min(1.0, float(pct) / 100.0)))

    def _update_scan_row(self, scan):
        """The scanner row of the progress panel, from the scan record."""
        from . import progress as prog
        row = prog.scan_row(scan) if scan else None
        if row is None:
            self._set_scan_row_visible(False)
            self.progress_bar.set_fraction(0.0)
            self.prog_scan_pct.set_text("")
        else:
            self._set_row(row, self.prog_scan_name, self.prog_scan_text,
                          self.progress_bar, self.prog_scan_pct)
            self._set_scan_row_visible(True)
        self._sync_progress_panel()

    # --------------------------------------------------------------- presets
    def _build_presets(self, side):
        """Five saved-settings slots at the top of the right-hand column."""
        f_pre = Gtk.Frame(label="Presets")
        g = Gtk.Grid(column_spacing=4, row_spacing=4)
        g.set_border_width(4)
        row_btns = Gtk.Box(spacing=4)
        self.preset_buttons = {}
        for n in range(1, presets.SLOTS + 1):
            b = Gtk.Button()
            lbl = Gtk.Label(label=str(n))
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_max_width_chars(14)
            b.add(lbl)
            b.set_tooltip_text(self._preset_tip(n))
            b.connect("clicked", self._preset_clicked, n)
            row_btns.pack_start(b, True, True, 0)
            self.preset_buttons[n] = b
        g.attach(row_btns, 0, 0, 2, 1)
        self.preset_name_entry = Gtk.Entry()
        self.preset_name_entry.set_width_chars(14)
        self.preset_name_entry.set_placeholder_text("Preset name")
        self.preset_name_entry.set_tooltip_text(
            "The name of the chosen preset slot. Type a name, then press "
            "Save to store the settings showing now under that name.")
        g.attach(self.preset_name_entry, 0, 1, 1, 1)
        self.preset_save_btn = Gtk.Button(label="Save")
        self.preset_save_btn.set_tooltip_text(
            "Save the settings showing now into the chosen preset slot, under "
            "the name in the box beside this button. The frame offsets and "
            "the output folder are not part of a preset.")
        self.preset_save_btn.connect("clicked", self._preset_save)
        g.attach(self.preset_save_btn, 1, 1, 1, 1)
        self.preset_name_entry.set_hexpand(True)
        row_btns.set_hexpand(True)
        f_pre.add(g)
        side.pack_start(f_pre, False, False, 0)
        self._preset_refresh()

    @staticmethod
    def _preset_tip(n):
        return (f"Preset slot {n}.\n"
                "Click to fill every option with the settings saved in this slot.\n"
                "To change what a slot holds, set the options you want, click "
                "the slot, type a name and press Save.")

    def _preset_refresh(self):
        """Redraw the slot labels and mark the active one."""
        for n in range(1, presets.SLOTS + 1):
            entry = presets.get_slot(self._preset_data, n)
            name = entry.get("name") or ""
            btn = self.preset_buttons[n]
            lbl = btn.get_child()
            if name:
                lbl.set_text(f"{n}  {name}")
            else:
                lbl.set_text(str(n))
            tip = self._preset_tip(n)
            if name and entry.get("settings"):
                tip = f"Preset slot {n}: {name}\n" + tip.split("\n", 1)[1]
            elif not entry.get("settings"):
                tip += "\nThis slot is empty."
            btn.set_tooltip_text(tip)
            if n == self._preset_active:
                btn.set_state_flags(Gtk.StateFlags.CHECKED, True)
            else:
                btn.unset_state_flags(Gtk.StateFlags.CHECKED)

    def _preset_clicked(self, _btn, n):
        self._preset_active = n
        entry = presets.get_slot(self._preset_data, n)
        self.preset_name_entry.set_text(entry.get("name") or "")
        if entry.get("settings"):
            self._apply_settings(entry["settings"])
            self.set_status(f"preset {n} loaded: {entry.get('name') or n}")
            self.log(f"preset {n} loaded: {entry.get('name') or n}")
        else:
            self.set_status(f"preset {n} is empty")
        self._preset_refresh()

    def _preset_save(self, *_):
        n = self._preset_active
        name = self.preset_name_entry.get_text().strip() or presets.default_name(n)
        presets.put_slot(self._preset_data, n, name,
                         self._settings_from_widgets())
        try:
            path = presets.save(self._preset_data)
        except OSError as exc:
            self.log(f"presets not saved: {exc}")
            self.set_status("preset not saved")
            return
        self.preset_name_entry.set_text(name)
        self._preset_refresh()
        self.log(f"preset {n} saved: {name}  ({path})")
        self.set_status(f"preset {n} saved")

    def _settings_from_widgets(self):
        """The scan options showing in the window right now, by plan field name."""
        adv = self._advanced()
        sel = self.measure_dpi.get_active_text() or "250"
        try:
            mdpi = int(sel.split()[0])
        except ValueError:
            mdpi = 250
        return dict(
            target=self.target_combo.get_active_text() or "negpy",
            dpi=int(self.dpi_combo.get_active_text() or "4000"),
            samples=int(self.samples_spin.get_value()),
            measure_dpi=mdpi,
            out_dpi=int(self.out_dpi_combo.get_active_text() or "4000"),
            compress=self.compress_combo.get_active_text() or outputs.DEFAULT_COMPRESS,
            frames=self.frames_entry.get_text().strip(),
            exposure=adv["exposure"],
            clip_guard=adv["clip_guard"],
            hdr=adv["hdr"],
            ir=adv["ir"],
            dust=adv["dust"],
            ice_frac=adv["ice_frac"],
            clean=adv["clean"],
            gem=adv["gem"],
            roc=adv["roc"],
            wb_lock=adv["wb_lock"],
            film_stock=adv["film_stock"],
            overwrite=adv["overwrite"],
        )

    def _apply_settings(self, s):
        """Fill every control from a preset's settings dict; unknown \
values leave the control as it is."""
        def by_text(combo, text):
            model = combo.get_model()
            if model is None:
                return
            for i, r in enumerate(model):
                if r[0] == text:
                    combo.set_active(i)
                    return

        if "target" in s:
            by_text(self.target_combo, str(s["target"]))
        if "dpi" in s:
            by_text(self.dpi_combo, str(int(s["dpi"])))
        if "samples" in s:
            self.samples_spin.set_value(int(s["samples"]))
        if "measure_dpi" in s:
            want = str(int(s["measure_dpi"]))
            model = self.measure_dpi.get_model()
            for i, r in enumerate(model or []):
                if r[0].split()[0] == want:
                    self.measure_dpi.set_active(i)
                    break
        if "out_dpi" in s:
            by_text(self.out_dpi_combo, str(int(s["out_dpi"])))
        if "compress" in s:
            by_text(self.compress_combo, str(s["compress"]))
        if "frames" in s:
            self.frames_entry.set_text(str(s["frames"] or ""))
        if "exposure" in s:
            self.exposure_spin.set_value(float(s["exposure"]))
        if "clip_guard" in s:
            self.clip_guard_check.set_active(bool(s["clip_guard"]))
        if "hdr" in s:
            self.hdr_combo.set_active_id(str(float(s["hdr"])))
        if "ir" in s:
            self.ir_check.set_active(bool(s["ir"]))
        if "dust" in s:
            self.dust_check.set_active(bool(s["dust"]))
        if "ice_frac" in s:
            self.dust_combo.set_active_id(f"{float(s['ice_frac']):.2f}")
        if "clean" in s:
            self.hwice_check.set_active(bool(s["clean"]))
        if "gem" in s:
            self.gem_combo.set_active_id(str(int(float(s["gem"]))))
        if "roc" in s:
            self.roc_combo.set_active_id(str(int(s["roc"])))
        if "wb_lock" in s:
            wb = s["wb_lock"]
            self.wb_combo.set_active_id(
                "lock" if wb is True else ("unlock" if wb is False else "default"))
        if "film_stock" in s:
            self.stock_entry.set_text(str(s["film_stock"] or ""))
        if "overwrite" in s:
            self.overwrite_check.set_active(bool(s["overwrite"]))
        # a preset cannot resurrect a cleaning the target does not allow: treat
        # the loaded values as the user's own choices and force the rules again
        self._rule_target = None
        self._apply_target_rules()

    # ---------------------------------------------------- target rules (one place)
    # Targets that need the IR plane, and the ones where a cleaning baked into
    # the RGB (or done by nkscan ICE) defeats the point: negpy has its own dust
    # slider fed by the _IR.tif sidecar and works on a clean RGB.
    IR_REQUIRED = ("negpy", "nlp", "dng")
    CLEAN_OFF = ("negpy",)

    def _apply_target_rules(self, target=None):
        """Force / release the cleanup controls for the chosen target.

        negpy:      IR plane on and locked; dust removal and nkscan ICE off and
                    locked (negpy's own slider does the cleaning).
        nlp / dng:  IR plane on and locked; dust and ICE stay usable.
        any other:  everything usable again.
        The user's own ticks are remembered while forced and put back when the
        target leaves a forcing one.  Sensitivity is then handed to
        _update_sensitivity(), which keeps forced controls grey while idle.
        """
        if target is None:
            target = self.target_combo.get_active_text() or "negpy"
        prev = getattr(self, "_rule_target", None)
        u = getattr(self, "_user_clean", None)
        if u is None:
            u = self._user_clean = {}

        def snap():
            u.clear()
            u.update(ir=self.ir_check.get_active(),
                     dust=self.dust_check.get_active(),
                     clean=self.hwice_check.get_active(),
                     dust_frac=self.dust_combo.get_active_id())

        if prev in self.IR_REQUIRED and target not in self.IR_REQUIRED:
            # leaving a forcing target: put the user's own choices back
            if u:
                self.ir_check.set_active(bool(u.get("ir", True)))
                self.dust_check.set_active(bool(u.get("dust", True)))
                self.hwice_check.set_active(bool(u.get("clean", False)))
                if u.get("dust_frac"):
                    self.dust_combo.set_active_id(u["dust_frac"])
        elif prev is None or (prev not in self.IR_REQUIRED
                              and target in self.IR_REQUIRED):
            # first run, or entering a forcing target: remember what is ticked
            snap()

        forced = set()
        if target in self.CLEAN_OFF:
            self.ir_check.set_active(True)
            self.dust_check.set_active(False)
            self.hwice_check.set_active(False)
            forced.update(("ir_check", "dust_check", "dust_combo", "hwice_check"))
        elif target in self.IR_REQUIRED:
            self.ir_check.set_active(True)
            forced.add("ir_check")
        self._forced_insensitive = forced
        self._rule_target = target
        self._update_sensitivity()

    # ------------------------------------------------------------- hover tips
    def _apply_tips(self):
        """Put a plain-English hover tip on every label and button in the
        window that has not been given one already."""
        def walk(w):
            if isinstance(w, Gtk.Label):
                text = w.get_text()
            elif isinstance(w, Gtk.Button):
                text = w.get_label()
            else:
                text = None
            if text and not w.get_tooltip_text():
                tip = PLAIN_TIPS.get(text.strip())
                if tip:
                    w.set_tooltip_text(tip)
            if isinstance(w, Gtk.Button):
                # the button's own label is a separate widget; give it the
                # same tip so hovering the words shows it too
                child = w.get_child()
                if isinstance(child, Gtk.Label) and not child.get_tooltip_text():
                    tip = w.get_tooltip_text()
                    if tip:
                        child.set_tooltip_text(tip)
            if isinstance(w, Gtk.Container):
                for child in w.get_children():
                    walk(child)
        walk(self)
        for attr, tip in CONTROL_TIPS.items():
            w = getattr(self, attr, None)
            if w is not None and not w.get_tooltip_text():
                w.set_tooltip_text(tip)

    # ------------------------------------------------------------- helpers
    def _begin_progress(self):
        from . import progress as prog
        prog.clear()
        self._last_output = None
        self._shown_frame = None
        self._shown_total = None

    # ------------------------------------------------- scanner state dot
    @staticmethod
    def _device_model():
        """The model of the Nikon scanner on the bus, or None when absent.

        Reads sysfs only - it never opens the scanner (opening it takes the
        single initiator slot away from whatever else is using it).
        """
        import glob
        for f in glob.glob("/sys/class/scsi_generic/*/device/vendor"):
            try:
                with open(f) as fh:
                    if "nikon" not in fh.read().strip().lower():
                        continue
            except OSError:
                continue
            model = ""
            try:
                with open(f.replace("vendor", "model")) as fh:
                    model = fh.read().strip()
            except OSError:
                pass
            return model or "Nikon scanner"
        return None

    @staticmethod
    def _device_present():
        """Cheap check that a Nikon scanner is on the bus (sysfs only)."""
        return NKFilmWindow._device_model() is not None

    def _set_scanner_dot(self, state, text):
        colours = {"ready": "#2ecc71", "busy": "#f1c40f", "offline": "#e74c3c"}
        col = colours.get(state, "#999999")
        self.scanner_label.set_markup(
            f'<span foreground="{col}" size="x-large">\u25cf</span>  '
            f'{GLib.markup_escape_text(text)}')

    def _probe_media(self):
        """Ask the scanner whether film is loaded - one slow background call
        at most every 30 s, only while idle.

        Never while any process holds the scanner lock: cmd_status now takes
        the lock for its whole body, so a probe during a scan is refused as
        busy, and this check keeps the probe from even starting in that
        window.  A probe that opened /dev/sg0 mid-pass is what ended the
        scanner's stream early on 28 Dec (a 5959-block pass cut at 3960).
        """
        from . import session
        if session.is_busy():
            return
        self._scanner_probe_running = True

        def run():
            if session.is_busy():
                def cancel():
                    self._scanner_probe_running = False
                    return False
                GLib.idle_add(cancel)
                return
            try:
                _rc, text = api.status(None)
            except Exception as exc:  # noqa: BLE001
                _rc, text = 1, str(exc)

            def finish():
                self._scanner_probe_running = False
                media = None
                for line in text.splitlines():
                    if line.startswith("media_loaded"):
                        media = line.split()[-1].strip().lower() == "true"
                self._scanner_media = media
                return False

            GLib.idle_add(finish)

        threading.Thread(target=run, daemon=True).start()

    def _update_scanner_indicator(self, p=None):
        """The status dot: which Nikon is on the bus and what is running.

        "<model> connected: <status>", the status being the combined activity
        ("scanning & saving", "previewing the strip", "measuring"), the last
        message (set_status), or "idle".  Green = on the bus and idle, yellow =
        working, red = off the bus.
        """
        import time
        from . import progress as prog
        model = self._device_model()
        if model is None:
            self._set_scanner_dot("offline", "no scanner found")
            return
        what = prog.op_word(p) if p else "idle"
        if what == "idle" and self.busy:
            what = "working"
        if what != "idle":
            self._set_scanner_dot("busy", f"{model} connected: {what}")
            return
        what = self._status_text or "idle"
        if what == "idle":
            media = self._scanner_media
            if media is True:
                what = "idle - film loaded"
            elif media is False:
                what = "idle - no film"
        self._set_scanner_dot("ready", f"{model} connected: {what}")
        now = time.time()
        if not self._scanner_probe_running and (now - self._scanner_probe_at) > 30:
            self._scanner_probe_at = now
            self._probe_media()

    def _update_save_bar(self, writer):
        """The saving row of the progress panel, from the writer record."""
        from . import progress as prog
        row = prog.writer_row(writer)
        if row is None:
            self._set_save_row_visible(False)
            self.progress_save.set_fraction(0.0)
            self.prog_save_pct.set_text("")
        else:
            self._set_row(row, self.prog_save_name, self.activity_label,
                          self.progress_save, self.prog_save_pct)
            self._set_save_row_visible(True)
        self._sync_progress_panel()

    def _update_progress(self, p):
        """Fill both progress rows from one progress record."""
        from . import progress as prog
        self._update_scan_row(prog.scan_of(p) if p else None)
        self._update_save_bar(prog.writer_of(p) if p else None)

    def _tick_progress(self):
        from . import progress as prog
        p = prog.read()
        scan = prog.scan_of(p)
        writer = prog.writer_of(p)
        self._update_progress(p)
        if getattr(self, "_done_dialog", None) is not None:
            # a CLI run touches the plan, the manifest or the progress record;
            # any such action closes the completion popup as 'ok'
            if self._cli_signature() != getattr(self, "_done_sig", None):
                self._close_done_popup()
        self._update_scanner_indicator(p)
        self._update_sensitivity(p)
        self.preview.set_locked(bool(scan) or self.busy)
        self._sync_panel_state(p)
        if getattr(self, "drag_hint", None) is not None:
            self.drag_hint.set_text("(dragging locked while the scanner is busy)"
                                    if self.preview.locked
                                    else "(drag a box along the strip to set its offset)")
        if not p:
            self._clear_previous_label()
            if not self.busy:
                self.progress_bar.set_fraction(0.0)
                # a background (CLI) operation has just finished: reload the plan
                # it updated so margins/offsets show, and go back to idle
                if getattr(self, "_foreign_active", False):
                    self._foreign_active = False
                    if self.plan_path and Path(self.plan_path).is_file():
                        try:
                            self._show_plan_dir(Path(self.plan_path).parent)
                        except Exception as exc:  # noqa: BLE001
                            self.log(f"plan reload: {exc}")
                    self.set_status("idle")
            return True
        if not self.busy:
            self._foreign_active = True
        if scan is None:
            # the scanner is done and only the writer is finishing the last
            # frame: the scanner row is hidden and the saving row shows the
            # writing on its own
            self._clear_previous_label()
            self.set_status("saving" if writer else "idle")
            return True
        p = scan
        if self.busy or p.get("phase") not in ("done", "error"):
            self.set_status(prog.op_word(scan))
        # the landed frame lives in its own record part ("last"): the capture
        # thread rewrites the scan part ten times a second while the NEXT
        # frame is being scanned, so a field inside it would be gone before
        # this 500 ms poll ever saw it
        last = prog.last_of(p)
        out = (last or {}).get("output")
        if (p.get("op") == "scan" and not last
                and getattr(self, "_last_output", None)):
            # a new scan run has started: nothing of IT has landed yet, so the
            # frame shown from an earlier run must not count as this run's
            self._last_output = None
            self._shown_frame = None
            self._shown_total = None
        if out and out != getattr(self, "_last_output", None) and Path(out).is_file():
            self._last_output = out
            self._shown_frame = (last or {}).get("frame")
            self._shown_total = (last or {}).get("frames_total")
            try:
                # a frame has landed: show it, labelled with what is still
                # running, so the pane is never silently stale
                self.preview.set_preview(_load_frame_view(out), [],
                                         caption=_live_caption(p))
                self.log(f"frame image {out}")
            except Exception as exc:  # noqa: BLE001
                self.log(f"frame view: {exc}")
                self.preview.set_busy(_live_caption(p))
        elif self._poll_live(p):
            pass  # the frame being scanned is filling the pane
        elif not getattr(self, "_last_output", None):
            # nothing of this run has landed yet: there is no previous frame,
            # so the old thumbnail is blanked rather than left on screen
            self.preview.set_busy(_live_caption(p))
        elif p.get("op") == "scan":
            # the frame already on screen is the PREVIOUS one: keep the
            # picture (the user asked for exactly this) and relabel it so it
            # cannot be mistaken for the frame now being scanned
            self.preview.set_caption(
                _previous_caption(p, getattr(self, "_shown_frame", None),
                                  getattr(self, "_shown_total", None)))
        return True

    def _poll_live(self, p):
        """Show the frame being scanned as far as it has filled.

        The CLI writes a live canvas while it scans (--live, which the window
        passes); this paints it in the strip pane.  True when it did, so the
        caller leaves the pane alone.  The canvas is a copy: the writer is
        still filling it, and the pane's 500 ms tick redraws it as it grows.
        """
        if (p or {}).get("op") not in ("scan", "preview", "measure"):
            return False
        got = self.live_reader.read()
        if got is None:
            return False
        arr, filled = got
        if filled <= 0:
            return False
        self._live_arr = arr
        self._live_caption = _live_caption(p)
        self._show_live()
        return True

    def _show_live(self):
        """Paint the last live canvas; the pane inverts or rotates it as asked."""
        import numpy as np
        from PIL import Image
        arr = getattr(self, "_live_arr", None)
        if arr is None:
            return
        positive = self.positive_check.get_active()
        tag = "LIVE POSITIVE" if positive else "LIVE NEGATIVE"
        cap = (getattr(self, "_live_caption", "") or "").strip()
        self.preview.positive = positive
        self.preview.set_live(Image.fromarray(np.ascontiguousarray(arr)),
                              f"{tag}   {cap}" if cap else tag)

    def _on_positive_toggled(self, *_):
        """Flip the picture on screen without re-reading it or rescanning.

        The live canvas and every static view (the plan thumbnail, a landed
        frame, the final output) follow the box; so does the 'LIVE ...' tag.
        """
        active = self.positive_check.get_active()
        self.preview.positive = active
        cap = getattr(self.preview, "caption", None) or ""
        if cap.startswith("LIVE"):
            self._show_live()
        else:
            self.preview.redisplay()

    def _on_rotate(self, *_):
        """Turn the picture a quarter turn: display only, never the saved file."""
        self.rotate_deg = (getattr(self, "rotate_deg", 0) + 90) % 360
        self.rotate_btn.set_label(f"Rotate {self.rotate_deg}\u00b0")
        self.preview.rotation = self.rotate_deg
        self.preview.redisplay()

    def _clear_previous_label(self):
        """Take the 'SHOWING PREVIOUS FRAME n' prefix off the caption.

        Called once the scanner is idle (the run has ended or only the writer
        is left): the pane then shows what it always showed, with no label
        claiming a frame is still being scanned.
        """
        cap = getattr(self.preview, "caption", None) or ""
        if cap.startswith("SHOWING PREVIOUS FRAME"):
            rest = cap.split("   ", 1)
            self.preview.set_caption(rest[1] if len(rest) > 1 else None)

    def _sync_panel_state(self, p):
        """The offset panel follows what the scanner is doing.

        preview / measure: the panel is blank (the rows describe the old strip
        or the old measurement).  scan: the offsets that measure (or a drag)
        set are shown and stay shown, but cannot be edited.
        """
        op = (p or {}).get("op") if p else None
        if op in ("preview", "measure"):
            if not self._frames_blank:
                self._blank_frames()
        elif op == "scan" and self._frames_blank:
            # measure has just written the offsets: show them for the scan
            self._restore_view()
        self._set_spins_editable()

    def _end_progress(self):
        self.progress_bar.set_fraction(0.0)
        self._update_save_bar(None)

    def log(self, text):
        buf = self.log_view.get_buffer()
        buf.insert(buf.get_end_iter(), text if text.endswith("\n") else text + "\n")
        self.log_view.scroll_to_iter(buf.get_end_iter(), 0.0, False, 0, 0)
        # the pane is memory only: every line also goes to the log file
        from . import logfile
        logfile.write(text)
        self._debug_action("log", text=text.rstrip("\n"))

    # ------------------------------------------------------------- debug mode
    def _debug_action(self, kind, **fields):
        """One debug record, when the Debug tick box is on."""
        if not getattr(self, "debug_active", False):
            return
        try:
            debuglog.write(kind, **fields)
        except Exception:  # noqa: BLE001
            pass

    def _on_debug_toggled(self, check):
        self.debug_active = bool(check.get_active())
        try:
            from . import appconfig
            data = appconfig.load()
            data["debug"] = self.debug_active
            appconfig.save(data)
        except Exception as exc:  # noqa: BLE001
            self.log(f"debug setting not saved: {exc}")
        if self.debug_active:
            try:
                debuglog.prune()
            except Exception:  # noqa: BLE001
                pass
            self._install_click_logger(self)
            self._start_debug_commands()
            self.log(f"debug mode on: {debuglog.log_path()} (48 h), commands in "
                     f"{debuglog.cmd_dir()}")
            self._debug_action("action", name="debug_on")
        else:
            self.log("debug mode off")
            if getattr(self, "_debug_cmd_source", None):
                GLib.source_remove(self._debug_cmd_source)
                self._debug_cmd_source = None

    def _debug_name_of(self, widget):
        """The attribute the window keeps this widget in, if any (e.g. btn_scan)."""
        try:
            for k, v in vars(self).items():
                if v is widget:
                    return k
            for k, v in vars(self).items():
                if isinstance(v, dict):
                    for kk, vv in v.items():
                        if vv is widget:
                            return f"{k}[{kk}]"
                if isinstance(v, (list, tuple)):
                    for i, vv in enumerate(v):
                        if vv is widget:
                            return f"{k}[{i}]"
        except Exception:  # noqa: BLE001
            pass
        return None

    def _on_debug_click(self, widget, ev):
        """Every pointer press anywhere in the window lands here (Debug on)."""
        if not self.debug_active:
            return False
        fields = {
            "widget": type(widget).__name__ if widget is not None else None,
            "name": self._debug_name_of(widget) if widget is not None else None,
            "x": round(float(ev.x), 1) if hasattr(ev, "x") else None,
            "y": round(float(ev.y), 1) if hasattr(ev, "y") else None,
            "x_root": round(float(ev.x_root), 1) if hasattr(ev, "x_root") else None,
            "y_root": round(float(ev.y_root), 1) if hasattr(ev, "y_root") else None,
            "button": int(ev.button) if hasattr(ev, "button") else None,
        }
        try:
            if hasattr(widget, "get_label") and widget.get_label() is not None:
                fields["label"] = str(widget.get_label())
        except Exception:  # noqa: BLE001
            pass
        try:
            tip = widget.get_tooltip_text() if widget is not None else None
            if tip:
                fields["tip"] = tip[:80]
        except Exception:  # noqa: BLE001
            pass
        self._debug_action("click", **fields)
        return False      # never swallow the click

    def _install_click_logger(self, root):
        """Hook button-press-event on every widget under `root`, once each."""
        try:
            stack = [root]
            while stack:
                w = stack.pop()
                if isinstance(w, Gtk.Container):
                    stack.extend(w.get_children())
                if getattr(w, "_dbg_click_hooked", False):
                    continue
                if w is root:
                    continue
                w._dbg_click_hooked = True
                try:
                    w.connect_after("button-press-event", self._on_debug_click)
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass

    # ------- driving the window from a backend (perf4000 debug send ...)
    def _start_debug_commands(self):
        if self._debug_cmd_source:
            return
        self._debug_cmd_source = GLib.timeout_add(250, self._poll_debug_commands)

    def _poll_debug_commands(self):
        if not self.debug_active:
            self._debug_cmd_source = None
            return False
        try:
            for cmd in debuglog.take_commands():
                self._run_debug_command(cmd)
        except Exception as exc:  # noqa: BLE001
            self._debug_action("cmd", ok=False, error=str(exc))
        return True

    def _debug_find_widget(self, cmd):
        """A widget by attribute name (btn_scan, offset_spins[1]) or by label."""
        name = cmd.get("name")
        if name:
            m = re.match(r"^(\w+)\[(.+)\]$", str(name))
            if m:
                cont = getattr(self, m.group(1), None)
                if isinstance(cont, dict):
                    return cont.get(m.group(2))
                if isinstance(cont, (list, tuple)):
                    try:
                        return cont[int(m.group(2))]
                    except (ValueError, IndexError):
                        return None
            w = getattr(self, str(name), None)
            if isinstance(w, Gtk.Widget):
                return w
        label = cmd.get("widget")
        if label:
            stack = [self]
            while stack:
                w = stack.pop(0)
                if isinstance(w, Gtk.Container):
                    stack.extend(w.get_children())
                try:
                    if isinstance(w, (Gtk.Button, Gtk.CheckButton)) and \
                            (w.get_label() or "").strip() == str(label).strip():
                        return w
                except Exception:  # noqa: BLE001
                    pass
        return None

    def _debug_snapshot(self):
        """What the window is showing right now, as one record."""
        plan = getattr(self, "plan", None) or {}
        frames = []
        for e in plan.get("frames", []):
            frames.append({"index": e.get("index"), "offset_mm": e.get("offset_mm"),
                           "offset_source": e.get("offset_source"),
                           "exposure": e.get("exposure_override"),
                           "blank": e.get("blank")})
        snap = {
            "status": getattr(self, "_status_text", None),
            "busy": bool(getattr(self, "busy", False)),
            "plan": str(self.plan_path) if getattr(self, "plan_path", None) else None,
            "fingerprint": plan.get("fingerprint"),
            "frames": frames,
            "target": self.target_combo.get_active_text(),
            "dpi": self.dpi_combo.get_active_text(),
            "samples": int(self.samples_spin.get_value()),
            "frames_text": self.frames_entry.get_text(),
            "exposure": round(float(self.exposure_spin.get_value()), 3),
            "roc": self.roc_combo.get_active_id(),
            "gem": self.gem_combo.get_active_id(),
        }
        try:
            snap["roll"] = self.roll_entry.get_text()
        except Exception:  # noqa: BLE001
            pass
        self._debug_action("state", **snap)
        return snap

    def _run_debug_command(self, cmd):
        """One backend command: run it, log ok/error, never raise."""
        name = str(cmd.get("cmd") or "")
        try:
            if name == "status":
                self._debug_snapshot()
                self._debug_action("cmd", ok=True, cmd=name)
                return True
            if name == "preview":
                self.on_preview()
            elif name == "measure":
                self.on_measure()
            elif name == "scan":
                self.on_scan()
            elif name == "auto":
                self.on_full_auto()
            elif name == "click":
                w = self._debug_find_widget(cmd)
                if w is None:
                    raise LookupError(f"no widget {cmd.get('name') or cmd.get('widget')}")
                if isinstance(w, (Gtk.Button, Gtk.CheckButton)):
                    if isinstance(w, Gtk.CheckButton):
                        w.set_active(not w.get_active())
                    else:
                        w.clicked()
                else:
                    w.emit("button-press-event", None)
            elif name == "set":
                w = self._debug_find_widget(cmd)
                if w is None:
                    raise LookupError(f"no widget {cmd.get('name')}")
                value = cmd.get("value")
                if isinstance(w, Gtk.ComboBoxText):
                    model = w.get_model()
                    hit = None
                    for i, row in enumerate(model):
                        if str(row[0]) == str(value):
                            hit = i
                            break
                    if hit is None:
                        raise LookupError(f"{cmd.get('name')} has no entry {value!r}")
                    w.set_active(hit)
                elif isinstance(w, Gtk.SpinButton):
                    w.set_value(float(value))
                elif isinstance(w, Gtk.Entry):
                    w.set_text(str(value))
                elif isinstance(w, Gtk.CheckButton):
                    w.set_active(bool(value))
                else:
                    raise TypeError(f"{cmd.get('name')} cannot be set")
            elif name == "set_offset":
                idx = cmd.get("frame")
                spin = self.offset_spins.get(idx)
                if spin is None:
                    raise LookupError(f"no frame {idx} in the offset panel")
                spin.set_value(float(cmd.get("value", 0.0)))
            else:
                raise ValueError(f"unknown command {name!r}")
            self._debug_action("cmd", ok=True, cmd=name, **{k: v for k, v in cmd.items() if k != "cmd"})
            return True
        except Exception as exc:  # noqa: BLE001
            self._debug_action("cmd", ok=False, cmd=name, error=str(exc))
            self.log(f"debug command {name!r} failed: {exc}")
            return False

    def on_stop_after_frame(self, *_):
        """Let the frame being scanned finish, then stop (same as a SIGTERM)."""
        from . import safety
        safety.request_stop()
        try:
            safety.STOP_FILE.write_text("stop")
        except OSError:
            pass
        self.log("stop requested: the frame in the scanner will finish, then the run stops")

    def on_stop_now(self, *_):
        """Stop now: cancel the pass in the scanner at once.

        Only the scanner is stopped: frames already scanned and queued are
        still cleaned, GEMd, ROCd, encoded, measured and saved.
        """
        from . import safety
        safety.request_cancel()
        self.log("Stop now: the frame in the scanner is discarded, "
                 "the frames already scanned are still saved")

    def _async(self, fn, *args, done=None, **kwargs):
        """Run fn in a worker thread, log its output, then call done(result)."""
        if self.busy:
            return
        self._keep_view = False
        self.busy = True
        self._update_sensitivity()
        self.set_status("working...")
        self._begin_progress()

        def run():
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                # a failure inside fn must not wedge the window: reset busy
                # and surface the error in the log
                def fail():
                    self._end_progress()
                    self.busy = False
                    self.log(f"{fn.__name__} failed: {exc!r}")
                    self.set_status(f"{fn.__name__} failed")
                    self._update_sensitivity()
                    return False

                GLib.idle_add(fail)
                return

            def finish():
                self._end_progress()
                self.busy = False
                self.set_status("idle")
                if done:
                    try:
                        done(*result)
                    except Exception as exc:  # noqa: BLE001
                        self.log(f"finish: {exc}")
                self._restore_view()
                self._update_sensitivity()
                return False

            GLib.idle_add(finish)

        threading.Thread(target=run, daemon=True).start()

    def _restore_view(self):
        """After an operation, put the plan's thumbnail and boxes back."""
        if getattr(self, "_keep_view", False):
            # the last thing on screen is the final scan output: leave it
            self._keep_view = False
            return
        if self.plan_path and Path(self.plan_path).is_file():
            try:
                self._show_plan_dir(Path(self.plan_path).parent)
            except Exception as exc:  # noqa: BLE001
                self.log(f"plan reload: {exc}")

    def set_status(self, text):
        """The status word shown after "<model> connected:" on the dot."""
        self._status_text = text

    # ------------------------------------------------------------- actions
    def on_status(self, *_):
        def done(rc, text):
            self.log(text)
            self.set_status("scanner ok" if rc == 0 else "scanner error")

        self._async(api.status, None, done=done)

    def on_eject(self, *_):
        """Hand the strip back.  The scanner's business only: it stays live while
        the writer is still saving the last frame, and the save carries on."""
        def done(rc, text):
            self.log(text)

        from . import progress as prog
        p = prog.read()
        writer = prog.writer_of(p)
        scan = prog.scan_of(p)
        if scan is not None and scan.get("phase") != "saving":
            self.log("the scanner is in the middle of a frame: eject after it finishes")
            return
        if self.busy and not writer:
            return
        if self.busy:
            # a scan of this window still has its writer draining: the eject
            # runs alongside it in its own thread and never waits for the queue
            def run_eject():
                try:
                    rc, text = api.eject(None)
                except Exception as exc:  # noqa: BLE001
                    rc, text = 1, f"eject failed: {exc!r}"

                def finish():
                    self.log(text)
                    return False

                GLib.idle_add(finish)

            threading.Thread(target=run_eject, daemon=True).start()
            return
        self._async(api.eject, None, done=done)

    def on_recover(self, *_):
        """Eject the film and take it back in: the way out of a media error
        (SA-21/SA-30 nonstandard film) without restarting the app.

        The scanner's business only, like Eject: it stays live whenever the
        scanner is idle, including right after an error, and it never waits
        for the writer queue of a finished scan.
        """
        from . import progress as prog
        p = prog.read()
        scan = prog.scan_of(p)
        if scan is not None and scan.get("phase") != "saving":
            self.log("the scanner is in the middle of a frame: recover after it finishes")
            return
        if self.busy and not prog.writer_of(p):
            return
        self.set_status("recovering: eject and re-load the film")

        def done(rc, text):
            self.log(text)
            self._scanner_media = None
            self._scanner_probe_at = 0.0
            if rc == 0:
                self.set_status("film re-loaded: ready")
            else:
                self.set_status("recover: the scanner did not take the film back")
            self._update_sensitivity()

        self._async(api.recover, None, done=done)

    def _plan_dir(self):
        """Where this strip's plan lives: the loaded plan's directory, or a
        temp dir when nothing has been loaded yet."""
        if self.plan_path:
            out = Path(self.plan_path).parent
        else:
            # the dev track gets its own folder: a working-tree run must never
            # overwrite the installed track's plan for the loaded strip
            out = env.runtime_path(
                "PREVIEW_DIR", Path(tempfile.gettempdir()) / "perf4000_preview")
        out.mkdir(parents=True, exist_ok=True)
        return out

    def _show_plan_dir(self, out):
        """Reload plan.json (and the thumbnail, if there is one) from `out`."""
        plan_path = Path(out) / "plan.json"
        self.plan_path = plan_path
        self.plan = json.loads(plan_path.read_text())
        self._frame_summaries = self._summaries_from_dir(Path(out))
        self.populate_frames()
        thumb = Path(out) / "preview_thumbnail.tif"
        img = None
        if thumb.exists():
            try:
                img = _load_thumbnail(thumb)
            except Exception as exc:  # noqa: BLE001
                self.log(f"thumbnail: {exc}")
        self.preview.set_preview(img, [])
        # draw the boxes where the capture will actually land, and give the
        # drag gesture its millimetres-per-column scale (both live in
        # _refresh_boxes; without it a drag silently did nothing)
        self._refresh_boxes()

    def on_preview(self, *_):
        # Write the preview (its plan and thumbnail) into the directory of the
        # plan currently loaded, so the offsets dragged here are the ones the
        # CLI reads and the next scan uses. Fall back to a temp dir only when
        # no plan has been loaded yet.
        out = self._plan_dir()

        def done(rc, text):
            self.log(text)
            if rc != 0:
                self.set_status("preview failed")
                return
            self._show_plan_dir(out)
            self.set_status(f"{len(self.plan['frames'])} frames found")

        self._async(api.preview, out, "negative", "135", True, 8.0, None, done=done,
                    live=True)

    def _blank_frames(self):
        """Clear the offset panel.

        Shown while a preview or a measure runs: the rows would otherwise
        describe the previous strip or the previous measurement, and an offset
        read off them while the scanner is re-measuring is misleading.
        """
        self._clear_frame_rows()
        self.offset_spins = {}
        self.exposure_combos = {}
        self._frames_blank = True

    def _clear_frame_rows(self):
        """Empty the frame list, keeping the column-header box alive."""
        hdr = getattr(self, "_hdr_box", None)
        if hdr is not None and hdr.get_parent() is not None:
            hdr.get_parent().remove(hdr)
        for row in self.frame_list.get_children():
            self.frame_list.remove(row)

    def _add_header_row(self):
        """Put the column headers in the list as its first, non-selectable
        row so they share the row insets and column widths of the data rows."""
        hdr = getattr(self, "_hdr_box", None)
        if hdr is None:
            return
        if hdr.get_parent() is not None:
            hdr.get_parent().remove(hdr)
        hrow = Gtk.ListBoxRow()
        hrow.set_activatable(False)
        hrow.set_selectable(False)
        hrow.set_can_focus(False)
        hrow.add(hdr)
        self.frame_list.add(hrow)
        self._hdr_row = hrow

    def _set_spins_editable(self):
        """Offsets and per-frame exposure can be changed only while the scanner
        is idle and the Edit per frame switch is on.  The \u21ba buttons follow
        the same rule and only light for a frame whose offset differs."""
        editable = self._frames_editable()
        for spin in self.offset_spins.values():
            if spin.get_sensitive() != editable:
                spin.set_sensitive(editable)
        for combo in self.exposure_combos.values():
            if combo.get_sensitive() != editable:
                combo.set_sensitive(editable)
        for idx in list(getattr(self, "_frame_row_widgets", {})):
            self._refresh_row(idx)

    # ---------------------------------------------------------- sensitivity
    # The settings that belong to the scan plan: they are fixed for the length
    # of a roll, so the whole panel is greyed out while a job runs.
    SETTING_ATTRS = (
        "roll_entry", "scan_root_btn", "strip_spin", "target_combo", "dpi_combo", "samples_spin",
        "measure_dpi", "out_dpi_combo", "compress_combo", "frames_entry",
        "exposure_spin", "clip_guard_check", "hdr_combo", "ir_check", "dust_check",
        "dust_combo", "hwice_check", "gem_combo", "roc_combo", "wb_combo",
        "stock_entry", "overwrite_check",
    )
    ACTION_ATTRS = ("btn_status", "btn_preview", "btn_load", "btn_process",
                    "btn_measure", "btn_scan", "btn_auto")
    # the settings column stops at its natural width (about 330 px, roughly
    # 70% of what a maximised window gave it before); every extra pixel of a
    # wider window goes to the preview pane, never to the controls
    SIDEBAR_MIN = 280
    SIDEBAR_MAX = 330
    SIDEBAR_FRACTION = 0.28

    def _on_body_allocated(self, _widget, alloc):
        """The settings column follows the window width.

        The column is SIDEBAR_FRACTION of the body's width, clamped to
        [SIDEBAR_MIN, SIDEBAR_MAX]; the preview pane takes what is left, so
        a wider window grows the picture and never the controls.
        """
        want = int(alloc.width * self.SIDEBAR_FRACTION)
        want = max(self.SIDEBAR_MIN, min(self.SIDEBAR_MAX, want))
        if want != getattr(self, "_sidebar_want", None):
            self._sidebar_want = want
            self.side_scroll.set_size_request(want, -1)

    @staticmethod
    def _expand_column(grid, columns=(1,)):
        """Let the controls in the given grid columns take the spare width.

        Without this a wider settings column just leaves blank space to the
        right of every field: the labels sit in column 0 and the controls
        keep their natural width.
        """
        for child in grid.get_children():
            if grid.child_get_property(child, "left-attach") in columns:
                child.set_hexpand(True)

    def _settings_panel_widgets(self):
        ws = [getattr(self, a) for a in self.SETTING_ATTRS]
        ws += [self.preset_name_entry, self.preset_save_btn]
        ws += [self.preset_buttons[n] for n in sorted(self.preset_buttons)]
        return ws

    def _update_sensitivity(self, p=None):
        """Every enable/disable decision in the window, in one place.

        Called from each busy/state change and from the progress poll, so the
        buttons and the settings panel always agree with the scanner:

        * Status / Preview / Load plan / Measure / Scan / Full auto: only while
          nothing is running (a job of this window or one started from the CLI).
        * Stop after frame: only while a scan is actually capturing; once the
          last frame is captured there is nothing left to stop.
        * Eject: only while the scanner is idle and there is film to hand back -
          it stays live while the writer is still saving the last frame, and is
          never live mid-frame.
        * the settings panel and the presets: not while a job is running.
        """
        from . import progress as prog
        if p is None:
            p = prog.read()
        scan = prog.scan_of(p)
        writer = prog.writer_of(p)
        job_running = bool(self.busy) or scan is not None
        saving_only = scan is not None and scan.get("phase") == "saving"
        scanner_idle = scan is None or saving_only
        for attr in self.ACTION_ATTRS:
            w = getattr(self, attr, None)
            if w is not None and w.get_sensitive() == job_running:
                w.set_sensitive(not job_running)
        # Stop: only a capture in progress can still be stopped
        stop_on = scan is not None and not saving_only
        if self.btn_stop.get_sensitive() != stop_on:
            self.btn_stop.set_sensitive(stop_on)
        # Stop now: live whenever ANY scanner operation is in flight (preview,
        # measure, scan, auto) and the scanner is not merely saving
        for w in (self.btn_stop, self.btn_stop_now):
            if w.get_sensitive() != stop_on:
                w.set_sensitive(stop_on)
        # Eject: the scanner's business only - the writer queue does not gate it
        eject_on = bool(scanner_idle and self._scanner_media is not False)
        if self.btn_eject.get_sensitive() != eject_on:
            self.btn_eject.set_sensitive(eject_on)
        # Recover: live whenever the scanner is idle (including right after a
        # media error, when the unit may report no film at all - re-loading it
        # is exactly the point); never mid-frame; the writer queue does not gate it.
        if self.btn_recover.get_sensitive() != bool(scanner_idle):
            self.btn_recover.set_sensitive(bool(scanner_idle))
        for w in self._settings_panel_widgets():
            if w is not None and w.get_sensitive() == job_running:
                w.set_sensitive(not job_running)
        # the target rules' locked controls stay grey while idle: busy disables
        # everything, idle restores exactly the rule set
        for attr in getattr(self, "_forced_insensitive", ()):
            w = getattr(self, attr, None)
            if w is not None and w.get_sensitive():
                w.set_sensitive(False)
        # Apply all suggestions: idle, and only when there is something to apply
        want = (not job_running) and self._has_suggestions()
        if self.btn_apply_all.get_sensitive() != want:
            self.btn_apply_all.set_sensitive(want)
        # Rotate turns the live picture only: greyed while a preview or measure
        # runs, and while the pane holds the boxed preview thumbnail - the boxes
        # are drawn in the picture's own columns and a turn would move them off
        # the frames they mark
        rot_on = ((scan or {}).get("op") not in ("preview", "measure")
                  and not getattr(self.preview, "boxes", None))
        if self.rotate_btn.get_sensitive() != rot_on:
            self.rotate_btn.set_sensitive(rot_on)
        return writer

    def _make_col_groups(self):
        """One horizontal SizeGroup per control column; the header labels and
        every row's widget join the same group, so the columns line up at any
        window width."""
        self._col_groups = {}
        for key in ("exposure", "offset", "from", "reset"):
            grp = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
            self._col_groups[key] = grp
            hl = (getattr(self, "_hdr_labels", None) or {}).get(key)
            if hl is not None:
                grp.add_widget(hl)

    def populate_frames(self):
        self._clear_frame_rows()
        self.offset_spins = {}
        self.exposure_combos = {}
        self._frame_row_widgets = {}
        self._frames_blank = False
        if getattr(self, "_hdr_labels", None):
            self._make_col_groups()
        frames = (self.plan or {}).get("frames") or []
        if not frames:
            self._hdr_row = None
            empty = Gtk.Label()
            empty.set_markup(
                "<small><span foreground='#777777'>No plan yet.  Press "
                "Preview strip to find the frames; Measure then fills this "
                "list in.</span></small>")
            empty.set_halign(Gtk.Align.START)
            box = Gtk.ListBoxRow()
            box.add(empty)
            box.set_activatable(False)
            self.frame_list.add(box)
            self.frame_list.show_all()
            self._update_frames_summary()
            self._update_sensitivity()
            return
        self._add_header_row()
        editable = self._frames_editable()
        for e in frames:
            row = Gtk.Box(spacing=6)
            m = e.get("margins") or {}
            parts = [f"Frame {e['index']}"]
            if e.get("blank"):
                parts.append("BLANK")
            elif not m.get("measured"):
                reason = m.get("margin_reason") or "band_not_found"
                word = {"sum_out_of_range": "margins don't fit the 36 mm frame",
                        "band_not_found": "no band found",
                        "blank": "blank"}.get(reason, "margin unknown")
                parts.append(word)
            else:
                parts.append(f"lead {m.get('lead_mm', 0):.2f}  "
                             f"trail {m.get('trail_mm', 0):.2f}")
            cf = e.get("clip_fraction")
            if cf is not None:
                share = exposure.clip_max(cf)
                if share > 0.005:
                    parts.append(f"clip {share * 100:.1f}%")
            text = "   ".join(parts)
            lbl = Gtk.Label(label=text)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            tips = []
            if m.get("note"):
                tips.append(m["note"])
            if e.get("suggest_mm") is not None:
                tips.append(f"Measured window offset: {e['suggest_mm']:+.2f} mm")
            if cf is not None:
                tips.append(f"Clip guard at 4000 dpi would aim for x{exposure.factor_for(cf):g}")
            if tips:
                lbl.set_tooltip_text("\n".join(tips))
            # the text column owns the spare width; the control columns are
            # fixed-size and grouped with their headers so they never drift
            left = Gtk.Box(spacing=6)
            left.pack_start(lbl, False, False, 0)
            summary = (getattr(self, "_frame_summaries", None) or {}).get(e["index"])
            if summary:
                # what the sidecar says was done to this frame, in small grey
                sl = Gtk.Label()
                sl.set_markup(f"<small><span foreground='#777777'>{summary}</span></small>")
                sl.set_halign(Gtk.Align.START)
                sl.set_ellipsize(Pango.EllipsizeMode.END)
                sl.set_tooltip_text("From the frame's own sidecar file")
                left.pack_start(sl, True, True, 0)
            row.pack_start(left, True, True, 0)
            combo = self._exposure_combo(e)
            combo.set_sensitive(editable)
            combo.set_size_request(-1, -1)
            row.pack_start(combo, False, False, 0)
            self._col_groups["exposure"].add_widget(combo)
            # the offset spin is the value the scan will use: 0.00 = no shift
            spin = Gtk.SpinButton.new_with_range(-10.0, 10.0, 0.05)
            spin.set_digits(2)
            spin.set_width_chars(6)
            spin.set_numeric(False)
            spin.set_value(float(e.get("offset_mm", 0.0)) if _offset_set(e) else 0.0)
            spin.set_tooltip_text(
                "Where the scan window lands along the film, in mm (0.00 = "
                "exactly the box drawn on the strip).\n"
                "auto = set by Measure to centre the picture.\n"
                "drag = moved by dragging the box on the strip.  manual = typed here.")
            spin.set_sensitive(editable)
            spin.connect("value-changed", self._offset_changed, e["index"])
            self.offset_spins[e["index"]] = spin
            row.pack_start(spin, False, False, 0)
            self._col_groups["offset"].add_widget(spin)
            tagl = Gtk.Label(label=self._offset_tag(e))
            tagl.set_tooltip_text("Where this offset came from: auto (Measure), "
                                  "drag (box moved), manual (typed), or not set")
            row.pack_start(tagl, False, False, 0)
            self._col_groups["from"].add_widget(tagl)
            restore = Gtk.Button(label="\u21ba")
            restore.set_tooltip_text("Put this frame's offset back to the measured value")
            restore.set_relief(Gtk.ReliefStyle.NONE)
            restore.connect("clicked", self._restore_offset, e["index"])
            row.pack_start(restore, False, False, 0)
            self._col_groups["reset"].add_widget(restore)
            self._frame_row_widgets[e["index"]] = (tagl, restore)
            self._refresh_row(e["index"])
            box = Gtk.ListBoxRow()
            box.add(row)
            self.frame_list.add(box)
            self.frame_list.show_all()
        self._update_frames_summary()
        # the reset button follows what the plan has
        self._update_sensitivity()
        if getattr(self, "debug_active", False):
            self._install_click_logger(self)

    def _frames_editable(self):
        """Per-frame widgets are editable only while the scanner is idle and
        the Edit per frame switch is on."""
        chk = getattr(self, "edit_frames_check", None)
        on = bool(chk.get_active()) if chk is not None else False
        return on and not (self.busy or self.preview.locked)

    def _on_edit_frames_toggled(self, _chk):
        self._set_spins_editable()

    def _refresh_row(self, idx):
        """Update one frame row's tag and \u21ba button from the plan entry."""
        widgets = getattr(self, "_frame_row_widgets", {}).get(idx)
        if not widgets:
            return
        tagl, restore = widgets
        e = next((f for f in (self.plan or {}).get("frames") or []
                  if f["index"] == idx), None)
        if e is None:
            return
        tagl.set_text(self._offset_tag(e))
        differs = self._offset_differs(e)
        restore.set_sensitive(self._frames_editable() and differs)
        restore.set_opacity(1.0 if differs else 0.35)

    def _update_frames_summary(self):
        lbl = getattr(self, "frames_summary", None)
        if lbl is None:
            return
        frames = (self.plan or {}).get("frames") or []
        if not frames:
            lbl.set_text("")
            return
        measured = sum(1 for e in frames if (e.get("margins") or {}).get("measured"))
        clip = sum(1 for e in frames
                   if e.get("clip_fraction") is not None
                   and exposure.clip_max(e["clip_fraction"]) > 0.005)
        fixed = sum(1 for e in frames if e.get("exposure_override") is not None)
        differ = sum(1 for e in frames if self._offset_differs(e))
        bits = [f"{len(frames)} frames", f"measured {measured}"]
        if clip:
            bits.append(f"{clip} clip")
        if fixed:
            bits.append(f"{fixed} fixed exp")
        if differ:
            bits.append(f"{differ} offset differ")
        lbl.set_text(" \u00b7 ".join(bits))
        lbl.set_tooltip_text(
            "Frames in the plan \u00b7 how many Measure has read \u00b7 frames "
            "that clip \u00b7 frames with an exposure fixed by hand \u00b7 "
            "offsets that differ from the measured value")

    @staticmethod
    def _offset_tag(e):
        if not _offset_set(e):
            return "not set"
        return {"measure": "auto", "suggest": "auto",
                "drag": "drag", "manual": "manual"}.get(e.get("offset_source"), "auto")

    @staticmethod
    def _offset_differs(e):
        """True when this frame's offset is not the value Measure suggested."""
        s = e.get("suggest_mm")
        if s is None:
            return False
        if not _offset_set(e):
            return True
        return abs(float(e.get("offset_mm", 0.0)) - float(s)) > 0.005

    def _restore_offset(self, _btn, idx):
        if self.busy or self.preview.locked or not self.plan:
            return
        for e in self.plan.get("frames") or []:
            if e["index"] != idx:
                continue
            s = e.get("suggest_mm")
            if s is None:
                return
            e["offset_mm"] = round(float(s), 2)
            e["offset_source"] = "measure"
            break
        else:
            return
        self._write_plan()
        self.log(f"frame {idx}: offset back to the measured {float(s):+.2f} mm")
        spin = self.offset_spins.get(idx)
        if spin is not None and abs(spin.get_value() - float(s)) > 1e-6:
            spin.handler_block_by_func(self._offset_changed)
            spin.set_value(float(s))
            spin.handler_unblock_by_func(self._offset_changed)
        self._refresh_row(idx)
        self._update_frames_summary()
        self._update_sensitivity()
        self._refresh_boxes()

    EXPOSURE_CHOICES = ("1.00", "0.80", "0.65", "0.50", "0.40", "0.32", "0.25")

    def _exposure_combo(self, e):
        """Per-frame exposure: auto (global Exposure, or the clip guard's step
        when it is on and steps lower), or a value fixed for this frame."""
        combo = Gtk.ComboBoxText()
        cf = e.get("clip_fraction")
        fac = exposure.factor_for(cf) if cf is not None else 1.0
        auto_txt = f"auto x{fac:g}" if fac < 1.0 else "auto"
        combo.append("auto", auto_txt)
        for v in self.EXPOSURE_CHOICES:
            combo.append(v, f"x{v}")
        manual = e.get("exposure_override")
        if manual is not None:
            key = f"{float(manual):.2f}"
            if key not in self.EXPOSURE_CHOICES:
                combo.append(key, f"x{float(manual):g}")
            combo.set_active_id(key)
        else:
            combo.set_active_id("auto")
        combo.set_tooltip_text(
            "Exposure for this frame only.\n"
            "auto - the global Exposure, lowered by the clip guard when the "
            "frame clips (x0.8 at 1%, x0.65 at 5%, x0.5 at 20%).\n"
            "x... - this frame scans at that multiplier on the scanner's own "
            "meter, whatever the global Exposure and the clip guard say.")
        combo.set_sensitive(not (self.busy or self.preview.locked))
        combo.connect("changed", self._frame_exposure_changed, e["index"])
        self.exposure_combos[e["index"]] = combo
        return combo

    def _frame_exposure_changed(self, combo, idx):
        if not self.plan:
            return
        if self.busy or self.preview.locked:
            return
        cid = combo.get_active_id()
        for e in self.plan.get("frames") or []:
            if e["index"] != idx:
                continue
            if cid in (None, "auto"):
                e.pop("exposure_override", None)
                self.log(f"frame {idx}: exposure back to auto")
            else:
                e["exposure_override"] = round(float(cid), 2)
                self.log(f"frame {idx}: exposure fixed at x{float(cid):g}")
            break
        self._write_plan()
        self._update_frames_summary()

    def _on_frame_row_activated(self, _listbox, row):
        """A frame row was clicked: light its box on the strip and centre it."""
        if not self.plan:
            return
        rows = self.frame_list.get_children()
        hdr_row = getattr(self, "_hdr_row", None)
        if hdr_row is not None:
            rows = [r for r in rows if r is not hdr_row]
        try:
            i = rows.index(row)
        except ValueError:
            return
        frames = self.plan.get("frames") or []
        if not (0 <= i < len(frames)):
            return
        idx = frames[i]["index"]
        # preview.boxes only holds frames that have a thumbnail slice
        box_i = -1
        for e in frames:
            if "thumb_cols" in e:
                box_i += 1
            if e["index"] == idx:
                break
        else:
            return
        if "thumb_cols" in frames[i]:
            self.preview.focus_box(box_i)

    def _has_suggestions(self):
        """Any frame whose offset is not (or not yet) the measured value."""
        return bool(self.plan and any(
            self._offset_differs(e) for e in self.plan.get("frames") or []))

    def on_apply_all_suggestions(self, *_):
        """Put every frame's offset back to the measured value, write the plan,
        redraw the boxes.  A no-op when every offset already is the measured one."""
        if self.busy or self.preview.locked or not self.plan:
            return
        n = 0
        for e in self.plan.get("frames") or []:
            s = e.get("suggest_mm")
            if s is None:
                continue
            new_off = round(float(s), 2)
            if _offset_set(e) and abs(float(e.get("offset_mm", 0.0)) - new_off) < 1e-6:
                continue
            e["offset_mm"] = new_off
            e["offset_source"] = "measure"
            n += 1
        if not n:
            return
        self._write_plan()
        self.log(f"offsets: {n} frame(s) reset to the measured value")
        for e in self.plan.get("frames") or []:
            if not _offset_set(e):
                continue
            spin = self.offset_spins.get(e["index"])
            if spin is not None and abs(spin.get_value() - float(e["offset_mm"])) > 1e-6:
                spin.handler_block_by_func(self._offset_changed)
                spin.set_value(float(e["offset_mm"]))
                spin.handler_unblock_by_func(self._offset_changed)
            self._refresh_row(e["index"])
        self._update_frames_summary()
        self._update_sensitivity()
        self._refresh_boxes()

    def _write_plan(self):
        try:
            if self.plan_path:
                self.plan_path.write_text(json.dumps(self.plan, indent=2))
        except OSError:
            pass

    def _offset_changed(self, spin, idx):
        if not self.plan:
            return
        if self.busy or self.preview.locked:
            return
        txt = spin.get_text().strip().lstrip("+")
        if txt == "":
            return
        try:
            val = float(txt)
        except ValueError:
            return
        for e in self.plan["frames"]:
            if e["index"] == idx:
                e["offset_mm"] = round(val, 2)
                e["offset_source"] = "manual"
        self._write_plan()
        self._refresh_row(idx)
        self._update_frames_summary()
        self._update_sensitivity()
        if getattr(self, "plan", None) and self.preview.pixbuf is not None:
            self._refresh_boxes()

    def on_load(self, *_):
        dlg = Gtk.FileChooserDialog(title="Open plan.json", transient_for=self,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Open", Gtk.ResponseType.OK)
        start = Path.home() / "Pictures"
        dlg.set_current_folder(str(start if start.exists() else Path.home()))
        if dlg.run() == Gtk.ResponseType.OK:
            path = Path(dlg.get_filename())
            dlg.destroy()
            self.load_plan(path)
        else:
            dlg.destroy()

    def load_plan(self, path):
        """Show an existing plan: frames, boxes and thumbnail from its folder."""
        self.plan_path = Path(path)
        self.plan = json.loads(self.plan_path.read_text())
        self._frame_summaries = self._summaries_from_dir(self.plan_path.parent)
        self.populate_frames()
        thumb = self.plan_path.parent / "preview_thumbnail.tif"
        img = None
        if thumb.exists():
            try:
                img = _load_thumbnail(thumb)
            except Exception as exc:  # noqa: BLE001
                self.log(f"thumbnail: {exc}")
        self._refresh_boxes(img)
        self.set_status(f"{len(self.plan['frames'])} frames loaded")
        self.log(f"plan {self.plan_path}")

    # ------------------------------------------------ offline TIFF processing
    def on_lab_open(self, *_):
        """Lab Mode: pick a pre-scanned TIFF and open it in the Lab window."""
        dlg = Gtk.FileChooserDialog(title="Open a pre-scanned TIFF (Lab Mode)",
                                    transient_for=self,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Open", Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("TIFF images")
        for pat in ("*.tif", "*.tiff", "*.TIF", "*.TIFF"):
            flt.add_pattern(pat)
        dlg.add_filter(flt)
        try:
            start = Path(self._scan_root())
        except Exception:  # noqa: BLE001
            start = None
        if not start or not start.exists():
            start = Path.home() / "Pictures"
        dlg.set_current_folder(str(start if start.exists() else Path.home()))
        if dlg.run() != Gtk.ResponseType.OK:
            dlg.destroy()
            return
        path = Path(dlg.get_filename())
        dlg.destroy()
        self.open_in_lab(path)

    def on_lab_show(self, *_):
        if self.lab_win is not None:
            self.lab_win.present()

    def open_in_lab(self, path):
        """Open `path` in the Lab window, creating it on first use."""
        from . import lab

        if self.lab_win is None:
            self.lab_win = lab.LabWindow(parent=self)
            self.lab_win.connect("destroy", self._on_lab_destroy)
            self.lab_show_item.set_sensitive(True)
        self.lab_win.present()
        return self.lab_win.open_file(Path(path))

    def _on_lab_destroy(self, *_):
        self.lab_win = None
        self.lab_show_item.set_sensitive(False)

    def on_process(self, *_):
        """Apply the Cleanup / ROC settings to saved TIFFs, no scanner involved.

        Dust removal needs the <stem>_IR.tif beside the RGB (the same sibling the
        scanner writes); without it that step is skipped.  The result goes to
        <stem>_proc.tif beside the source, with a <stem>_proc.json sidecar.
        """
        gem_level = float(self.gem_combo.get_active_id() or 0.0)
        roc_level = int(self.roc_combo.get_active_id() or 0)
        dust = bool(self.dust_check.get_active()) and not self.hwice_check.get_active()
        if not (dust or gem_level or roc_level):
            self.log("Process TIFF: nothing to do - tick Dust removal or pick a GEM / ROC level")
            self.set_status("nothing to do")
            return
        dlg = Gtk.FileChooserDialog(title="Process saved TIFFs", transient_for=self,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Process", Gtk.ResponseType.OK)
        dlg.set_select_multiple(True)
        flt = Gtk.FileFilter()
        flt.set_name("TIFF images")
        for pat in ("*.tif", "*.tiff", "*.TIF", "*.TIFF"):
            flt.add_pattern(pat)
        dlg.add_filter(flt)
        try:
            start = Path(self._scan_root())
        except Exception:  # noqa: BLE001
            start = None
        if not start or not start.exists():
            start = Path.home() / "Pictures"
        dlg.set_current_folder(str(start if start.exists() else Path.home()))
        if dlg.run() != Gtk.ResponseType.OK:
            dlg.destroy()
            return
        files = [Path(f) for f in dlg.get_filenames()]
        dlg.destroy()
        self._process_tiffs(files, dust, gem_level, roc_level)

    def _process_tiffs(self, files, dust, gem_level, roc_level):
        from . import offline

        ice_frac = float(self.dust_combo.get_active_id() or 0.40)
        self.log(f"processing {len(files)} TIFF(s): dust {'on' if dust else 'off'}, "
                 f"GEM {gem_level:g}, ROC {roc_level}")

        def job(_=None):
            lines, rc = [], 0
            for f in files:
                try:
                    info = offline.process_file(f, dust=dust, ice_frac=ice_frac,
                                                gem_level=gem_level, roc_level=roc_level,
                                                overwrite=True)
                except Exception as exc:  # noqa: BLE001 - one bad file must not stop the rest
                    lines.append(f"{f.name}: {exc}")
                    rc = 1
                    continue
                done = []
                if info["dust"]:
                    done.append(f"dust {info['dust']['masked_fraction'] * 100:.3f}%")
                if info["gem"]:
                    done.append(f"GEM {info['gem']['level']:g}")
                if info["roc"]:
                    done.append(f"ROC {info['roc']['level']}")
                lines.append(f"{f.name}: {', '.join(done) if done else 'no change'} "
                             f"-> {Path(info['out']).name}")
            return rc, "\n".join(lines)

        def done(rc, text):
            self.log(text)
            self.set_status("TIFF processed" if rc == 0 else "TIFF processing failed")

        self._async(job, None, done=done)

    # ------------------------------------------------------- strip geometry
    def _mm_per_col(self):
        """Millimetres of film per thumbnail column, from the plan's strip span."""
        try:
            lo, hi = self.plan["strip"]
            width = (self.plan.get("thumb_size") or [0])[0] or self.preview.pixbuf.get_width()
            return (hi - lo) / float(width) * 25.4 / 4000.0
        except Exception:  # noqa: BLE001
            return None

    def _refresh_boxes(self, img="keep"):
        """Draw the frame boxes where the capture will actually land: the
        discovery columns shifted by the frame's current offset."""
        if img == "keep":
            img = None
        mpc = self._mm_per_col()
        self.preview.mm_per_col = mpc
        boxes = []
        for e in self.plan["frames"]:
            if "thumb_cols" in e:
                c0, c1 = e["thumb_cols"]
                shift = (float(e.get("offset_mm", 0.0)) / mpc) if mpc else 0.0
                boxes.append({"cols": [c0 + shift, c1 + shift],
                              "rows": e["thumb_rows"],
                              "blank": e.get("blank", False),
                              "clip": exposure.clip_level(e.get("clip_fraction"))})
        self.preview.set_preview(img, boxes)

    def _zoom_by(self, direction):
        z = round(self.preview.zoom / ZOOM_STEP) * ZOOM_STEP + direction * ZOOM_STEP
        z = round(max(ZOOM_MIN, min(ZOOM_MAX, z)), 2)
        self.preview.set_zoom(z)
        self.zoom_label.set_text(_zoom_text(z))

    def _on_box_moved(self, box_index, delta_mm):
        """A frame box was dragged: apply the change to that frame's offset."""
        if self.preview.locked or self.busy:
            self.log("offset change refused: a scan or preview is running")
            return
        if not self.plan or box_index >= len(self.plan["frames"]):
            return
        e = self.plan["frames"][box_index]
        old = float(e.get("offset_mm", 0.0))
        new = round(max(-10.0, min(10.0, old + delta_mm)), 2)
        e["offset_mm"] = new
        e["offset_source"] = "drag"
        spin = self.offset_spins.get(e["index"])
        if spin is not None:
            spin.handler_block_by_func(self._offset_changed)
            spin.set_value(new)
            spin.handler_unblock_by_func(self._offset_changed)
        else:
            # the frame had no offset yet (blank panel): show the spin now
            self.populate_frames()
        try:
            if self.plan_path:
                self.plan_path.write_text(json.dumps(self.plan, indent=2))
        except OSError:
            pass
        self.log(f"frame {e['index']}: offset {old:+.2f} -> {new:+.2f} mm (dragged)")
        self._refresh_boxes()

    def on_measure(self, *_):
        # Measure does not need a preview first: with no plan yet the CLI does
        # the discovery itself and writes the plan and thumbnail into this dir.
        out = self._plan_dir()
        plan_path = out / "plan.json"
        sel = self.measure_dpi.get_active_text() or "250"
        dpi = int(sel.split()[0])
        had_plan = plan_path.exists()
        self.log(f"measure start at {dpi} dpi (no IR, 1 sample)"
                 + ("" if had_plan else " - no plan yet, discovering the strip first"))

        def done(rc, text):
            self.log(text)
            if rc != 0:
                self.set_status("measure failed")
                return
            if plan_path.exists():
                try:
                    self._show_plan_dir(out)
                except Exception as exc:  # noqa: BLE001
                    self.log(f"plan reload: {exc}")
            note = kept_offsets_note(text)
            self.set_status(f"measured - {note}" if note else "measured")

        self._async(api.measure, plan_path, dpi, None, done=done, live=True)

    def _scan_root(self):
        """Where rolls live: the Scan folder setting (default ~/Pictures)."""
        try:
            from . import appconfig
            return appconfig.scan_root()
        except Exception:  # noqa: BLE001
            return DEFAULT_ROOT

    def _on_scan_root_changed(self, btn):
        """The user picked a new Scan folder: persist it and use it from now on."""
        if getattr(self, "_restoring_session", False):
            return          # a restored session does not re-save its own folder
        folder = btn.get_current_folder() or btn.get_filename()
        if not folder:
            return
        try:
            from . import appconfig
            appconfig.set_scan_root(folder)
        except Exception as exc:  # noqa: BLE001
            self.log(f"scan folder: {exc}")
            return
        btn.set_tooltip_text(f"Rolls are saved in {folder}")
        self.log(f"scan folder {folder}")
        self._refresh_roll_names()

    def _refresh_roll_names(self):
        """Fill the Roll completion from the roll history database (newest first).

        The names come from ~/.config/perf4000/rolls.db, not from the folders on
        disk, so a roll saved anywhere is still one pick away.
        """
        try:
            from . import rollhist
            names = rollhist.recent()
        except Exception:  # noqa: BLE001  (a broken DB must not break the GUI)
            names = []
        store = getattr(self, "_roll_store", None)
        if store is None:
            return
        store.clear()
        for n in names:
            store.append([n])

    def _advanced(self):
        """The second options row: exposure, clip guard, passes, HDR and the rest."""
        wb = self.wb_combo.get_active_id()
        wb_lock = True if wb == "lock" else (False if wb == "unlock" else None)
        try:
            hdr = float(self.hdr_combo.get_active_id() or 0.0)
        except ValueError:
            hdr = 0.0
        return dict(
            exposure=round(float(self.exposure_spin.get_value()), 2),
            clip_guard=bool(self.clip_guard_check.get_active()),
            passes=1,
            hdr=hdr,
            superfine=False,
            overwrite=bool(self.overwrite_check.get_active()),
            ir=bool(self.ir_check.get_active()),
            dust=bool(self.dust_check.get_active()),
            ice_frac=float(self.dust_combo.get_active_id() or 0.40),
            clean=bool(self.hwice_check.get_active()),
            gem=float(self.gem_combo.get_active_id() or 0.0),
            roc=int(self.roc_combo.get_active_id() or 0),
            wb_lock=wb_lock,
            film_stock=(self.stock_entry.get_text().strip() or None),
        )

    TARGET_NAMES = {"negpy": "NegPy", "nlp": "NLP", "dng": "DNG"}

    def _clip_guard_rows(self, frames_text, will_measure=False):
        """One line per frame the clip guard will expose lower, with its reading.

        Frames with a hand-set per-frame exposure are named instead: that value
        wins, so the guard does not touch them.
        """
        frames = (self.plan or {}).get("frames") or []
        if will_measure:
            return ["Clip guard: <b>measured first</b> - a frame that clips is "
                    "exposed lower on its own"]
        try:
            sel = cli.parse_frame_selection(frames_text or "all",
                                            valid=[f["index"] for f in frames]) if frames else None
        except ValueError:
            sel = None
        chosen = [f for f in frames if sel is None or f["index"] in sel]
        rows = []
        for f in chosen:
            manual = f.get("exposure_override")
            cf = f.get("clip_fraction")
            if manual is not None:
                m = exposure.clip_max(cf) if cf is not None else None
                tail = f"clip {m * 100:.1f}%" if (m is not None and m > 0.005) else "no reading"
                rows.append(f"Frame {f['index']}: <b>{tail}</b> - set by hand to "
                            f"x{float(manual):g} (guard skipped)")
                continue
            if cf is None:
                continue
            fac = exposure.factor_for(cf)
            if fac < 1.0:
                m = exposure.clip_max(cf)
                rows.append(f"Frame {f['index']}: <b>clip {m * 100:.1f}%</b> "
                            f"\u2192 exposure x{fac:g}")
        if not rows:
            if any(f.get("clip_fraction") is not None for f in chosen):
                return ["Clip guard: <b>nothing to adjust</b> - no frame clips above 1%"]
            return ["Clip guard: <b>off for this strip</b> - Measure has not "
                    "been run, so no frame has a reading"]
        return rows

    def _fixed_exposure_note(self):
        fixed = [f["index"] for f in (self.plan or {}).get("frames") or []
                 if f.get("exposure_override") is not None]
        if not fixed:
            return ""
        return " (frame" + ("s " if len(fixed) > 1 else " ") + \
            ", ".join(str(i) for i in fixed) + " set by hand)"

    def _summary_markup(self, roll, strip, target, dpi, samples, adv, frames, out_dpi, compress,
                        will_measure=False):
        """One Pango-markup line per setting, for the confirm dialogs.

        The values are the user's own text, so each one goes through
        markup_escape_text before it is wrapped in bold. Settings that are off
        or at their default are left out, so the list only names what will
        actually be done.
        """
        e = GLib.markup_escape_text

        def row(label, value):
            return f"{label}: <b>{e(str(value))}</b>"

        lines = [
            row("Roll", roll or "-"),
            row("Strip", strip if strip else "auto"),
            row("Target", self.TARGET_NAMES.get(target, target)),
            row("DPI", dpi),
            row("Samples", samples),
            row("IR", "on" if adv["ir"] else "off"),
            row("Exposure", f"x{adv['exposure']:g}" + self._fixed_exposure_note()),
        ]
        if adv["clip_guard"]:
            lines.append(row("Clip guard", "on"))
            lines.extend(self._clip_guard_rows(frames, will_measure))
        if adv["passes"] > 1:
            lines.append(row("Passes", adv["passes"]))
        if adv["hdr"] > 0:
            lines.append(row("HDR", f"\u00b1{adv['hdr']:g} EV"))
        if adv.get("gem"):
            lines.append(row("GEM", f"{adv['gem']:g}"))
        if adv.get("roc"):
            lines.append(row("ROC", f"{adv['roc']}"))
        lines.append(row("Frames", frames or "all"))
        lines.append(row("Output", f"{out_dpi} dpi, {compress} compression"))
        return "\n".join(lines)

    def _frames_field_ok(self, text, against_plan=True):
        """Check the Frames field before the scanner is driven.

        Returns True when the choice parses (and, with against_plan, names
        frames the plan holds).  On a bad choice the reason goes to the log,
        the field is marked, and the caller stops before any dialog."""
        valid = None
        if against_plan and self.plan and self.plan.get("frames"):
            valid = [e["index"] for e in self.plan["frames"]]
        try:
            cli.parse_frame_selection(text, valid=valid)
        except ValueError as exc:
            msg = str(exc).replace("--frames: ", "")
            self.log(f"Frames: {msg}")
            self.set_status("check the Frames field")
            self._mark_frames_field(bad=True)
            return False
        self._mark_frames_field(bad=False)
        return True

    def _mark_frames_field(self, bad):
        ctx = self.frames_entry.get_style_context()
        if bad:
            ctx.add_class("nk-bad")
        else:
            ctx.remove_class("nk-bad")

    def on_scan(self, *_):
        if not self.plan_path:
            self.log("run Preview first")
            return
        roll = self.roll_entry.get_text().strip() or None
        strip = int(self.strip_spin.get_value()) or None
        target = self.target_combo.get_active_text() or "negpy"
        dpi = int(self.dpi_combo.get_active_text() or "4000")
        samples = int(self.samples_spin.get_value())
        out_dpi = int(self.out_dpi_combo.get_active_text() or "4000")
        compress = self.compress_combo.get_active_text() or outputs.DEFAULT_COMPRESS
        err = outputs.validate_compress(target, compress)
        if err:
            self.log(err)
            return
        adv = self._advanced()
        frames_text = self.frames_entry.get_text().strip() or "all"
        if not self._frames_field_ok(frames_text):
            return
        # a strip moves film; confirm before the scanner is driven
        dlg = Gtk.MessageDialog(transient_for=self, modal=True,
                                message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.NONE,
                                text="Scan the strip now?")
        dlg.format_secondary_markup(self._summary_markup(
            roll, strip, target, dpi, samples, adv, frames_text, out_dpi, compress))
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Scan", Gtk.ResponseType.OK)
        resp = dlg.run()
        dlg.destroy()
        if resp != Gtk.ResponseType.OK:
            self.log("scan cancelled")
            return
        self.log(f"scan start: roll={roll} strip={strip} target={target} "
                 f"dpi={dpi} samples={samples} out_dpi={out_dpi} compress={compress} "
                 f"exposure={adv['exposure']} clip_guard={adv['clip_guard']} "
                 f"passes={adv['passes']} hdr={adv['hdr']} superfine={adv['superfine']} "
                 f"gem={adv.get('gem', 0):g} roc={adv.get('roc', 0)} ir={adv['ir']}")
        self._save_last_session()

        def done(rc, text):
            self.log(text)
            self.set_status("scan done" if rc == 0 else "scan failed")
            if rc == 0:
                self._scan_finished(text, roll, strip, offer_eject=True)

        frames = self.frames_entry.get_text().strip() or None
        self._async(api.scan, self.plan_path, None, roll, strip, str(self._scan_root()),
                    target, dpi, samples, frames, False, True, None, done=done,
                    out_dpi=out_dpi, compress=compress, live=True, **adv)

    def on_auto(self, *_):
        """Preview, measure, scan and eject in one go, no steps in between."""
        out = self._plan_dir()
        plan_path = out / "plan.json"
        roll = self.roll_entry.get_text().strip() or None
        strip = int(self.strip_spin.get_value()) or None
        target = self.target_combo.get_active_text() or "negpy"
        dpi = int(self.dpi_combo.get_active_text() or "4000")
        samples = int(self.samples_spin.get_value())
        out_dpi = int(self.out_dpi_combo.get_active_text() or "4000")
        compress = self.compress_combo.get_active_text() or outputs.DEFAULT_COMPRESS
        err = outputs.validate_compress(target, compress)
        if err:
            self.log(err)
            return
        sel = self.measure_dpi.get_active_text() or "250"
        mdpi = int(sel.split()[0])

        dlg = Gtk.MessageDialog(transient_for=self, modal=True,
                                message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.NONE,
                                text="Run the whole strip unattended?")
        adv = self._advanced()
        frames_text = self.frames_entry.get_text().strip() or "all"
        if not self._frames_field_ok(frames_text, against_plan=False):
            return
        e = GLib.markup_escape_text
        dlg.format_secondary_markup(
            f"Steps: <b>preview, measure at {mdpi} dpi, scan and eject</b>\n"
            + self._summary_markup(roll, strip, target, dpi, samples, adv,
                                   frames_text, out_dpi, compress, will_measure=True)
            + f"\nPlan: <b>{e(str(plan_path))}</b>")
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Run", Gtk.ResponseType.OK)
        resp = dlg.run()
        dlg.destroy()
        if resp != Gtk.ResponseType.OK:
            self.log("auto cancelled")
            return
        self.log(f"auto start: plan={plan_path} roll={roll} strip={strip} "
                 f"target={target} dpi={dpi} samples={samples} out_dpi={out_dpi} "
                 f"compress={compress} measure_dpi={mdpi} ir={adv['ir']}")
        self._save_last_session()

        def done(rc, text):
            self.log(text)
            self._show_plan_dir(out)
            self.set_status("auto done" if rc == 0 else "auto failed")
            if rc == 0:
                # the auto run has already ejected the film
                self._scan_finished(text, roll, strip, offer_eject=False)

        frames = self.frames_entry.get_text().strip() or None
        self._async(api.auto, plan_path, roll, strip, str(self._scan_root()),
                    "negative", "135", target, dpi, samples, out_dpi, compress,
                    mdpi, None, None, True, done=done, frames=frames,
                    live=True, **self._advanced())

    # ------------------------------------------------------ scan complete
    @staticmethod
    def _summaries_from_files(files):
        """{frame index: grey summary} from the sidecar beside each saved file."""
        out = {}
        for i, f in enumerate(files or [], 1):
            side = Path(f).with_suffix(".json")
            try:
                data = json.loads(side.read_text())
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(data, dict):
                continue
            idx = data.get("frame_index_in_strip") or i
            text = frame_summary(data)
            if text:
                try:
                    out[int(idx)] = text
                except (TypeError, ValueError):
                    out[i] = text
        return out

    @staticmethod
    def _summaries_from_dir(directory):
        """{frame index: grey summary} from any frame sidecars in a folder."""
        out = {}
        try:
            sides = sorted(Path(directory).glob("*.json"))
        except OSError:
            return out
        for side in sides:
            if side.name == "plan.json":
                continue
            try:
                data = json.loads(side.read_text())
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(data, dict) or "stem" not in data:
                continue
            idx = data.get("frame_index_in_strip")
            if idx is None:
                continue
            text = frame_summary(data)
            if text:
                try:
                    out.setdefault(int(idx), text)
                except (TypeError, ValueError):
                    pass
        return out

    def _notify_strip_done(self, n):
        """Tell the desktop a strip finished - only when the window is not in front."""
        argv = notify_argv(n)
        if not argv:
            return
        try:
            if not shutil.which(argv[0]):
                return
            if self.is_active():
                return          # the user is looking at the window already
            subprocess.run(argv, check=False, timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:  # noqa: BLE001
            pass

    def _scan_finished(self, text, roll, strip, offer_eject=True):
        """A scan has just finished: say so, show the output, offer eject."""
        rgb = saved_frame_files(text)
        n = saved_frame_count(text, rgb)
        strip_no = strip
        if strip_no is None and roll:
            try:
                root = self._scan_root()
                man = json.loads((root / roll / f"{roll}.json").read_text())
                keys = [int(k) for k in (man.get("strips") or {})]
                strip_no = max(keys) if keys else None
            except Exception:  # noqa: BLE001
                pass
        where = f"{roll or '-'} strip {strip_no if strip_no is not None else 'auto'}"
        self.log(f"SCAN COMPLETE  ·  {where}  ·  {n} frames")
        # a custom Frames choice (e.g. "1-3") belongs to the strip just scanned:
        # the next strip starts from all frames again
        cur = self.frames_entry.get_text().strip()
        if cur and cur.lower() != "all":
            self.frames_entry.set_text("")
            self.log(f"Frames: back to all (was {cur})")
        # per-frame summaries from the sidecars beside the saved frames
        try:
            self._frame_summaries.update(self._summaries_from_files(rgb))
            if self.plan:
                self.populate_frames()
        except Exception as exc:  # noqa: BLE001
            self.log(f"frame summaries: {exc}")
        # a desktop notification when the window is not in front
        self._notify_strip_done(n)
        if rgb:
            try:
                # the strip pane shows the final output: the last frame written
                self.preview.set_preview(_load_frame_view(rgb[-1]), [],
                                         caption=f"FINAL OUTPUT  {Path(rgb[-1]).name}")
                self._keep_view = True
            except Exception as exc:  # noqa: BLE001
                self.log(f"final output: {exc}")
        self._show_done_popup(where, n, offer_eject)

    def _show_done_popup(self, where, n, offer_eject=True):
        self._close_done_popup()
        from . import progress as prog
        prog.read()          # drop the terminal record our own run left behind
        dlg = Gtk.MessageDialog(transient_for=self, modal=False,
                                message_type=Gtk.MessageType.INFO,
                                buttons=Gtk.ButtonsType.NONE,
                                text="complete :)")
        dlg.format_secondary_text(f"{where}  ·  {n} frames")
        dlg.add_button("ok", Gtk.ResponseType.OK)
        if offer_eject:
            dlg.add_button("eject", Gtk.ResponseType.ACCEPT)
        dlg.set_default_response(Gtk.ResponseType.OK)
        dlg.connect("response", self._on_done_response)
        dlg.connect("delete-event", self._on_done_delete)
        self._done_dialog = dlg
        self._done_sig = self._cli_signature()
        dlg.show_all()

    def _on_done_response(self, dlg, resp):
        self._close_done_popup()
        if resp == Gtk.ResponseType.ACCEPT:
            self.on_eject()

    def _on_done_delete(self, *_):
        self._close_done_popup()
        return False

    def _close_done_popup(self):
        dlg = getattr(self, "_done_dialog", None)
        self._done_dialog = None
        if dlg is not None:
            try:
                dlg.destroy()
            except Exception:  # noqa: BLE001
                pass

    def _cli_signature(self):
        """Cheap fingerprint of what a CLI run changes on disk, so the
        completion popup can close itself (as 'ok') when one happens."""
        parts = []
        root = self._scan_root()
        paths = [Path("/tmp/perf4000-progress.json"),
                 root / "scan_report.json"]
        if self.plan_path:
            paths += [Path(self.plan_path), Path(self.plan_path).parent]
        roll = (self.roll_entry.get_text() or "").strip()
        if roll:
            paths += [root / roll, root / roll / f"{roll}.json"]
        for p in paths:
            try:
                st = p.stat()
                parts.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append((str(p), None))
        return tuple(parts)


class NKFilmApp(Gtk.Application):
    def __init__(self, plan_path=None):
        super().__init__(application_id=APP_ID)
        self.plan_path = plan_path

    def do_activate(self):
        win = NKFilmWindow(application=self)
        win.show_all()
        win.maximize()
        if self.plan_path:
            try:
                win.load_plan(Path(self.plan_path))
            except Exception as exc:  # noqa: BLE001
                win.log(f"plan: {exc}")
        try:
            win._restore_last_session_prompt()
        except Exception as exc:  # noqa: BLE001
            win.log(f"last session: {exc}")


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    plan_path = None
    rest = [argv[0]]
    for a in argv[1:]:
        if a in ("-h", "--help"):
            print("usage: perf4000-gui [plan.json]")
            return 0
        if plan_path is None and not a.startswith("-"):
            plan_path = a
        else:
            rest.append(a)
    app = NKFilmApp(plan_path)
    _APP_CSS = _style_app()   # noqa: F841  (provider must outlive main)
    try:
        Gtk.Window.set_default_icon_name("perf4000")
    except Exception:  # noqa: BLE001
        pass
    return app.run(rest)


if __name__ == "__main__":
    raise SystemExit(main())
