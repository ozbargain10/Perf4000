"""Debug mode: a click-by-click trace of the window, and a way to drive it.

The Debug tick box in the top bar (on by default) turns this on.  While it is
on the window appends one JSON object per line to

    $XDG_STATE_HOME/perf4000/debug.jsonl      (PERF4000_DEBUG_LOG overrides)

Records, one per line, keys ``t`` (unix time), ``at`` (local time to the
millisecond), ``pid`` and ``kind`` plus the fields of that kind:

    click    every pointer press in the window: widget class, the attribute
             name the window keeps it in, its label/tooltip text, the pointer
             position and the button
    action   a handler ran and what it was given (preview, measure, scan, an
             offset drag, a settings change ...)
    log      every line the window writes to its Log pane
    state    a snapshot of the window: status line, busy, run settings, the
             loaded plan's frames and offsets
    cmd      a backend command that was received and whether it worked

Records older than 48 hours are dropped: at the start of a session and at most
once every ten minutes while the file is being appended to.

Driving the window from a backend: a command is a JSON object in a file in
$XDG_STATE_HOME/perf4000/debug_cmd/ (``perf4000 debug send '{"cmd": ...}'``
writes one, ``perf4000 debug tail`` reads the log back).  The window polls
that folder four times a second while debug is on:

    {"cmd": "status"}                              write a state snapshot
    {"cmd": "click", "name": "btn_preview"}         activate a button
    {"cmd": "click", "widget": "Preview strip"}     ... found by its label
    {"cmd": "set", "name": "dpi_combo", "value": "2000"}
    {"cmd": "set_offset", "frame": 1, "value": 0.5}
    {"cmd": "preview" | "measure" | "scan" | "auto"}

Every command is answered with a ``cmd`` record saying ok or the error.
Nothing here ever raises into the window: a debug log that cannot be written
must not break a scan.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

MAX_AGE = 48 * 3600            # records older than this are dropped
PRUNE_EVERY = 600.0            # seconds between prunes in one process
KEEP_BYTES = 64 * 1024 * 1024  # never let the file grow past this without a prune

_last_prune = 0.0


def _env_get(name: str):
    """The runtime override, honouring the dev track (see env.runtime_path)."""
    from . import env as _env
    return _env.get(name)


def log_path() -> Path:
    override = _env_get("DEBUG_LOG")
    if override:
        return Path(override)
    from . import env as _env
    return _env.state_dir() / "debug.jsonl"


def cmd_dir() -> Path:
    override = _env_get("DEBUG_CMD_DIR")
    if override:
        return Path(override)
    from . import env as _env
    return _env.state_dir() / "debug_cmd"


def _stamp(t: float) -> str:
    lt = time.localtime(t)
    return "%s.%03d" % (time.strftime("%Y-%m-%d %H:%M:%S", lt), int((t % 1) * 1000))


def _record(kind: str, **fields) -> dict:
    now = time.time()
    rec = {"t": round(now, 3), "at": _stamp(now), "pid": os.getpid(), "kind": kind}
    for k, v in fields.items():
        if isinstance(v, float):
            rec[k] = round(v, 4)
        else:
            rec[k] = v
    return rec


def write(kind: str, path=None, **fields) -> None:
    """Append one record.  Errors are swallowed; debug must never break a scan."""
    p = Path(path) if path else log_path()
    rec = _record(kind, **fields)
    line = json.dumps(rec, ensure_ascii=False, default=str) + "\n"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(line)
        if time.time() - _last_prune > PRUNE_EVERY:
            prune(path=p)
    except OSError:
        pass


def prune(path=None, now: float | None = None, max_age: float = MAX_AGE) -> int:
    """Drop records older than `max_age` seconds.  Returns how many went."""
    global _last_prune
    p = Path(path) if path else log_path()
    now = time.time() if now is None else now
    _last_prune = now
    try:
        if not p.exists():
            return 0
        keep, dropped = [], 0
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
                t = float(rec.get("t", 0))
            except (ValueError, TypeError, AttributeError):
                dropped += 1          # a torn or foreign line goes too
                continue
            if now - t > max_age:
                dropped += 1
                continue
            keep.append(raw)
        if dropped:
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text("\n".join(keep) + ("\n" if keep else ""),
                           encoding="utf-8")
            os.replace(tmp, p)
        return dropped
    except OSError:
        return 0


def read(path=None, since: float | None = None, limit: int | None = None) -> list:
    """Records, oldest first.  `since` is a unix time; `limit` keeps the last N."""
    p = Path(path) if path else log_path()
    out = []
    try:
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if since is not None and float(rec.get("t", 0)) < since:
                continue
            out.append(rec)
    except OSError:
        return []
    if limit:
        out = out[-int(limit):]
    return out


def tail(n: int = 40, since: float | None = None, path=None) -> list:
    return read(path=path, since=since, limit=n)


def send(command: dict, path=None) -> Path:
    """Drop one command for the running window to pick up."""
    d = Path(path) if path else cmd_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = "%020.6f-%d.json" % (time.time(), os.getpid())
    p = d / name
    tmp = d / (name + ".tmp")
    tmp.write_text(json.dumps(command, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return p


def take_commands(path=None) -> list:
    """All commands waiting, oldest first; each file is removed as it is read."""
    d = Path(path) if path else cmd_dir()
    if not d.is_dir():
        return []
    out = []
    try:
        files = sorted(f for f in d.iterdir() if f.suffix == ".json")
    except OSError:
        return []
    for f in files:
        try:
            raw = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            f.unlink()
        except OSError:
            pass
        try:
            rec = json.loads(raw)
        except ValueError:
            rec = {"cmd": None, "_error": "not JSON"}
        if isinstance(rec, dict):
            out.append(rec)
    return out
