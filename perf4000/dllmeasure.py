"""The Nikon plugin's per-frame noise measurement, from the frame's own pixels.

Port of the DRAGNKL1.dll measurement chain that feeds the variance-stabilising
input LUT used by GEM (opcode 0x0a) and by the ROC level stage:

    FUN_1001a600  per-block record  (flag, level, noise, weight)
    FUN_100199e0  binning            -> 3 x 256 x 256 level-by-deviation stat
    FUN_10017140  stat               -> 3 x 256 noise table
    FUN_100176b0  noise(v) lookup    (linear interpolation over the clamped v)
    FUN_100183a0  inlut              LUT[v] = trapz(1 / (noise(v) * f9^2))

Verified against the live dumps of the 14:52-15:00 run (roc-re/live23/ and the
probe119 dumps): records exact with the 200-bin validity mask, stat exact
(0 of 196608 cells differ), noise table exact (0 of 768), inlut to 1e-6 of
its own value (float accumulation order; see roc-re/analysis/28_full_chain.py
and dll_measure.py).

What the DLL does that is NOT reproduced here: the per-channel scale f9.
It is (FUN_100183a0 asm 0x100183b6..0x10018408)

    f9   = n_int * (1/499) * sqrt(0.4 * ctx[0x2c])          (1/499 = 0x10059c84,
                                                             0.4 = 0x10069260)
    f9^2 = f32(f9 * f9)                                     stored f32

with ctx[0x2c] the block-magnitude max (FUN_1001a210: max over the 289 bins of
each channel's 20-byte record's +0xc float, divided by the per-channel grain
strength when the weighted variant runs) and n_int = table[ch][0], the
0x100bf520 3 x 289 float table FUN_10018010 fills at 0x10018340.  n_int is
NOT a histogram count: it is a row index (0..499) in the 289-column label
raster FUN_10017820 builds over the 500 x 289 magnitude histogram of the
"Measure 3x3 Freq vs Mag weighted" pass.  f9_from() below is the formula;
computing n_int needs FUN_10017820/FUN_10018010, which are not ported, so
frame_inlut still takes f9^2 as a parameter.  Live-measured f9^2: 1.06 /
1.06 / 1.19 (p119, ctx2c 13.01) and 1.90 / 2.37 / 2.34 (dbg23, ctx2c 17.74).
"""
from __future__ import annotations

import numpy as np

F32 = np.float32

#: The 16x16 analysis window of FUN_1001a600: (1/sqrt2) sin(pi(r+.5)/16) sin(pi(c+.5)/16)
W16 = (1.0 / np.sqrt(2.0)) * np.outer(
    np.sin(np.pi * (np.arange(16) + 0.5) / 16.0),
    np.sin(np.pi * (np.arange(16) + 0.5) / 16.0))

#: Centred 17x17 spectrum packing: index i is frequency (i + 8) mod 16.
IDX17 = np.array([(k + 8) % 16 for k in range(17)])

#: Validity mask of the 17x17 block spectrum, 200 of 289 bins.
#: DLL table 0x1005fd30 (the one the live measure pass actually used; the
#: mode-6 dpi<4000 branch of FUN_1000dca0 points at 0x1005eb10, 176 bins, but
#: the live records only match this 200-bin table exactly).
MASK_ZEROS = [0, 1, 8, 15, 16, 17, 25, 33, 74, 75, 76, 77, 78, 90, 91, 92, 93, 94,
              95, 96, 106, 107, 108, 109, 110, 111, 112, 113, 114, 123, 124, 125,
              126, 127, 128, 129, 130, 131, 136, 137, 140, 141, 142, 143, 144, 145,
              146, 147, 148, 151, 152, 157, 158, 159, 160, 161, 162, 163, 164, 165,
              174, 175, 176, 177, 178, 179, 180, 181, 182, 192, 193, 194, 195, 196,
              197, 198, 210, 211, 212, 213, 214, 255, 263, 271, 272, 273, 280, 287,
              288]


#: The other two mode-6 mask tables (FUN_1000dca0): dpi < 4000 uses 0x1005eb10
#: (70 zeros, 219 bins); dpi >= 4000 uses 0x1005f420 (33 zeros, 256 bins).
MASK_ZEROS_6_LO = [0, 1, 2, 8, 14, 15, 16, 17, 18, 25, 32, 33, 34, 50, 58, 59, 60,
                   74, 75, 76, 77, 78, 90, 91, 92, 93, 94, 95, 96, 106, 107, 108,
                   109, 110, 111, 112, 113, 114, 122, 123, 124, 125, 126, 127, 128,
                   129, 130, 131, 132, 136, 137, 142, 143, 144, 145, 146, 151, 152,
                   160, 161, 162, 178, 255, 263, 271, 272, 273, 280, 287, 288]
MASK_ZEROS_6_HI = [0, 1, 8, 15, 16, 17, 25, 33, 110, 126, 127, 128, 136, 137, 142,
                   143, 144, 145, 146, 151, 152, 160, 161, 162, 178, 255, 263, 271,
                   272, 273, 280, 287, 288]


def valid_mask(mode: int = 8, dpi: int = 0) -> np.ndarray:
    """(289,) bool: the bins the record's noise sum keeps.

    Always the 89-zero 0x1005fd30 table (MASK_ZEROS).  FUN_1000dca0 does
    read two other tables for mode 6/7 (0x1005f420 at dpi >= 4000,
    0x1005eb10 below), but the p119 record dump (a mode-6 run) matches the
    0x1005fd30 table EXACTLY - noise ratio 1.000000, std 0.000000 for all
    three channels - and neither mode-6 table comes close (noise 10-16%
    low with 0x1005f420, 6-10% low with 0x1005eb10).  So the mode-6
    tables are kept above only for reference: do not select them without
    a new dump that actually shows the DLL using one.
    """
    m = np.ones(289, dtype=bool)
    m[MASK_ZEROS] = False
    return m


def records(rgb: np.ndarray, block_step: int = 2,
            mask_mode: int = 8, dpi: int = 0) -> dict:
    """FUN_1001a600 over the frame's 16x16 blocks.

    ``rgb`` is HxWx3, uint16 (an 8-bit frame is scaled by 257 first so the
    measurement sees 16-bit code units like the DLL does).
    Blocks are taken on the DLL's grid: 16x16, every ``block_step`` blocks
    along both axes (the live measure pass records bx, by even only).

    Returns a dict of per-block arrays: flag (n,3) bool, level/noise (n,3),
    weight (n,), and the frame scalars the DLL keeps in ctx+0x30..0x48.
    """
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        raise ValueError("expected HxWx3 RGB")
    if rgb.dtype != np.uint16:
        raise ValueError("records() takes a uint16 frame")
    h, w = rgb.shape[:2]
    nbx, nby = w // 16, h // 16
    bxs = np.arange(0, nbx, block_step)
    bys = np.arange(0, nby, block_step)
    n = len(bxs) * len(bys)
    valid = valid_mask(mask_mode, dpi)
    flag = np.zeros((n, 3), dtype=bool)
    level = np.zeros((n, 3), dtype=np.float64)
    noise = np.zeros((n, 3), dtype=np.float64)
    weight = np.zeros(n, dtype=np.float64)
    pmax = 0.0
    pmin = 65535.0
    lo, hi = 327, 65207                      # 0.005 / 0.995 of 65535
    k = 0
    for by in bys:
        y0 = 16 * by
        for bx in bxs:
            x0 = 16 * bx
            b = rgb[y0:y0 + 16, x0:x0 + 16, :3].astype(np.float64).transpose(2, 0, 1)
            cnt = ((b <= lo) | (b >= hi)).reshape(3, -1).sum(-1)
            flag[k] = cnt <= 128
            mean = b.reshape(3, -1).sum(-1) / 256.0
            d = (b - mean[:, None, None]) * W16
            level[k] = mean + d.reshape(3, -1).sum(-1) / 256.0
            F = np.fft.fft2(d)
            G = F[:, IDX17, :][:, :, IDX17].copy()
            G[:, 8, 8] = 0.0
            g = G.reshape(3, 289)
            A, B, C = g[0][valid], g[1][valid], g[2][valid]
            AA = float((A.real ** 2 + A.imag ** 2).sum())
            BB = float((B.real ** 2 + B.imag ** 2).sum())
            CC = float((C.real ** 2 + C.imag ** 2).sum())
            BA = float((B.real * A.real + B.imag * A.imag).sum())
            CA = float((C.real * A.real + C.imag * A.imag).sum())
            BC = float((B.real * C.real + B.imag * C.imag).sum())
            BA = 1e-4 if BA == 0 else BA
            CA = 1e-4 if CA == 0 else CA
            BC = 1e-4 if BC == 0 else BC
            d0 = 1.0 / (2.0 * BC)
            d4 = CA * d0
            d0 = d0 * BA
            c8 = 1.0 / (2.0 * CA)
            cc8 = c8 * BC
            c8 = c8 * BA
            c0 = 1.0 / (2.0 * BA)
            c4 = c0 * BC
            c0 = c0 * CA
            # the clamps of FUN_1001a600 (.rdata 0.3 / 0.25 / 0.4 / 0.4 / 0.35 / 0.4)
            d4 = min(max(d4, 0.0), 0.30)
            d0 = min(max(d0, 0.0), 0.25)
            cc8 = min(max(cc8, 0.0), 0.40)
            c8 = min(max(c8, 0.0), 0.40)
            c4 = min(max(c4, 0.0), 0.35)
            c0 = min(max(c0, 0.0), 0.40)
            rA = (A * np.conj(A - (C * d0 + B * d4))).real
            rB = (B * np.conj(B - (C * c8 + A * cc8))).real
            rC = (C * np.conj(C - (A * c4 + B * c0))).real
            nv = float(valid.sum())
            noise[k] = [np.sqrt(np.maximum(r, 0.0)).sum() / nv for r in (rA, rB, rC)]
            tot = AA + BB + CC
            w = 0.0
            if tot > 0.0:
                coh = (CA + BC + BA) / tot
                if coh < 0.0:
                    w = 1.0
                elif 1.0 <= coh:
                    w = 0.0
                else:
                    w = 1.0 - np.sqrt(coh)
            weight[k] = w * w
            pmax = max(pmax, float(b.max()))
            pmin = min(pmin, float(b.min()))
            k += 1
    # FUN_1001a170 / 1001a1d0 range over the records the DLL actually wrote,
    # i.e. every block of the pass, NOT only the flagged ones: the p119 dump
    # has lmax 54937.164 = ctx+0x38, lmin 819.4839 = ctx+0x3c, nmax 24423.748
    # = ctx+0x40 over all written records, and the flagged-only lmin would be
    # 1264.68.  pmax/pmin stay over all pixels.
    ctx = {"pmax": pmax, "pmin": pmin,
           "lmax": float(level.max()), "lmin": float(level.min()),
           "nmax": float(noise.max())}
    # FUN_1001a170/1001a1d0 (max of level and noise) and the two means of
    # FUN_1001a210 -> ctx+0x44 / ctx+0x48.
    ctx[0x44] = 0.5 * (ctx["pmax"] + ctx["lmax"])
    ctx[0x48] = 0.5 * (ctx["pmin"] + ctx["lmin"])
    ctx[0x40] = ctx["nmax"]
    return {"flag": flag, "level": level, "noise": noise, "weight": weight,
            "ctx": ctx}


def stat(rec: dict) -> np.ndarray:
    """FUN_100199e0: 3 x 256 x 256 level-by-deviation stat, max-normalised."""
    ctx = rec["ctx"]
    inv44 = 1.0 / ((ctx[0x44] - ctx[0x48]) * float(np.float32(1.0 / 255.0)))
    inv40 = 1.0 / (ctx[0x40] * float(np.float32(1.0 / 255.0)))
    out = np.zeros((3, 256, 256), dtype=np.float32)
    for ch in range(3):
        m = rec["flag"][:, ch]
        if not m.any():
            continue
        X = (((rec["level"][m, ch] - ctx[0x48]) * inv44 + 0.5).astype(np.int32)) & 0xffff
        Y = (rec["noise"][m, ch] * inv40 + 0.5).astype(np.int32) & 0xffff
        np.add.at(out[ch], (Y, X), rec["weight"][m].astype(np.float32))
        mx = out[ch].max()
        if mx > 0:
            out[ch] /= mx
    return out


#: FUN_10017140, transcription of the disassembly (roc-re/analysis/17_f17140_model.py).
#: Bit-exact against the live stat->noise dumps (0 of 768 cells differ).
def noise_table(n2d: np.ndarray) -> np.ndarray:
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


def noise_at(noise: np.ndarray, ch: int, x: float,
             ctx40: float, ctx44: float, ctx48: float) -> float:
    """FUN_100176b0: the noise(v) lookup - clamp, 255-step interp, scale."""
    xc = min(max(x, ctx48), ctx44)
    t = 1.0 if ctx44 == ctx48 else 255.0 * (xc - ctx48) / (ctx44 - ctx48)
    i0 = int(t)
    i1 = min(i0 + 1, 255)
    frac = t - i0
    return ((float(noise[ch][i0]) * (1.0 - frac) + float(noise[ch][i1]) * frac)
            * float(np.float32(1.0 / 255.0)) * ctx40)


def f9(n_int: float, ctx2c: float) -> float:
    """FUN_100183a0's per-channel scale: n_int * (1/499) * sqrt(0.4 * ctx[0x2c]).

    ``n_int`` is table[ch][0] of the 3 x 289 table at 0x100bf520 (the row
    index FUN_10018010 finds for column 0, 0..499), ``ctx2c`` is the
    block-magnitude max of FUN_1001a210.  Both are DLL-side measurements the
    port does not compute yet.
    """
    return float(n_int) * float(np.float32(1.0 / 499.0)) * float(np.sqrt(
        np.float32(0.4) * np.float32(ctx2c)))


def f92(n_int, ctx2c) -> float:
    """f9^2 as the DLL stores it: f32(f9 * f9), per channel when given lists."""
    if np.ndim(n_int):
        return [float(np.float32(f9(a, b) ** 2)) for a, b in zip(n_int, ctx2c)]
    return float(np.float32(f9(n_int, ctx2c) ** 2))


def inlut(noise: np.ndarray, ctx: dict, f92=1.0,
          nval: int = 65536) -> np.ndarray:
    """FUN_100183a0: the variance-stabilising input LUT, per channel.

        f(v)   = 1 / (noise(v) * f9^2)          (1.0 where the product is 0)
        LUT[v] = 0.5*(f(v-1)+f(v)) + LUT[v-1],  LUT[0] = 0

    accumulation in float32 at every step, as the DLL does.  ``f92`` is the
    per-channel f9^2 (the DLL takes it from its magnitude histogram; 1.0 here).
    """
    ctx40, ctx44, ctx48 = ctx[0x40], ctx[0x44], ctx[0x48]
    out = np.zeros((3, nval), dtype=np.float32)
    f92v = [float(x) for x in f92] if np.ndim(f92) else [float(f92)] * 3
    for ch in range(3):
        f92 = f92v[ch]
        n = noise_at(noise, ch, 0.0, ctx40, ctx44, ctx48) * f92
        prev = float(np.float32(1.0 / n if n else 1.0))
        acc = 0.0
        for v in range(1, nval):
            n = noise_at(noise, ch, float(v), ctx40, ctx44, ctx48) * f92
            f = 1.0 if n == 0 else 1.0 / n
            acc = float(np.float32((prev + f) * 0.5 + acc))
            out[ch, v] = acc
            prev = float(np.float32(f))
    return out


def frame_inlut(rgb: np.ndarray, f92=1.0) -> tuple[np.ndarray, np.ndarray, dict]:
    """The whole chain for one frame: pixels -> noise table -> inlut.

    ``rgb`` is the frame the DLL would be given: uint16 (8-bit input is
    scaled by 257).  Returns (lut, noise_table, ctx).
    """
    if rgb.dtype != np.uint16:
        r16 = (rgb.astype(np.uint16) * 257) if rgb.dtype == np.uint8 \
            else rgb.astype(np.uint16)
    else:
        r16 = rgb
    rec = records(r16)
    st = stat(rec)
    nt = noise_table(st)
    return inlut(nt, rec["ctx"], f92), nt, rec["ctx"]
