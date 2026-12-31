"""Live progress of a running scanner operation.

Written by the CLI (scan / measure / preview) through a callback into the
nkscan bindings, and read by the GTK app on a timer so the user sees the scan
as it happens.  The scan record also carries an optional "writer" object: the
post-processing / saving step of the background writer (ice, gem, roc, encode,
measure, hash) for the frame it is working on, so the window can show a second
bar for the save while the scan bar belongs to the scanner.

One JSON object in a fixed path; absent means idle.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from . import env as _env

DEFAULT_PATH = _env.runtime_path("PROGRESS", "/tmp/perf4000-progress.json")
# the pre-rename record: still READ when the new file does not exist
LEGACY_PATH = Path("/tmp/nkfilm-progress.json")

# the capture loop and the writer thread both update the one file
_LOCK = threading.RLock()


def _update(path, mutate):
    p = Path(path) if path else DEFAULT_PATH
    with _LOCK:
        try:
            obj = json.loads(p.read_text())
        except (OSError, ValueError):
            obj = {}
        if not isinstance(obj, dict):
            obj = {}
        mutate(obj)
        tmp = p.with_suffix(p.suffix + ".tmp")
        try:
            tmp.write_text(json.dumps(obj))
            os.replace(tmp, p)
        except OSError:
            pass


def write(path=None, **fields):
    """Replace the scan part of the progress object atomically.

    The writer record and the landed-frame record (if any) are preserved: they
    are written by another thread and neither may erase the scan part, nor the
    scan part erase them.
    """
    def mutate(obj):
        writer = obj.get("writer")
        last = obj.get("last")
        obj.clear()
        obj.update(fields)
        obj.setdefault("pid", os.getpid())
        obj["t"] = round(time.time(), 3)
        if writer is not None:
            obj["writer"] = writer
        if last is not None:
            obj["last"] = last

    _update(path, mutate)


def write_last(path=None, **fields):
    """Set the landed-frame record (the frame the writer has just saved).

    Its own record part, like "writer": the capture thread rewrites the scan
    part about ten times a second while the NEXT frame is being scanned, so a
    field inside the scan part is gone within milliseconds - long before the
    window's 500 ms poll could see it.  No fields clears the record.
    """
    def mutate(obj):
        if not fields:
            obj.pop("last", None)
            return
        rec = dict(fields)
        rec.setdefault("pid", os.getpid())
        rec["t"] = round(time.time(), 3)
        obj["last"] = rec

    _update(path, mutate)


def fail(path=None, error=None):
    """Mark a running scan record as failed, so it reads as finished.

    A command that dies half way through (a MediaError during discovery, any
    exception) must not leave phase='discover' behind: the GUI runs the CLI
    in-process, so the record carries the window's own live pid, and a live
    pid with an unfinished phase reads as a running scan for ever - every
    button stays greyed out.  Nothing is written when no scan record is
    running, and a finished record is left alone.
    """
    p = Path(path) if path else DEFAULT_PATH
    with _LOCK:
        try:
            obj = json.loads(p.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(obj, dict) or not obj:
            return
        if obj.get("phase") in ("done", "error"):
            return
        op = obj.get("op") or "?"
        pid = obj.get("pid")
        # only our own record: another process's live scan is not ours to end
        # (a `status` run in a terminal must not mark a running scan failed)
        if pid is not None and str(pid) != str(os.getpid()):
            return
    write(p, op=op, phase="error", error="" if error is None else str(error))


def write_writer(path=None, **fields):
    """Set the writer (post-processing / saving) record; no fields clears it."""
    def mutate(obj):
        if not fields:
            obj.pop("writer", None)
            return
        rec = dict(fields)
        rec.setdefault("pid", os.getpid())
        rec["t"] = round(time.time(), 3)
        obj["writer"] = rec

    _update(path, mutate)


def _is_client(pid: int) -> bool:
    """True when this pid looks like a Perf4000 client (CLI, GUI or api runner)."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    cmd = raw.replace(b"\0", b" ").decode("utf-8", "replace")
    return ("perf4000" in cmd or "nkfilm" in cmd) and "test" not in cmd.lower()


_is_nkfilm = _is_client          # old name, kept for any caller


def _live(rec, path) -> bool:
    """True when a record was written by a live nkfilm process."""
    if not isinstance(rec, dict):
        return False
    pid = rec.get("pid")
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if not pid or not os.path.exists(f"/proc/{pid}"):
        return False
    # A record written by some other program (a test run, a bench script) is
    # not ours to show: only an nkfilm process may drive the window.
    if pid != os.getpid() and not _is_client(pid):
        return False
    return True


def read(path=None):
    """Current progress object, or None when nothing is running.

    A record written by a process that has since exited (a crash, a kill) is
    stale by definition: the pid in the record is gone, so it reads as idle
    rather than pinning the GUI on the last phase forever.

    The scan part and the optional "writer" part are validated separately: a
    scan that has finished leaves no scan record, but a writer still saving the
    last frame is reported as {"writer": {...}} so the window can show the save
    bar (and offer Eject) while the scanner itself is idle.
    """
    p = Path(path) if path else DEFAULT_PATH
    if path is None and not p.exists() and LEGACY_PATH.exists():
        p = LEGACY_PATH        # read the pre-rename record location
    with _LOCK:
        try:
            obj = json.loads(p.read_text())
        except (OSError, ValueError):
            return None
    if not isinstance(obj, dict):
        return None
    writer = obj.pop("writer", None)
    if not _live(writer, p):
        writer = None
    last = obj.pop("last", None)
    if not _live(last, p):
        last = None
    scan = None
    if _live(obj, p):
        # A finished operation is idle by definition. The record cannot be
        # cleared by its writer alone: the GUI runs its own preview in a worker
        # thread of the GUI process, so the pid stays alive and the record would
        # pin the window in "busy" (drag locked, bar full) forever.
        finished = obj.get("phase") in ("done", "error")
        # A record left on its last frame (older measure runs wrote frame_done
        # but no final done) is finished too: every frame is accounted for.
        if (obj.get("phase") == "frame_done"
                and obj.get("frames_done") is not None
                and obj.get("frames_done") == obj.get("frames_total")):
            finished = True
        if not finished:
            scan = obj
    if scan is None and writer is None:
        clear(p)
        return None
    out = dict(scan) if scan is not None else {}
    if writer is not None:
        out["writer"] = writer
    if last is not None:
        out["last"] = last
    return out


def scan_of(p):
    """The scan part of a read() result, or None when the scanner is idle."""
    if not p or p.get("phase") is None:
        return None
    return p


def writer_of(p):
    """The writer (post-processing / saving) part of a read() result, or None."""
    return (p or {}).get("writer") or None


def last_of(p):
    """The landed-frame part of a read() result, or None."""
    return (p or {}).get("last") or None


def describe_writer(w):
    """One line for the save bar: 'saving frame 3 - encode'."""
    if not w:
        return ""
    frame = w.get("frame")
    of = w.get("frames_total")
    bit = f"saving frame {frame}" + (f" of {of}" if of else "") if frame is not None else "saving"
    step = w.get("step")
    return f"{bit} - {step}" if step else bit


# plain words for the writer's steps, shown in the header activity line
WRITER_STEP_WORDS = {
    "ice": "cleaning dust",
    "gem": "grain reduction (GEM)",
    "roc": "colour restoration (ROC)",
    "encode": "encoding",
    "measure": "measuring",
    "hash": "checksum",
}


# The name shown in the first column of the progress panel, by operation
OP_ROW_NAMES = {"scan": "Scanner", "preview": "Preview", "measure": "Measure"}


def op_word(p):
    """The status dot's short state word: what is running right now.

    The scanner and the writer run at the same time, so the words combine:
    "scanning & saving", "previewing the strip", "measuring", "idle".
    """
    if not p:
        return "idle"
    scan = scan_of(p)
    parts = []
    if scan:
        op = scan.get("op") or ""
        phase = scan.get("phase") or ""
        if phase not in ("done", "error"):
            if op == "preview":
                parts.append("previewing the strip")
            elif op == "measure":
                parts.append("measuring")
            elif phase == "saving":
                parts.append("saving")
            else:
                parts.append("scanning")
    if writer_of(p) and "saving" not in parts:
        parts.append("saving")
    return " & ".join(parts) if parts else "idle"


def scan_row(p):
    """(name, text, percent) for the scanner row of the progress panel, or None.

    `percent` is the whole operation - frames already done plus this frame's
    fraction - so the bar creeps across the roll rather than restarting at
    every frame; the text says which frame that keeps it honest.
    """
    s = scan_of(p)
    if not s:
        return None
    op = s.get("op") or "working"
    name = OP_ROW_NAMES.get(op, op.capitalize())
    frame, of = s.get("frame"), s.get("frames_total")
    phase = s.get("phase") or ""
    if op == "preview" and phase == "discover":
        text = "finding the frames"
    elif frame is not None:
        text = f"frame {frame} of {of}" if of else f"frame {frame}"
    else:
        text = ""
    pct = s.get("percent")
    return name, text, (int(pct) if pct is not None else None)


def writer_row(w):
    """(name, text, percent) for the saving row of the progress panel, or None.

    `percent` is the writer's own step-weighted estimate of the current frame
    (clean 22 %, GEM 70 %, ROC 76 %, encode 91 %, measure 96 %, hash 100 %).
    """
    if not w:
        return None
    frame, of = w.get("frame"), w.get("frames_total")
    text = (f"frame {frame}" + (f" of {of}" if of else "")
            if frame is not None else "")
    word = WRITER_STEP_WORDS.get(w.get("step"))
    if word:
        text = f"{text} - {word}" if text else word
    pct = w.get("percent")
    return "Saving", text, (int(pct) if pct is not None else None)


def describe_activity(p):
    """The header activity line: the story of the run in plain words.

    The writer part wins when it exists (the frame being saved while the next
    one scans); otherwise the scan line.  Empty when nothing runs.
    """
    if not p:
        return ""
    w = writer_of(p)
    if w:
        frame, of = w.get("frame"), w.get("frames_total")
        head = (f"saving frame {frame}" + (f" of {of}" if of else "")
                if frame is not None else "saving")
        word = WRITER_STEP_WORDS.get(w.get("step"))
        return f"{head} - {word}" if word else head
    scan = scan_of(p)
    if scan:
        frame, of = scan.get("frame"), scan.get("frames_total")
        pos = (f" {frame}" + (f" of {of}" if of else "")
               if frame is not None else "")
        op = scan.get("op")
        if op == "scan":
            if scan.get("phase") == "frame_done" and frame is not None:
                return f"saved frame{pos}"
            return f"scanning frame{pos}" if frame is not None else "scanning"
        if op == "preview":
            return "previewing the strip"
        if op == "measure":
            return "measuring the frames"
        return (scan.get("op") or "working")
    return ""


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
