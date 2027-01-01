"""Small application settings for the Perf4000 GTK app.

One JSON object in ``~/.config/perf4000/config.json``, in the same folder as
presets.json (honouring ``XDG_CONFIG_HOME``).  Today it holds one key:

    scan_root - where the GUI reads and writes rolls (default ~/Pictures)

The Scan folder picker in the window writes it; every place the window looks
for a roll uses it.  A missing or corrupt file reads as the defaults and never
raises; saving writes a temp file beside the real one and swaps it in, so a
crash half-way cannot leave a broken config file behind.  The command line
keeps its own --root default: this file is the GUI's choice, not a CLI override.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

def _default_root() -> str:
    from . import env as _env
    return str(_env.default_scan_root())


DEFAULTS = {
    "scan_root": _default_root(),
    "debug": True,          # the Debug tick box: verbose trace, on until turned off
}


def config_path() -> Path:
    """Where the app settings live: $XDG_CONFIG_HOME/perf4000/config.json."""
    from . import env as _env
    return _env.config_dir() / "config.json"


def load(path=None) -> dict:
    """Read the settings, filled out with the defaults for anything missing."""
    p = Path(path) if path is not None else config_path()
    data = dict(DEFAULTS)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if not isinstance(raw, dict):
        return data
    root = raw.get("scan_root")
    if isinstance(root, str) and root.strip():
        data["scan_root"] = root.strip()
    ls = raw.get("last_session")
    if isinstance(ls, dict) and ls:
        data["last_session"] = ls
    if isinstance(raw.get("debug"), bool):
        data["debug"] = raw["debug"]
    return data


def save(data: dict, path=None) -> Path:
    """Write the settings atomically (temp file in the same folder, replace)."""
    p = Path(path) if path is not None else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = dict(DEFAULTS)
    if isinstance(data, dict) and isinstance(data.get("scan_root"), str):
        clean["scan_root"] = data["scan_root"]
    if isinstance(data, dict) and isinstance(data.get("last_session"), dict):
        clean["last_session"] = data["last_session"]
    if isinstance(data, dict) and isinstance(data.get("debug"), bool):
        clean["debug"] = data["debug"]
    text = json.dumps(clean, indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return p


def scan_root(path=None) -> Path:
    """The configured scan root as a Path (defaults to ~/Pictures)."""
    return Path(load(path)["scan_root"]).expanduser()


def set_scan_root(folder, path=None) -> Path:
    """Persist a new scan root and return it as a Path."""
    data = load(path)
    data["scan_root"] = str(folder)
    save(data, path)
    return Path(str(folder)).expanduser()


def last_session(path=None):
    """The settings of the last session (preset-shaped dict + roll +
    scan_root + saved_at), or None when there is nothing to restore."""
    s = load(path).get("last_session")
    return dict(s) if isinstance(s, dict) and s else None


def save_last_session(session: dict, path=None):
    """Remember this session's settings for the restore prompt next launch.

    Kept beside scan_root in the same config.json: the settings keep the exact
    shape a preset stores, with the roll and the scan root alongside.  Errors
    are swallowed - a failed save must never stop a scan from starting.
    """
    try:
        data = load(path)
        out = {k: v for k, v in dict(session).items()
               if k not in ("saved_at", "roll", "scan_root")}
        out["roll"] = session.get("roll")
        out["scan_root"] = session.get("scan_root")
        out["saved_at"] = time.time()
        data["last_session"] = out
        save(data, path)
        return True
    except Exception:  # noqa: BLE001
        return False
