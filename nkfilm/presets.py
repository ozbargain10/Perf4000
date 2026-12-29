"""Saved presets for the nkfilm GTK application.

Five fixed slots (1..5), each with a name the user can type and a settings
dict holding the scan options that were set when it was saved.  The frame
offsets and the output directory are deliberately not part of a preset: they
describe one strip of film, not the way the user likes to scan.

The file is ``~/.config/nkfilm/presets.json`` (honouring ``XDG_CONFIG_HOME``).
A missing or corrupt file reads as five empty slots and never raises; saving
writes a temp file beside the real one and swaps it in with os.replace, so a
crash half-way cannot leave a broken presets file behind.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

SLOTS = 5

# The scan-plan fields a preset holds, by their exact names in
# nkfilm.api.scan / the GUI's _advanced() dict.  wb_lock is None (default),
# True (lock) or False (unlock) - the same value api.scan takes.
FIELDS = (
    "target", "dpi", "samples", "measure_dpi", "out_dpi", "compress",
    "frames", "exposure", "clip_guard", "hdr", "ir", "dust", "ice_frac", "clean",
    "gem", "roc", "wb_lock", "film_stock", "overwrite",
)


def config_path() -> Path:
    """Where the presets live: $XDG_CONFIG_HOME/nkfilm/presets.json."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "nkfilm" / "presets.json"


def default_name(slot: int) -> str:
    """The name a slot gets when the user leaves the name box empty."""
    return f"Preset {slot}"


def empty() -> dict:
    """Five untouched slots: no name, no settings."""
    return {"slots": [{"name": "", "settings": {}} for _ in range(SLOTS)]}


def _clean_settings(settings) -> dict:
    """Keep only the known fields, with values that can be written as JSON."""
    out = {}
    if not isinstance(settings, dict):
        return out
    for k in FIELDS:
        if k not in settings:
            continue
        v = settings[k]
        if isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v
    return out


def load(path=None) -> dict:
    """Read the presets.  Anything unreadable or malformed -> five empty slots."""
    p = Path(path) if path is not None else config_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty()
    if not isinstance(raw, dict) or not isinstance(raw.get("slots"), list):
        return empty()
    data = empty()
    for i, item in enumerate(raw["slots"][:SLOTS]):
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        data["slots"][i]["name"] = name if isinstance(name, str) else ""
        data["slots"][i]["settings"] = _clean_settings(item.get("settings"))
    return data


def save(data: dict, path=None) -> Path:
    """Write the presets atomically (temp file in the same folder, then replace)."""
    p = Path(path) if path is not None else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".presets-", suffix=".json", dir=str(p.parent))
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


def get_slot(data: dict, slot: int) -> dict:
    """The slot object for slot 1..5 (a copy is not needed: it is the live dict)."""
    if not 1 <= slot <= SLOTS:
        raise ValueError(f"slot must be 1..{SLOTS}, not {slot}")
    return data["slots"][slot - 1]


def put_slot(data: dict, slot: int, name: str, settings: dict) -> dict:
    """Store settings into slot 1..5 under `name` (default Preset N if blank)."""
    entry = get_slot(data, slot)
    entry["name"] = (name or "").strip() or default_name(slot)
    entry["settings"] = _clean_settings(settings)
    return entry
