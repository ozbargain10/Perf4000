"""Environment variables and per-user folders for Perf4000 (formerly nkfilm).

Environment variables are read with the PERF4000_* name first and the old
NKFILM_* name as a fallback, so existing scripts and shells keep working:

    PERF4000_FAKE / NKFILM_FAKE              use the simulated scanner
    PERF4000_PROGRESS / NKFILM_PROGRESS      live progress record path
    PERF4000_LOG / NKFILM_LOG                log file path
    PERF4000_ROLLS_DB / NKFILM_ROLLS_DB      roll history database path
    PERF4000_STOP / NKFILM_STOP              stop-after-frame flag file
    PERF4000_CANCEL / NKFILM_CANCEL          stop-now flag file
    PERF4000_LOCK_FILE / NKFILM_LOCK_FILE    scanner lock file

The config folder moved from ~/.config/nkfilm to ~/.config/perf4000 (and the
state folder from ~/.local/state/nkfilm to ~/.local/state/perf4000).  On the
first run after the rename the old folder is moved / copied across.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def get(name: str, default=None):
    """Env var by short name: PERF4000_<name> first, NKFILM_<name> as fallback."""
    for prefix in ("PERF4000_", "NKFILM_"):
        v = os.environ.get(prefix + name)
        if v is not None and v != "":
            return v
    return default


def _xdg(var: str, default: Path) -> Path:
    return Path(os.environ.get(var) or str(default))


def _migrate(old: Path, new: Path, copy: bool = False) -> None:
    """Move (or copy) the old folder across on the first run after the rename."""
    if new.exists() or not old.is_dir():
        return
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            shutil.copytree(old, new)
        else:
            shutil.move(str(old), str(new))
    except OSError:
        pass


def config_dir() -> Path:
    """~/.config/perf4000 (honours XDG_CONFIG_HOME), migrated from nkfilm."""
    base = _xdg("XDG_CONFIG_HOME", Path.home() / ".config")
    new, old = base / "perf4000", base / "nkfilm"
    _migrate(old, new)
    return new


def state_dir() -> Path:
    """~/.local/state/perf4000 (honours XDG_STATE_HOME), copied from nkfilm."""
    base = _xdg("XDG_STATE_HOME", Path.home() / ".local" / "state")
    new, old = base / "perf4000", base / "nkfilm"
    _migrate(old, new, copy=True)
    return new
