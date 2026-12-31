"""Digital ROC for perf4000 - the DRAGNKL1.dll 4.0.3 chain, ported.

The full chain runs in NumPy with no Nikon Scan and no DLL (roc_models.py is the
clean-room transcription; roc-re/ROC.md, CONFIRMED 2027-01-01):

  1. per 16x16 block records (FUN_1001a600) and the 3 x 256 x 256 level-noise
     stat (FUN_100199e0)
  2. noise table (FUN_10017140) and the VST input LUT (FUN_100183a0)
  3. grain-coherence crosstalk k6 (opcodes 3-5, FUN_100192f0)
  4. opcode 6 thumbnail: inlut, 4x (below 4000 dpi) or 8x downsample, 5x5 median
  5. unmix (FUN_10016e20), level LUTs (FUN_10016230), apply (FUN_100156a0)

Input is an H x W x 3 uint16 scanner frame (8-bit input is widened by 257).
Like Nikon Scan, the chain works in the positive, gamma-2.2 domain and not on
the raw negative: ``apply`` turns the frame into that domain (invert if it is a
negative, then encode gamma 2.2), runs the chain, and converts back, so a
negative in gives a negative out.  Like the DLL, the level LUT is normalised to
the frame's own min/max, so the output fills 0..65535.

The ROC setting is Nikon Scan's 0..10 slider; it scales the crosstalk gain
(slider / 5.0) and 0 leaves the frame untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
import operator
from typing import Optional

import numpy as np

from . import roc_models as _m

#: Highest colour level.  Nikon Scan's ROC slider runs 0 through 10.
ROC_MAX = 10

#: rows of the full frame handled per pass (keeps the VST planes to ~100 MB)
_TILE_ROWS = 512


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


@dataclass(frozen=True)
class RocResult:
    """What the chain measured and applied for one frame."""

    output_u16: np.ndarray
    S: float
    R: tuple[float, float, float]
    k6: np.ndarray
    m_med: float
    min_all: float
    max_all: float


@dataclass(frozen=True)
class RocAnalysis:
    """The chain's measurement of a frame, reusable across ROC levels."""

    k6: np.ndarray
    S: float
    R: tuple[float, float, float]
    m_med: float
    inlut: np.ndarray
    level_luts: np.ndarray
    min_all: float
    max_all: float

    def cache_key(self) -> tuple:
        return (
            tuple(float(v) for v in self.k6),
            float(self.S),
            float(self.m_med),
            float(self.min_all),
            float(self.max_all),
            tuple(float(v) for v in self.inlut.ravel()[::1024]),
            tuple(float(v) for v in self.level_luts.ravel()[::1024]),
        )


def _analyse(pixels: np.ndarray, scanner: str, dpi: float, slider: float):
    profile = _m.SCANNER_PROFILES[scanner]
    mask1, _ = _m.frequency_masks(profile, dpi)
    blocks = _m.extract_blocks(pixels)
    valid, level, noise, weight = _m.opcode0_records(blocks, mask1)
    stat, ctx40, ctx44, ctx48 = _m.bin_stat_2d(valid, level, noise, weight)
    noise_tab = _m.noise_table(stat)
    inlut = _m.build_inlut_x87(noise_tab, ctx40, ctx44, ctx48)

    b_int = np.clip(blocks.astype(np.int64), 0, 65535)
    warped = np.stack([inlut[c][b_int[:, c]] for c in range(3)], axis=1).astype(np.float64)
    k6, S, R, m_med = _m.estimate_crosstalk(warped, profile, dpi)

    thumb = _m.build_thumbnail(pixels, inlut, dpi)
    thumb_unmixed = _m.unmix_vst(thumb, k6, slider=slider)
    level_luts, min_all, max_all = _m.build_level_luts(
        thumb_unmixed, profile.local_scale, profile.shadow_lift)
    return R, k6, S, m_med, inlut, level_luts, min_all, max_all


def analyze(
    image: np.ndarray,
    level: int = 5,
    *,
    scanner: str = "LS-4000",
    dpi: float = 4000.0,
) -> RocAnalysis:
    """Measure a frame the way the DLL does (stat, inlut, crosstalk, level LUT)."""
    pixels = _validate_image(image)
    level = validate(level)
    if pixels.dtype == np.uint8:
        pixels = pixels.astype(np.uint16) * 257
    R, k6, S, m_med, inlut, level_luts, min_all, max_all = _analyse(
        pixels, scanner, float(dpi), float(level))
    return RocAnalysis(k6=k6, S=S, R=R, m_med=m_med, inlut=inlut,
                       level_luts=level_luts, min_all=min_all, max_all=max_all)


def _apply_tiled(pixels: np.ndarray, analysis: RocAnalysis, level: int) -> np.ndarray:
    """FUN_100156a0 stage: inlut, unmix and level LUT over the whole frame, tiled."""
    out = np.empty_like(pixels)
    rows = pixels.shape[0]
    for y0 in range(0, rows, _TILE_ROWS):
        tile = pixels[y0 : y0 + _TILE_ROWS]
        vst = np.stack(
            [analysis.inlut[c][tile[:, :, c]] for c in range(3)], axis=0
        ).astype(np.float64)
        unmixed = _m.unmix_vst(vst, analysis.k6, slider=float(level))
        levelled = _m.apply_level_luts(
            unmixed, analysis.level_luts, analysis.min_all, analysis.max_all)
        out[y0 : y0 + _TILE_ROWS] = np.clip(
            np.rint(np.moveaxis(levelled, 0, 2)), 0, 65535).astype(np.uint16)
    return out


#: Nikon Scan's download gamma while ROC is on (its ROC chain expects the
#: frame in the positive, gamma-encoded domain, not the scanner's raw negative).
GAMMA = 2.2


def to_roc_domain(pixels: np.ndarray, negative: bool = True) -> np.ndarray:
    """Scanner frame -> the domain the DLL chain works in: positive, gamma 2.2."""
    x = pixels.astype(np.float32) / 65535.0
    if negative:
        x = 1.0 - x
    g = np.clip(x, 0.0, 1.0) ** (1.0 / GAMMA)
    return np.clip(np.rint(g * 65535.0), 0, 65535).astype(np.uint16)


def from_roc_domain(out: np.ndarray, negative: bool = True) -> np.ndarray:
    """The chain's positive output -> back to the scanner's frame domain."""
    x = np.clip(out.astype(np.float32) / 65535.0, 0.0, 1.0) ** GAMMA
    if negative:
        x = 1.0 - x
    return np.clip(np.rint(x * 65535.0), 0, 65535).astype(np.uint16)


def apply(
    image: np.ndarray,
    level: int,
    *,
    analysis: Optional[RocAnalysis] = None,
    scanner: str = "LS-4000",
    dpi: float = 4000.0,
    tile_rows: int = _TILE_ROWS,
    in_place: bool = False,
    negative: bool = True,
) -> np.ndarray:
    """Digital ROC, DRAGNKL1.dll 4.0.3 port.  level 0 returns the image unchanged.

    ``image`` is a scanner frame: a negative in the scanner's linear codes when
    ``negative`` is true (the normal case), a positive otherwise.  The frame is
    turned into the positive gamma-2.2 domain the chain expects, run, and turned
    back, so the result is in the same domain as the input.
    """
    del tile_rows, in_place  # kept for callers of the old approximation API
    pixels = _validate_image(image)
    level = validate(level)
    if level == 0:
        return pixels
    eight = pixels.dtype == np.uint8
    work = (pixels.astype(np.uint16) * 257) if eight else pixels
    judged = to_roc_domain(work, negative)
    measured = analysis or analyze(judged, level, scanner=scanner, dpi=dpi)
    out = from_roc_domain(_apply_tiled(judged, measured, level), negative)
    return (out >> 8).astype(np.uint8) if eight else out


def run_roc(
    img_u16: np.ndarray,
    slider: float = 5.0,
    scanner: str = "LS-4000",
    dpi: float = 4000.0,
) -> RocResult:
    """One-shot ROC on an (H, W, 3) uint16 frame (used by the tests)."""
    pixels = _validate_image(img_u16)
    if pixels.dtype == np.uint8:
        pixels = pixels.astype(np.uint16) * 257
    level = validate(int(round(slider)))
    R, k6, S, m_med, inlut, level_luts, min_all, max_all = _analyse(
        pixels, scanner, float(dpi), float(level))
    measured = RocAnalysis(k6=k6, S=S, R=R, m_med=m_med, inlut=inlut,
                           level_luts=level_luts, min_all=min_all, max_all=max_all)
    out = _apply_tiled(pixels, measured, level)
    return RocResult(out, S, R, k6, m_med, min_all, max_all)


__all__ = [
    "ROC_MAX",
    "RocAnalysis",
    "RocResult",
    "GAMMA",
    "analyze",
    "apply",
    "from_roc_domain",
    "is_disabled",
    "run_roc",
    "to_roc_domain",
    "validate",
]
