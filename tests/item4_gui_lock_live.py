"""ITEM 4 live check: the GUI's 30 s status probe must not abort a scan.

Runs the real NKFilmWindow (same widget, same tick, same probe timer as
./filmgui), loads the f1 comparison plan, sets a fresh roll name and presses
"Scan strip" through its own on_scan handler (the confirmation dialog is
auto-answered OK).  Prints the log and the resulting per-frame JSON.
"""
import sys
import time
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib  # noqa: E402

sys.path.insert(0, "/home/dylan/AIWorkspace/PROJECTS/Coolscan/nkscan-film")
from nkfilm import gui  # noqa: E402

PLAN = "/tmp/item4plan/plan.json"
ROLL = sys.argv[1] if len(sys.argv) > 1 else "item4lock"
DELAY = int(sys.argv[2]) if len(sys.argv) > 2 else 20


class App(gui.NKFilmApp):
    def do_activate(self):
        w = gui.NKFilmWindow(application=self)
        w.show_all()
        w.load_plan(Path(PLAN))
        w.roll_entry.set_text(ROLL)
        w.frames_entry.set_text('2')
        orig_log = w.log

        def log2(text):
            print("[gui log %.0f] %s" % (time.time(), text), flush=True)
            orig_log(text)

        w.log = log2
        orig_probe = w._probe_media

        def probe2():
            print("[probe %.0f]" % time.time(), flush=True)
            orig_probe()

        w._probe_media = probe2
        self.win = w
        print("window up; preview in %d s; roll %s" % (DELAY, ROLL), flush=True)
        GLib.timeout_add_seconds(DELAY, self._preview)

    def _preview(self):
        Gtk.MessageDialog.run = lambda self: Gtk.ResponseType.OK
        print("on_preview at %.0f" % time.time(), flush=True)
        self.win.on_preview(None)
        GLib.timeout_add_seconds(5, self._poll)
        return False

    def _poll(self):
        if getattr(self.win, "busy", False):
            return True
        print("preview done, on_scan at %.0f" % time.time(), flush=True)
        self.win.on_scan(None)
        return False


rc = App(None).run([sys.argv[0]])
print("gui rc", rc, flush=True)
