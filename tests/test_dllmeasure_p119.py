"""Reference test: dllmeasure.records() / stat() against the DLL's own dump.

The p119 wine run gave the DLL a frame (src_rocC_x257.bin, 1469 x 2275 x 3
interleaved uint16) and dumped what FUN_1001a600 wrote: 38,766 records of
24 bytes (int32 flag @0, f32 level @4, f32 noise @8, f32 weight @20) over
the 91 x 142 block grid, plus the 3 x 256 x 256 stat at the measure pass.

The written blocks are the even-even grid (the block_step=2 pass) plus the
DLL's trailing corner block (141, 90); the port's step-2 grid has the 3266
even-even blocks, which is what is compared here.

Run:  ./venv/bin/python -m tests.test_dllmeasure_p119
"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from perf4000 import dllmeasure  # noqa: E402

DRAG = "/home/dylan/AIWorkspace/PROJECTS/Coolscan/gem-re/wine32/drive_c/drag"
REC = os.path.join(DRAG, "p119_records_measure.bin")
STAT = os.path.join(DRAG, "p119_n2d_measure.bin")
FRAME = os.path.join(DRAG, "src_rocC_x257.bin")


def main():
    raw = np.fromfile(FRAME, dtype="<u2").reshape(2275, 1469, 3)
    rec = dllmeasure.records(raw, block_step=2)

    # DLL dump -> arrays
    b = np.fromfile(REC, dtype=np.uint8).reshape(-1, 24)
    recs = np.frombuffer(np.ascontiguousarray(b).tobytes(), dtype="<f4").reshape(-1, 3, 6)
    ints = np.frombuffer(np.ascontiguousarray(b).tobytes(), dtype="<i4").reshape(-1, 3, 6)
    flag = (ints[:, :, 0] == 1)
    level = recs[:, :, 1].astype(np.float64)
    noise = recs[:, :, 2].astype(np.float64)
    weight = recs[:, :, 5].astype(np.float64)

    by, bx = np.divmod(np.arange(12922), 91)
    S = (by % 2 == 0) & (bx % 2 == 0)
    S[12921] = False                      # the DLL's corner block, k=12921
    idx = np.where(S)[0]

    ok = True
    for c in range(3):
        agree = int((rec["flag"][:, c] == flag[idx, c]).sum())
        dl = np.abs(level[idx, c] - rec["level"][:, c]).max()
        dn = np.abs(noise[idx, c] - rec["noise"][:, c])
        dn_rel = float((dn / np.maximum(noise[idx, c], 1.0)).max())
        dw = np.abs(weight[idx, 0] - rec["weight"]).max()
        print(f"ch{c} flag {agree}/3266  level max|d| {dl:.5f}  noise max|d| {dn.max():.4f} (rel {dn_rel:.2e})  weight max|d| {dw:.7f}")
        ok &= agree == 3266 and dl < 0.01 and dn_rel < 1e-4 and dw < 1e-4

    # ctx against the log's reference values
    ctx = rec["ctx"]
    for key, ref in (("lmax", 54937.1641), ("lmin", 819.4839), ("nmax", 24423.748),
                     (0x44, 60236.082), (0x48, 409.74195)):
        good = abs(ctx[key] - ref) < 1e-3 * ref + 0.01
        print(f"ctx {key}: port {ctx[key]:.4f} ref {ref}  {'ok' if good else 'BAD'}")
        ok &= good

    # stat against the DLL's measure-time 3 x 256 x 256 f32
    st = dllmeasure.stat(rec)
    dll = np.fromfile(STAT, dtype=np.float32).reshape(3, 256, 256)
    for c in range(3):
        corr = float(np.corrcoef(dll[c].ravel(), st[c].ravel())[0, 1])
        md = float(np.abs(dll[c] - st[c]).mean())
        print(f"stat ch{c}: corr {corr:.6f}  mean|d| {md:.8f}  sums {dll[c].sum():.4f} {st[c].sum():.4f}")
        ok &= corr > 0.9999 and md < 1e-4

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
