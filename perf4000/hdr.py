"""Exposure bracketing (HDR) and fusion for one frame.

A negative can hold more range than the CCD captures at one exposure: the
densest highlights sit at the sensor's ceiling while the shadows are down in
the noise.  Scanning the frame at three exposures - the metered one, one
darker and one brighter by `stops` EV - and fusing them keeps both.

All three are brought back to the metered exposure's scale (a pixel in the
dark pass is multiplied by 1/f), aligned (the stage can land a pixel off
between passes) and combined with a triangular weight so a clipped pixel
counts for nothing and the mid-tones come from the metered frame.
"""
from __future__ import annotations

import numpy as np

from . import exposure as exposure_mod

CLIP = int(exposure_mod.CLIP_LEVEL * 65535)
FLOOR = 64


def bracket(exposures: dict, stops: float):
    """(factor, exposures) for the darker, metered and brighter passes."""
    f_dark = 2.0 ** (-abs(stops))
    f_bright = 2.0 ** abs(stops)
    return [
        (f_dark, exposure_mod.scale_exposures(exposures, f_dark)),
        (1.0, dict(exposures)),
        (f_bright, exposure_mod.scale_exposures(exposures, f_bright)),
    ]


def _luma(img):
    a = np.asarray(img, dtype=np.float32)
    if a.ndim == 3:
        a = a[..., :3].mean(axis=2)
    return a


def shift_estimate(ref, img, max_shift: int = 2, step: int = 4):
    """Integer (dy, dx) that best aligns img onto ref, within +-max_shift."""
    a = _luma(ref)[::step, ::step]
    b = _luma(img)[::step, ::step]
    h = min(a.shape[0], b.shape[0])
    w = min(a.shape[1], b.shape[1])
    a = a[:h, :w] - a[:h, :w].mean()
    b = b[:h, :w] - b[:h, :w].mean()
    na = float(np.sqrt((a * a).sum())) or 1.0
    nb = float(np.sqrt((b * b).sum())) or 1.0
    best = (-2.0, 0, 0)
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            s = np.roll(np.roll(b, dy, axis=0), dx, axis=1)
            c = float((a * s).sum()) / (na * nb)
            if c > best[0]:
                best = (c, dy, dx)
    return best[1], best[2]


def align(img, dy: int, dx: int):
    if dy == 0 and dx == 0:
        return img
    return np.roll(np.roll(img, dy, axis=0), dx, axis=1)


def _weight(x):
    """Triangular: 0 at the floor and the ceiling, 1 at mid scale."""
    x = np.asarray(x, dtype=np.float32)
    w = 1.0 - np.abs(2.0 * x / 65535.0 - 1.0)
    w = np.clip(w, 0.0, 1.0)
    w[x >= CLIP] = 0.0
    w[x <= FLOOR] = 0.0
    return w


def fuse(images, factors, ref_index: int = 1):
    """Fuse bracketed frames (uint16, same shape) into one uint16 frame.

    factors[i] is that pass's exposure relative to the metered one; the result
    is on the metered pass's scale.  The brighter passes are aligned onto the
    metered frame first.
    """
    ref = np.asarray(images[ref_index], dtype=np.float32)
    acc = np.zeros_like(ref)
    # the weight is per channel (a clipped red pixel still has a usable green):
    # the denominator must be per channel too.  It used to accumulate w[..., 0]
    # only, so green and blue were divided by the red weight of a different
    # pixel value - a tone-dependent colour cast (fixed 2026-12-29).
    wsum = np.zeros(ref.shape, dtype=np.float32)
    for i, (img, f) in enumerate(zip(images, factors)):
        a = np.asarray(img, dtype=np.float32)
        if i != ref_index:
            dy, dx = shift_estimate(ref, a)
            a = np.roll(np.roll(a, dy, axis=0), dx, axis=1)
        w = _weight(a)
        if w.ndim == 2 and acc.ndim == 3:
            w = w[..., None]
        # back to the metered scale: a half-exposure pass is multiplied by 2
        v = a * (1.0 / float(f))
        acc += w * v
        wsum += w
    out = np.where(wsum > 0, acc / np.maximum(wsum, 1e-6), ref)
    return np.clip(np.rint(out), 0, 65535).astype(np.uint16)
