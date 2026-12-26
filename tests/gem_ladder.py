"""Calibrate / check the native GEM against the Nikon Scan ladder.

The ladder (gem-re/GEM_RESULTS.md) was produced on one real 4000 dpi frame,
re-scanned at GEM 0..4.  It reports the radial band power of the green
channel at GEM 0..4:

    hi  (200..600 cycles / 2000 px) : 268.7 213.0 160.4 123.5 53.9  (e6)
    vhi (600..1000)                 :  88.6 137.6  90.6  58.3 18.9 (e6)

Because those are five separate scans they are not pixel-registered, so the
ladder is used here as a *ratio* target (band power relative to GEM 0), and
this script applies the native filter to the GEM 0 frame and compares.

Usage:  python tests/gem_ladder.py [crop]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import tifffile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from nkfilm import gem  # noqa: E402

LADDER_HI = {1: 0.79, 2: 0.60, 3: 0.46, 4: 0.20}
LADDER_VHI = {1: 1.55, 2: 1.02, 3: 0.66, 4: 0.21}

FRAME = ROOT.parent / "gem-re" / "gem_pairs" / "gx0.tif"


def band_powers(gray, crop, y0, x0):
    a = gray[y0:y0 + crop, x0:x0 + crop]
    hi = gem.radial_band_power(a, 200, 600, crop=crop)
    vhi = gem.radial_band_power(a, 600, 1000, crop=crop)
    return hi, vhi


def main() -> int:
    crop = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    img = tifffile.imread(FRAME)
    y0, x0 = 500, 1500
    base = img[y0:y0 + crop, x0:x0 + crop].copy()
    g0 = base[:, :, 1].astype(np.float64)
    hi0, vhi0 = band_powers(g0, crop, 0, 0)
    print(f"frame {FRAME.name} crop {crop}x{crop} at ({y0},{x0}), green channel")
    print(f"GEM 0: hi {hi0 / 1e6:.1f}e6  vhi {vhi0 / 1e6:.1f}e6")
    print("lvl   hi%   target   vhi%   target   mean0->1  std0->1")
    for lvl in (1, 2, 3, 4):
        out, info = gem.reduce_rgb(base, float(lvl))
        g1 = out[:, :, 1].astype(np.float64)
        hi, vhi = band_powers(g1, crop, 0, 0)
        print(f"  {lvl}  {hi / hi0 * 100:5.1f}  {LADDER_HI[lvl] * 100:6.1f}   "
              f"{vhi / vhi0 * 100:5.1f}  {LADDER_VHI[lvl] * 100:6.1f}   "
              f"{g0.mean():6.1f}->{g1.mean():6.1f}  {g0.std():5.2f}->{g1.std():5.2f}")
        print("      sigma(density) ", info["channels"]["G"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
