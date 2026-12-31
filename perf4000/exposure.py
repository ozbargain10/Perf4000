"""Per-frame exposure control: a scalar multiplier, and an automatic clip guard.

The scanner meters each frame to its own exposure target, and on a bright
frame that target puts the densest highlights at the sensor's ceiling - once a
pixel is at 0.99 of full scale there is no density left and no edit recovers
it.  On this film that happened to 10-46 % of a channel on the bright frames.

Two ways to expose lower, both finished here:

  --exposure F       one scalar for every frame (F = 1.0 is the meter's own)
  --clip-guard       per frame: the low-dpi measure pass records how much of
                     each frame sat at the ceiling; before scanning a frame
                     whose reading was above the threshold its metered
                     exposure is scaled down by the step for that reading.

Exposures are the dict nkscan uses: per-channel terms in 10 ns units.
"""
from __future__ import annotations

# pixels at or above this share of full scale are clipped (the same 0.99
# linear negpy reports as "scan clip")
CLIP_LEVEL = 0.99

# The clip reading is taken from the picture only.  The outer bands of a
# frame rect are the clear film rebate / leader, which sits at the sensor
# ceiling on nearly every frame and is not image: frame 1 of strip 7 read
# 2.1 % clipped with 100 % of it in the left 260 columns (the rebate), and
# the guard cost that frame 20 % of its exposure for nothing.  5 % of the
# columns each side is 1.8 mm of a 36 mm frame, 3 % of the rows is ~0.9 mm.
CLIP_INSET_COLS = 0.05
CLIP_INSET_ROWS = 0.03

# (clip fraction at or above, exposure factor).  First match wins.
# Derived from the scans: a frame clipping 20 %+ needs a full stop off; 1-5 %
# is recovered by a third of a stop.
CLIP_GUARD_STEPS = ((0.20, 0.5), (0.05, 0.65), (0.01, 0.8))
CLIP_GUARD_MIN = 0.4          # never go below this factor automatically


def picture_slice(shape, inset=True):
    """(row_slice, col_slice) of the picture inside a frame array.

    Drops the rebate border: CLIP_INSET_COLS of the width each side and
    CLIP_INSET_ROWS of the height top and bottom.  A frame too small for the
    inset is used whole.
    """
    h, w = shape[0], shape[1]
    if not inset:
        return slice(0, h), slice(0, w)
    c0 = int(w * CLIP_INSET_COLS)
    r0 = int(h * CLIP_INSET_ROWS)
    if w - 2 * c0 <= 0 or h - 2 * r0 <= 0:
        return slice(0, h), slice(0, w)
    return slice(r0, h - r0), slice(c0, w - c0)


def clip_fraction(arr, inset=True):
    """Per-channel share of picture pixels at the ceiling, plus the largest.

    The rebate border is dropped first (picture_slice); pass inset=False to
    measure the whole array.
    """
    import numpy as np

    a = np.asarray(arr)
    if a.ndim == 2:
        a = a[..., None]
    rs, cs = picture_slice(a.shape, inset)
    a = a[rs, cs]
    level = CLIP_LEVEL * 65535.0
    out = {}
    for i, name in enumerate(("red", "green", "blue")[: a.shape[2]]):
        out[name] = round(float((a[..., i] >= level).mean()), 5)
    out["max"] = max(out.values()) if out else 0.0
    return out


# warning thresholds for the preview frame boxes: orange from 1 %, red from 5 %
CLIP_WARN_LOW = 0.01
CLIP_WARN_HIGH = 0.05


def clip_level(clip):
    """'high', 'low' or None for the preview box colour from a clip reading."""
    m = clip_max(clip)
    if m >= CLIP_WARN_HIGH:
        return "high"
    if m >= CLIP_WARN_LOW:
        return "low"
    return None


def clip_max(clip) -> float:
    """Largest channel share from a clip dict (or a bare number)."""
    if clip is None:
        return 0.0
    if isinstance(clip, (int, float)):
        return float(clip)
    return float(clip.get("max", max([v for k, v in clip.items() if k != "max"] or [0.0])))


def factor_for(clip) -> float:
    """Exposure factor for a frame whose reading clipped `clip` of a channel."""
    m = clip_max(clip)
    for at_least, factor in CLIP_GUARD_STEPS:
        if m >= at_least:
            return factor
    return 1.0


def scale_exposures(exposures: dict, factor: float) -> dict:
    """Every channel's exposure term multiplied by `factor` (1.0: unchanged)."""
    f = max(CLIP_GUARD_MIN, float(factor))
    out = {}
    for k, v in (exposures or {}).items():
        try:
            out[k] = max(1, int(round(float(v) * f)))
        except (TypeError, ValueError):
            continue
    return out
