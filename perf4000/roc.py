"""APPROXIMATE Digital ROC for perf4000 - placeholder until the real chain is ported.

The real ROC stage is portable: DRAGNKL1.dll builds its statistics image itself
(DRAGCore opcode 6: inlut, 4x/8x downsample, 6-pixel edge fix, 5x5 median ->
unmix FUN_10016e20) and FUN_10016230 turns that reference into the level LUT
(roc-re/ROC.md, CONFIRMED 2027-01-01).  What is still missing for a port is a
Python transcription of the level-stage family (FUN_10016230 and its helpers)
and of FUN_100192f0; the measurement chain in dllmeasure.py (records, stat,
noise table, inlut) is already there and bit-exact.

So this module is an APPROXIMATION in the style of nkcolor's portable ROC
(wtouchstone/nkcolor, src/nkcolor/nikon/roc.py, MIT): whole-image per-channel
histogram percentiles (0.2 %, 50 %, 99.8 %) mapped towards the medians of the
three channels, blended by the ROC level 0..10.  It reproduces the *look* of
Digital ROC (a per-channel grey-point / tone restoration towards a neutral
median) and is NOT the Nikon curve.  Labelled approximate in GEM.md.
"""

from __future__ import annotations

from dataclasses import dataclass
import operator
from typing import Optional

import numpy as np

#: Highest colour level.  Nikon Scan's ROC slider runs 0 through 10.
ROC_MAX = 10

#: 4096-bin histogram: 16-bit codes shifted right 4, twelve source bits.
_HISTOGRAM_BINS = 4096
_LOW_FRACTION = 0.002
_HIGH_FRACTION = 0.998


@dataclass(frozen=True)
class RocAnalysis:
    """Whole-image measurements used by the approximate ROC."""

    low: np.ndarray
    middle: np.ndarray
    high: np.ndarray
    target_low: float
    target_middle: float
    target_high: float

    def cache_key(self) -> tuple:
        return tuple(float(v) for v in (
            *self.low, *self.middle, *self.high,
            self.target_low, self.target_middle, self.target_high,
        ))


def validate(value: object) -> int:
    """The ROC setting as an int in 0..10, or raise."""
    try:
        level = operator.index(value)
    except TypeError:
        raise ValueError("the Digital ROC setting must be an integer") from None
    if not 0 <= level <= ROC_MAX:
        raise ValueError("the Digital ROC setting must be 0 through 10")
    return int(level)


def is_disabled(value: object) -> bool:
    return validate(value) == 0


def _validate_image(image: np.ndarray) -> np.ndarray:
    pixels = np.asarray(image)
    if pixels.ndim != 3 or pixels.shape[2] != 3 or pixels.dtype not in (np.uint16, np.uint8):
        raise TypeError("returned image must be H x W x 3 uint16 or uint8")
    return pixels


def _histogram_percentile(histogram: np.ndarray, fraction: float) -> float:
    total = int(histogram.sum(dtype=np.uint64))
    if total == 0:
        return 0.0
    target = min(total - 1, max(0, int(round((total - 1) * fraction))))
    cumulative = np.cumsum(histogram, dtype=np.uint64)
    index = int(np.searchsorted(cumulative, target + 1, side="left"))
    return float(index * 16 + 7.5)


def analyze(image: np.ndarray, tile_rows: int = 512) -> RocAnalysis:
    """Measure the per-channel low / middle / high percentiles of an image."""
    pixels = _validate_image(image)
    full_scale = 65535.0 if pixels.dtype == np.uint16 else 255.0
    scale = 65535.0 / full_scale
    histograms = np.zeros((3, _HISTOGRAM_BINS), dtype=np.uint64)
    rows = max(1, int(tile_rows))
    for row in range(0, pixels.shape[0], rows):
        block = pixels[row : row + rows].astype(np.uint16, copy=False)
        if pixels.dtype == np.uint8:
            block = (block.astype(np.uint32) * 257).astype(np.uint16)
        for channel in range(3):
            histograms[channel] += np.bincount(
                np.right_shift(block[..., channel], 4).ravel(),
                minlength=_HISTOGRAM_BINS,
            ).astype(np.uint64, copy=False)
    low = np.array([_histogram_percentile(histograms[c], _LOW_FRACTION) for c in range(3)], dtype=np.float32)
    middle = np.array([_histogram_percentile(histograms[c], 0.5) for c in range(3)], dtype=np.float32)
    high = np.array([_histogram_percentile(histograms[c], _HIGH_FRACTION) for c in range(3)], dtype=np.float32)
    return RocAnalysis(
        low=low,
        middle=middle,
        high=high,
        target_low=float(np.median(low)),
        target_middle=float(np.median(middle)),
        target_high=float(np.median(high)),
    )


def build_tables(analysis: RocAnalysis, level: int) -> np.ndarray:
    """Three monotone 65536-entry 16-bit tables for one ROC setting."""
    amount = validate(level) / float(ROC_MAX)
    codes = np.arange(65536, dtype=np.float32)
    tables = np.empty((3, 65536), dtype=np.uint16)
    for channel in range(3):
        source_points = np.array(
            [0.0, analysis.low[channel], analysis.middle[channel], analysis.high[channel], 65535.0],
            dtype=np.float32,
        )
        for index in range(1, source_points.size):
            source_points[index] = max(source_points[index], source_points[index - 1] + 1.0)
        source_points[-1] = max(source_points[-2], 65535.0)
        target_points = np.array(
            [0.0, analysis.target_low, analysis.target_middle, analysis.target_high, 65535.0],
            dtype=np.float32,
        )
        restored = np.interp(codes, source_points, target_points).astype(np.float32)
        values = codes + np.float32(amount) * (restored - codes)
        tables[channel] = np.rint(np.clip(values, 0.0, 65535.0)).astype(np.uint16)
    return tables


def apply(
    image: np.ndarray,
    level: int,
    *,
    analysis: Optional[RocAnalysis] = None,
    tile_rows: int = 512,
    in_place: bool = False,
) -> np.ndarray:
    """APPROXIMATE Digital ROC.  level 0 returns the image unchanged."""
    pixels = _validate_image(image)
    level = validate(level)
    if level == 0:
        return pixels
    measured = analysis or analyze(pixels, tile_rows=tile_rows)
    tables = build_tables(measured, level)
    if pixels.dtype == np.uint8:
        tables = (tables >> 8).astype(np.uint8)
    output = pixels if (in_place and pixels.flags.writeable) else pixels.copy()
    rows = max(1, int(tile_rows))
    for row in range(0, output.shape[0], rows):
        block = output[row : row + rows]
        for channel in range(3):
            block[..., channel] = tables[channel, block[..., channel]]
    return output


__all__ = [
    "ROC_MAX",
    "RocAnalysis",
    "analyze",
    "apply",
    "build_tables",
    "is_disabled",
    "validate",
]
