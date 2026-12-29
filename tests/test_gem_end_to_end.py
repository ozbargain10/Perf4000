"""End-to-end reference test for nkfilm.gem at the four real GEM strengths.

For each GEM slider level the DLL's own coring output was captured live
(testdata/live_gem{1..4}_{in,out}.bin: the 3 x 289-bin block spectrum before
and after FUN_100136a0).  This test checks the port end to end at the
shipped defaults (COH_MODE 6, LEVEL_STRENGTH 0.60/0.40/0.20/0.05):

  1. band power gain 0.4-0.5 cyc/px, DLL capture vs the port's predicted
     output spectrum  (tolerance 0.02 absolute);
  2. complex output spectrum relative error  |pred - dll| / |dll|  over the
     coring's half plane (reported; regression guard < 0.35).
  3. reduce_rgb applied to a real crop (when the reference scan is present)
     gives monotone attenuation across the four levels.

The captures are test fixtures only: the shipped gem module computes
everything from the image, with no DLL and no Wine.

Run:  ./venv/bin/python -m tests.test_gem_end_to_end
"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nkfilm import gem  # noqa: E402
from tests.dll_block import load_block, to_port_half  # noqa: E402

TESTDATA = "/home/dylan/AIWorkspace/PROJECTS/Coolscan/GEM-RE/testdata"
SCAN = "/home/dylan/AIWorkspace/PROJECTS/Coolscan/gem-re/gem_pairs/gx0.tif"

LEVEL_STRENGTH = {1: 0.60, 2: 0.40, 3: 0.20, 4: 0.05}
BAND_TOL = 0.02
COMPLEX_TOL = 0.35


def _spec(name, level):
    return load_block(os.path.join(TESTDATA, name % level))


def _band_mask():
    ky, kx = np.meshgrid(np.arange(17) - 8, np.arange(17) - 8, indexing="ij")
    rad = np.sqrt(ky ** 2 + kx ** 2) / 17.0
    return ((rad >= 0.4) & (rad < 0.5))[:9, :]


def main():
    band9 = _band_mask()
    worst_band = 0.0
    worst_cplx = 0.0
    print("level strength  band gain dll   port   diff   complex rel err")
    for level, strength in LEVEL_STRENGTH.items():
        si = _spec("live_gem%d_in.bin", level)
        so = _spec("live_gem%d_out.bin", level)
        sp = to_port_half(si).reshape(3, 1, 1, 16, 9).astype(np.complex64)
        g17, _ = gem.dll_gem_coring(sp, gem.COH_MODE, strength)
        gg = np.asarray(g17).reshape(3, 17, 17)[:, :9, :]

        z9 = si[:, :9, :]
        pred = z9 * gg
        dll = so[:, :9, :]
        m = np.broadcast_to(band9, (3, 9, 17))
        g_dll = (np.abs(dll) ** 2)[m].sum() / (np.abs(z9) ** 2)[m].sum()
        g_port = (np.abs(pred) ** 2)[m].sum() / (np.abs(z9) ** 2)[m].sum()
        # the DC bin is 0 in the capture (its gain is 0/0): leave it out of the norm
        keep = np.ones((9, 17), dtype=bool)
        keep[8, 8] = False
        rel = np.linalg.norm((pred - dll)[:, keep]) / np.linalg.norm(dll[:, keep])
        worst_band = max(worst_band, abs(g_dll - g_port))
        worst_cplx = max(worst_cplx, rel)
        print("%5d %8.2f %12.4f %9.4f %7.4f %12.4f"
              % (level, strength, g_dll, g_port, g_dll - g_port, rel))

    ok = worst_band < BAND_TOL and worst_cplx < COMPLEX_TOL

    if os.path.exists(SCAN):
        import tifffile

        img = tifffile.imread(SCAN)[1000:1256, 1500:1756]
        x = img[:, :, 1].astype(np.float64)
        x -= x.mean()
        p = np.abs(np.fft.fft2(x)) ** 2
        fy = np.fft.fftfreq(x.shape[0])[:, None]
        fx = np.fft.fftfreq(x.shape[1])[None, :]
        r = np.sqrt(fy ** 2 + fx ** 2)
        m = (r >= 0.4) & (r < 0.5)
        b0 = p[m].mean()
        gains = []
        for level in (1, 2, 3, 4):
            out, _ = gem.reduce_rgb(img, float(level))
            y = out[:, :, 1].astype(np.float64)
            y -= y.mean()
            gains.append(float((np.abs(np.fft.fft2(y)) ** 2)[m].mean() / b0))
        print("reduce_rgb band gain 0.4-0.5 by level:", " ".join("%.3f" % g for g in gains))
        ok = ok and all(gains[i] > gains[i + 1] for i in range(3))

    print("PASS" if ok else "FAIL",
          "(band worst %.4f, tol %.2f; complex worst %.4f, tol %.2f)"
          % (worst_band, BAND_TOL, worst_cplx, COMPLEX_TOL))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
