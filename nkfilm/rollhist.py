"""Roll names the user has worked with, kept in a small internal database.

The Roll field used to offer only the rolls found on disk under ~/Pictures, so
a roll saved somewhere else was forgotten as soon as it scrolled out of the
folder.  This module keeps the names themselves in sqlite at
``~/.config/nkfilm/rolls.db`` (honouring ``XDG_CONFIG_HOME``;
``NKFILM_ROLLS_DB`` overrides the path outright for tests): one table

    roll(name TEXT PRIMARY KEY, last_used REAL)

``record(name)`` upserts a name with the current time, ``recent(limit)`` returns
the names newest first.  A missing, unreadable or corrupt database reads as an
empty list and never raises: the history is a convenience, not a requirement
for a scan.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path


def db_path() -> Path:
    """Where the roll history lives: $NKFILM_ROLLS_DB or the config dir."""
    override = os.environ.get("NKFILM_ROLLS_DB")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "nkfilm" / "rolls.db"


def _connect(path):
    p = Path(path) if path else db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=5)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS roll ("
            "name TEXT PRIMARY KEY, last_used REAL)")
    except Exception:
        con.close()
        raise
    return con


def record(name, path=None):
    """Remember `name` as used now.  Blank names and any failure are ignored."""
    name = (name or "").strip()
    if not name:
        return False
    try:
        con = _connect(path)
    except Exception:  # noqa: BLE001  (a broken DB must never stop a scan)
        return False
    try:
        with con:
            con.execute(
                "INSERT INTO roll (name, last_used) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET last_used=excluded.last_used",
                (name, time.time()))
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        con.close()


def recent(limit: int = 50, path=None):
    """Roll names newest first; empty on a missing or corrupt database."""
    p = Path(path) if path else db_path()
    if not p.exists():
        return []      # a read never creates an empty database
    try:
        con = _connect(path)
    except Exception:  # noqa: BLE001
        return []
    try:
        rows = con.execute(
            "SELECT name FROM roll ORDER BY last_used DESC LIMIT ?",
            (int(limit),)).fetchall()
    except Exception:  # noqa: BLE001
        return []
    finally:
        con.close()
    return [r[0] for r in rows if r and r[0]]
