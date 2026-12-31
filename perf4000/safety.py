"""Motor protection for the LS-4000 transport.

Three ways this mechanism is driven to grind, all documented in nkscan:

1. A stage target past the Y boundary comes out behind the home stop and the
   mechanism grinds there *until a power cycle* (src/scan/framing.rs,
   `reachable`).  So a rectangle must stay on the film.
2. Aborting a stage move in flight grinds until a power cycle; a move has no
   checkpoint and always finishes (src/bin/nkscan/cancel.rs).  So a signal
   must stop the loop *between* frames, never in the middle of a scan call.
3. A host that stops draining the read buffer starves the unit and stalls the
   mechanism (src/session/scan.rs, `Timing.starved`).  So nothing else should
   be running on the box that can block the process mid-pass.

A fourth, from the field: on a strip shorter than 6 frames nkscan can place a
frame beyond the end of the film (issue #63), and the unit then refuses with
`02h-3Ah-00h-04h frame beyond the number of frames in the film`, or moves to
a target it cannot reach.

This module is the guard the CLI puts in front of every move.
"""
from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

_stop = {"requested": False, "busy": False, "cancel": False}

# A file any other process can touch to ask a running scan to stop after the
# frame it is on: the same safe point a SIGTERM sets.  The GUI's "Stop after
# frame" button uses it, so a scan started from a terminal can be stopped too.
from . import env as _env
STOP_FILE = _env.runtime_path("STOP", "/tmp/perf4000-stop")

# The hard stop: the nkscan progress callback returns False, the pass fails
# with nkscan.ScanCancelled and the unread remainder is drained by the driver.
# Nothing waits for the mechanism and no ABORT is sent, so the unit is left
# fine.  A separate file from STOP_FILE so the two never get confused.
CANCEL_FILE = _env.runtime_path("CANCEL", "/tmp/perf4000-cancel")


def _handler(signum, _frame):
    # First signal: ask the loop to stop at the next safe point.  A second one
    # while a scan call is in flight is ignored on purpose - killing here is
    # what leaves the stage grinding.
    if _stop["busy"]:
        print(f"signal {signum} ignored: a scan is in flight and a stage move "
              "must finish (aborting it grinds the mechanism)", file=sys.stderr)
        return
    if not _stop["requested"]:
        _stop["requested"] = True
        print("stop requested: finishing the current step, then stopping",
              file=sys.stderr)


def install():
    """Defer SIGTERM/SIGINT to between frames."""
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):  # not the main thread, or not supported
            pass


def stop_requested() -> bool:
    return _stop["requested"] or STOP_FILE.exists()


def request_stop():
    """Ask the loop to stop at the next safe point (between frames)."""
    _stop["requested"] = True


def clear_stop():
    """Forget a stop request: called when a new operation starts."""
    _stop["requested"] = False
    try:
        STOP_FILE.unlink()
    except OSError:
        pass


def cancel_requested() -> bool:
    """True when Stop now has been asked for (in-process flag or the file)."""
    if _stop["cancel"]:
        return True
    try:
        return CANCEL_FILE.exists()
    except OSError:
        return False


def request_cancel():
    """Stop now: make the next progress callback return False.

    This is the designed nkscan mid-pass cancel (ScanCancelled), safe in the
    middle of a frame pass, metering, preview, measure or discovery.
    """
    _stop["cancel"] = True
    try:
        CANCEL_FILE.parent.mkdir(parents=True, exist_ok=True)
        CANCEL_FILE.write_text("now")
    except OSError:
        pass


def clear_cancel():
    """Forget a Stop now: called when a new operation starts."""
    _stop["cancel"] = False
    try:
        CANCEL_FILE.unlink()
    except OSError:
        pass


def reset():
    _stop["requested"] = False
    _stop["busy"] = False
    clear_stop()
    clear_cancel()


class in_flight:
    """Context manager marking a scanner call that must not be interrupted."""

    def __enter__(self):
        _stop["busy"] = True
        return self

    def __exit__(self, *exc):
        _stop["busy"] = False
        return False


def clamp_rect(rect, strip_range=None, margin_mm=0.0, mm_per_unit=None, label=""):
    """Keep a scan rectangle on the film.

    `strip_range` is (first_address, last_address) for the loaded strip as
    discovery reported it.  A rectangle that would run past the last address
    is shortened, and one that starts before the first is moved in, so the
    stage is never asked to step behind the home stop or past the film end.
    A rectangle that cannot be made safe (more than half off the film) is
    refused outright.
    """
    top, left, bottom, right = (int(x) for x in rect)
    if bottom <= top or right <= left:
        raise ValueError(f"frame {label}: degenerate rect {rect}")
    if not strip_range:
        return (top, left, bottom, right)
    lo, hi = int(strip_range[0]), int(strip_range[1])
    orig = (top, left, bottom, right)
    extent = bottom - top
    if top < lo:
        top = lo
    if bottom > hi:
        bottom = hi
    if bottom - top <= extent // 2:
        raise ValueError(
            f"frame {label}: rect {orig} lies mostly off the film "
            f"({lo}..{hi}); refusing to move the stage there")
    if (top, left, bottom, right) != orig:
        moved = bottom - top
        note = f"clamped to {lo}..{hi} ({moved} of {extent} units)"
        print(f"frame {label}: rect {orig} {note}", file=sys.stderr)
    return (top, left, bottom, right)
