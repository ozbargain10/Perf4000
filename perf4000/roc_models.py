"""DRAGNKL1.dll 4.0.3 Digital ROC chain, clean-room NumPy port.

Transcribed from the decompilation in roc-re (GEM-RE/tools/decomp_dragnkl1.c);
the same code as roc-re analysis/17_f17140_model.py,
analysis/32_opcode5_model.py, analysis/33_f16230_model.py and
analysis/34_roc_standalone.py (thetalkingdrum, feat/complete-roc-models),
with the __main__ blocks removed.  Stages:
  1. FUN_1001a070/1001a600 + FUN_100199e0: per-block records and 256x256 stat
  2. FUN_10017140: noise table
  3. FUN_100183a0: VST input LUT (inlut)
  4. opcodes 3-5: spectral whitening, grain-coherence crosstalk k6 (FUN_100192f0)
  5. opcode 6: VST thumbnail (4x/8x downsample, 5x5 median)
  6. FUN_10016e20 unmix, FUN_10016230 level LUTs, FUN_100156a0 apply

Validated against the live DLL dumps (roc-re live23/live24): stages 1-3 bit
exact, level LUT r~0.999 / MAE ~5/255.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np


# ---------------------------------------------------------------- analysis/17_f17140_model.py (lines 14-185)
import sys
import numpy as np

F32 = np.float32


def noise_table(n2d):
    nch = n2d.shape[0]
    out = np.zeros((nch, 256), dtype=np.float32)
    for ch in range(nch):
        T = n2d[ch].astype(np.float64)
        colsum = np.zeros(256, dtype=np.float64)
        total = 0.0
        for j in range(256):
            s = float(T[:, j].sum())
            colsum[j] = float(F32(s))     # fsts -> float32
            total += s                     # faddp of the extended sum
        first = 0
        while first < 256 and not (colsum[first] > 0):
            first += 1
        last = 255
        while last >= 0 and not (colsum[last] > 0):
            last -= 1
        lo = float(F32(0.1 * total * 0.5))       # fsts 0x18
        hi = float(F32(0.1 * total * 0.5 * 1.2))  # fstps 0x10
        left = [0] * 256
        right = [0] * 256
        if first <= last:
            for j in range(first, last + 1):
                X = colsum[j]
                Y = colsum[j]
                l = j
                r = j
                edi = 0
                ecx = 0
                # ---- 0x10017255 window state machine
                while True:
                    if l == first:
                        edi = 1
                    if r == last:
                        ecx = 1
                    if edi:
                        if ecx:
                            break                      # 0x10017375 -> 0x100173d5
                        # 0x1001731c: left done; grow right
                        if 0.9 * X >= Y:
                            pass                       # -> 17344
                        else:
                            if 1.1 * X > Y:            # 1732f -> 17370
                                ecx = 1
                                break
                        if Y > X:                      # 17344 -> 1735a
                            if Y <= X:                 # 1735a test 0x4100 jne 17375
                                if edi:
                                    break
                                continue
                            Y -= colsum[r]
                            r -= 1
                            ecx = 1
                            if not ecx:                # 17370 sets ecx=1 -> 17375
                                pass
                            break                      # edi=1 and ecx=1 -> store
                        r += 1
                        Y += colsum[r]
                        if ecx == 0:
                            continue
                        break
                    if ecx:
                        # 0x10017381: right done; grow left
                        if 0.9 * Y >= X:
                            pass
                        else:
                            if 1.1 * Y > X:
                                edi = 1
                                break
                        if X > Y:                      # 173a9 (jp when X > Y)
                            if X <= Y:
                                continue
                            X -= colsum[l]
                            l += 1
                            edi = 1
                            break
                        l -= 1
                        X += colsum[l]
                        continue
                    # ---- neither side done
                    if Y > X:
                        # 0x100172d7 left growth
                        l -= 1
                        X += colsum[l]
                        if X < lo:
                            continue          # 172fb: X<hi -> 17255
                        if X < hi:
                            edi = 1           # 172e9..172f4 -> 1731c
                            continue
                        # 172fb second half: X >= hi -> undo one step
                        X -= colsum[l]
                        l += 1
                        edi = 1
                        continue
                    else:
                        # 0x10017286 right growth
                        r += 1
                        Y += colsum[r]
                        if Y < lo:
                            if Y < hi:
                                continue
                            Y -= colsum[r]
                            r -= 1
                            ecx = 1
                            continue
                        if Y < hi:
                            ecx = 1
                            continue
                        Y -= colsum[r]
                        r -= 1
                        ecx = 1
                        continue
                left[j] = l
                right[j] = r
        # ---- 0x100173fc: marking pass
        label = np.zeros((256, 256), dtype=np.uint8)   # [row][col]
        mincol = 0xff
        minrow = 0
        maxcol = 0
        maxrow = 0
        if first <= last:
            for j in range(first, last + 1):
                l = left[j]
                r = right[j]
                S = 0.0
                for c in range(l, r + 1):
                    S += colsum[c]
                if l == first or r == last:
                    if 0.02 * total > S:
                        continue
                moment = 0.0
                for row in range(256):
                    v = float(T[row, l:r + 1].sum())
                    moment += row * v
                if S > 0:
                    eax = int(moment / S)
                    if eax == 0:
                        eax = 1
                else:
                    eax = 1
                label[eax, j] = 1
                if j < mincol:
                    mincol = j
                    minrow = eax
                if j > maxcol:
                    maxcol = j
                    maxrow = eax
        else:
            maxcol = 0
                # 0x10017542 with eax = maxcol(0)
        if maxcol < 0xff:
            for c in range(maxcol + 1, 256):
                label[maxrow, c] = 1
        if mincol >= 2:
            for c in range(0, mincol):
                label[minrow, c] = 1
        elif mincol > 0:
            label[minrow, 0] = 1
        # ---- 0x10017608 readout: first marked row per column
        for j in range(256):
            rows = np.nonzero(label[:, j])[0]
            if rows.size:
                out[ch, j] = np.float32(rows[0])
    return out



# ---------------------------------------------------------------- pr-talkingdrum/32_opcode5_model.py (lines 17-213)

from dataclasses import dataclass
from pathlib import Path

import numpy as np

BLOCK = 16
SIDE = 17
_AXIS = np.arange(SIDE) - BLOCK // 2
_WRAP = (np.arange(SIDE) + 8) % BLOCK
_RADIUS2 = (_AXIS[:, None] ** 2 + _AXIS[None, :] ** 2).ravel()
_RADIAL_ORDER = np.argsort(_RADIUS2, kind="stable")

# Exact mode-6 >=4000 dpi mask1 zero slots (0x1005f420)
_MODE6_HI_MASK1_ZEROS = [
    0, 1, 8, 15, 16, 17, 25, 33, 110, 126, 127, 128, 136, 137, 142, 143,
    144, 145, 146, 151, 152, 160, 161, 162, 178, 255, 263, 271, 272,
    273, 280, 287, 288,
]

# FUN_100127c0 exact 16x16 sine window (DAT_1032a620)
_SINE16 = np.sin(np.pi * (np.arange(BLOCK) + 0.5) / float(BLOCK))
W16 = (1.0 / np.sqrt(2.0)) * np.outer(_SINE16, _SINE16)

PAIRS = ((0, 1), (0, 2), (1, 2))  # (R,G), (R,B), (G,B)


@dataclass(frozen=True)
class ScannerProfile:
    name: str
    code: int
    mask1_lo: int   # < 4000 dpi
    mask2_lo: int
    mask1_hi: int   # >= 4000 dpi
    mask2_hi: int
    weight_floor: float = 0.31622777  # 1 / sqrt(10)
    shadow_lift: float = 0.0
    local_scale: tuple[float, float, float] = (1.0, 1.0, 1.0)


SCANNER_PROFILES: dict[str, ScannerProfile] = {
    "LS-4000": ScannerProfile("SUPER COOLSCAN 4000 ED", 6, 176, 248, 256, 276),
    "LS-IV":   ScannerProfile("COOLSCAN IV ED",         7, 176, 248, 256, 276),
    "LS-8000": ScannerProfile("SUPER COOLSCAN 8000 ED", 8, 200, 264, 200, 232),
    "LS-9000": ScannerProfile("SUPER COOLSCAN 9000 ED", 14, 200, 264, 200, 232),
    "LS-5000": ScannerProfile("SUPER COOLSCAN 5000 ED", 12, 136, 208, 204, 216),
    "LS-V":    ScannerProfile("COOLSCAN V ED",          13, 136, 208, 204, 216),
}


def frequency_masks(profile: ScannerProfile, dpi: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (mask1, mask2) boolean masks of shape (289,) in row-major 17x17 order."""
    if profile.code in (6, 7) and dpi >= 4000:
        m1 = np.ones(SIDE * SIDE, dtype=bool)
        m1[_MODE6_HI_MASK1_ZEROS] = False
        m2 = np.zeros(SIDE * SIDE, dtype=bool)
        m2[_RADIAL_ORDER[SIDE * SIDE - profile.mask2_hi :]] = True
        return m1, m2
    n1 = profile.mask1_hi if dpi >= 4000 else profile.mask1_lo
    n2 = profile.mask2_hi if dpi >= 4000 else profile.mask2_lo
    m1 = np.zeros(SIDE * SIDE, dtype=bool)
    m2 = np.zeros(SIDE * SIDE, dtype=bool)
    m1[_RADIAL_ORDER[SIDE * SIDE - n1 :]] = True
    m2[_RADIAL_ORDER[SIDE * SIDE - n2 :]] = True
    return m1, m2


def block_level_and_spectrum(blocks: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """FUN_10012980 + FUN_1001b620: per-block level (N, 3) and centred 17x17 FFT (N, 3, 17, 17)."""
    mean = blocks.sum(axis=(-2, -1)) / 256.0
    d = (blocks - mean[..., None, None]) * W16
    level = mean + d.sum(axis=(-2, -1)) / 256.0
    F = np.fft.fft2(d)
    G = F[..., _WRAP, :][..., :, _WRAP].copy()
    G[..., 8, 8] = 0.0
    return level, G


def _local_mean_3x3(G: np.ndarray) -> np.ndarray:
    """3x3 neighbourhood mean magnitude over the periodic 17x17 FFT grid."""
    mag = np.abs(G)
    idx = np.arange(-1, SIDE + 1) % BLOCK
    pad = mag[..., idx, :][..., :, idx]
    total = sum(pad[..., dy : dy + SIDE, dx : dx + SIDE] for dy in range(3) for dx in range(3))
    return total / 9.0


def _lower_envelope_ridge(local_mag: np.ndarray, mask1_rank: np.ndarray) -> np.ndarray:
    """Lower-envelope grain-ridge tracking (0x10017820 / 0x10018010) in radial rank order."""
    root = np.sqrt(np.maximum(local_mag, 0.0))
    top = max(float(np.percentile(root[:, mask1_rank], 99.0)) * 1.5, 1e-6)
    bins_n = 500
    step = top / bins_n
    b = np.minimum((root / step).astype(int), bins_n - 1)
    ranks = root.shape[1]
    hist = np.bincount((b + np.arange(ranks) * bins_n).ravel(), minlength=ranks * bins_n).reshape(ranks, bins_n).astype(np.float64)
    hist[:, -1] = 0.0
    r_half = 12
    cum = np.cumsum(np.pad(hist, ((r_half + 1, r_half), (0, 0)), mode="edge"), axis=0)
    hist = cum[2 * r_half + 1 :] - cum[: -2 * r_half - 1]
    k = np.exp(-0.5 * (np.arange(-24, 25) / 8.0) ** 2)
    hist = np.stack([np.convolve(row, k, mode="same") for row in hist])
    peak = np.zeros(hist.shape, dtype=bool)
    peak[:, 1:-1] = (hist[:, 1:-1] >= hist[:, :-2]) & (hist[:, 1:-1] > hist[:, 2:])
    peak &= hist >= 0.5 * hist.max(axis=1, keepdims=True)
    ridge = (np.where(peak.any(axis=1), peak.argmax(axis=1), hist.argmax(axis=1)) + 0.5) * step
    rank_idx = np.arange(ranks, dtype=np.float64)
    line = np.polyval(np.polyfit(rank_idx[mask1_rank], ridge[mask1_rank], 1), rank_idx)
    return np.where(mask1_rank, 0.5 * (ridge + line), ridge) ** 2


def estimate_crosstalk(
    blocks_vst: np.ndarray,
    profile: ScannerProfile = SCANNER_PROFILES["LS-4000"],
    dpi: float = 4000.0,
) -> tuple[np.ndarray, float, tuple[float, float, float], float]:
    """Run Opcodes 3-5 on (N, 3, 16, 16) VST-warped blocks.

    Returns (k6, S, (R_RG, R_RB, R_GB), m_med).
    k6 is in DRAGNKL1 cyclic order [k_RG, k_BR, k_GB, k_GR, k_RB, k_BG].
    """
    mask1, mask2 = frequency_masks(profile, dpi)
    mask1_rank = mask1[_RADIAL_ORDER]
    mask2_rank = mask2[_RADIAL_ORDER]

    # LUT-space block-mean range d_c = max_c - min_c (ctx+0x7c..0x88)
    bmean = blocks_vst.mean(axis=(-2, -1))
    d_range = bmean.max(axis=0) - bmean.min(axis=0)

    _, G = block_level_and_spectrum(blocks_vst)
    local = _local_mean_3x3(G).reshape(blocks_vst.shape[0], 3, -1)[:, :, _RADIAL_ORDER]

    # Opcodes 3-4: spectral whitening weights (ctx+0x9c)
    weights = np.empty((3, SIDE * SIDE), dtype=np.float64)
    for c in range(3):
        ridge = _lower_envelope_ridge(local[:, c], mask1_rank)
        g0 = float(np.median(ridge[mask1_rank]))
        weights[c] = g0 / np.maximum(ridge, profile.weight_floor * g0)

    # Opcode 5: whitened spectra
    G_rank = G.reshape(blocks_vst.shape[0], 3, -1)[:, :, _RADIAL_ORDER]
    mag = np.abs(G_rank)
    m = mag * weights[None, :, :]
    m_med = float(np.median(m[:, :, mask1_rank]))

    # 0x100194b0: block flatness weight w
    n2 = float(mask2_rank.sum())
    w_flat = 3.0 * n2 / (0.75 * n2 + (m[:, :, mask2_rank] ** 2).sum(axis=(1, 2)))

    # 0x100195b0: phase coherence R_ij
    m1 = m[:, :, mask1_rank]
    phase = G_rank[:, :, mask1_rank] / np.maximum(mag[:, :, mask1_rank], 1e-30)
    q = m1 / (1.0 + m1 * m1)

    R = np.zeros(3, dtype=np.float64)
    for idx, (i, j) in enumerate(PAIRS):
        p = w_flat[:, None] * q[:, i] * q[:, j]
        den = float(p.sum())
        if den > 0.0:
            R[idx] = float((p * (phase[:, i] * phase[:, j].conj()).real).sum()) / den

    # 0x100192f0: safety switch and dynamic-range split
    S = float(R.sum())
    gain = 0.5 if S < 1.5 else (0.25 if S < 2.0 else 0.0)

    def _k(r_val: float, i: int, j: int) -> float:
        denom = d_range[i] + d_range[j]
        return gain * r_val * d_range[i] / denom if denom > 0.0 else 0.0

    k6 = np.array([
        _k(R[0], 0, 1),
        _k(R[1], 2, 0),
        _k(R[2], 1, 2),
        _k(R[0], 1, 0),
        _k(R[1], 0, 2),
        _k(R[2], 2, 1),
    ], dtype=np.float64)
    return k6, S, (float(R[0]), float(R[1]), float(R[2])), m_med


def unmix_vst(y: np.ndarray, k6: np.ndarray, slider: float = 5.0) -> np.ndarray:
    """FUN_10016830 / FUN_10016e20: 3x3 unmix on (3, ...) VST-domain array.

    slider in 1..10 maps to gain s = slider / 5.0 (0.2..2.0); slider=0 -> s=0.
    """
    s = float(slider) / 5.0
    k0, k1, k2, k3, k4, k5 = k6 * s
    nR = 1.0 / np.sqrt(max(1.0 - k4 * k4 - k0 * k0, 0.35))
    nG = 1.0 / np.sqrt(max(1.0 - k3 * k3 - k2 * k2, 0.35))
    nB = 1.0 / np.sqrt(max(1.0 - k5 * k5 - k1 * k1, 0.35))
    out = np.empty_like(y, dtype=np.float64)
    out[0] = (y[0] - k4 * y[2] - k0 * y[1]) * nR
    out[1] = (y[1] - k3 * y[0] - k2 * y[2]) * nG
    out[2] = (y[2] - k5 * y[1] - k1 * y[0]) * nB
    return out



# ---------------------------------------------------------------- pr-talkingdrum/33_f16230_model.py (lines 20-247)

from pathlib import Path

import numpy as np


def local_color_curves(
    thumb01: np.ndarray,
    local_scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> np.ndarray:
    """0x10021b90: gradient-ratio tone matching with priors (R=0.0, G=-0.2, B=+0.6).

    Returns (3, 256) float64 curves in [0, 1].
    """
    priors = (0.0, -0.2, 0.6)
    other_pairs = ((1, 2), (0, 2), (1, 0))

    gx = np.zeros_like(thumb01)
    gy = np.zeros_like(thumb01)
    gx[:, :, 1:-1] = 0.5 * (thumb01[:, :, 2:] - thumb01[:, :, :-2])
    gy[:, 1:-1, :] = 0.5 * (thumb01[:, 2:, :] - thumb01[:, :-2, :])
    gmag = np.sqrt(gx * gx + gy * gy)

    # Scale-normalized intensity u_c = (c - min_c) / ((E[c^2]/E[c]) - min_c)
    u = np.zeros_like(thumb01)
    cdfs = np.zeros((3, 256), dtype=np.float64)
    for c in range(3):
        p = thumb01[c]
        mn = float(p.min())
        e1 = float(p.mean())
        e2 = float((p * p).mean())
        denom = (e2 / max(e1, 1e-9)) - mn
        u[c] = np.clip((p - mn) / max(denom, 1e-9), 0.0, 10.0)
        h_c, _ = np.histogram(np.clip(p * 255.0, 0.0, 255.0), bins=256, range=(0.0, 256.0))
        cdfs[c] = np.cumsum(h_c) / max(float(h_c.sum()), 1.0)

    curves = np.zeros((3, 256), dtype=np.float64)
    ys = np.arange(257, dtype=np.float64)[:, None]

    for c in range(3):
        hist = np.zeros((257, 256), dtype=np.float64)
        x_bin = np.clip((thumb01[c] * 255.0 + 0.5).astype(np.int32), 0, 255)
        uA, gxA, gyA, mA = u[c], gx[c], gy[c], gmag[c]
        for o in other_pairs[c]:
            uB, gxB, gyB, mB = u[o], gx[o], gy[o], gmag[o]
            dot = gxA * gxB + gyA * gyB
            ok = (uA > 0.0) & (uB > 0.0) & (dot > 0.0) & (mA > 1e-7) & (mB > 1e-7)
            if not np.any(ok):
                continue
            cos_t = dot[ok] / (mA[ok] * mB[ok])
            u_rat = np.minimum(uA[ok], uB[ok]) / np.maximum(uA[ok], uB[ok])
            w = u_rat * cos_t * np.power(mA[ok] * mB[ok], 0.25)
            ratio = np.power(mB[ok] / mA[ok], 2.0 / 3.0)
            y_bin = np.clip((ratio * 128.0 + 0.5).astype(np.int32), 0, 256)
            np.add.at(hist, (y_bin, x_bin[ok]), w)

        # Asymmetric per-channel prior weighting (0x10022440)
        y_target = 128.0 * (1.0 + priors[c] * (cdfs[c] - 0.5))
        prior_w = np.maximum(1.0 - ((y_target[None, :] - ys) / 256.0) ** 2, 0.1)
        hist *= prior_w

        col_sum = hist.sum(axis=0)
        slope = np.where(col_sum > 1e-12, (hist * (ys / 128.0)).sum(axis=0) / np.maximum(col_sum, 1e-12), 1.0)
        k_sm = np.ones(9, dtype=np.float64) / 9.0
        slope = np.convolve(np.pad(slope, 4, mode="edge"), k_sm, mode="valid")
        integ = np.cumsum(slope)
        integ = (integ - integ[0]) / max(integ[-1] - integ[0], 1e-9)
        curves[c] = integ * local_scale[c] * float(slope.mean())

    curves /= max(float(curves[:, -1].max()), 1e-9)
    return curves


def apply_256_curves(thumb01: np.ndarray, curves: np.ndarray) -> np.ndarray:
    """0x10015300: apply (3, 256) curves to (3, H, W) thumbnail in [0, 1]."""
    out = np.empty_like(thumb01)
    for c in range(3):
        pos = np.clip(thumb01[c], 0.0, 1.0) * 255.0
        i0 = np.floor(pos).astype(np.int32)
        i1 = np.minimum(i0 + 1, 255)
        f = pos - i0
        out[c] = curves[c][i0] * (1.0 - f) + curves[c][i1] * f
    return out


def align_rb_to_green(thumb01: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """0x10020e30: 6th-power neutral-weighted highlight/shadow alignment (gain in [0.75, 1.25])."""
    bins = np.clip((thumb01 * 511.0 + 0.5).astype(np.int32), 0, 511) + 64
    cdfs = np.zeros((3, 1024), dtype=np.float64)
    for c in range(3):
        h = np.bincount(bins[c].ravel(), minlength=1024).astype(np.float64)
        cdfs[c] = np.cumsum(h) / max(float(h.sum()), 1.0)

    cR, cG, cB = cdfs[0][bins[0]], cdfs[1][bins[1]], cdfs[2][bins[2]]
    qR, qG, qB = 1.0 - cR, 1.0 - cG, 1.0 - cB

    w_hi = (
        np.minimum(cR, cG) ** 3 * np.minimum(cR, cB) * (cR ** 2),
        np.minimum(cG, cR) ** 3 * np.minimum(cG, cB) * (cG ** 2),
        np.minimum(cB, cG) ** 3 * np.minimum(cB, cR) * (cB ** 2),
    )
    w_lo = (
        np.minimum(qR, qG) ** 3 * np.minimum(qR, qB) * (qR ** 2),
        np.minimum(qG, qR) ** 3 * np.minimum(qG, qB) * (qG ** 2),
        np.minimum(qB, qG) ** 3 * np.minimum(qB, qR) * (qB ** 2),
    )

    hi = np.zeros(3, dtype=np.float64)
    lo = np.zeros(3, dtype=np.float64)
    for c in range(3):
        b_f = bins[c].astype(np.float64)
        s_hi = float(w_hi[c].sum())
        s_lo = float(w_lo[c].sum())
        hi[c] = float((b_f * w_hi[c]).sum()) / s_hi if s_hi > 1e-12 else 575.0
        lo[c] = float((b_f * w_lo[c]).sum()) / s_lo if s_lo > 1e-12 else 64.0

    gains = np.ones(3, dtype=np.float64)
    offsets = np.zeros(3, dtype=np.float64)
    g_span = max(hi[1] - lo[1], 1.0)
    for c in (0, 2):
        c_span = max(hi[c] - lo[c], 1.0)
        gains[c] = float(np.clip(g_span / c_span, 0.75, 1.25))
        offsets[c] = lo[1] - gains[c] * lo[c]

    grid = np.arange(1024, dtype=np.float64)
    aligned_cdfs = np.zeros((3, 1024), dtype=np.float64)
    aligned_cdfs[1] = cdfs[1]
    for c in (0, 2):
        src = np.clip((grid - offsets[c]) / gains[c], 0.0, 1023.0)
        aligned_cdfs[c] = np.interp(src, grid, cdfs[c])
    return gains, offsets, aligned_cdfs


def damped_leveling_curves(aligned_cdfs: np.ndarray) -> np.ndarray:
    """0x10021610 / 0x10021940: damped shared luma equalization + per-channel toe/shoulder."""
    luma_cdf = 0.36 * aligned_cdfs[0] + 0.46 * aligned_cdfs[1] + 0.18 * aligned_cdfs[2]
    h = np.maximum(np.diff(luma_cdf, prepend=0.0), 0.0)
    h1 = np.sqrt(h)
    h2 = np.power(h, 0.2)
    h1 /= max(float(h1.sum()), 1e-12)
    h2 /= max(float(h2.sum()), 1e-12)
    h_damp = np.minimum(h1, h2)

    box = np.ones(41, dtype=np.float64) / 41.0
    h_smooth = np.convolve(np.pad(h_damp, 20, mode="edge"), box, mode="valid")
    master = np.cumsum(h_smooth)
    master = (master - master[0]) / max(master[-1] - master[0], 1e-12)

    def _endpoints(cdf: np.ndarray) -> tuple[int, int]:
        lo_i = int(np.searchsorted(cdf, 0.002))
        hi_i = int(np.searchsorted(cdf, 0.998))
        return max(lo_i, 0), min(max(hi_i, lo_i + 1), 1023)

    s_lo, s_hi = _endpoints(luma_cdf)
    curves = np.zeros((3, 1024), dtype=np.float64)
    grid = np.arange(1024, dtype=np.float64)

    for c in range(3):
        c_lo, c_hi = _endpoints(aligned_cdfs[c])
        b_lo = min(0.8 * c_lo + 0.2 * s_lo, 64.0 + (35.0 / 256.0) * 511.0)
        b_hi = max(0.8 * c_hi + 0.2 * s_hi, 64.0 + (221.0 / 256.0) * 511.0)
        t_lo = float(np.interp(b_lo, grid, master))
        t_hi = float(np.interp(b_hi, grid, master))
        u = np.clip((master - t_lo) / max(t_hi - t_lo, 1e-9), 0.0, 1.0)
        y = u.copy()
        toe = u < 0.05
        sh = u > 0.95
        if np.any(toe):
            z = u[toe] / 0.05
            y[toe] = 0.05 * (2.0 * z - z * z) * 0.5 + 0.5 * u[toe]
        if np.any(sh):
            z = (1.0 - u[sh]) / 0.05
            y[sh] = 1.0 - (0.05 * (2.0 * z - z * z) * 0.5 + 0.5 * (1.0 - u[sh]))
        curves[c] = np.clip(y, 0.0, 1.0)
    return curves


def build_level_luts(
    ref_vst: np.ndarray,
    local_scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
    shadow_lift: float = 0.0,
    maxval: int = 65535,
) -> tuple[np.ndarray, float, float]:
    """FUN_10016230: build (luts[3, maxval+1], min_all, max_all) from (3, H, W) VST reference."""
    min_all = float(ref_vst.min())
    max_all = float(ref_vst.max())
    span = max(max_all - min_all, 1e-9)
    thumb01 = np.clip((ref_vst - min_all) / span, 0.0, 1.0)

    lc_curves = local_color_curves(thumb01, local_scale)
    thumb_lc = apply_256_curves(thumb01, lc_curves)
    gains, offsets, aligned_cdfs = align_rb_to_green(thumb_lc)
    lvl_curves = damped_leveling_curves(aligned_cdfs)

    n_entries = maxval + 1
    x01 = np.linspace(0.0, 1.0, n_entries, dtype=np.float64)
    grid256 = np.linspace(0.0, 1.0, 256, dtype=np.float64)
    grid1024 = np.arange(1024, dtype=np.float64)
    luts = np.zeros((3, n_entries), dtype=np.float32)

    for c in range(3):
        y1 = np.interp(x01, grid256, lc_curves[c])
        bin_pos = np.clip(gains[c] * (y1 * 511.0 + 64.0) + offsets[c], 0.0, 1023.0)
        y2 = np.interp(bin_pos, grid1024, lvl_curves[c])
        if shadow_lift > 0.0:
            y3 = (1.0 - shadow_lift) * y2 + shadow_lift - shadow_lift * np.maximum(1.0 - y2 / (2.0 * shadow_lift), 0.0) ** 2
        else:
            y3 = y2
        luts[c] = np.clip(y3 * maxval, 0.0, float(maxval)).astype(np.float32)
    return luts, min_all, max_all


def apply_level_luts(
    unmixed_vst: np.ndarray, luts: np.ndarray, min_all: float, max_all: float
) -> np.ndarray:
    """FUN_100156a0: rescale unmixed VST (3, ...) by [min_all, max_all] and interpolate LUTs."""
    maxval = luts.shape[1] - 1
    span = max(max_all - min_all, 1e-9)
    idx = np.clip((unmixed_vst - min_all) * (float(maxval) / span), 0.0, float(maxval))
    i0 = np.floor(idx).astype(np.int32)
    i1 = np.minimum(i0 + 1, maxval)
    f = idx - i0
    out = np.empty_like(unmixed_vst, dtype=np.float64)
    for c in range(3):
        out[c] = luts[c][i0[c]] * (1.0 - f[c]) + luts[c][i1[c]] * f[c]
    return out



# ---------------------------------------------------------------- pr-talkingdrum/34_roc_standalone.py (lines 19-243)

from dataclasses import dataclass
import importlib.util
from pathlib import Path
from typing import Optional

import numpy as np

F32 = np.float32
BLOCK = 16


import sys as _sys

# the three model files are concatenated into this module, so the names the
# helpers call through point at the module itself
_m17 = _m32 = _m33 = _sys.modules[__name__]


def extract_blocks(img_u16: np.ndarray, max_blocks: int = 1024) -> np.ndarray:
    """Power-of-2 strided 16x16 native 1:1 blocks as (N, 3, 16, 16) float64."""
    h, w, _ = img_u16.shape
    nby, nbx = h // BLOCK, w // BLOCK
    total = nby * nbx
    stride = 1
    while total // (stride * stride) > max_blocks:
        stride *= 2
    ys = np.arange(0, nby, stride) * BLOCK
    xs = np.arange(0, nbx, stride) * BLOCK
    blocks = np.empty((len(ys) * len(xs), 3, BLOCK, BLOCK), dtype=np.float64)
    idx = 0
    for y in ys:
        for x in xs:
            blocks[idx] = np.moveaxis(img_u16[y : y + BLOCK, x : x + BLOCK, :], 2, 0)
            idx += 1
    return blocks


def opcode0_records(
    blocks: np.ndarray, mask1: np.ndarray, maxval: int = 65535
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """FUN_1001a070 + FUN_1001a600: (valid, level, noise, weight) per block."""
    lo, hi = int(maxval * 0.005), int(maxval * 0.995)
    bad = ((blocks <= lo) | (blocks >= hi)).reshape(blocks.shape[0], 3, -1).sum(axis=-1)
    valid = bad <= int(0.5 * BLOCK * BLOCK)

    level, G = _m32.block_level_and_spectrum(blocks)
    nb = blocks.shape[0]
    Gf = G.reshape(nb, 3, -1)[:, :, mask1]
    A, B, C = Gf[:, 0], Gf[:, 1], Gf[:, 2]

    AA = (A.real ** 2 + A.imag ** 2).sum(axis=1)
    BB = (B.real ** 2 + B.imag ** 2).sum(axis=1)
    CC = (C.real ** 2 + C.imag ** 2).sum(axis=1)
    BA = (B.real * A.real + B.imag * A.imag).sum(axis=1)
    CA = (C.real * A.real + C.imag * A.imag).sum(axis=1)
    BC = (B.real * C.real + B.imag * C.imag).sum(axis=1)

    BA = np.where(BA == 0.0, 1e-4, BA)
    CA = np.where(CA == 0.0, 1e-4, CA)
    BC = np.where(BC == 0.0, 1e-4, BC)

    d4 = np.clip(CA / (2.0 * BC), 0.0, 0.30)
    d0 = np.clip(BA / (2.0 * BC), 0.0, 0.25)
    cc = np.clip(BC / (2.0 * CA), 0.0, 0.40)
    c8 = np.clip(BA / (2.0 * CA), 0.0, 0.40)
    c4 = np.clip(BC / (2.0 * BA), 0.0, 0.35)
    c0 = np.clip(CA / (2.0 * BA), 0.0, 0.40)

    rA = (A * np.conj(A - (C * d0[:, None] + B * d4[:, None]))).real
    rB = (B * np.conj(B - (C * c8[:, None] + A * cc[:, None]))).real
    rC = (C * np.conj(C - (A * c4[:, None] + B * c0[:, None]))).real

    nvalid = float(mask1.sum())
    noise = np.stack([np.sqrt(np.maximum(r, 0.0)).sum(axis=1) / nvalid for r in (rA, rB, rC)], axis=1)

    tot = AA + BB + CC
    coh = np.divide(CA + BC + BA, tot, out=np.zeros_like(tot), where=tot > 0.0)
    w = np.where(tot <= 0.0, 0.0, np.where(coh < 0.0, 1.0, np.where(coh >= 1.0, 0.0, 1.0 - np.sqrt(np.maximum(coh, 0.0)))))
    return valid, level, noise, w * w


def bin_stat_2d(
    valid: np.ndarray,
    level: np.ndarray,
    noise: np.ndarray,
    weight: np.ndarray,
    ctx40: Optional[float] = None,
    ctx44: Optional[float] = None,
    ctx48: Optional[float] = None,
) -> tuple[np.ndarray, float, float, float]:
    """FUN_100199e0: 3 x 256 x 256 normalized level-by-deviation statistic."""
    k, c = np.nonzero(valid)
    if k.size == 0:
        raise ValueError("No valid blocks for grain calibration")
    if ctx48 is None:
        ctx48 = float(level[k, c].min())
    if ctx44 is None:
        ctx44 = float(level[k, c].max())
    if ctx40 is None:
        ctx40 = max(float(np.percentile(noise[k, c], 99.5)), 1e-3)

    inv44 = 1.0 / (max(ctx44 - ctx48, 1e-6) * (1.0 / 255.0))
    inv40 = 1.0 / (max(ctx40, 1e-6) * (1.0 / 255.0))
    stat = np.zeros((3, 256, 256), dtype=np.float32)
    X = np.clip((((level[k, c] - ctx48) * inv44 + 0.5).astype(np.int32)) & 0xFFFF, 0, 255)
    Y = np.clip(((noise[k, c] * inv40 + 0.5).astype(np.int32)) & 0xFFFF, 0, 255)
    np.add.at(stat, (c, Y, X), weight[k].astype(np.float32))
    for ch in range(3):
        m = stat[ch].max()
        if m > 0:
            stat[ch] /= m
    return stat, ctx40, ctx44, ctx48


def build_inlut_x87(
    noise: np.ndarray,
    ctx40: float,
    ctx44: float,
    ctx48: float,
    f9_scales: tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> np.ndarray:
    """FUN_100183a0: exact float32-trapezoid VST input LUT (3, 65536)."""
    inv255 = float(F32(1.0 / 255.0))
    out = np.zeros((3, 65536), dtype=np.float32)
    span = max(ctx44 - ctx48, 1e-9)
    for ch in range(3):
        f92 = float(F32(f9_scales[ch] * f9_scales[ch]))
        row = noise[ch].astype(np.float64)

        def noise_at(x: float) -> float:
            xc = min(max(x, ctx48), ctx44)
            t = 1.0 if ctx44 == ctx48 else 255.0 * (xc - ctx48) / span
            i0 = int(t)
            i1 = min(i0 + 1, 255)
            frac = t - i0
            return (row[i0] * (1.0 - frac) + row[i1] * frac) * inv255 * ctx40

        n0 = noise_at(0.0) * f92
        prev = float(F32(1.0 / n0 if n0 else 1.0))
        acc = 0.0
        for v in range(1, 65536):
            n = noise_at(float(v)) * f92
            f = 1.0 if n == 0.0 else 1.0 / n
            acc = float(F32((prev + f) * 0.5 + acc))
            out[ch, v] = acc
            prev = float(F32(f))
    return out


def _median_5x5(plane: np.ndarray) -> np.ndarray:
    pad = np.pad(plane, 2, mode="edge")
    h, w = plane.shape
    patches = np.empty((25, h, w), dtype=plane.dtype)
    n = 0
    for dy in range(5):
        for dx in range(5):
            patches[n] = pad[dy : dy + h, dx : dx + w]
            n += 1
    return np.partition(patches, 12, axis=0)[12]


def build_thumbnail(img_u16: np.ndarray, inlut: np.ndarray, dpi: float) -> np.ndarray:
    """Opcode 6 (0x1000ef75 + 0x10018fd0): VST-warped 4x/8x downscale + 5x5 median."""
    factor = 8 if dpi >= 4000 else 4
    h, w, _ = img_u16.shape
    th, tw = max(h // factor, 8), max(w // factor, 8)
    crop = img_u16[: th * factor, : tw * factor, :]
    planes = np.empty((3, th, tw), dtype=np.float64)
    for c in range(3):
        vst = inlut[c][crop[:, :, c]].astype(np.float64)
        down = vst.reshape(th, factor, tw, factor).mean(axis=(1, 3))
        planes[c] = _median_5x5(down)
    return planes


@dataclass
class RocResult:
    output_u16: np.ndarray
    S: float
    R: tuple[float, float, float]
    k6: np.ndarray
    m_med: float
    min_all: float
    max_all: float


def run_roc(
    img_u16: np.ndarray,
    slider: float = 5.0,
    scanner: str = "LS-4000",
    dpi: float = 4000.0,
) -> RocResult:
    """Run standalone pure-Python Digital ROC on an (H, W, 3) uint16 gamma-2.2 image."""
    profile = _m32.SCANNER_PROFILES[scanner]
    mask1, _ = _m32.frequency_masks(profile, dpi)

    blocks = extract_blocks(img_u16)
    valid, level, noise, weight = opcode0_records(blocks, mask1)
    stat, ctx40, ctx44, ctx48 = bin_stat_2d(valid, level, noise, weight)
    noise_tab = _m17.noise_table(stat)
    inlut = build_inlut_x87(noise_tab, ctx40, ctx44, ctx48)

    b_int = np.clip(blocks.astype(np.int64), 0, 65535)
    warped_blocks = np.stack([inlut[c][b_int[:, c]] for c in range(3)], axis=1).astype(np.float64)
    k6, S, R, m_med = _m32.estimate_crosstalk(warped_blocks, profile, dpi)

    thumb = build_thumbnail(img_u16, inlut, dpi)
    thumb_unmixed = _m32.unmix_vst(thumb, k6, slider=slider)
    level_luts, min_all, max_all = _m33.build_level_luts(thumb_unmixed, profile.local_scale, profile.shadow_lift)

    vst_full = np.stack([inlut[c][img_u16[:, :, c]] for c in range(3)], axis=0).astype(np.float64)
    unmixed_full = _m32.unmix_vst(vst_full, k6, slider=slider)
    leveled = _m33.apply_level_luts(unmixed_full, level_luts, min_all, max_all)
    out_u16 = np.clip(np.rint(np.moveaxis(leveled, 0, 2)), 0, 65535).astype(np.uint16)
    return RocResult(out_u16, S, R, k6, m_med, min_all, max_all)


