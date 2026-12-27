"""Digital-GEM-style grain reduction, native (no Nikon DLL).

The Nikon Scan 4 post-processing plugin (``DRAGNKL1.dll``, LS-1 generation)
runs a scripted pipeline over each colour channel.  Its own stage descriptors
(``GetDRAGProcessInstructions``) name the seven measurement steps in order:

    0  Measure Grain Strength vs Density
    1  Track Max 3x3 Freq vs. Mag weighted by Grain Strength
    2  Measure 3x3 Freq vs. Mag weighted by Grain Strength
    3  Track Max 3x3 Freq vs. Mag
    4  Measure 3x3 Freq vs. Mag
    5  Determine Fade Correction Color Leakage values
    6  Create normalized, downsized, median filtered image

and opcode 0x0a is the reduction itself: 16x16 pixel blocks, mean removed,
windowed, transformed with a 16x16 real FFT, power smoothed by a binomial
3x3 kernel in the frequency plane, attenuated, inverse transformed, windowed
again and the per-block mean added back.  The binary's own strings call the
per-channel pass "NRA Process RED/GREEN/BLUE channel".

``3x3 Freq`` therefore means a 3x3 neighbourhood in *frequency*, not in
pixels: the DLL computes the magnitude plane of a 16x16 block, squares it
and smooths it with [0.25, 0.5, 0.25] on each axis (constants read from
``.rdata`` 0x10059bf0 / 0x10059b84).

This module follows that structure:

  * density domain, because film grain is a density fluctuation;
  * a grain strength vs density curve measured on the frame itself, from a
    median-filtered, downsized, re-expanded copy (stage 6);
  * a grain noise PSD measured per frequency bin on the residual, by the
    same 16x16 windowed transform and the same 3x3 binomial smoothing;
  * a per-block, per-bin coring gain, applied per channel, followed by the
    DLL's cross-channel blend: each bin becomes a radial-weighted mix of the
    channel and its correlation with the other two (0.7 / 0.4), normalised by
    (1-w) + w^2.

Still not matched to the binary: the exact multi-channel coherence scalar
(FUN_10012da0), the packed real-FFT layout, and the 500-bin magnitude
histogram that feeds its curve fit.  The reverse engineering notes describe
those; the gain constants here are calibrated against Nikon's measured ladder
instead of taken from them.

The slider is 0..4 (the Nikon Scan GEM slider range).  ``LEVEL_FLOOR`` and
``LEVEL_K`` hold the two per-step constants, calibrated so that the
high-frequency band power retention of a real scan lands on the ladder
measured from Nikon Scan itself (see ``tests/gem_ladder.py``).
"""
from __future__ import annotations

import numpy as np
from scipy import fft as sfft
from scipy import ndimage

#: Analysis geometry, as the DLL has it: 16x16 pixel blocks, 50 % overlap.
TILE = 16
HOP = TILE // 2

#: Frequency-plane smoothing kernel (DLL .rdata 0.25 / 0.5 / 0.25).
FREQ_KERNEL = np.array([0.25, 0.5, 0.25], dtype=np.float32)

#: Radial grain-frequency weight, from FUN_10012c10: the DLL builds
#:     w[i,j] = 1 / (1 + 0.04 * ((i-8)^2 + (j-8)^2))
#: on its 17x17 magnitude grid (double arithmetic, .rdata 0x10059ba8 = 0.2 as
#: the spacing, 0x10059b50 = 1.0 as a *double*).  r is the distance in bins
#: from DC, so w is 1 at DC and falls as a Lorentzian with radius.
RADIAL_K = 0.2

#: Cross-channel blend weights, FUN_10013cc0: the other two channels enter the
#: blend at 0.7 and 0.4 (.rdata 0x10059c00, 0x10059c30).  This is the DLL's
#: multi-channel step - grain is correlated between layers, real detail is not.
CROSS_A = 0.7
CROSS_B = 0.4

#: GEM slider position -> residual grain floor.  The floor is the fraction of
#: grain *amplitude* the filter never removes: the square root of the
#: high-frequency band-power retention measured on Nikon Scan's own ladder
#: (GEM 1..4 -> 79 / 60 / 46 / 20 % of the GEM 0 high-band power).
LEVEL_FLOOR = {0: 1.00, 1: 0.747, 2: 0.652, 3: 0.570, 4: 0.373}

#: GEM slider position -> coring constant ``k`` in
#: gain = clip(1 - k * N(f)/P(f), LEVEL_FLOOR, 1).
#: Fitted so the band-power retention of a real scan lands on that ladder.
LEVEL_K = {0: 0.0, 1: 4.0, 2: 4.0, 3: 4.0, 4: 4.0}

#: GEM slider -> the incoming grain strength (FUN_100136a0 param_4).  Calibrated:
#: the descriptor field it is read from (descriptor+0x20) is not written by
#: GetDRAGProcessInstructions and is never populated in the harness run.
WEIGHT_RATIO = 0.0
LEVEL_STRENGTH = {0: 1.0, 1: 0.60, 2: 0.40, 3: 0.20, 4: 0.05}

#: FUN_10013520's amplitude multiplier p4 for the mode-3 chain, per GEM
#: level.  The DLL takes it from the descriptor and never derives it; these
#: four numbers are what put the ladder on Nikon's 79/60/46/20.
LEVEL_P4 = {0: 1e9, 1: 1.678, 2: 1.195, 3: 0.879, 4: 0.322}

#: modes whose 0x0a opcode runs the FUN_10012da0 chain (estimator, gain,
#: blend) instead of the single FUN_100136a0 coring.  Mode 3 is the plain
#: "Apply grain reduction only" program, i.e. Digital GEM on its own.
CHAIN_MODES = (0, 1, 2, 3, 4, 5, 0xb)

#: Quantile of the per-tile sigma taken as the grain strength in a density
#: bin: grain is a property of the stock, so it is the quiet end of each bin
#: that measures it.  Detail inside a tile can only raise a sigma.
STRENGTH_QUANTILE = 0.20

#: Density bins for the grain-strength curve.
STRENGTH_BINS = 24

#: Density floor: 16-bit sample 1 is the darkest value we will take a
#: logarithm of.
DENSITY_FLOOR = 1.0 / 65535.0


# --------------------------------------------------------------------- stages

def _to_density(plane: np.ndarray, white: float) -> np.ndarray:
    """Stage: normalise.  Value -> density, ``D = -log10(v / white)``."""
    v = np.maximum(plane.astype(np.float32), DENSITY_FLOOR * white) / white
    return (-np.log10(v)).astype(np.float32)


def _from_density(d: np.ndarray, white: float) -> np.ndarray:
    """Stage: unnormalise the result (the inverse of ``_to_density``)."""
    return (np.power(10.0, -d) * white).astype(np.float32)


def _vst_lut(edges: np.ndarray, curve: np.ndarray, white: float,
             vmax: int) -> np.ndarray:
    """FUN_100184c0: the variance-stabilising input LUT.

    The DLL replaces every sample with ``LUT[v]`` before the block is
    transformed (FUN_100167c0), and with the inverse afterwards.  The LUT is
    the integral of the reciprocal grain variance in value units:

        LUT[0] = 0
        LUT[v] = LUT[v-1] + 0.5*(f(v-1) + f(v)),   f(v) = 1 / sigma_v(v)^2

    which is what makes the grain variance constant across the tone range
    (a variance-stabilising transform), so one coring threshold suits every
    density.  ``sigma_v(v)`` is the measured density grain curve carried into
    value units: sigma_v = sigma_d * v * ln(10).
    """
    ctr = 0.5 * (edges[:-1] + edges[1:])
    v = np.arange(1, vmax + 1, dtype=np.float64)
    dv = -np.log10(np.maximum(v, 1.0) / white)
    sd = np.interp(dv, ctr, curve)
    sv = sd * v * np.log(10.0)
    f = np.where(sv > 1e-9, 1.0 / (sv ** 2), 0.0)
    return np.concatenate([[0.0], np.cumsum(f)]).astype(np.float32)


def _smooth_reference(d: np.ndarray, factor: int = 4) -> np.ndarray:
    """Stage 6: "create normalized, downsized, median filtered image".

    A median-filtered, downsized, re-expanded copy of the density plane.
    It carries the tonal structure and none of the grain, which is what the
    grain-strength measurement compares against.
    """
    med = ndimage.median_filter(d, size=3, mode="reflect")
    h, w = med.shape
    small = ndimage.zoom(med, (1.0 / factor, 1.0 / factor), order=1,
                         mode="nearest", grid_mode=True)
    ref = ndimage.zoom(small, (h / small.shape[0], w / small.shape[1]),
                       order=1, mode="nearest", grid_mode=True)
    return ref[:h, :w].astype(np.float32)


def _blocks(x: np.ndarray, bs: int = TILE, hop: int = HOP):
    """Read-only (nh, nw, bs, bs) view over ``x`` with the given hop."""
    h, w = x.shape
    nh = (h - bs) // hop + 1
    nw = (w - bs) // hop + 1
    s0, s1 = x.strides
    return np.lib.stride_tricks.as_strided(
        x, shape=(nh, nw, bs, bs), strides=(s0 * hop, s1 * hop, s0, s1))


def _fold(blocks: np.ndarray, hop: int = HOP) -> np.ndarray:
    """Overlap-add (nh, nw, bs, bs) blocks laid down on a ``hop`` grid."""
    nh, nw, bs, _ = blocks.shape
    acc = np.zeros((nh + 1, nw + 1, hop, hop), dtype=np.float64)
    t = blocks.reshape(nh, nw, 2, hop, 2, hop)
    for a in (0, 1):
        for b in (0, 1):
            acc[a:nh + a, b:nw + b] += t[:, :, a, :, b, :]
    return acc.transpose(0, 2, 1, 3).reshape((nh + 1) * hop, (nw + 1) * hop)


def _window(bs: int = TILE) -> np.ndarray:
    one = np.hanning(bs + 2)[1:-1].astype(np.float32)
    return one[:, None] * one[None, :]


def radial_weight(bs: int = TILE) -> np.ndarray:
    """The DLL's per-bin radial weight, on this module's rfft2 grid.

    ``w(f) = 1 / (1 + k^2 r^2)`` with k = ``RADIAL_K`` and r in bins from DC,
    which is FUN_10012c10's ``1 / (1 + 0.04 ((i-8)^2 + (j-8)^2))`` written in
    frequency-index terms.  DC gets 1, Nyquist about 0.24.
    """
    fy = np.fft.fftfreq(bs, d=1.0 / bs)          # bins, -8..7
    fx = np.fft.rfftfreq(bs, d=1.0 / bs)         # bins, 0..8
    r2 = fy[:, None] ** 2 + fx[None, :] ** 2
    return (1.0 / (1.0 + (RADIAL_K ** 2) * r2)).astype(np.float32)


def cross_channel_blend(spec: np.ndarray, w: np.ndarray) -> np.ndarray:
    """FUN_10013cc0: blend each channel with the other two, per bin.

    ``spec`` is (3, nh, nw, TILE, TILE//2+1) complex.  For each channel:

        A' = (A*w + (CROSS_B*C + CROSS_A*B) * (1-w)) / ((1-w) + w^2)

    where B is the next channel and C the one after it.  At DC w = 1 so the
    bin is untouched; where grain lives (w small) the channel is pulled toward
    the other two, which are carrying the same grain and different detail.
    """
    one_minus = (1.0 - w)[None, None, :, :].astype(np.float32)
    ww = (w ** 2)[None, None, :, :].astype(np.float32)
    den = one_minus + ww
    wb = w[None, None, :, :].astype(np.float32)
    out = np.empty_like(spec)
    for c in range(3):
        nxt = spec[(c + 1) % 3]
        nxt2 = spec[(c + 2) % 3]
        out[c] = (spec[c] * wb + (CROSS_B * nxt2 + CROSS_A * nxt) * one_minus) / den
    return out


def _smooth_freq(power: np.ndarray) -> np.ndarray:
    """3x3 binomial smoothing in the frequency plane, as the DLL does.

    The kernel is separable [0.25, 0.5, 0.25] on each axis with wrap-around
    in the periodic (f_y) direction and edge clamping in the half plane.
    """
    p = power.astype(np.float32, copy=True)
    k = FREQ_KERNEL
    p = k[0] * np.roll(p, 1, axis=-2) + k[1] * p + k[2] * np.roll(p, -1, axis=-2)
    left = np.concatenate([p[..., :1], p[..., :-1]], axis=-1)
    right = np.concatenate([p[..., 1:], p[..., -1:]], axis=-1)
    return k[0] * left + k[1] * p + k[2] * right


# ------------------------------------------------------------------ measure

def measure_grain_strength(d: np.ndarray, ref: np.ndarray):
    """Stage 0: "measure grain strength vs density".

    The residual ``d - ref`` is grain plus whatever fine detail the median
    and the downsizing took out.  Its robust sigma per density bin is the
    grain strength curve.  Returns (edges, curve) with ``curve[i]`` in
    density units for density bin ``i``.
    """
    r = np.abs((d - ref).astype(np.float32))
    edges = np.quantile(d[::4, ::4], np.linspace(0.0, 1.0, STRENGTH_BINS + 1))
    t = _blocks(np.pad(r, 1, mode="reflect"), TILE, TILE)
    sigma = (np.median(t.reshape(t.shape[0], t.shape[1], -1), axis=2)
             .astype(np.float32) * 1.4826 / 0.6745)
    dt = _blocks(np.pad(d, 1, mode="reflect"), TILE, TILE).mean(axis=(2, 3))
    idx = np.clip(np.searchsorted(edges, dt.ravel()) - 1, 0, STRENGTH_BINS - 1)
    sflat = sigma.ravel()
    curve = np.empty(STRENGTH_BINS, dtype=np.float32)
    for i in range(STRENGTH_BINS):
        m = idx == i
        curve[i] = (np.quantile(sflat[m], STRENGTH_QUANTILE)
                    if m.any() else np.nan)
    good = np.isfinite(curve)
    if good.any():
        curve = np.interp(np.arange(STRENGTH_BINS), np.flatnonzero(good),
                          curve[good]).astype(np.float32)
    curve = ndimage.uniform_filter1d(curve, size=3, mode="nearest")
    return edges, curve


def measure_noise_psd(d: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Stages 2/4: "measure 3x3 freq vs. mag" on the grain alone.

    The residual is transformed exactly as the image will be (16x16, mean
    removed, windowed, power, 3x3 binomial in frequency) over the quiet
    quarter of the blocks.  Returns the mean noise power per bin for a block
    of unit grain sigma, shape (TILE, TILE//2+1).
    """
    r = (d - ref).astype(np.float32)
    blk = _blocks(np.pad(r, HOP, mode="reflect"))
    nh, nw = blk.shape[:2]
    win = _window()
    # robust sigma of the residual in the unit the block is transformed in:
    # the transform sees (residual - mean) * window, so the sigma that goes
    # with a coefficient is the windowed residual's
    sd = blk * win
    sigma = (np.median(np.abs(sd.reshape(nh, nw, -1)), axis=2)
             * 1.4826 / 0.6745).astype(np.float32)
    sigma = np.maximum(sigma, 1e-6)
    quiet = sigma <= np.percentile(sigma, 25)
    rows = np.flatnonzero(quiet.any(axis=1))
    acc = np.zeros((TILE, TILE // 2 + 1), dtype=np.float64)
    n = 0
    for r0 in range(0, len(rows), 256):
        sel = rows[r0:r0 + 256]
        sub = sd[sel] - sd[sel].mean(axis=(2, 3), keepdims=True)
        f = sfft.rfft2(sub, axes=(-2, -1))
        p = _smooth_freq(f.real ** 2 + f.imag ** 2)
        p = p / (sigma[sel] ** 2)[:, :, None, None]
        acc += p[quiet[sel]].sum(axis=0)
        n += int(quiet[sel].sum())
    psd = acc / max(n, 1)
    psd[0, 0] = 0.0
    return psd.astype(np.float32)


def _strength_lookup(edges: np.ndarray, curve: np.ndarray,
                     d: np.ndarray) -> np.ndarray:
    """Per-pixel grain sigma from the density curve."""
    idx = np.clip(np.searchsorted(edges, d) - 1, 0, len(curve) - 1)
    return curve[idx]


# -------------------------------------------------------------------- apply

def _plane_gain(spectrum, noise_psd, sigma_block, k, floor):
    power = _smooth_freq(spectrum.real ** 2 + spectrum.imag ** 2)
    scale = (sigma_block ** 2)[:, :, None, None] * noise_psd[None, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        gain = 1.0 - k * scale / (power + 1e-12)
    np.clip(gain, 0.0, 1.0, out=gain)
    # FUN_10013520: the gain is blended toward the block's coherence scalar,
    # g = g*(1 - p3) + p3, so p3 is the floor and it varies per block.
    fl = np.asarray(floor, dtype=np.float32)
    if fl.ndim == 2:
        fl = fl[:, :, None, None]
    gain = gain * (1.0 - fl) + fl
    gain[..., 0, 0] = 1.0                       # never touch DC
    return gain


def reduce_plane(plane: np.ndarray, level: float, white: float) -> np.ndarray:
    """Grain-reduce one channel.  ``plane`` is 2-D, ``white`` the value that
    maps to density 0 (sensor white)."""
    k = LEVEL_K.get(int(level), float(level))
    floor = LEVEL_FLOOR.get(int(level), 0.0)
    if k <= 0.0:
        return plane
    d = _to_density(plane, white)
    ref = _smooth_reference(d)
    edges, curve = measure_grain_strength(d, ref)
    psd = measure_noise_psd(d, ref)
    sigma = _strength_lookup(edges, curve, d)

    h, w = d.shape
    xp = np.pad(d, HOP, mode="reflect")
    sp = np.pad(sigma, HOP, mode="reflect")
    win = _window()
    blk = _blocks(xp)
    sblk = _blocks(sp)
    nh, nw = blk.shape[:2]
    nf = TILE // 2 + 1

    out = np.empty((nh, nw, TILE, TILE), dtype=np.float32)
    mout = np.empty((nh, nw, TILE, TILE), dtype=np.float32)
    chunk = max(1, int(8_000_000 // (nw * TILE * nf)))
    for r0 in range(0, nh, chunk):
        r1 = min(nh, r0 + chunk)
        sub = blk[r0:r1]
        mean = sub.mean(axis=(2, 3), keepdims=True)
        f = sfft.rfft2((sub - mean) * win, axes=(-2, -1))
        s = sblk[r0:r1].mean(axis=(2, 3)) * float(win.std())
        gain = _plane_gain(f, psd, s, k, floor)
        f *= gain
        rec = sfft.irfft2(f, s=(TILE, TILE), axes=(-2, -1)).astype(np.float32)
        out[r0:r1] = rec * win                # synthesis window
        mout[r0:r1] = mean * (win ** 2)       # block mean, same normaliser

    den = _fold(np.broadcast_to((win ** 2)[None, None],
                                (nh, nw, TILE, TILE)).astype(np.float64))
    den = np.maximum(den, 1e-9)
    res = (_fold(out) + _fold(mout)) / den
    res = res[HOP:HOP + h, HOP:HOP + w]
    return _from_density(res.astype(np.float32), white)


# ------------------------------------------------- the DLL's packed geometry
#
# FUN_1001d090 permutes a 16-wide packed real-FFT row layout into the 17x17
# centred grid the coring reads: index 8 is DC, the 17th row/column is the
# Nyquist duplicate (index 16 == index 0 under the 16-period).  Of the 289
# bins only the first 187 (11 rows of 17, 0x2ec bytes of floats) are walked
# by the estimator and the blend; the rest are conjugate mirrors.

UNIQUE_BINS = 187                 # 0x2ec bytes / 4, rows 0..10 x 17 cols
GRID = TILE + 1                   # 17

#: FUN_10012da0's per-mode curve constants (a, b): the returned scalar is
#: ((s/(1+s)) * b + 1) * a.  GEM-family modes 6,7,8,0xc,0xd,0xe,0x11,0x12 and
#: 10 share (0.36, 0.5); mode 2 is (0.36, 0.4); the remaining (ROC-side) modes
#: fall back to (0.1, 1.0).  Read from the immediates at 10012e0f-10012e53.
COHERENCE_MODES = {(0, 1, 3, 4, 5, 0xb): (0.1, 1.0),
                   (2,): (0.36, 0.4),
                   (6, 7, 8, 10, 0xc, 0xd, 0xe, 0x11, 0x12): (0.36, 0.5)}

#: The GEM-family mode the plugin runs for the GEM slider.  It selects the
#: (0.36, 0.5) curve above and c = 1.0 in the radial gain table.
COH_MODE = 6

#: The estimator's constants: 0.25 / 1.2 in the scale, 1.0 as the accumulator
#: floor and the |X||Y| + 1 regulariser, 0.9 / 0.7 as the per-channel weights.
COH_SCALE_K = 0.25
COH_SCALE_M = 1.2
COH_REG = 1.0
COH_W_SELF = 0.9
COH_W_CROSS = 0.7

#: FUN_10019bf0's histogram: 500 magnitude bins per block, 289 frequency
#: columns, binomial wrap at 499 (the scale 0.002004008 is 1/499).
HIST_BINS = 500
HIST_SCALE = 0.002004008016032064
HIST_REF = 0.4

#: FUN_100194b0's bucket edges for the (3N)/(0.25*3N + S) ratio.
GRAIN_BUCKETS = (0.2, 0.4, 0.6, 0.8, 1.0)

#: FUN_10012c10's two radial gain tables (DAT_10328660 and DAT_10329d80):
#:     r  = c * sqrt(((i-8)^2 + (j-8)^2) / 10240)      (9.765625e-05 double)
#:     T1 = 0.5 * max(1 - r, 0.6)                      (0.6 at 0x10059be0)
#:     T2 = 1 + r
#: with c = 1.0 for the GEM family and 0.6 for the other modes.
GAIN_R_DEN = 64.0          # 0x10059be8 = 1/64, so r = c*sqrt(dx^2+dy^2)/8
GAIN_CLAMP = 0.6           # 0x10059be0, double: max(1-r, 0.6)




def _radial_gain_tables(c: float = 1.0):
    """T1 and T2 of FUN_10012c10 on the 17x17 centred grid."""
    k = np.arange(GRID) - (GRID // 2)
    r = c * np.sqrt((k[:, None] ** 2 + k[None, :] ** 2) / GAIN_R_DEN)
    t1 = 0.5 * np.maximum(1.0 - r, GAIN_CLAMP)
    return t1.astype(np.float32), (1.0 + r).astype(np.float32)


def _unpack187(vals: np.ndarray) -> np.ndarray:
    """Scatter the 187 half-plane bins onto the full 17x17 grid.

    Rows 11..16 are the conjugate mirror of rows 5..0 (F[16-i, 16-j] =
    conj(F[i, j])); the gain is real, so the mirror is a plain reverse.
    """
    out = np.empty(vals.shape[:-1] + (GRID * GRID,), dtype=np.float32)
    out[..., :UNIQUE_BINS] = vals
    full = out.reshape(vals.shape[:-1] + (GRID, GRID))
    for i in range(GRID - 11):
        full[..., GRID - 1 - i, :] = full[..., i, ::-1]
    return full



def _psd_centred(psd: np.ndarray) -> np.ndarray:
    """A (TILE, TILE//2+1) rfft2-plane array on the 17x17 centred grid."""
    out = np.zeros((GRID, GRID), dtype=psd.dtype)
    for i in range(GRID):
        fy = (i - GRID // 2) % TILE
        out[i, :TILE // 2 + 1] = psd[fy]
        out[i, TILE // 2 + 1:] = psd[fy, :TILE // 2][::-1]
    return out


def _from_centred(g17: np.ndarray) -> np.ndarray:
    """Map a 17x17 centred grid back onto this module's rfft2 half plane."""
    rows = np.arange(TILE)
    fy = np.where(rows <= TILE // 2 - 1, rows, rows - TILE)
    return g17[..., fy + GRID // 2, GRID // 2:GRID // 2 + TILE // 2 + 1]


def _dll_gain(corr: np.ndarray, t1: np.ndarray, t2: np.ndarray,
              p4: float, p3: np.ndarray) -> np.ndarray:
    """FUN_10013520: g = min(p4 * T1 * M, T2), blended toward p3.

    ``corr`` is the coherence-corrected magnitude over the 187 bins and
    ``p3`` the block's coherence scalar.  Only bins whose blended gain is
    below 1 are attenuated, as the DLL only multiplies then.
    """
    t1f = t1.reshape(-1)[:UNIQUE_BINS]
    t2f = t2.reshape(-1)[:UNIQUE_BINS]
    g = np.minimum(p4 * t1f * corr, t2f)
    p = np.asarray(p3, dtype=np.float32)[..., None]
    g = g * (1.0 - p) + p
    return np.minimum(g, 1.0).astype(np.float32)



#: FUN_100136a0 walks 153 bins: centred rows 0..8, all 17 columns
#: (loop bound 0x264 = 612 bytes = 153 floats), unlike the 187-bin
#: estimator that walks rows 0..10.
CORING_ROWS = 9

#: bins the coring and its gain walk: 9 rows of the 17-column centred grid.
CORING_BINS = CORING_ROWS * GRID

#: mode table of FUN_100136a0.  GEM modes 6/7/8/0xc/0xd/0xe and the 0x11/0x12
#: and 10 paths take (0.36, 0.5); 2 takes (0.36, 0.4); 0/1/3/4 take (0.1, 1.0)
#: (that last pair is the "no coring" fallback).
CORING_MODES = {(6, 7, 8, 0xc, 0xd, 0xe, 10, 0x11, 0x12): (0.36, 0.5),
                (2,): (0.36, 0.4),
                (0, 1, 3, 4, 5, 0xb): (0.1, 1.0)}

#: when the incoming strength is below 0.1 the DLL blends `a` from 0.125 up
#: to 0.36:  a = s*10*0.36 + (1 - s*10)*0.125   (0.125 = 0x10059b30 double,
#: 10.0 = 0x10059c20 double, 0.36 = 0x10059c18 float)
CORING_A_LOW = 0.125
CORING_STRENGTH_KNEE = 0.1


def coring_ab(mode: int, strength: float = 0.0):
    """The (a, b) pair FUN_100136a0 picks for a mode, incl. the low-strength blend."""
    a = b = None
    for keys, ab in CORING_MODES.items():
        if mode in keys:
            a, b = ab
            break
    if a is None:
        a, b = 0.1, 1.0
    if mode in (6, 7, 8, 0xc, 0xd, 0xe, 10, 0x11, 0x12) and strength < CORING_STRENGTH_KNEE:
        a = (strength * 10.0 * 0.36
             + (1.0 - strength * 10.0) * CORING_A_LOW)
    return a, b


def dll_gem_coring(spec: np.ndarray, mode: int = COH_MODE,
                   strength: float = 0.0):
    """FUN_100136a0: the GEM coring, transcribed from the disassembly.

    Works on the 153-bin half plane (centred rows 0..8).  Three channels are
    held together, A = R, B = G, C = B, with B as the coherence reference:

        cAB = dot(A,B) * w / (|A||B| + 1)
        cAC = dot(A,C) * w / (|A||C| + 1)
        cBC = dot(B,C)       / (|B||C| + 1)
        nA  = |A| + 0.9*cAB + 0.7*cAC
        nB  = |B| + 0.9*cBC + 0.7*cAB
        nC  = |C| + 0.9*cBC + 0.7*cAC     (each clamped at 0)

    with w the radial Lorentzian of FUN_10012c10.  The block scalar is

        acc = max( sum_bins (dot(A,B) + dot(C,B)) * w, 1.0 )
        s   = acc * (0.25 / sqrt(sum w)) * 1.2
        p3  = ((s/(1+s)) * b + 1) * a

    and per bin g = clamp(p3 * T1 * n, 0, T2), blended to the strength:
    g = g*(1 - strength) + strength, applied only where g < 1.

    Returns (gain17, p3): gain17 is (3, ..., 17, 17) on the centred grid with
    1.0 outside the 153 bins, so it maps straight back with _from_centred.
    """
    k = np.arange(GRID) - (GRID // 2)
    w17 = (1.0 / (1.0 + (RADIAL_K ** 2) * (k[:, None] ** 2 + k[None, :] ** 2))
           ).astype(np.float32)
    w17[GRID // 2, GRID // 2] = 0.0        # DC carries no weight in the DLL
    w = w17[:CORING_ROWS]
    sum_w = float(w.sum())
    t1, t2 = _radial_gain_tables(1.0)
    t1 = t1[:CORING_ROWS].reshape(-1)
    t2 = t2[:CORING_ROWS].reshape(-1)

    re17, im17 = _centred_parts(spec)
    r0 = re17[0][..., :CORING_ROWS, :]
    i0 = im17[0][..., :CORING_ROWS, :]
    r1 = re17[1][..., :CORING_ROWS, :]
    i1 = im17[1][..., :CORING_ROWS, :]
    r2 = re17[2][..., :CORING_ROWS, :]
    i2 = im17[2][..., :CORING_ROWS, :]

    mA = np.sqrt(r0 * r0 + i0 * i0)
    mB = np.sqrt(r1 * r1 + i1 * i1)
    mC = np.sqrt(r2 * r2 + i2 * i2)

    dotAB = r0 * r1 + i0 * i1
    dotAC = r0 * r2 + i0 * i2
    dotBC = r1 * r2 + i1 * i2

    cAB = dotAB * w / (mA * mB + 1.0)
    cAC = dotAC * w / (mA * mC + 1.0)
    cBC = dotBC / (mB * mC + 1.0)

    nA = np.maximum(mA + 0.9 * cAB + 0.7 * cAC, 0.0)
    nB = np.maximum(mB + 0.9 * cBC + 0.7 * cAB, 0.0)
    nC = np.maximum(mC + 0.9 * cBC + 0.7 * cAC, 0.0)

    acc = ((dotAB + dotBC) * w).sum(axis=(-2, -1), dtype=np.float64)
    acc = np.maximum(acc, 1.0)
    a, b = coring_ab(mode, strength)
    s = acc * ((0.25 / np.sqrt(sum_w)) * 1.2)
    p3 = ((s / (1.0 + s)) * b + 1.0) * a

    p3f = p3.astype(np.float32)[..., None, None]
    g = np.stack([
        np.minimum(p3f * t1.reshape(CORING_ROWS, GRID) * n.reshape(n.shape[:-2] + (CORING_ROWS, GRID)), t2.reshape(CORING_ROWS, GRID))
        for n in (nA, nB, nC)
    ])
    g = g * (1.0 - strength) + strength
    g = np.where(g < 1.0, g, 1.0).astype(np.float32)

    gain17 = np.ones(spec.shape[:-2] + (GRID, GRID), dtype=np.float32)
    gain17[..., :CORING_ROWS, :] = g
    # Hermitian symmetry: the coring only walks the half plane, so the
    # conjugate rows take the mirrored gain (row 8+k = row 8-k).  The DLL
    # restores the same symmetry by conjugation after the call
    # (FUN_10013dd0's `puVar3[1] = -imag` copy loop).
    gain17[..., CORING_ROWS:, :] = gain17[..., GRID // 2 - 1::-1, :]
    return gain17, np.asarray(p3, dtype=np.float32)


def centred_grid(spec: np.ndarray) -> np.ndarray:
    """The DLL's 17x17 centred layout from this module's rfft2 half plane.

    Centred index k in 0..16 is signed frequency f = k - 8; row is f mod 16
    and the rfft column is |f| (magnitude is even).  Returns (..., 17, 17).
    """
    mag = np.abs(spec)
    f = np.arange(GRID) - (GRID // 2)              # -8..8
    row = f % TILE
    col = np.abs(f)
    return mag[..., row[:, None], col[None, :]]


def _centred_parts(spec: np.ndarray):
    """Centred 17x17 real and imaginary parts of an rfft2 half plane."""
    re = spec.real
    im = spec.imag
    f = np.arange(GRID) - (GRID // 2)
    row = f % TILE
    col = np.abs(f)
    sign = np.where(f < 0, -1.0, 1.0).astype(np.float32)   # conj for f < 0
    re17 = re[..., row[:, None], col[None, :]]
    im17 = im[..., row[:, None], col[None, :]] * sign[:, None]
    return re17, im17


def coherence_scalar(spec: np.ndarray, mode: int = 6):
    """FUN_10012da0: the multi-channel coherence scalar for each block.

    ``spec`` is (3, ..., TILE, TILE//2+1) complex -- the three channels of a
    block in R, G, B order.  Returns ``p3`` per block, the value the gain is
    blended toward:

        s   = max( sum_bins w * (dot01 + dot12), 1.0 )
        acc = s * (0.25 / sqrt(sum w)) * 1.2
        p3  = ((acc / (1 + acc)) * b + 1) * a

    with dot01 = R.G and dot12 = G.B (the green channel is the reference),
    the sum over the 187 unique bins, and (a, b) from the mode table.  The
    magnitude correction the same routine writes into its output arrays is
    returned as the second value; the DLL builds it before the gain sees the
    spectrum.
    """
    k = np.arange(GRID) - (GRID // 2)
    w = (1.0 / (1.0 + (RADIAL_K ** 2) * (k[:, None] ** 2 + k[None, :] ** 2))
         ).astype(np.float32)
    w1 = w.reshape(-1)[:UNIQUE_BINS]

    re17, im17 = _centred_parts(spec)
    flat = spec.shape[:-2] + (GRID * GRID,)
    re17 = re17.reshape(flat)[..., :UNIQUE_BINS]
    im17 = im17.reshape(flat)[..., :UNIQUE_BINS]

    r0, i0 = re17[0], im17[0]
    r1, i1 = re17[1], im17[1]
    r2, i2 = re17[2], im17[2]

    m0 = np.sqrt(r0 * r0 + i0 * i0)
    m1 = np.sqrt(r1 * r1 + i1 * i1)
    m2 = np.sqrt(r2 * r2 + i2 * i2)

    dot01 = r0 * r1 + i0 * i1
    dot02 = r0 * r2 + i0 * i2
    dot12 = r1 * r2 + i1 * i2

    acc = ((dot01 + dot12) * w1).sum(axis=-1, dtype=np.float64)
    acc = np.maximum(acc, 1.0)
    scale = (COH_SCALE_K / np.sqrt(float(w1.sum()))) * COH_SCALE_M
    a, b = _mode_curve(mode)
    s = acc * scale
    p3 = ((s / (1.0 + s)) * b + 1.0) * a

    # the same routine's magnitude correction (written to its param_2)
    raw01 = dot01 * w1 / (m0 * m1 + COH_REG)
    raw02 = dot02 * w1 / (m0 * m2 + COH_REG)
    rat12 = dot12 / (m1 * m2 + COH_REG)
    n0 = np.maximum(m0 + COH_W_SELF * raw01 + COH_W_CROSS * raw02, 0.0)
    n1 = np.maximum(m1 + COH_W_CROSS * raw01 + COH_W_SELF * rat12, 0.0)
    n2 = np.maximum(m2 + COH_W_CROSS * raw02 + COH_W_SELF * rat12, 0.0)
    corr = np.stack([n0, n1, n2])
    return p3, corr


def _mode_curve(mode: int):
    for keys, ab in COHERENCE_MODES.items():
        if mode in keys:
            return ab
    return (0.1, 1.0)


def magnitude_histogram(mag: np.ndarray, grain: np.ndarray,
                        ref: float) -> np.ndarray:
    """FUN_10019bf0: the 500-bin magnitude histogram, per frequency bin.

    ``mag`` is (nblocks, 289) magnitudes, ``grain`` the per-block grain
    strength, ``ref`` the blob's 0x2c field.  Bin = round(sqrt(mag / (grain
    * 0.4 * ref)) * 499); bins 0 and 499 are dropped, as the DLL drops them.
    Returns counts shaped (nblocks * 500, 289).
    """
    nblk = mag.shape[0]
    scale = 1.0 / (np.sqrt(HIST_REF * ref) * HIST_SCALE)
    ratio = np.sqrt(mag / np.maximum(grain[:, None], 1e-20)) * scale
    b = np.floor(ratio + 0.5).astype(np.int32)
    keep = (b > 0) & (b < HIST_BINS - 1)
    hist = np.zeros((nblk * HIST_BINS, mag.shape[1]), dtype=np.float32)
    for bi in range(nblk):
        kb = keep[bi]
        if not kb.any():
            continue
        cols = np.nonzero(kb)[0]
        rows = b[bi, kb] + bi * HIST_BINS
        np.add.at(hist, (rows, cols), 1.0)
    return hist


def grain_class(ratio: float) -> int:
    """FUN_100194b0: bucket a (3N)/(0.25*3N + S) ratio into 0..5."""
    for i, edge in enumerate(GRAIN_BUCKETS):
        if ratio < edge:
            return i
    return len(GRAIN_BUCKETS)


# ---------------------------------------------------------------------- api

def reduce_rgb(rgb: np.ndarray, level: float = 2.0,
               domain: str = "vst") -> tuple[np.ndarray, dict]:
    """Apply GEM at ``level`` (0..4) to an RGB frame, per channel.

    Works on the native dtype of ``rgb`` (uint8 or uint16) and returns the
    same dtype.  Channel order is assumed RGB, matching the rest of nkscan.

    ``domain`` chooses the working space the blocks are transformed in:
    ``"vst"`` (default, the DLL's variance-stabilising LUT of FUN_100184c0,
    see ``_vst_lut``) or ``"density"`` (the port's older own curve).
    """
    if domain not in ("density", "vst"):
        raise ValueError(f"unknown domain {domain!r}")
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        raise ValueError(f"expected HxWx3 RGB, got {rgb.shape}")
    level = float(level)
    if not 0.0 <= level <= 4.0:
        raise ValueError(f"GEM level {level} outside the 0..4 slider range")
    white = 255.0 if rgb.dtype == np.uint8 else (
        65535.0 if rgb.dtype == np.uint16 else 1.0)
    info = {"level": level,
            "k": LEVEL_K.get(int(level), level),
            "strength": LEVEL_STRENGTH.get(int(level), 0.0),
            "coherence_mode": COH_MODE,
            "floor": None,               # filled in with the measured p3 mean
            "tile": TILE, "hop": HOP, "channels": {}}
    if level == 0:
        info["floor"] = 1.0
        return rgb.copy(), info
    k = LEVEL_K.get(int(level), level)
    out = np.empty_like(rgb)
    p3_sum = 0.0
    p3_n = 0

    # Per-channel measurement first: density, stage-6 reference, grain curve,
    # noise PSD.  The DLL measures every channel before it reduces any.
    dens = np.empty((3,) + rgb.shape[:2], dtype=np.float32)
    luts = []
    psds = []
    sigmas = []
    for c in range(3):
        plane = rgb[:, :, c].astype(np.float32)
        d = _to_density(plane, white)
        ref = _smooth_reference(d)
        edges, curve = measure_grain_strength(d, ref)
        if domain == "vst":
            # the DLL's input transform: sample -> LUT[sample], built from
            # the grain curve just measured, and undone after the reduction
            vmax = int(min(plane.max(), 65535.0)) + 1
            lut = _vst_lut(edges, curve, white, vmax)
            d = lut[np.clip(plane, 0, vmax - 1).astype(np.int32)]
            ref = _smooth_reference(d)
            luts.append((lut, vmax))
        else:
            luts.append(None)
        info["channels"]["RGB"[c]] = {
            "sigma_density": float(np.median(curve)),
            "sigma_min": float(curve.min()), "sigma_max": float(curve.max()),
        }
        dens[c] = d
        psds.append(measure_noise_psd(d, ref))
        sigmas.append(_strength_lookup(edges, curve, d))

    # Reduction: blocks in lockstep across the three channels, gain then
    # cross-channel blend, exactly the DLL's order.
    h, w = dens.shape[1:]
    win = _window()
    wgt = radial_weight()
    t1, t2 = _radial_gain_tables(1.0)
    strength = LEVEL_STRENGTH.get(int(level), 0.0)
    t1f = t1.reshape(-1)[:CORING_BINS]
    t2f = t2.reshape(-1)[:CORING_BINS]
    blk = np.stack([_blocks(np.pad(dens[c], HOP, mode="reflect"))
                    for c in range(3)])
    sblk = np.stack([_blocks(np.pad(sigmas[c], HOP, mode="reflect"))
                     for c in range(3)])
    nh, nw = blk.shape[1], blk.shape[2]
    # Spectrum weight of FUN_100185f0.  The DLL keeps noise at ctx+0x9c
    # and builds w = max(ratio * noise, 1) (ratio = ctx+0x12 / ctx+0x10,
    # which comes from the host via InitDRAGImageProcess, not the DLL).
    # noise itself is FUN_100184c0: noise[k] = (u0 / u[k])^2 where u is
    # the measured per-bin charge rounded to an integer, so over the
    # 17x17 centred grid it is (mag0 / mag[k])^2 with flat index 0 as the
    # reference.  WEIGHT_RATIO 0 makes w = 1 and the stage a no-op.
    if WEIGHT_RATIO:
        wgt = []
        for c in range(3):
            g17 = _psd_centred(psds[c])
            flat = g17.reshape(-1).astype(np.float64)
            u = np.maximum(np.rint(np.sqrt(flat)), 1.0)
            noise = (u[0] / u) ** 2
            wgt.append(np.maximum(WEIGHT_RATIO * noise.reshape(GRID, GRID), 1.0))
        wgt_fac = np.stack([_from_centred(w) for w in wgt])[:, None, None].astype(np.float32)
    else:
        wgt_fac = np.float32(1.0)
    nf = TILE // 2 + 1

    rec_out = np.empty((3, nh, nw, TILE, TILE), dtype=np.float32)
    mout = np.empty((3, nh, nw, TILE, TILE), dtype=np.float32)
    chunk = max(1, int(4_000_000 // (3 * nw * TILE * nf)))
    for r0 in range(0, nh, chunk):
        r1 = min(nh, r0 + chunk)
        sub = blk[:, r0:r1]
        mean = sub.mean(axis=(3, 4), keepdims=True)
        f = sfft.rfft2((sub - mean) * win, axes=(-2, -1))
        # FUN_10016dd0 x2 either side of the coring: the spectrum the coring
        # reads is scaled by w = max(ratio * noise, 1), and the gain is then
        # applied to the unscaled spectrum (dividing by w afterwards).
        fw = f * wgt_fac
        if COH_MODE in CHAIN_MODES:
            # the FUN_10012da0 chain: estimator -> FUN_10013520 gain ->
            # FUN_10013cc0 cross-channel blend, the order FUN_10013dd0 runs.
            p3, corr = coherence_scalar(fw, COH_MODE)
            g = np.minimum(LEVEL_P4.get(int(level), 1.0) * t1f * corr[..., :CORING_BINS],
                           t2f)
            g = g * (1.0 - p3[..., None]) + p3[..., None]
            g = np.minimum(g, 1.0).astype(np.float32)
            g17 = np.ones(fw.shape[:-2] + (GRID, GRID), dtype=np.float32)
            g17[..., :CORING_ROWS, :] = g.reshape(g.shape[:-1]
                                                  + (CORING_ROWS, GRID))
            g17[..., CORING_ROWS:, :] = g17[..., GRID // 2 - 1::-1, :]
            f = cross_channel_blend(f * _from_centred(g17), radial_weight())
        else:
            gain17, p3 = dll_gem_coring(fw, COH_MODE, strength)
            f = f * _from_centred(gain17)
        p3_sum += float(p3.sum())
        p3_n += p3.size
        rec = sfft.irfft2(f, s=(TILE, TILE), axes=(-2, -1)).astype(np.float32)
        rec_out[:, r0:r1] = rec * win
        mout[:, r0:r1] = mean * (win ** 2)

    den = _fold(np.broadcast_to((win ** 2)[None, None],
                                (nh, nw, TILE, TILE)).astype(np.float64))
    den = np.maximum(den, 1e-9)
    for c in range(3):
        res = (_fold(rec_out[c]) + _fold(mout[c])) / den
        res = res[HOP:HOP + h, HOP:HOP + w]
        got = _from_density(res.astype(np.float32), white)
        if luts[c] is not None:
            lut, vmax = luts[c]
            got = np.interp(res.astype(np.float32), lut,
                            np.arange(vmax + 1, dtype=np.float32))
        if rgb.dtype == np.uint8:
            out[:, :, c] = np.clip(np.rint(got), 0, 255).astype(np.uint8)
        elif rgb.dtype == np.uint16:
            out[:, :, c] = np.clip(np.rint(got), 0, 65535).astype(np.uint16)
        else:
            out[:, :, c] = got.astype(rgb.dtype)
    if p3_n:
        info["floor"] = p3_sum / p3_n
    return out, info


def radial_band_power(gray: np.ndarray, lo: float, hi: float,
                      crop: int = 2000, y0: int | None = None,
                      x0: int | None = None) -> float:
    """Mean power in the radial frequency band ``lo..hi`` cycles per crop.

    The same measurement used on the Nikon Scan ladder, so native results can
    be compared to it directly.
    """
    h, w = gray.shape
    c = min(crop, h, w)
    y0 = (h - c) // 2 if y0 is None else y0
    x0 = (w - c) // 2 if x0 is None else x0
    a = gray[y0:y0 + c, x0:x0 + c].astype(np.float64)
    a -= a.mean()
    win = np.hanning(c)[:, None] * np.hanning(c)[None, :]
    f = sfft.fft2(a * win)
    p = f.real ** 2 + f.imag ** 2
    fy = np.fft.fftfreq(c) * c
    fx = np.fft.fftfreq(c) * c
    r = np.sqrt(fy[:, None] ** 2 + fx[None, :] ** 2)
    m = (r >= lo) & (r < hi)
    if not m.any():
        return float("nan")
    return float(p[m].mean())
