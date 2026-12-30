"""A small rotating log file for the GUI and the failed commands.

The log pane in the window lives in memory only, so an error the user sees
once (a MediaError, a traceback) is gone when the window closes.  Every line
the window logs, and every failed command's output, is appended here too, so
it can be read afterwards without a screenshot.

Location: $XDG_STATE_HOME/perf4000/perf4000.log, else
~/.local/state/perf4000/perf4000.log (PERF4000_LOG / NKFILM_LOG override for
tests).  On the first run after the rename an old ~/.local/state/nkfilm folder
is copied across.

Plain line-based append, no logging framework: the file is opened per write so
a truncated or rotated file never leaves a stale handle behind, and every
error is swallowed - a log that cannot be written must never break a scan.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

MAX_BYTES = 512 * 1024        # rotate at 512 KB, keeping one .1 backup
KEEP_DAYS = 7                 # prune anything older than this


def default_path() -> Path:
    from . import env as _env
    override = _env.get("LOG")
    if override:
        return Path(override)
    folder = _env.state_dir()
    new = folder / "perf4000.log"
    if not new.exists():
        old = folder / "nkfilm.log"
        if old.exists():
            try:
                import shutil
                shutil.copy2(old, new)
            except OSError:
                pass
    return new


LOG_PATH = default_path()


def _path(path=None) -> Path:
    return Path(path) if path else LOG_PATH


def _rotate(p: Path):
    """Move the full log aside to <name>.1 (replacing an older backup)."""
    backup = p.with_name(p.name + ".1")
    try:
        os.replace(p, backup)
    except OSError:
        pass


def write(line: str, path=None, stamp: str | None = None) -> None:
    """Append one line, prefixed with a local timestamp and the pid."""
    p = _path(path)
    text = "" if line is None else str(line)
    if not text.strip():
        return
    when = stamp or time.strftime("%Y-%m-%d %H:%M:%S")
    prefix = f"{when} [{os.getpid()}] "
    for part in text.rstrip("\n").split("\n"):
        entry = f"{prefix}{part}\n"
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            if size and size + len(entry.encode("utf-8", "replace")) > MAX_BYTES:
                _rotate(p)
            with open(p, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(entry)
        except OSError:
            return


def prune(days: int = KEEP_DAYS, path=None) -> None:
    """Delete log files older than `days` in the log's directory."""
    p = _path(path)
    cutoff = time.time() - days * 86400
    try:
        folder = p.parent
        if not folder.is_dir():
            return
        for item in folder.iterdir():
            if not item.name.startswith(p.name):
                continue
            try:
                if item.stat().st_mtime < cutoff:
                    item.unlink()
            except OSError:
                continue
    except OSError:
        return


def read(path=None, max_chars: int = 20000) -> str:
    """The tail of the log, for the tests and for a support copy."""
    p = _path(path)
    try:
        data = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return data[-max_chars:]
