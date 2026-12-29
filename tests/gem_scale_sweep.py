"""Sweep a single spectrum-magnitude scale k on the DLL coring (mode 6) and
see whether the measured slider strengths (0.60/0.40/0.20/0.05) reproduce the
Nikon ladder once the magnitudes the coring reads are scaled by k."""
import sys
import numpy as np
import tifffile

sys.path.insert(0, '.')
from nkfilm import gem

K = [1.0]


def scaled_coring(spec, mode=6, strength=0.0):
    GRID, CORING_ROWS = gem.GRID, gem.CORING_ROWS
    k = np.arange(GRID) - (GRID // 2)
    w17 = (1.0 / (1.0 + (gem.RADIAL_K ** 2) * (k[:, None] ** 2 + k[None, :] ** 2))).astype(np.float32)
    w17[GRID // 2, GRID // 2] = 0.0
    w = w17[:CORING_ROWS]
    sum_w = float(w.sum())
    t1, t2 = gem._radial_gain_tables(1.0)
    t1 = t1[:CORING_ROWS].reshape(-1)
    t2 = t2[:CORING_ROWS].reshape(-1)
    re17, im17 = gem._centred_parts(spec)
    r0, i0 = re17[0][..., :CORING_ROWS, :], im17[0][..., :CORING_ROWS, :]
    r1, i1 = re17[1][..., :CORING_ROWS, :], im17[1][..., :CORING_ROWS, :]
    r2, i2 = re17[2][..., :CORING_ROWS, :], im17[2][..., :CORING_ROWS, :]
    mA = np.sqrt(r0 * r0 + i0 * i0)
    mB = np.sqrt(r1 * r1 + i1 * i1)
    mC = np.sqrt(r2 * r2 + i2 * i2)
    dotAB = r0 * r1 + i0 * i1
    dotAC = r0 * r2 + i0 * i2
    dotBC = r1 * r2 + i1 * i2
    cAB = dotAB * w / (mA * mB + 1.0)
    cAC = dotAC * w / (mA * mC + 1.0)
    cBC = dotBC / (mB * mC + 1.0)
    kk = K[0]
    nA = np.maximum(kk * (mA + 0.9 * cAB + 0.7 * cAC), 0.0)
    nB = np.maximum(kk * (mB + 0.9 * cBC + 0.7 * cAB), 0.0)
    nC = np.maximum(kk * (mC + 0.9 * cBC + 0.7 * cAC), 0.0)
    acc = ((dotAB + dotBC) * w).sum(axis=(-2, -1), dtype=np.float64)
    acc = np.maximum(acc, 1.0)
    a, b = gem.coring_ab(mode, strength)
    s = acc * ((0.25 / np.sqrt(sum_w)) * 1.2)
    p3 = ((s / (1.0 + s)) * b + 1.0) * a
    p3f = p3.astype(np.float32)[..., None, None]
    g = np.stack([
        np.minimum(p3f * t1.reshape(CORING_ROWS, GRID) * n.reshape(n.shape[:-2] + (CORING_ROWS, GRID)),
                   t2.reshape(CORING_ROWS, GRID))
        for n in (nA, nB, nC)
    ])
    g = g * (1.0 - strength) + strength
    g = np.where(g < 1.0, g, 1.0).astype(np.float32)
    gain17 = np.ones(spec.shape[:-2] + (GRID, GRID), dtype=np.float32)
    gain17[..., :CORING_ROWS, :] = g
    gain17[..., CORING_ROWS:, :] = gain17[..., GRID // 2 - 1::-1, :]
    return gain17, np.asarray(p3, dtype=np.float32)


gem.dll_gem_coring = scaled_coring
gem.COH_MODE = 6
MEAS = {1: 0.60, 2: 0.40, 3: 0.20, 4: 0.05}
gem.LEVEL_STRENGTH = {0: 1.0, **MEAS}

img = tifffile.imread('/home/dylan/AIWorkspace/PROJECTS/Coolscan/gem-re/gem_pairs/gx0.tif')
base = img[500:500 + 400, 1500:1500 + 400]
hi0 = gem.radial_band_power(base[:, :, 1].astype(float), 200, 600, crop=400)
print('target Nikon 79 / 60 / 46 / 20', flush=True)
for k in (10.0, 14.0, 20.0, 30.0):
    K[0] = k
    row = []
    for lvl in (1, 2, 3, 4):
        out, _ = gem.reduce_rgb(base, float(lvl))
        g = out[:, :, 1].astype(float)
        row.append(gem.radial_band_power(g, 200, 600, crop=400) / hi0 * 100)
    print('k=%-4.1f  %s' % (k, '  '.join('%5.1f' % v for v in row)), flush=True)
