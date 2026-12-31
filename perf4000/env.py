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
    PERF4000_TRACK                           "dev" or "installed": which track this run belongs to

The config folder moved from ~/.config/nkfilm to ~/.config/perf4000 (and the
state folder from ~/.local/state/nkfilm to ~/.local/state/perf4000).  On the
first run after the rename the old folder is moved / copied across.

TWO TRACKS ON ONE HOST
A working tree can be edited and run while the installed package (the .deb in
/usr/lib/perf4000) is in the middle of a scan in the GUI.  The two must not
share a file.  A run is on the dev track when it is imported from a source
checkout (a pyproject.toml beside the package, not /usr/lib/perf4000) or when
PERF4000_TRACK=dev is set.  The dev track keeps its own progress record, live
canvas, stop flags, log, config folder, roll history and default scan root,
all tagged with a short hash of the checkout path.  The scanner lock file is
deliberately NOT split: there is one unit, so a real (non-fake) run from the
working tree still waits for, or is refused by, the installed track's scan.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

INSTALLED_ROOT = Path("/usr/lib/perf4000")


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


def _source_root() -> Path:
    """The checkout this package was imported from (the folder above perf4000/)."""
    return Path(__file__).resolve().parent.parent


def dev_track() -> bool:
    """True when this run belongs to a working tree rather than the installed package.

    PERF4000_TRACK decides when set ("dev" or "installed"); otherwise a run is
    dev when the package sits in a source checkout: a pyproject.toml beside it
    and the folder is not the installed /usr/lib/perf4000.
    """
    forced = os.environ.get("PERF4000_TRACK", "").strip().lower()
    if forced:
        return forced in ("dev", "src", "source", "worktree")
    root = _source_root()
    if root == INSTALLED_ROOT or INSTALLED_ROOT in root.parents:
        return False
    return (root / ".git").exists() or (root / "scripts" / "make_deb.sh").exists()


def dev_tag() -> str:
    """Short stable tag of the checkout path, so two trees do not share dev files."""
    return hashlib.sha1(str(_source_root()).encode()).hexdigest()[:8]


def dev_state_dir() -> Path:
    """Where a working-tree run keeps its own state (never the installed one)."""
    base = _xdg("XDG_STATE_HOME", Path.home() / ".local" / "state")
    return base / f"perf4000-dev-{dev_tag()}"


def runtime_path(name: str, default: str) -> Path:
    """Path of a runtime file shared across processes: progress record, live
    canvas, stop flag, cancel flag.

    An explicit env var (`name`: PROGRESS, LIVE, STOP, CANCEL) wins.  Otherwise
    the installed track uses `default`, and a working-tree run uses a named
    sibling inside the same folder, tagged with the checkout hash, so the two
    tracks can never read or overwrite each other's files.
    """
    override = get(name)
    if override:
        return Path(override)
    p = Path(default)
    if not dev_track():
        return p
    return p.with_name(p.name.replace("perf4000", f"perf4000-dev-{dev_tag()}"))


def default_scan_root() -> Path:
    """Where rolls go when the user has not chosen a folder.

    ~/Pictures for the installed track; a working-tree run gets its own
    folder under the dev state dir, so a test scan cannot drop files into the
    user's real Pictures while a real scan is running.
    """
    if dev_track():
        d = dev_state_dir() / "rolls"
        d.mkdir(parents=True, exist_ok=True)
        return d
    return Path.home() / "Pictures"


def config_dir() -> Path:
    """~/.config/perf4000 (honours XDG_CONFIG_HOME), migrated from nkfilm."""
    base = _xdg("XDG_CONFIG_HOME", Path.home() / ".config")
    if dev_track():
        d = base / f"perf4000-dev-{dev_tag()}"
        return d
    new, old = base / "perf4000", base / "nkfilm"
    _migrate(old, new)
    return new


def state_dir() -> Path:
    """~/.local/state/perf4000 (honours XDG_STATE_HOME), copied from nkfilm."""
    base = _xdg("XDG_STATE_HOME", Path.home() / ".local" / "state")
    if dev_track():
        return dev_state_dir()
    new, old = base / "perf4000", base / "nkfilm"
    _migrate(old, new, copy=True)
    return new
