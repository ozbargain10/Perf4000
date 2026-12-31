"""Roll manifest: one roll, many strips, continuous frame numbers.

A roll arrives as several 6-frame strips.  The scanner only ever knows a
strip, so the roll is our record: which strip is which, what frame number
each picture has in the roll, and where its files are.

    <root>/roll01/roll01.json
    <root>/roll01/roll01_s1_f01.tif          RGB
    <root>/roll01/roll01_s1_f01_IR.tif       infrared plane
    <root>/roll01/roll01_s1_f01.json         sidecar for that frame
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

VERSION = 1


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def name_error(roll):
    """Why `roll` cannot be used as a folder and file-name prefix, or None.

    The roll is a directory name under the scan root and a prefix on every
    file, so a path separator or a bare dot would put the files somewhere
    other than the roll the operator asked for.
    """
    if roll is None:
        return None
    s = str(roll)
    if s in (".", ".."):
        return f"roll name {s!r} is refused: it is not a folder name"
    if any(c in s for c in ("/", "\\", "\0")):
        return f"roll name {s!r} is refused: a roll is one folder, so it cannot contain a path separator"
    return None


def roll_dir(root, roll) -> Path:
    """Directory holding one roll's files and manifest."""
    return Path(root) / roll


def manifest_path(root, roll) -> Path:
    return roll_dir(root, roll) / f"{roll}.json"


def new_manifest(roll: str, film: str = "negative", fmt: str = "135") -> dict:
    return {
        "version": VERSION,
        "roll": roll,
        "film": film,
        "format": fmt,
        "created": now_iso(),
        "updated": now_iso(),
        "last_frame": 0,
        "next_strip": 1,
        "strips": {},
        "frames": [],
    }


def load_manifest(root, roll) -> dict:
    path = manifest_path(root, roll)
    if not path.exists():
        raise FileNotFoundError(f"no manifest at {path}")
    return json.loads(path.read_text())


def save_manifest(root, manifest: dict) -> Path:
    """Write the roll manifest through a temp file and rename it into place."""
    from .outputs import write_text_atomic

    manifest["updated"] = now_iso()
    path = manifest_path(root, manifest["roll"])
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_text_atomic(path, json.dumps(manifest, indent=2) + "\n")


def frame_stem(roll: str, strip: int, frame_num: int) -> str:
    """Filename stem for one frame: roll01_s1_f01."""
    return f"{roll}_s{int(strip)}_f{int(frame_num):02d}"


def recent_rolls(root, limit: int = 25):
    """Roll names that already have a manifest under `root`, newest first.

    Used by the GUI's Roll field so a roll already on disk (another strip of
    the same roll) is one pick away instead of retyped from memory.
    """
    found = []
    try:
        for p in Path(root).glob("*/*.json"):
            if p.stem == p.parent.name:
                found.append((p.stat().st_mtime, p.stem))
    except OSError:
        return []
    found.sort(reverse=True)
    out = []
    for _m, name in found:
        if name not in out:
            out.append(name)
    return out[:limit]


def allocate_strip(manifest: dict, count: int, strip=None):
    """Reserve `count` frame numbers for a new strip; returns (strip, [numbers])."""
    strip = int(strip) if strip is not None else int(manifest.get("next_strip", 1))
    first = int(manifest["last_frame"]) + 1
    numbers = list(range(first, first + int(count)))
    manifest["strips"][str(strip)] = {
        "first_frame": numbers[0],
        "last_frame": numbers[-1],
        "count": len(numbers),
    }
    manifest["last_frame"] = numbers[-1]
    manifest["next_strip"] = max(
        int(manifest.get("next_strip", 1)), strip
    ) + 1
    return strip, numbers


def record_frame(manifest: dict, entry: dict):
    """Insert or replace one frame entry, keyed on frame number."""
    frames = [f for f in manifest["frames"] if int(f["frame"]) != int(entry["frame"])]
    frames.append(entry)
    frames.sort(key=lambda f: int(f["frame"]))
    manifest["frames"] = frames


def find_frame(manifest: dict, num: int):
    return next((f for f in manifest["frames"] if int(f["frame"]) == int(num)), None)


SERVICE_EVERY = 50


def note_service(manifest: dict, frames: int = 0) -> int | None:
    """Count frames scanned on this unit; return the total on a service-due frame.

    The manifest carries the count (shared across strips of the roll).  Every
    SERVICE_EVERY frames the caller prints one reminder: the SA-21 slot sensors
    and the optics want a clean, and the transport a look-over.
    """
    svc = manifest.setdefault("service", {"frames_scanned": 0})
    before = int(svc.get("frames_scanned", 0))
    after = before + int(frames)
    svc["frames_scanned"] = after
    if after // SERVICE_EVERY > before // SERVICE_EVERY:
        svc["last_reminder_at"] = after
        return after
    return None


def is_done(entry: dict | None, root, roll) -> bool:
    """A frame is done when its manifest entry names a file that exists and is non-empty."""
    if not entry or not entry.get("file"):
        return False
    p = roll_dir(root, roll) / entry["file"]
    return p.exists() and p.stat().st_size > 0


_OLD_NAME = re.compile(r"^(?P<base>.+?)_(?P<idx>\d+)(?P<ir>_IR)?\.tif$")


def adopt_strip(manifest, root, basename: str, strip, count, move: bool = True):
    """Rename an existing `<basename>_<i>.tif` set into roll naming.

    Returns the list of (old, new) paths that were renamed.  Frames are
    allocated contiguously from the manifest's last frame.  The caller is
    responsible for having checked the source files.
    """
    directory = roll_dir(root, manifest["roll"])
    directory.mkdir(parents=True, exist_ok=True)
    strip_num, numbers = allocate_strip(manifest, count, strip)
    renames = []
    for i, num in enumerate(numbers, 1):
        stem = frame_stem(manifest["roll"], strip_num, num)
        src_rgb = Path(root) / f"{basename}_{i}.tif"
        if not src_rgb.exists():
            # nothing to adopt for this index: do not record a ghost frame
            continue
        for suffix in ("", "_IR"):
            src = Path(root) / f"{basename}_{i}{suffix}.tif"
            if not src.exists():
                continue
            dst = directory / f"{stem}{suffix}.tif"
            if move:
                src.rename(dst)
            renames.append((str(src), str(dst)))
        record_frame(
            manifest,
            {
                "frame": num,
                "strip": strip_num,
                "index_in_strip": i,
                "file": f"{stem}.tif",
                "ir_file": f"{stem}_IR.tif",
            },
        )
    # roll last_frame back to the highest frame actually adopted
    if manifest["frames"]:
        manifest["last_frame"] = max(int(f["frame"]) for f in manifest["frames"])
    return renames
