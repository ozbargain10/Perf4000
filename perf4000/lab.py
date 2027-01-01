"""Lab Mode: work on an already-scanned TIFF without the scanner.

A small window that loads one RGB frame (and its ``_IR`` sibling, if present)
and shows it with live GEM, ROC and dust-removal settings applied.  Every
control change re-runs the chain on a native-resolution crop in a worker
thread and redraws the picture, so the effect is visible within a second or
two; Save runs the same settings over the full frame and writes a 16-bit
TIFF.

The chain is the one the scan pipeline uses (``offline.process_array``):
dust -> GEM -> ROC, with rotation applied afterwards to both the preview and
the saved file.
"""

from __future__ import annotations

import threading
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from . import offline  # noqa: E402

# The crop shown while adjusting: a native-resolution window on the frame, so
# grain and dust are at their real scale (what the algorithms see).  About
# 0.8 MP instead of 24 MP: a re-render takes a fraction of a second.
CROP_W = 1100
CROP_H = 800

GEM_LEVELS = (("0", "off"), ("1", "1 - lightest"), ("2", "2"),
              ("3", "3"), ("4", "4 - strongest"))
ROC_LEVELS = (("0", "off"), ("1", "1 - lightest"), ("3", "3"),
              ("5", "5 - Nikon default"), ("7", "7"), ("10", "10 - strongest"))
DUST_LEVELS = (("0.25", "gentle (0.25)"), ("0.32", "light (0.32)"),
               ("0.40", "default (0.40)"), ("0.45", "stronger (0.45)"),
               ("0.50", "max - takes grain (0.50)"))


def to_display(arr, positive=True, rotate=0):
    """uint16 frame -> 8-bit RGB numpy array for the screen.

    `positive` inverts (the frame is a negative film scan); `rotate` is the
    clockwise degrees applied by numpy's rot90.
    """
    import numpy as np

    a = np.asarray(arr)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=2)
    a = a[:, :, :3].astype(np.float32)
    sample = a[::4, ::4]
    lo, hi = np.percentile(sample, [0.5, 99.8])
    if hi <= lo:
        hi = lo + 1.0
    a = np.clip((a - lo) * (255.0 / (hi - lo)), 0, 255)
    if positive:
        a = 255.0 - a
    out = a.astype(np.uint8)
    if rotate:
        out = np.rot90(out, k=-(int(rotate) // 90))
    return np.ascontiguousarray(out)


def crop_box(height, width, max_w=CROP_W, max_h=CROP_H):
    """The centred native-resolution crop: (r0, r1, c0, c1)."""
    h = min(height, max_h)
    w = min(width, max_w)
    r0 = max(0, (height - h) // 2)
    c0 = max(0, (width - w) // 2)
    return r0, r0 + h, c0, c0 + w


class LabWindow(Gtk.Window):
    """The Lab Mode window: a TIFF, its adjustments, and Save."""

    def __init__(self, parent=None):
        super().__init__(title="Perf4000 Lab Mode")
        self.set_transient_for(parent)
        self.set_default_size(1250, 820)
        self.source = None        # Path of the open TIFF
        self.rgb = None           # full uint16 frame
        self.ir = None            # full IR plane or None
        self.dpi = 4000.0
        self.negative = True
        self._gen = 0             # preview render generation
        self._busy = False
        self._last_preview = None
        self._build()

    # ------------------------------------------------------------- layout
    def _build(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_border_width(8)
        self.add(outer)

        bar = Gtk.Box(spacing=6)
        self.btn_open = Gtk.Button(label="Open TIFF...")
        self.btn_open.set_tooltip_text("Load a pre-scanned RGB TIFF (its _IR sibling is "
                                       "picked up automatically for dust removal)")
        self.btn_save = Gtk.Button(label="Save TIFF...")
        self.btn_save.set_tooltip_text("Run these settings over the whole frame and write "
                                       "a 16-bit TIFF")
        self.btn_save.set_sensitive(False)
        self.btn_save_ir = Gtk.Button(label="Save IR...")
        self.btn_save_ir.set_tooltip_text("Write the IR plane as its own 16-bit TIFF")
        self.btn_save_ir.set_sensitive(False)
        self.btn_reset = Gtk.Button(label="Reset")
        self.btn_reset.set_tooltip_text("Back to the file as it was: no GEM, ROC or dust")
        for b in (self.btn_open, self.btn_save, self.btn_save_ir, self.btn_reset):
            bar.pack_start(b, False, False, 0)
        self.file_label = Gtk.Label()
        self.file_label.set_halign(Gtk.Align.END)
        self.file_label.set_ellipsize(3)   # Pango.EllipsizeMode.END
        bar.pack_end(self.file_label, True, True, 6)
        outer.pack_start(bar, False, False, 0)

        body = Gtk.Box(spacing=8)

        # picture
        self.picture = Gtk.Image()
        self.picture.set_halign(Gtk.Align.CENTER)
        self.picture.set_valign(Gtk.Align.CENTER)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sw.add(self.picture)
        body.pack_start(sw, True, True, 0)

        # controls
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.set_size_request(300, -1)

        grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        row = 0
        grid.attach(Gtk.Label(label="GEM", halign=Gtk.Align.START), 0, row, 1, 1)
        self.gem_combo = Gtk.ComboBoxText()
        for val, label in GEM_LEVELS:
            self.gem_combo.append(val, label)
        self.gem_combo.set_active(0)
        grid.attach(self.gem_combo, 1, row, 1, 1)
        row += 1
        grid.attach(Gtk.Label(label="ROC", halign=Gtk.Align.START), 0, row, 1, 1)
        self.roc_combo = Gtk.ComboBoxText()
        for val, label in ROC_LEVELS:
            self.roc_combo.append(val, label)
        self.roc_combo.set_active(0)
        grid.attach(self.roc_combo, 1, row, 1, 1)
        row += 1
        self.dust_check = Gtk.CheckButton(label="Dust removal (IR plane)")
        self.dust_check.set_active(False)
        grid.attach(self.dust_check, 0, row, 2, 1)
        row += 1
        grid.attach(Gtk.Label(label="Dust level", halign=Gtk.Align.START), 0, row, 1, 1)
        self.dust_combo = Gtk.ComboBoxText()
        for val, label in DUST_LEVELS:
            self.dust_combo.append(val, label)
        self.dust_combo.set_active_id("0.40")
        grid.attach(self.dust_combo, 1, row, 1, 1)
        row += 1
        grid.attach(Gtk.Label(label="Rotate", halign=Gtk.Align.START), 0, row, 1, 1)
        self.rotate_combo = Gtk.ComboBoxText()
        for val, label in (("0", "0\u00b0"), ("90", "90\u00b0"), ("180", "180\u00b0"),
                           ("270", "270\u00b0")):
            self.rotate_combo.append(val, label)
        self.rotate_combo.set_active(0)
        grid.attach(self.rotate_combo, 1, row, 1, 1)
        row += 1
        self.view_ir_check = Gtk.CheckButton(label="View IR plane")
        self.view_ir_check.set_tooltip_text("Show the infrared plane instead of the "
                                            "picture - what the dust detector sees")
        grid.attach(self.view_ir_check, 0, row, 2, 1)
        row += 1
        self.positive_check = Gtk.CheckButton(label="Show as positive")
        self.positive_check.set_active(True)
        grid.attach(self.positive_check, 0, row, 2, 1)
        f_adj = Gtk.Frame(label="Adjustments")
        f_adj.add(grid)
        side.pack_start(f_adj, False, False, 0)

        self.info = Gtk.Label()
        self.info.set_halign(Gtk.Align.START)
        self.info.set_line_wrap(True)
        self.info.set_xalign(0.0)
        side.pack_start(self.info, False, False, 0)

        self.status = Gtk.Label()
        self.status.set_halign(Gtk.Align.START)
        self.status.set_line_wrap(True)
        self.status.set_xalign(0.0)
        side.pack_start(self.status, False, False, 0)

        body.pack_start(side, False, False, 0)
        outer.pack_start(body, True, True, 0)

        self.btn_open.connect("clicked", self.on_open)
        self.btn_save.connect("clicked", self.on_save)
        self.btn_save_ir.connect("clicked", self.on_save_ir)
        self.btn_reset.connect("clicked", self.on_reset)
        for w in (self.gem_combo, self.roc_combo, self.dust_combo, self.rotate_combo):
            w.connect("changed", self._on_change)
        for w in (self.dust_check, self.view_ir_check, self.positive_check):
            w.connect("toggled", self._on_change)
        self.set_status("Open a TIFF to begin")

    # ------------------------------------------------------------- open
    def on_open(self, *_):
        dlg = Gtk.FileChooserDialog(title="Open a scanned TIFF", transient_for=self,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Open", Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("TIFF images")
        for pat in ("*.tif", "*.tiff", "*.TIF", "*.TIFF"):
            flt.add_pattern(pat)
        dlg.add_filter(flt)
        if self.source is not None:
            dlg.set_current_folder(str(self.source.parent))
        if dlg.run() != Gtk.ResponseType.OK:
            dlg.destroy()
            return
        path = Path(dlg.get_filename())
        dlg.destroy()
        self.open_file(path)

    def open_file(self, path):
        """Load a TIFF (and its _IR sibling, if any) and render the preview."""
        import tifffile

        path = Path(path)
        try:
            rgb = tifffile.imread(str(path))
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"could not read {path.name}: {exc}")
            return False
        if rgb.ndim != 3 or rgb.shape[2] < 3:
            self.set_status(f"{path.name}: expected an RGB TIFF, got {rgb.shape}")
            return False
        self.source = path
        self.rgb = offline._as_uint16(rgb[:, :, :3])
        self.dpi = offline.photo_dpi(path) or 4000.0
        self.negative = offline.is_negative(path)
        ir_path = offline.ir_sibling(path)
        self.ir = None
        if ir_path is not None:
            try:
                ir = tiffile_imread(ir_path)
                if ir.shape[:2] == rgb.shape[:2]:
                    self.ir = offline._as_uint16(ir)
            except Exception:  # noqa: BLE001
                self.ir = None
        self.dust_check.set_sensitive(self.ir is not None)
        self.view_ir_check.set_sensitive(self.ir is not None)
        if self.ir is None:
            self.dust_check.set_active(False)
            self.view_ir_check.set_active(False)
        self.positive_check.set_active(self.negative)
        h, w = self.rgb.shape[:2]
        self.file_label.set_text(path.name)
        self.set_title(f"Perf4000 Lab Mode - {path.name}")
        self.info.set_text(
            f"{w} x {h} px, {self.dpi:g} dpi, {'negative' if self.negative else 'positive'}"
            + (f", IR plane {self.ir.shape[1]} x {self.ir.shape[0]}" if self.ir is not None
               else ", no IR plane"))
        self.btn_save.set_sensitive(True)
        self.btn_save_ir.set_sensitive(self.ir is not None)
        self._render()
        return True

    # ------------------------------------------------------- preview
    def _settings(self):
        return {
            "gem": float(self.gem_combo.get_active_id() or 0.0),
            "roc": int(self.roc_combo.get_active_id() or 0),
            "dust": bool(self.dust_check.get_active() and self.ir is not None),
            "ice_frac": float(self.dust_combo.get_active_id() or 0.40),
            "rotate": int(self.rotate_combo.get_active_id() or 0),
            "positive": bool(self.positive_check.get_active()),
        }

    def _on_change(self, *_):
        """Any control moved: mark dirty and re-render shortly."""
        self.set_status("rendering...")
        GLib.timeout_add(200, self._render_once)

    def _render_once(self):
        self._render()
        return False

    def _render(self):
        """Re-run the chain on the preview crop in a thread; draw when done."""
        if self.rgb is None:
            return
        self._gen += 1
        gen = self._gen
        s = self._settings()
        if self.view_ir_check.get_active() and self.ir is not None:
            h, w = self.ir.shape[:2]
            r0, r1, c0, c1 = crop_box(h, w)
            arr8 = to_display(self.ir[r0:r1, c0:c1], positive=False, rotate=s["rotate"])
            self._show(arr8, "IR plane")
            return
        rgb = self.rgb
        ir = self.ir
        h, w = rgb.shape[:2]
        r0, r1, c0, c1 = crop_box(h, w)
        crop = rgb[r0:r1, c0:c1]
        ircrop = ir[r0:r1, c0:c1] if ir is not None else None

        def work():
            try:
                out, info = offline.process_array(
                    crop, ir=ircrop, dust=s["dust"], ice_frac=s["ice_frac"],
                    gem_level=s["gem"], roc_level=s["roc"],
                    negative=self.negative, dpi=self.dpi)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._render_failed, gen, str(exc))
                return
            arr8 = to_display(out, positive=s["positive"], rotate=s["rotate"])
            GLib.idle_add(self._render_done, gen, arr8, info)

        threading.Thread(target=work, daemon=True).start()

    def _render_failed(self, gen, msg):
        if gen == self._gen:
            self.set_status(f"render failed: {msg}")
        return False

    def _render_done(self, gen, arr8, info):
        if gen != self._gen:
            return False
        self._show(arr8, self._summary(info))
        return False

    def _summary(self, info):
        parts = []
        if info.get("dust"):
            parts.append(f"dust {info['dust'].get('masked_fraction', 0) * 100:.3f}%")
        if info.get("gem"):
            parts.append(f"GEM {info['gem'].get('level'):g}")
        if info.get("roc"):
            parts.append(f"ROC {info['roc'].get('level')}")
        return ", ".join(parts) if parts else "none"

    def _show(self, arr8, caption):
        import numpy as np
        from PIL import Image

        img = Image.fromarray(np.ascontiguousarray(arr8))
        self.picture.set_from_pixbuf(_pixbuf(img))
        self.set_status(caption)

    # ------------------------------------------------------- actions
    def on_reset(self, *_):
        self.gem_combo.set_active(0)
        self.roc_combo.set_active(0)
        self.dust_check.set_active(False)
        self.rotate_combo.set_active(0)
        self.view_ir_check.set_active(False)
        self._render()

    def on_save(self, *_):
        """Run the settings over the whole frame and write a 16-bit TIFF."""
        if self.rgb is None or self._busy:
            return
        s = self._settings()
        default = self.source.with_name(self.source.stem + "_lab.tif")
        dlg = Gtk.FileChooserDialog(title="Save processed TIFF", transient_for=self,
                                    action=Gtk.FileChooserAction.SAVE)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Save", Gtk.ResponseType.OK)
        dlg.set_do_overwrite_confirmation(True)
        dlg.set_current_folder(str(self.source.parent))
        dlg.set_current_name(default.name)
        if dlg.run() != Gtk.ResponseType.OK:
            dlg.destroy()
            return
        out = Path(dlg.get_filename())
        dlg.destroy()
        self.save_to(out)

    def save_to(self, out):
        """Process the full frame with the current settings and write it to `out`."""
        if self.rgb is None or self._busy:
            return
        out = Path(out)
        s = self._settings()
        self._busy = True
        self.btn_save.set_sensitive(False)
        self.set_status("saving - applying the settings to the full frame...")

        def work():
            from . import outputs
            try:
                arr, info = offline.process_array(
                    self.rgb, ir=self.ir, dust=s["dust"], ice_frac=s["ice_frac"],
                    gem_level=s["gem"], roc_level=s["roc"],
                    negative=self.negative, dpi=self.dpi)
                if s["rotate"]:
                    import numpy as np
                    arr = np.ascontiguousarray(np.rot90(arr, k=-(s["rotate"] // 90)))
                outputs.save_tiff16(out, arr, dpi=self.dpi)
                meta = {"source": self.source.name, "written": outputs.now_iso(),
                        "dpi": self.dpi, "negative": self.negative,
                        "ir": self.ir is not None,
                        "dust": info["dust"], "gem": info["gem"], "roc": info["roc"],
                        "rotate": s["rotate"],
                        "sha256": outputs.sha256_file(out)}
                outputs.write_sidecar(out.parent, out.stem, meta)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._save_done, f"save failed: {exc}", False)
                return
            GLib.idle_add(self._save_done, f"saved {out.name} ({self._summary(info)})", True)

        threading.Thread(target=work, daemon=True).start()

    def _save_done(self, msg, ok):
        self._busy = False
        self.btn_save.set_sensitive(True)
        self.set_status(msg)
        return False

    def on_save_ir(self, *_):
        """Write the IR plane as its own 16-bit TIFF."""
        if self.ir is None or self._busy:
            return
        default = self.source.with_name(self.source.stem + "_IR_export.tif")
        dlg = Gtk.FileChooserDialog(title="Save IR plane", transient_for=self,
                                    action=Gtk.FileChooserAction.SAVE)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Save", Gtk.ResponseType.OK)
        dlg.set_do_overwrite_confirmation(True)
        dlg.set_current_folder(str(self.source.parent))
        dlg.set_current_name(default.name)
        if dlg.run() != Gtk.ResponseType.OK:
            dlg.destroy()
            return
        out = Path(dlg.get_filename())
        dlg.destroy()
        try:
            from . import outputs
            outputs.save_tiff16(out, self.ir, dpi=self.dpi)
            self.set_status(f"saved IR plane {out.name}")
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"IR save failed: {exc}")

    def set_status(self, text):
        self.status.set_text(text)


def tiffile_imread(path):
    """Small indirection so tests can stub tifffile if they want."""
    import tifffile
    return tifffile.imread(str(path))


def _pixbuf(img):
    """PIL image -> GdkPixbuf."""
    from gi.repository import GdkPixbuf, GLib

    img = img.convert("RGB")
    w, h = img.size
    data = img.tobytes()
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, w, h, w * 3)
