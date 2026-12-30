"""Small application settings for the nkfilm GTK app (Perf4000).

One JSON object in ``~/.config/nkfilm/config.json``, in the same folder as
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
from pathlib import Path

DEFAULTS = {
    "scan_root": str(Path.home() / "Pictures"),
}


def config_path() -> Path:
    """Where the app settings live: $XDG_CONFIG_HOME/nkfilm/config.json."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "nkfilm" / "config.json"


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
    return data


def save(data: dict, path=None) -> Path:
    """Write the settings atomically (temp file in the same folder, replace)."""
    p = Path(path) if path is not None else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = dict(DEFAULTS)
    if isinstance(data, dict) and isinstance(data.get("scan_root"), str):
        clean["scan_root"] = data["scan_root"]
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
