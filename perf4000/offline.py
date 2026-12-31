"""Post-processing of already-scanned TIFFs, with no scanner involved.

Dust removal (from the infrared plane), Digital GEM and Digital ROC are pure
array operations.  The scan pipeline runs them on the way to the TIFF, in that
order (``cli._process_and_finish``); this module runs the same three steps on a
frame that already exists - one written by perf4000, or by any other scanner
program - so it can be cleaned, GEM'd and ROC'd without the scanner running.

The order is fixed by the pipeline: dust -> GEM -> ROC.  A step runs only when
its level is above zero; dust needs the ``_IR`` plane beside the RGB file (or
one passed in).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import gem, ice, outputs, roc

PROC_SUFFIX = "_proc"


def ir_sibling(path: Path) -> Path | None:
    """The ``<stem>_IR.tif`` beside a frame, if it is there."""
    path = Path(path)
    cand = path.with_name(path.stem + "_IR.tif")
    return cand if cand.exists() else None


def sidecar_for(path: Path) -> dict | None:
    """The ``<stem>.json`` sidecar beside a frame, if there is one."""
    path = Path(path)
    side = path.with_suffix(".json")
    if not side.exists():
        return None
    try:
        return json.loads(side.read_text())
    except Exception:  # noqa: BLE001 - a broken sidecar must not stop a job
        return None


def is_negative(path: Path) -> bool:
    """Is this frame a negative?  From the sidecar's ``film`` when it says so.

    Slide/positive film is scanned and saved with that tag; everything else
    (including a frame with no sidecar, the normal case for our own scans)
    is a negative.
    """
    side = sidecar_for(path) or {}
    film = str(side.get("film") or "").lower()
    if film in ("slide", "positive", "pos"):
        return False
    return True


def photo_dpi(path: Path) -> float | None:
    """The TIFF's resolution tag, if it has a usable one."""
    import tifffile

    try:
        with tifffile.TiffFile(str(path)) as tf:
            tags = tf.pages[0].tags
            x = tags.get("XResolution")
            if x is None:
                return None
            val = x.value
            num, den = val if isinstance(val, tuple) else (val, 1)
            dpi = float(num) / float(den or 1)
            return dpi if dpi >= 100 else None
    except Exception:  # noqa: BLE001
        return None


def _as_uint16(arr: np.ndarray) -> np.ndarray:
    if arr.dtype == np.uint8:
        return arr.astype(np.uint16) * 257
    if arr.dtype != np.uint16:
        arr = arr.astype(np.float32)
        top = float(arr.max()) or 1.0
        scale = 65535.0 / (255.0 if top <= 255.0 else top)
        arr = np.clip(arr * scale, 0, 65535).astype(np.uint16)
    return arr


def process_array(
    rgb: np.ndarray,
    *,
    ir: np.ndarray | None = None,
    dust: bool = False,
    ice_frac: float | None = None,
    leakage: float | None = None,
    gem_level: float = 0.0,
    roc_level: int = 0,
    negative: bool = True,
    dpi: float = 4000.0,
    log=None,
):
    """Run dust -> GEM -> ROC on an RGB frame.  Returns (frame, info)."""
    arr = _as_uint16(np.asarray(rgb))
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError(f"expected an RGB frame, got shape {arr.shape}")
    arr = arr[:, :, :3].copy()
    info = {"dust": None, "gem": None, "roc": None}

    if dust:
        if ir is None:
            if log:
                log("no IR plane: dust removal skipped")
        else:
            cleaned, _mask, ice_info = ice.clean(arr, _as_uint16(np.asarray(ir)),
                                                 leakage=leakage,
                                                 frac=ice_frac or ice.DUST_FRAC)
            arr = cleaned
            info["dust"] = {k: ice_info[k] for k in
                            ("masked_pixels", "masked_fraction", "clear_level",
                             "leakage", "calibrated", "frac")
                            if k in ice_info}

    if gem_level and float(gem_level) > 0:
        arr, gem_info = gem.reduce_rgb(arr, float(gem_level))
        arr = _as_uint16(arr)
        info["gem"] = {k: gem_info[k] for k in
                       ("level", "k", "strength", "coherence_mode", "floor")
                       if k in gem_info}

    if roc_level and int(roc_level) > 0:
        level = roc.validate(int(roc_level))
        arr = roc.apply(arr, level, negative=negative, dpi=dpi)
        arr = _as_uint16(arr)
        info["roc"] = {"level": level}

    return arr, info


def process_file(
    path: Path,
    *,
    out: Path | None = None,
    out_dir: Path | None = None,
    ir: Path | None = None,
    dust: bool = True,
    ice_frac: float | None = None,
    leakage: float | None = None,
    gem_level: float = 0.0,
    roc_level: int = 0,
    negative: bool | None = None,
    overwrite: bool = False,
    log=None,
):
    """Process one saved TIFF (dust from the _IR sibling, GEM, ROC).

    Writes ``<stem>_proc.tif`` beside the source (or into ``out_dir``, or the
    exact ``out`` path) and a ``<stem>_proc.json`` sidecar recording what was
    done.  Returns a dict with the result path and the step info.
    """
    import tifffile

    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")
    rgb = tifffile.imread(str(path))
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        raise ValueError(f"{path.name}: expected an RGB TIFF, got {rgb.shape}")

    dpi = photo_dpi(path) or 4000.0
    ir_path = Path(ir) if ir else ir_sibling(path)
    ir_arr = None
    if dust and ir_path is not None and Path(ir_path).exists():
        ir_arr = tifffile.imread(str(ir_path))
        if ir_arr.shape[:2] != rgb.shape[:2]:
            raise ValueError(f"{ir_path.name}: IR shape {ir_arr.shape[:2]} does not "
                             f"match the RGB {rgb.shape[:2]}")
    if negative is None:
        negative = is_negative(path)

    if out is not None:
        out_path = Path(out)
    elif out_dir is not None:
        out_path = Path(out_dir) / (path.stem + PROC_SUFFIX + ".tif")
    else:
        out_path = path.with_name(path.stem + PROC_SUFFIX + ".tif")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and not overwrite:
        raise FileExistsError(f"{out_path.name} already exists (pass --overwrite)")

    arr, info = process_array(
        rgb, ir=ir_arr, dust=dust, ice_frac=ice_frac, leakage=leakage,
        gem_level=gem_level, roc_level=roc_level, negative=negative, dpi=dpi,
        log=log)

    outputs.save_tiff16(out_path, arr, dpi=dpi)
    meta = {
        "source": path.name, "written": outputs.now_iso(), "dpi": dpi,
        "negative": negative, "ir": (Path(ir_path).name if ir_arr is not None else None),
        "dust": info["dust"], "gem": info["gem"], "roc": info["roc"],
        "sha256": outputs.sha256_file(out_path),
    }
    outputs.write_sidecar(out_path.parent, out_path.stem, meta)
    info["out"] = str(out_path)
    info["negative"] = negative
    info["dpi"] = dpi
    info["sha256"] = meta["sha256"]
    return info
