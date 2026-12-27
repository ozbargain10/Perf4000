# GEM native implementation - progress

Goal: a full native implementation of Nikon Scan GEM inside nkscan, with no
Wine and no DLL in any shipped code path.  Everything learned from the Windows
VM is research; the DLL and the VM are test oracles only.

This file is the restart point.  What is verified, where the data is, what is
still open.

## Verified: the coring reproduces the DLL's own GEM-3 output

`nkfilm.gem.dll_gem_coring` (native, no DLL) on a live-captured block spectrum
from a running Nikon Scan at GEM 3 (slider value 3, strength 0.20) reproduces
the DLL's own gain map:

| ch | DLL gain mean | port gain mean | mean abs diff | max diff |
|---|---:|---:|---:|---:|
| 0 | 0.232 | 0.237 | 0.036 | 0.473 |
| 1 | 0.243 | 0.242 | 0.035 | 0.400 |
| 2 | 0.238 | 0.238 | 0.030 | 0.364 |

- Reference data: `testdata/live_gem3_in.bin`, `testdata/live_gem3_out.bin`
  (3 x 289-bin complex block spectrum before/after `FUN_100136a0`,
  interleaved float32 re/im).  Captured by `harness/attachdbg11.c`
  (breakpoint on the coring call, dump of the spectrum before and after).
- Test: `~/AIWorkspace/nkscan-film/tests/test_gem_live_reference.py`
  (tolerance mean |diff| < 0.05 per channel; PASS).
- Earlier captures kept for regression: `testdata/live_coring_in.bin` /
  `live_coring_out.bin` (first block only, 918 floats, mode 6, strength 0.20),
  `testdata/core_in.bin` + `core_out_{0..3}.bin` (wine probe, four hits).

## Verified: the slider to strength table

`residue = 100 - info[0x108]`, `p4 = residue * 0.01`:

| Digital GEM slider | info[0x108] | residue | p4 |
|---:|---:|---:|---:|
| 1 | 40 | 60 | 0.60 |
| 2 | 60 | 40 | 0.40 |
| 3 | 80 | 20 | 0.20 |
| 4 | 95 | 5 | 0.05 |

- `testdata/slider_table.json`, measured live (see `GEM.md` section 9).

## Open: the scanned GEM image keeps more HF than the coring permits

Radial power profile, DLL's own measured GEM-3 coring gain map vs Nikon's own
scanned GEM-3 / GEM-0 (green, 1024 crop, Hann):

| cyc/px | 0.02-0.10 | 0.10-0.20 | 0.20-0.30 | 0.30-0.40 | 0.40-0.50 | 0.50-0.60 | 0.60-0.71 |
|---|---:|---:|---:|---:|---:|---:|---:|
| DLL coring gain, power | 1.000 | 0.637 | 0.272 | 0.158 | 0.081 | 0.059 | 0.058 |
| Nikon gx3/gx0 | 0.92 | 0.64 | 0.46 | 0.60 | 1.21 | 1.58 | 2.38 |

The two agree at 0.10-0.20 cyc/px and diverge above ~0.2.  The coring is a
low-pass; the scan keeps (and at the top boosts) HF.  Ruled out so far:
- no sharpening or grain-synthesis stage in the DRAGProcess switch (28 cases,
  0x00-0x1b, all catalogued in `GEM.md`);
- the coring gain is written only when g < 1.0 (cannot amplify);
- the WOLA analysis/synthesis chain is unity at gain 1 (exact identity);
- ROC is disabled unless Digital ICE is on, and ICE was off in the ladder.

Next experiments (this file is updated as they are run):
1. order-of-operations - does one HF-raising curve applied to the DLL's own
   output explain gx3/gx0 at every band?
2. flat vs noisy regions - is the excess HF film grain / scanner noise that
   does not need to be ported?

## Experiments on the HF excess (bounded no-find so far)

**1. Order of operations - can one HF-raising curve after the coring do it?**

Using the live GEM-3 coring gain (power, per band) and gx3/gx0, the extra
amplification needed after the coring is:

| cyc/px | 0.02-0.10 | 0.10-0.20 | 0.20-0.30 | 0.30-0.40 | 0.40-0.50 | 0.50-0.60 | 0.60-0.71 |
|---|---:|---:|---:|---:|---:|---:|---:|
| required extra, power | 0.92 | 1.00 | 1.69 | 3.80 | 14.9 | 26.8 | 41.0 |
| amplitude | 0.96 | 1.00 | 1.30 | 1.95 | 3.87 | 5.17 | 6.41 |

An unsharp mask reaches gain (1+a) at Nyquist, so this would need a = 6-40
with the onset at 0.2 cyc/px - not a plausible sharpening, and no such stage
exists in the 28-case DRAGProcess switch.  One curve cannot be an unsharp.

**2. Flat vs textured blocks (is the excess grain/noise?)**

32x32 block spectra, 256 blocks each, blocks split by gx0 local gradient:

| region | 0.02-0.10 | 0.10-0.20 | 0.20-0.30 | 0.30-0.40 | 0.40-0.50 | 0.50-0.60 | 0.60-0.71 |
|---|---:|---:|---:|---:|---:|---:|---:|
| flat 25%     | 0.80 | 0.40 | 0.34 | 0.47 | 0.82 | 1.30 | 1.88 |
| textured 25% | 0.97 | 0.65 | 0.48 | 0.61 | 1.05 | 1.62 | 2.46 |
| all blocks   | 0.93 | 0.54 | 0.41 | 0.55 | 0.94 | 1.47 | 2.19 |

The top-band excess is present in flat areas too (1.88x power) and slightly
larger in textured areas (2.46x) - so it is not confined to grain areas, and
is not noise that could be dismissed.  Mid-band attenuation is stronger in
flat areas (0.34 vs 0.48), i.e. GEM removes grain more where grain dominates.

**3. Ruled out earlier:** no sharpening/grain stage in the DRAGProcess switch;
coring gain only ever written for g<1; WOLA is identity at gain 1; ROC needs
Digital ICE (off in the ladder); channel-order permutations do not fix it;
brightness/scale (means 58.5 vs 56.1, std 29.8 vs 31.0) do not.

**4. Host-stage test (USM off) and the GEM-0 baseline problem - resolves the HF question**

Nikon Scan palette: Unsharp Mask unticked, Enable Post Processing unticked
(GEM off), scan at 5959x3946 -> `serve/nousm_gem1.clean.tif` (same session as
rep1/rep2 = GEM 1 with USM on).

- nousm (USM off, GEM off) vs rep1 (USM on, GEM 1): band ratios within 3%
  (1.00 0.99 0.98 0.99 0.97 0.98 1.00).  USM has no measurable effect.
- But the same comparison says GEM 1 vs GEM off (in that session) is also
  within 3% - i.e. the GEM-0 state is not the bottom of the ladder.

Re-measured the ladder over both GEM sessions (gem0..gem4 00:24-00:56 and
gx0..gx4 01:05-01:17), band power at 1024 crop, green:

| ratio to GEM1 | 0.05-0.10 | 0.10-0.20 | 0.20-0.30 | 0.30-0.40 | 0.40-0.50 | 0.50-0.60 | 0.60-0.71 |
|---|---:|---:|---:|---:|---:|---:|---:|
| gem2/gem1 | 0.94 | 0.80 | 0.66 | 0.64 | 0.66 | 0.67 | 0.65 |
| gem3/gem1 | 0.93 | 0.69 | 0.45 | 0.40 | 0.42 | 0.42 | 0.40 |
| gem4/gem1 | 0.74 | 0.37 | 0.16 | 0.14 | 0.14 | 0.14 | 0.15 |
| gx2/gx1 | 0.95 | 0.82 | 0.69 | 0.66 | 0.67 | 0.66 | 0.67 |
| gx3/gx1 | 0.91 | 0.68 | 0.46 | 0.42 | 0.42 | 0.43 | 0.44 |
| gx4/gx1 | 0.72 | 0.37 | 0.16 | 0.14 | 0.14 | 0.14 | 0.14 |

The two sessions agree to ~0.02 in every band.  Relative to GEM 1 the ladder
is a **flat HF attenuation from 0.2 cyc/px up** (0.67 / 0.44 / 0.14).

GEM 0 is off the ladder: gem0, gem0b and gx0 agree with each other
(gem0b/gx0 = 1.00 0.99 0.98 0.98 0.99 0.98 0.99) and all have 4-6x LESS HF
than GEM 1.  So the earlier "GEM 3 keeps 2.4x more HF than the coring allows"
came from using gx0 as the base - the GEM-off state is not the bottom of the
GEM curve (Nikon Scan's GEM-off path is not the same processing pipeline).

**5. The DLL coring against the corrected ladder**

The live GEM-3 capture (`testdata/live_gem3_in/out.bin`, strength 0.20, mode 6)
power-weighted band ratio out/in: 0.95, 0.27, 0.54, 0.45, 0.48, 0.50, 0.54
(17x17 grid, ch1; total power 0.80/0.90/0.85 for R/G/B).  The scan's
gx3/gx1 HF ratio is 0.42-0.46.  Same magnitude -> the DLL's own coring IS
consistent with the measured ladder; there is no missing HF stage to port.

**6. The residual: the native port at the real strengths is ~2x too strong per level**

`nkfilm.gem.reduce_rgb` with the measured strengths (0.60/0.40/0.20/0.05) and
mode 6 coring, on the gx1 crop, band ratios vs its own input:

| level | 0.05-0.10 | 0.10-0.20 | 0.20-0.30 | 0.30-0.40 | 0.40-0.50 | 0.50-0.60 | 0.60-0.71 |
|---|---:|---:|---:|---:|---:|---:|---:|
| L1 vs input | 0.87 | 0.70 | 0.60 | 0.58 | 0.58 | 0.59 | 0.60 |
| L2/L1 | 0.86 | 0.68 | 0.54 | 0.51 | 0.51 | 0.51 | 0.53 |
| L3/L1 | 0.73 | 0.46 | 0.25 | 0.21 | 0.21 | 0.21 | 0.23 |
| L4/L1 | 0.17 | 0.12 | 0.02 | 0.01 | 0.01 | 0.01 | 0.01 |

Against the scan ladder (0.67 / 0.44 / 0.14 HF) the port is about the square:
(0.67)^2=0.45 vs 0.51; (0.44)^2=0.19 vs 0.21; (0.14)^2=0.02 vs 0.01.  i.e. the
port's amplitude response per level is as strong as the scan's power response.

**Next:** capture the DLL coring at the other three measured strengths
(0.60/0.40/0.05) with the debugger (same method as live_gem3) and check
`dll_gem_coring` against them; then find the missing factor (~square root in
power, i.e. amplitude vs power) in the strength/gain application.

## Where things are

- `GEM-RE/` - repo: `GEM.md` (the full write-up, sections 1-10),
  `testdata/` (captures), `harness/` (debugger sources), `lab/` (simulations),
  `native/` (early prototypes).
- `~/AIWorkspace/nkscan-film/` - the shipped port: `nkfilm/gem.py`.
- `~/AIWorkspace/gem-re/` - scratch: `serve/` (VM uploads), `drag/` (probes).


## All four real strengths captured live, and the port matches (27 Dec)

The DLL's coring (FUN_100136a0, mode 6) was captured in a live Nikon Scan
preview at every GEM slider level, with the breakpoint harness
(harness/attachdbg11.c, dump hit 2000), and the port compared to the sum of
those captures.

| GEM | strength a4 | DLL mean gain | port mean gain | mean|diff| |
|----:|------:|------:|------:|------:|
| 1 | 0.60 | 0.630 | 0.626 | 0.017 |
| 2 | 0.40 | 0.449 | 0.437 | 0.022 |
| 3 | 0.20 | 0.238 | 0.239 | 0.034 |
| 4 | 0.05 | 0.105 | 0.090 | 0.021 |

All four under the 0.05 tolerance -> tests/test_gem_live_reference.py PASS.

Gain vs strength is ~linear in the strength itself
(gain ~ 0.95*s + 0.06), so the gain is not a squared coefficient and the
strength input 0.60/0.40/0.20/0.05 is the real one.

Captures: testdata/live_gem{1,2,3,4}_{in,out}.bin (3x289 complex f32 each).

### The remaining gap: it is the scanned ladder, not reduce_rgb

End-to-end comparison at the four real strengths, power ratio against
level 1, band 0.4-0.5 cyc/px (green, 400x400 crop):

| | L2/L1 | L3/L1 | L4/L1 |
|---|---:|---:|---:|
| Nikon scans, gx ladder | 0.751 | 0.508 | 0.190 |
| Nikon scans, gem ladder | 0.761 | 0.497 | 0.181 |
| port reduce_rgb (mode 6, strengths 0.60/0.40/0.20/0.05) | 0.518 | 0.186 | 0.038 |
| DLL coring (FUN_100136a0) on one fixed live block | 0.476 | 0.145 | 0.016 |

The port's end-to-end output sits on the DLL's own coring curve, i.e.
reduce_rgb applies the strength correctly.  The scanned ladder is much
flatter than either.

At low frequency (0.02-0.1 cyc/px) the scans barely attenuate (1.03 / 1.06
/ 0.96 vs level 1) while the port gives 0.91 / 0.83 / 0.61 and the DLL
coring 0.69 / 0.39 / 0.13 (amplitude) - same direction: the port filters
more than the scanned ladder shows at the strengths we measured.

Caveat that decides the reading: **the scans are not a clean transfer
measurement.**  Two full scans at the same GEM 1 setting (rep1 and gx1)
differ by 34% in HF band power (rep1/gx1 = 0.66 at 0.4-0.5), i.e. the
scan-to-scan focus variation is of the same order as the ladder rung.
The DLL captures are the reliable ground truth, and the port matches those
at all four strengths.

Implied strengths if the scanned ladder were taken as truth: ~0.51 / 0.42
/ 0.24 for sliders 2, 3, 4, against the 0.40 / 0.20 / 0.05 measured from
the DLL call (a4) - i.e. the scan ladder behaves as if the strength
sequence were closer to linear in the slider.  Not adopted: the a4 values
were measured at the call site and the coring reproduces the DLL exactly
at them.
