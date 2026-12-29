"""Live progress of a running scanner operation.

Written by the CLI (scan / measure / preview) through a callback into the
nkscan bindings, and read by the GTK app on a timer so the user sees the scan
as it happens.

One JSON object in a fixed path; absent means idle.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

DEFAULT_PATH = Path(os.environ.get("NKFILM_PROGRESS", "/tmp/nkfilm-progress.json"))


def write(path=None, **fields):
    """Replace the progress object atomically."""
    p = Path(path) if path else DEFAULT_PATH
    fields.setdefault("pid", os.getpid())
    fields["t"] = round(time.time(), 3)
    tmp = p.with_suffix(p.suffix + ".tmp")
    try:
        tmp.write_text(json.dumps(fields))
        os.replace(tmp, p)
    except OSError:
        pass


def _is_nkfilm(pid: int) -> bool:
    """True when this pid looks like an nkfilm client (CLI, GUI or api runner)."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    cmd = raw.replace(b"\0", b" ").decode("utf-8", "replace")
    return "nkfilm" in cmd and "test" not in cmd.lower()


def read(path=None):
    """Current progress object, or None when nothing is running.

    A record written by a process that has since exited (a crash, a kill) is
    stale by definition: the pid in the record is gone, so it reads as idle
    rather than pinning the GUI on the last phase forever.
    """
    p = Path(path) if path else DEFAULT_PATH
    try:
        obj = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    pid = obj.get("pid")
    if not pid or not os.path.exists(f"/proc/{int(pid)}"):
        clear(p)
        return None
    # A record written by some other program (a test run, a bench script) is
    # not ours to show: only an nkfilm process may drive the window.
    if int(pid) != os.getpid() and not _is_nkfilm(int(pid)):
        return None
    # A finished operation is idle by definition. The record cannot be cleared
    # by its writer alone: the GUI runs its own preview in a worker thread of
    # the GUI process, so the pid stays alive and the record would pin the
    # window in "busy" (drag locked, bar full) forever.
    if obj.get("phase") in ("done", "error"):
        clear(p)
        return None
    # A record left on its last frame (older measure runs wrote frame_done but no
    # final done) is finished too: every frame is accounted for, so idle.
    if (obj.get("phase") == "frame_done"
            and obj.get("frames_done") is not None
            and obj.get("frames_done") == obj.get("frames_total")):
        clear(p)
        return None
    return obj


def clear(path=None):
    p = Path(path) if path else DEFAULT_PATH
    try:
        p.unlink()
    except OSError:
        pass


def percent(done, total):
    if not total:
        return 0
    return max(0, min(100, int(100 * done / total)))


def describe(p):
    """One line for a status label or a CLI print."""
    if not p:
        return "idle"
    op = p.get("op", "?")
    phase = p.get("phase", "")
    if phase == "done":
        return f"{op} done"
    if phase == "error":
        return f"{op} failed: {p.get('error', '')}"
    frame = p.get("frame")
    of = p.get("frames_total")
    bit = f"frame {frame}" + (f" of {of}" if of else "") if frame is not None else ""
    pc = p.get("percent")
    fpc = p.get("frame_percent")
    if pc is not None or fpc is not None:
        parts = []
        if fpc is not None:
            parts.append(f"frame {fpc}%")
        if pc is not None:
            parts.append(f"roll {pc}%")
        return f"{op} {bit} {phase} " + " · ".join(parts)
    return f"{op} {bit} {phase}".strip()
