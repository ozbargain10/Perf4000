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

**Next candidate:** a Nikon Scan host-level stage outside DRAGNKL1 (the 8-bit
output conversion / auto-levels / the Tools palette's Unsharp Mask option,
which is enabled in the palette on the test VM), i.e. not part of the GEM
algorithm and not to be ported into the native implementation.

## Where things are

- `GEM-RE/` - repo: `GEM.md` (the full write-up, sections 1-10),
  `testdata/` (captures), `harness/` (debugger sources), `lab/` (simulations),
  `native/` (early prototypes).
- `~/AIWorkspace/nkscan-film/` - the shipped port: `nkfilm/gem.py`.
- `~/AIWorkspace/gem-re/` - scratch: `serve/` (VM uploads), `drag/` (probes).
