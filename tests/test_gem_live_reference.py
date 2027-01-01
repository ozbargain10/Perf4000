"""Reference test: nkfilm.gem's coring against the DLL's own live output.

The DLL's coring (FUN_100136a0) was captured in a live Nikon Scan session
(harness/attachdbg11.c breakpoint on the call): the 3 x 289-bin block spectrum
before the call and after it, at all four real GEM slider strengths -
level 1 = 0.60, level 2 = 0.40, level 3 = 0.20, level 4 = 0.05 (the values the
DLL receives in info[0x108] as 100 - residue) - with mode 6.

The same coring was also captured at Nikon Scan's 14-bit output depth (levels
1 and 3); those pairs live beside these as live_gem{1,3}_14bit_{in,out}.bin and
are checked the same way, which proves the port's arithmetic does not assume an
8-bit sample range.
The captures are the reference oracle only.  The shipped gem module computes
everything itself from the image; no DLL, no Wine.

Run:  ./venv/bin/python -m tests.test_gem_live_reference
"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nkfilm import gem  # noqa: E402
from tests.dll_block import load_block, to_port_half  # noqa: E402

TESTDATA = "/home/dylan/AIWorkspace/PROJECTS/Coolscan/GEM-RE/testdata"

# GEM slider level -> the strength value the DLL is called with (a4)
LEVEL_STRENGTH = {1: 0.60, 2: 0.40, 3: 0.20, 4: 0.05}
TOL = 0.05


def main():
    worst = 0.0
    for level, strength in LEVEL_STRENGTH.items():
        fin = os.path.join(TESTDATA, "live_gem%d_in.bin" % level)
        fout = os.path.join(TESTDATA, "live_gem%d_out.bin" % level)
        if not (os.path.exists(fin) and os.path.exists(fout)):
            print("SKIP: reference captures for level %d not present" % level)
            continue
        sin, sout = load_block(fin), load_block(fout)
        g_dll = np.abs(sout) / np.maximum(np.abs(sin), 1e-12)

        # the port's rfft2 half-plane convention (see tests/dll_block.py)
        sp = to_port_half(sin).reshape(3, 1, 1, 16, 9)
        g17, _ = gem.dll_gem_coring(sp.astype(np.complex64), 6, strength)
        gp = np.asarray(g17).reshape(3, 17, 17)

        # the DC bin of the captured block is exactly 0, so its gain is 0/0
        valid = np.abs(sin[:, :9, :]) > 1e-9

        print("GEM %d (strength %.2f)" % (level, strength))
        for c in range(3):
            d = g_dll[c, :9, :][valid[c]]
            p = gp[c, :9, :][valid[c]]
            m = float(np.abs(d - p).mean())
            worst = max(worst, m)
            print("  ch %d  dll mean %.3f  port mean %.3f  mean|diff| %.4f  max %.3f"
                  % (c, d.mean(), p.mean(), m, np.abs(d - p).max()))

    # 14-bit output depth: same coring, same strengths, different sample range.
    for level in (1, 3, 4):
        strength = LEVEL_STRENGTH[level]
        fin = os.path.join(TESTDATA, "live_gem%d_14bit_in.bin" % level)
        fout = os.path.join(TESTDATA, "live_gem%d_14bit_out.bin" % level)
        if not (os.path.exists(fin) and os.path.exists(fout)):
            print("SKIP: 14-bit reference captures for level %d not present" % level)
            continue
        sin, sout = load_block(fin), load_block(fout)
        g_dll = np.abs(sout) / np.maximum(np.abs(sin), 1e-12)
        sp = to_port_half(sin).reshape(3, 1, 1, 16, 9)
        g17, _ = gem.dll_gem_coring(sp.astype(np.complex64), 6, strength)
        gp = np.asarray(g17).reshape(3, 17, 17)
        valid = np.abs(sin[:, :9, :]) > 1e-9
        print("GEM %d 14-bit (strength %.2f)" % (level, strength))
        for c in range(3):
            d = g_dll[c, :9, :][valid[c]]
            p = gp[c, :9, :][valid[c]]
            m = float(np.abs(d - p).mean())
            worst = max(worst, m)
            print("  ch %d  dll mean %.3f  port mean %.3f  mean|diff| %.4f  max %.3f"
                  % (c, d.mean(), p.mean(), m, np.abs(d - p).max()))
    ok = worst < TOL
    print("PASS" if ok else "FAIL", " (worst mean|diff| %.4f, tolerance %.2f)" % (worst, TOL))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
