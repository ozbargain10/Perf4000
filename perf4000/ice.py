"""Our own dust removal from the infrared plane (the ICE half we kept).

A colour negative passes infrared light through its dyes; dust, hair and
scratches block it.  So dust shows up as pixels that are much darker in the
IR plane than clear film is.  Removing it is two steps:

  1. mask  - IR pixels below a fraction of the clear-film level, after
             subtracting the red-channel leakage that ICE normally corrects
  2. fill  - inpaint the masked pixels from their unmasked neighbours

Why this exists: nkscan's --clean runs Nikon's original algorithm, whose
leakage constant is a value extracted from ICEDLL for the LS-5000; on the
LS-4000 at defaults it rebuilds 61% of pixels and costs ~40% of fine detail
(see RESEARCH.md).  This module never touches the raw files: the caller
writes a separate <stem>_ICE.tif.
"""
from __future__ import annotations

import numpy as np

# R -> IR leakage for a colour negative, from the ICEDLL constants nkscan
# documents (NEGATIVE_LEAKAGE = 0.17).  Used only when a frame cannot be
# calibrated (see `calibrate`): normally the crosstalk is measured per frame.
LEAKAGE = 0.17
# Dust threshold as a fraction of the clear-film level of the corrected IR.
DUST_FRAC = 0.40
# 0.40 measured on the demo frame: 2.5x the dust of 0.25 (0.09% -> 0.22% of
# the frame, 202 -> 1532 blobs) with no grain loss; at 0.50 the mask jumps
# 12x (19140 blobs) and starts taking grain pixels.
# Grow the mask by this many pixels before filling, so the fill reaches a
# pixel that is only partly covered by the dust edge.
GROW = 1
CLEAR_PERCENTILE = 99.5
# The fraction of the frame taken as clear film when calibrating: the top
# slice of the IR plane, which is film base with no dust on it.
CALIB_PERCENTILE = 85.0


def calibrate(ir, red, percentile: float = CALIB_PERCENTILE):
    """The three values Nikon's Digital ICE derives from a low-res pass.

    irCrosstalk - how much of the visible red signal bleeds into the IR
                  channel.  Subtracted from IR so the dust gate reacts to
                  dust and scratches only, not to the picture.
    Rref        - the red reading of clear film.  The baseline that term is
                  measured against.
    irRefRaw    - the IR reading of clear film: the "no dust" IR level,
                  before the crosstalk correction.

    openICE reads them from a separate low-res scan; its validation shows a
    downsampled copy of the frame itself gives visually the same result, so
    they are measured here from the frame's own clear-film pixels: a robust
    least-squares line of IR against red over the top slice of the IR plane.
    """
    ir_a = np.asarray(ir, dtype=np.float32)
    if red is None:
        return {"crosstalk": 0.0, "rref": None, "irref": None}
    red_a = np.asarray(red, dtype=np.float32)
    if red_a.shape != ir_a.shape:
        return {"crosstalk": float(LEAKAGE), "rref": None, "irref": None}
    # subsample: this is a calibration, not a measurement of the frame
    ir_s = ir_a[::4, ::4].ravel()
    red_s = red_a[::4, ::4].ravel()
    if ir_s.size < 100:
        return {"crosstalk": float(LEAKAGE), "rref": None, "irref": None}
    thr = np.percentile(ir_s, percentile)
    sel = ir_s >= thr
    if sel.sum() < 50 or float(red_s[sel].std()) < 1.0:
        return {"crosstalk": float(LEAKAGE), "rref": None, "irref": None}
    x = red_s[sel]
    y = ir_s[sel]
    b, a = np.polyfit(x, y, 1)
    # one robustifying pass: drop the pixels well off the line and refit
    resid = y - (a + b * x)
    keep = np.abs(resid) < 2.0 * float(resid.std() or 1.0)
    if keep.sum() >= 50:
        b, a = np.polyfit(x[keep], y[keep], 1)
        x = x[keep]
        y = y[keep]
    b = float(max(-0.5, min(0.5, b)))
    return {
        "crosstalk": round(b, 4),
        "rref": round(float(np.median(x)), 1),
        "irref": round(float(a), 1),
    }


def corrected_ir(ir, red=None, leakage=LEAKAGE):
    """IR with the red-channel leakage taken out (nkscan's g = IR - c*red)."""
    ir = ir.astype(np.float32)
    if red is None or leakage == 0.0:
        return ir
    return ir - leakage * red.astype(np.float32)


def clear_level(corrected, percentile: float = CLEAR_PERCENTILE) -> float:
    """The level of clear film: a high percentile of the corrected plane."""
    return float(np.percentile(np.asarray(corrected[::8, ::8], dtype=np.float32), percentile))


def _dilate(mask: np.ndarray, grow: int) -> np.ndarray:
    """Binary dilation by `grow` pixels (8-neighbourhood), numpy only."""
    out = mask.copy()
    for _ in range(int(grow)):
        p = np.pad(out, 1, mode="constant")
        nxt = out.copy()
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                nxt |= p[dy:dy + out.shape[0], dx:dx + out.shape[1]]
        out = nxt
    return out


def picture_rows(mask, edge_frac: float = 0.05):
    """Top and bottom rows of the picture: a mostly-masked edge band is rebate.

    The window is 37.8 mm long for 36 mm of picture, so the top and bottom of
    every frame are clear film base (the sprocket rebate), which reads as one
    huge masked band.  It is not dust and must not be inpainted; trimming it
    also keeps the fill fast.
    """
    h = mask.shape[0]
    rowfrac = mask.mean(axis=1)
    top = 0
    while top < h and rowfrac[top] > edge_frac:
        top += 1
    bot = h
    while bot > top and rowfrac[bot - 1] > edge_frac:
        bot -= 1
    return top, bot


def dust_mask(ir, red=None, leakage=None, frac: float = DUST_FRAC,
              grow: int = GROW, clear_percentile: float = CLEAR_PERCENTILE,
              trim_rebate: bool = True):
    """Boolean dust mask for one frame.

    leakage=None calibrates the dye->IR crosstalk from the frame itself
    (`calibrate`); a number forces that constant.

    Returns (mask, info) where info has the clear level and the mask fraction.
    """
    calib = None
    if leakage is None:
        calib = calibrate(ir, red)
        leakage = float(calib["crosstalk"])
    g = corrected_ir(ir, red, leakage)
    clear = clear_level(g, clear_percentile)
    mask = g < (frac * clear)
    top, bot = picture_rows(mask) if trim_rebate else (0, mask.shape[0])
    if trim_rebate:
        mask[:top] = False
        mask[bot:] = False
    if grow:
        mask = _dilate(mask, grow)
    info = {
        "clear_level": round(clear, 1),
        "frac": frac,
        "leakage": round(float(leakage), 4),
        "calibrated": calib,
        "picture_rows": [int(top), int(bot)],
        "masked_pixels": int(mask.sum()),
        "masked_fraction": round(float(mask.mean()), 6),
    }
    return mask, info


def _neighbour_sum(a: np.ndarray, known: np.ndarray):
    """Sum and count of the 4-connected known neighbours of every pixel."""
    acc = np.zeros_like(a)
    cnt = np.zeros(a.shape, dtype=np.float32)
    p = np.pad(a, 1, mode="edge")
    k = np.pad(known.astype(np.float32), 1, mode="constant")
    h, w = a.shape
    for dy, dx in ((0, 1), (1, 2), (1, 0), (2, 1)):
        acc += p[dy:dy + h, dx:dx + w] * k[dy:dy + h, dx:dx + w]
        cnt += k[dy:dy + h, dx:dx + w]
    return acc, cnt


def inpaint_channel(plane: np.ndarray, mask: np.ndarray, iterations: int = 8):
    """Fill masked pixels from their known neighbours, one ring at a time."""
    out = plane.astype(np.float32).copy()
    known = ~mask
    todo = mask.copy()
    for _ in range(int(iterations)):
        acc, cnt = _neighbour_sum(out, known)
        frontier = todo & (cnt > 0)
        if not frontier.any():
            break
        out[frontier] = acc[frontier] / cnt[frontier]
        known |= frontier
        todo &= ~frontier
    return out, int(todo.sum())


def clean(rgb: np.ndarray, ir: np.ndarray, leakage=None,
          frac: float = DUST_FRAC, grow: int = GROW, iterations: int = 8):
    """Return (cleaned_rgb uint16, mask, info) for one frame."""
    red = rgb[..., 0] if rgb.ndim == 3 else None
    mask, info = dust_mask(ir, red, leakage=leakage, frac=frac, grow=grow)
    if not mask.any():
        return rgb.copy(), mask, info
    cleaned = rgb.astype(np.float32).copy()
    unfilled = 0
    for c in range(rgb.shape[2]):
        ch, left = inpaint_channel(rgb[..., c], mask, iterations)
        cleaned[..., c] = ch
        unfilled = max(unfilled, left)
    info["unfilled_pixels"] = unfilled
    info["filled_fraction"] = round(float(mask.mean() - unfilled / mask.size), 6)
    return np.clip(np.rint(cleaned), 0, 65535).astype(np.uint16), mask, info
