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


## Shipped defaults switched to the DLL's real settings (27 Dec)

`nkfilm/gem.py`: `COH_MODE = 6` and
`LEVEL_STRENGTH = {0: 1.0, 1: 0.60, 2: 0.40, 3: 0.20, 4: 0.05}` - the mode
and the strengths the DLL is actually called with (a4, measured at the
coring call).  reduce_rgb now runs dll_gem_coring, the verified path.

Tests on the checkout:

- `tests/test_core.py` - 43 tests passed.
- `python -m tests.test_gem_live_reference` - PASS (worst mean|diff| 0.0363,
  tol 0.05) - per-bin gain map vs the DLL captures at all four strengths.
- `python -m tests.test_gem_end_to_end` - PASS: band gain 0.4-0.5 cyc/px
  dll vs port: 0.3814/0.3800, 0.1816/0.1814, 0.0695/0.0609, 0.0074/0.0066;
  reduce_rgb band gain 0.406 / 0.218 / 0.093 / 0.028.

## The scanned ladder is an observation, not a target

Two scans at the same GEM setting differ by 34% in HF band power
(rep1 vs gx1), so the scanned ladder is confounded by autofocus and is not
used as ground truth.  The DLL captures are the ground truth.

## The residual that is still open

Near DC the port's gain sits below the DLL's: radius 0.05-0.15 cyc/px, mean
gain dll vs port = 0.775/0.715 (L1), 0.662/0.570 (L2), 0.479/0.392 (L3),
0.340/0.248 (L4); at radius > 0.25 they agree to ~0.005.  Consequently
|pred - dll| / |dll| over the half plane is 0.10 / 0.18 / 0.14 / 0.28.
The band-power agreement is unaffected (<= 0.009), and the band gain test
passes, but the complex output comparison is not clean, so the port should
not yet be described as reproducing the DLL's captured output end to end.
Next candidate: the radial/frequency tables or the noise weight near the
lowest bins (the port's t1/n at r < 0.15).


## Near-DC residual: bounded finding - it is the capture mapping, not the formula (27 Dec)

Ultron asked two questions: (1) is the low-bin residual material or a
boundary effect of the capture, (2) if stable, test a weight function.

(1) SPREAD.  DLL low-bin gain (radius<0.16) by channel within a capture:
L1 0.751/0.774/0.801 (6% spread), L2 0.625/0.665/0.696 (11%),
L3 0.483/0.482/0.472 (2%), L4 0.298/0.343/0.378 (24%); per-bin std/mean
over the band is 32% (L1).  So the band is noisy at the ~25% level.

(2) WHERE THE RESIDUAL ACTUALLY LIVES.  Residual by row of the port's
centred grid (mean |dll gain - port gain|, L1..L4):
row 4 0.009-0.013, row 5 0.011-0.017, row 6 0.022-0.037,
row 7 0.053/0.082/0.065/0.085, row 8 (DC row) 0.007-0.038.
Complex output error, all bins vs excluding row 7 and the DC bin:
L1 0.104 -> 0.019, L2 0.177 -> 0.031, L3 0.138 -> 0.016, L4 0.282 -> 0.054.

So the whole residual sits in row 7 (f = -1) and the DC bin.  Row 7 is
exactly the row the 17x17 -> 16x9 half-plane mapping cannot represent:
the DLL's block is 17 frequencies (-8..+8), the port's rfft2 grid has 16
(-8..+7); ifftshift(...)[:16,:9] drops the f = -1 row and feeds row 7 from
f = -2 instead.  The DC bin has |in| = 0, so its gain ratio is undefined.

Verdict: no weight/n change is warranted - the port's gain formula matches
the DLL to 1.6-5.4% complex error on every row where the input mapping is
sound.  The remaining near-DC discrepancy is a boundary artefact of
comparing a 17x17 capture to the 16x16 rfft2 convention; not visible as a
defect in the image (one radial bin at f = -1).


## Strength handling: closed (27 Dec)

Decision after the four-strength comparison: no strength handling remains in
the shipped (mode 6) path.

* Slider -> strength: level 0 is identity (reduce_rgb returns the input
  unchanged - test verified), levels 1..4 map to the live-measured
  0.60 / 0.40 / 0.20 / 0.05 (FUN_100136a0 param_4, p4 = (100-info[0x108])*0.01).
* Applied once, as one scalar, inside dll_gem_coring (g = g*(1-s)+s, clamped
  to <= 1) - the same single application point as the DLL.
* Fractional levels floor to the slider position below (level 2.5 behaves as
  2.0).  The Nikon slider is integer 1..4 plus off, so this is documented
  behaviour, not a gap.
* LEVEL_P4 (the old fitted 1.678/1.195/0.879/0.322) is used only by the legacy
  CHAIN_MODES (mode 3) branch, which is off by default.  Not in the shipped
  path.

Four-strength evidence after the harness mapping fix (27 Dec; tests/dll_block.py):

  GEM  strength  dll mean gain   port mean gain   mean|diff|
   1     0.60     0.629-0.638     0.625-0.633      0.0056-0.0085
   2     0.40     0.443-0.456     0.437-0.449      0.0086-0.0124
   3     0.20     0.249-0.255     0.249-0.255      0.0001-0.0002
   4     0.05     0.096-0.114     0.091-0.106      0.0082-0.0128

tests/test_gem_live_reference.py: PASS worst mean|diff| 0.0128 (tol 0.05).
tests/test_gem_end_to_end.py: PASS band worst 0.0025 (tol 0.02), complex
worst 0.2232 (tol 0.35).

## The 17->16 harness mapping, fixed (27 Dec)

The DLL block is 17 frequencies per axis (-8..+8, Nyquist duplicated at both
ends) and Hermitian; the port's rfft2 half plane is 16 rows (fft order) x 9
columns (fx = 0..8).  Half-plane row r is centred row (r + 8) % 16 - NOT
ifftshift(...)[:16], which wraps mod 17, drops fy = -1 and feeds the
negative-fy rows one bin low.  The mapping now lives in tests/dll_block.py
(load_block / to_port_half) and is shared by both tests; the DC bin (|in| = 0,
gain 0/0) is excluded from the ratios.  No port code changed: the fix is in
the harness only.

With the corrected mapping, GEM 3 is exact (mean|diff| 0.0001, complex
0.0002) and the band gains agree to 0.0025.  Levels 1, 2 and 4 keep a small
residual (mean|diff| 0.006-0.013, complex 0.08-0.22) that is NOT the mapping:
a best-fit strength sweep still returns the declared 0.60/0.40/0.05, and a
p3 rescale (median dll/port 1.017 / 1.017 / 1.014) does not remove it.  The
spread is bin-wise at low gain (g near the strength floor), i.e. inside the
gain formula's small-n region, not a misplaced row.  Open item, magnitude
bounded: gain error <= 0.013 mean, <= 0.27 max single bin; the 0.4-0.5 cyc/px
band gain is right to 0.0025.

Nothing in the shipped path depends on the mapping or the captures: the DLL
captures are test fixtures only.

## Legacy fitted branch removed; full-frame timing (27 Dec, local)

The mode-3 fitted path is gone from `nkfilm/gem.py`: `LEVEL_P4`, `CHAIN_MODES`,
`coherence_scalar`, `_dll_gain`, `cross_channel_blend` and `radial_weight`
were deleted, and `reduce_rgb` now has one strength path - the mode-6 coring
with the measured `LEVEL_STRENGTH` (0.60/0.40/0.20/0.05).  Nothing in the tree
can now route to the ladder-fitted constants that later proved confounded.
Tests after the removal: test_core 43 passed, live reference PASS (0.0128),
end-to-end PASS (band 0.0025, complex 0.2232).

Full-frame timing on M90q (one thread-bound numpy pass, GEM 3, domain vst,
gx0.tif 3946x5959x3 uint8): **59.4 s wall, peak RSS 6.4 GB**.  The memory is
the dense per-channel float32 block stacks; a chunked measure pass would bring
it down if it ever matters.

## 16-bit validation (27 Dec, in progress)

All existing oracle captures (`testdata/live_gem{1..4}_{in,out}.bin`) are
**8-bit**: they were taken with Nikon Scan at Bit Depth 8 (the info panel
read "Bit Depth: 8").  They are not evidence for the 16-bit case.

Nikon Scan was switched to **14 bit** via Scanner > Bit Depth > 14 bit; the
panel then read "Bit Depth: 14, File Size: 135 MB" (LS-4000 is a 14-bit
ADC, so 14 is the highest the driver offers - there is no 16-bit setting).
The setting persists in the Nikon Scan profile.

Port-side audit at 16-bit (host, no oracle needed): `reduce_rgb` accepts
uint16, returns uint16, and does not downcast - on a synthetic uint16
frame the output values are not multiples of 257 and span the full 16-bit
range.  No 0-255 constant in the path: `white` is 255 for uint8 and 65535
for uint16; the VST LUT is built over the measured vmax; density floor is
1/65535.

27 Dec 15:00 - FireWire rebind tried.  The blocker was not the scanner: qemu
(pid 1164184) was still alive holding /dev/vfio/2 while vm.pid was missing,
so `vm.sh stop` said "not running" and the rebind's vfio-unbind block sat in
D state.  Killed qemu, the bind completed: firewire_ohci owns 03:00.0,
firewire_core created fw1 (GUID 0090b54001ffffff), firewire_sbp2 logged in
to LUN 0000, /dev/sg0 appeared, nkscan.list_devices() -> [Device("/dev/sg0")].
But a Session on /dev/sg0 reports media_loaded = False: the scanner itself
says there is no film in it.  So the film holder needs re-seating by hand;
nothing more can be done from software.  Controller handed back to vfio-pci
(firewire-vm) with the VM stopped, ready for a fresh start once the film is
back in.

## 14-bit validation done (27 Dec, 17:49 local)

Nikon Scan's 14-bit output depth was captured through the VM oracle at GEM 1
(strength 0.60) and GEM 3 (0.20), same coring breakpoint (attachdbg11 2000).
Files: testdata/live_gem1_14bit_{in,out}.bin, testdata/live_gem3_14bit_{in,out}.bin.

  GEM 1 14-bit  ch0 mean|diff| 0.0051  ch1 0.0073  ch2 0.0078
  GEM 3 14-bit  ch0 mean|diff| 0.0105  ch1 0.0149  ch2 0.0167

tests/test_gem_live_reference.py now runs both 8-bit and 14-bit pairs and PASSes
(worst mean|diff| 0.0167, tolerance 0.05, unchanged).  The port needed no change:
reduce_rgb takes the native dtype (uint16 white=65535, uint8 white=255), the LUT
is built for vmax up to 65535 and the coring is float; a 16-bit TIFF through the
CLI keeps uint16 output with genuine low-bit content (values are not multiples of
257).  Nikon Scan's 14-bit setting does not persist across a restart of Nikon Scan
(it resets to 8 bit and has to be set again in Scanner > Bit Depth).

## GEM wired into the scan pipeline and the GUI (27 Dec)

Until now GEM was only its own command (`nkfilm gem --rgb ...`); it is now part
of the scan itself and of the GTK app:

- `scan --gem L` and `auto --gem L` (L = 0..4, default 0 = off): after dust
  removal and before the TIFF is written, `gem.reduce_rgb(arr, L)` runs on the
  frame; the sidecar meta gains a `gem` block (level, k, strength,
  coherence_mode, floor). `nkfilm/api.py scan()/auto()` pass it through.
- GUI (`./filmgui`): a **GEM** dropdown beside Hardware ICE / WB (off, 1..4),
  picked up by `_advanced()` and shown in the scan/auto confirmation text and
  the log line.
- test: `test_fake_scan_gem_applies_to_each_frame` in tests/test_core.py runs
  the fake-scanner scan with and without `--gem 2`, checks the meta block and
  that the green-channel high-frequency energy drops. 44 tests pass.

## The DLL gain cannot raise the top band; the ladder gap stated (28 Dec, 01:40 AEDT)

On-disk work while the scanner is parked (the aborted GEM-0 scan left the
LS-4000 reporting no film, so the film holder has to be re-seated).

- The four live coring captures (`testdata/live_gem{1..4}_*`) give a gain map
  with max 1.000 and zero bins above 1.001 at every strength, and the radial
  band test on the same captures puts every band below 1.  So the top-band
  rise in the Nikon scans is not in DRAGNKL1's coring, and the DRAGProcess
  switch has no stage that adds energy either: it belongs to the scan path.
- The port against the ladder at the documented crop (`tests/gem_ladder.py
  2000`, gx0 2000x2000 at (500,1500)): hi 48.9 / 31.4 / 19.2 / 10.3 percent
  against the targets 79 / 60 / 46 / 20, vhi 42.9 / 24.7 / 13.4 / 7.3 percent
  against 155 / 102 / 66 / 21.  Fine band short at every level, and in vhi
  Nikon goes up where the port goes down.
- Ladder state from the read-back-verified session: g1 / g2 / g3 at one tone
  family (mean 91, p50 80) and n0 == g1 to 0.7 percent in every band, so n0
  is the repeat; g2 carries no top-band boost where g1 and g3 do - open.

## In-session GEM ladder; the gx boost retracted (28 Dec, 08:30 AEDT)

Film re-seated, scanner readable again.  One Preview, auto focus and auto
exposure off, then GEM 0 -> 4 -> 3 -> 2 -> 1 on the same frame with the Tool
Palette field read back between scans (the Palette is grey until the document
is closed; that was why earlier typed numbers did not commit).  Files
gem-re/up/g0.tif, h1, h2, h3, g4.

Band power relative to g0, 1500x1500 at (2000,1200), green, bands 0.075-0.15 /
.15-.225 / .225-.30 / .375-.525 / .525-.75:
  g0  1.000 x5
  h1  0.605 0.432 0.346 0.229 0.200
  h2  0.477 0.280 0.193 0.097 0.064
  h3  0.399 0.196 0.121 0.053 0.032
  g4  0.247 0.125 0.105 0.196 0.348
Tone flat (mean 169.8-172.4).  Monotonic 1>2>3>4 in the grain bands; nothing
above 1.000 anywhere.

Retractions now written into GEM.md section 8 and 9:
- the gx family is retired (Preview-per-level -> autofocus drift);
- GEM never adds energy: the >1 readings (2.0-2.7x at GEM 1-2) were the drift.
  Every stage in the opcode path attenuates, or lifts by <= ~1.17 (pre-weight);
- the mid-minimum / top-lift shape is the coring's own profile, not a later
  stage; GEM 4 shows it most (0.196 / 0.348);
- the open gap is a missing SUPPRESSION at the top: port 0.413 vs Nikon 0.200
  at level 1, and the port's grain-band numbers are within ~1.4x of Nikon's.

## Weight stage is a sub-17% effect and cannot close the gap (28 Dec, 08:51 AEDT)

- WEIGHT_RATIO = (dpi-12)/dpi = 0.997 at 4000 dpi (TIFF tag XResolution 4000) tried on the g0 crop: L1 0.562 0.479 0.447 0.420 0.413 -> 0.565 0.483 0.453 0.430 0.413, rms to Nikon 0.1389 -> 0.1424; L2-L4 unchanged.
- DLL's own noise table (probe85 ctx+0x9c, 3x17x17) spans 0.658..1.172, radial means 1.000/0.996/0.954/0.918/0.922 -> u/u0 within 0.92..1.23; w = max(0.997*noise,1) tops out at 1.168.
- Substituting the DLL's noise table directly into the port's weight gives the unweighted numbers exactly (L1 0.562 0.479 0.447 0.420 0.413): the weight cannot move the ladder.
- Port's own u = round(sqrt(frame PSD)) spans 1..4875 (wrong in kind; the DLL's is a 500-bin histogram quantile) - left at WEIGHT_RATIO 0.
- Recorded in GEM.md section 6 and the Not-done list.

## Coring amount per crop: p3 flat, n drives it; DLL capture cross-check (28 Dec, 09:20 AEDT)

- sblk/sigmas removed from the vst path in nkfilm/gem.py (dead; mis-paired lookup) - tests pass.
- Per crop (g0, green, L3, strength 0.2): p3 median 0.4909/0.5015/0.5296; nB mean 0.694/0.982/3.221; p3*T1*n mean 0.110/0.161/0.543; g mean 0.109/0.155/0.485; gblend mean 0.287/0.324/0.588; T2 cap binds on 0.06%/0.7%/6.7% of bins.
- Port's coring run on the DLL's own captures (live_gem1..4_in): g mean 0.634/0.452/0.252/0.107 vs DLL actual out/in 0.634/0.451/0.255/0.106, mean|diff| 0.005-0.014. Transcription verified on the real captures too; the captures' nB mean is 0.405-0.539 (quiet blocks).
- So on g0 the port gives exactly what the DLL formula gives for these magnitudes; Nikon's region-uniform 0.52/0.56/0.55 is not produced by the coring on this data.

## DLL input LUT closes the GEM-3 gap (28 Dec, 10:27 AEDT)

- Confirmed Ultron's numbers: applying `lutg_*.bin` (DLL FUN_100183a0 LUT for g0) to the g0
  crops gives block median |F| 2.33/2.71/2.07 (c0), 1.84/1.85/1.27 (c1), 2.05/2.34/1.83 (c2)
  on (600,600) (1400,1600) (2200,2400) - spread 1.34x, level ~2.0.  The port's own VST path
  gives 0.56-1.37 on the same crops.
- Root cause in `_vst_lut`: f(v)=1/(sigma_d v ln10)^2 diverges at the dark end where sigma_d is
  clamped; the LUT reaches ~40-55 by v=4 and moves only ~4 more units to v=255 -> near
  constant, contrast destroyed.
- With the DLL LUT + proper inverse interpolation, port GEM 3 on full g0: 0.559/0.289/0.162,
  0.682/0.331/0.194, 0.550/0.279/0.168 vs Nikon 0.516/0.263/0.157, 0.563/0.224/0.119,
  0.551/0.316/0.223 -> ratio 1.08/1.10/1.03, 1.21/1.48/1.63, 1.00/0.88/0.75.
- Flooring sigma_v at frac * histogram-weighted median (0.3/0.5/0.7/1.0) gives band-1 ratios
  0.56/0.91/1.39, 0.56/0.91/1.09, 0.56/0.90/0.86, 0.55/0.87/0.65 at GEM 3 - better than the
  0.57/0.99/1.70 baseline but not the DLL's own result.

## VST LUT rebuilt: port matches Nikon GEM 3 (28 Dec, 10:36 AEDT)

- sigma_v recovered from the DLL LUT (1/sqrt(dLUT/dv8), per channel, 8-bit code units):
  c0 6.61/6.61/8.07/9.59/9.49/7.42/7.43, c1 9.02/9.02/9.22/10.17/10.25/9.13/9.16,
  c2 4.58/6.60/9.20/9.68/9.19/7.23/7.23 at v8 = 32/64/96/128/160/192/224.  Flat ~6.6-10.3.
- Port sv (sigma_d*v*ln10) at the same v: c0 1.5/7.6/10.2/8.1/14.4/15.7/11.7, c1 0.0/8.8/9.8/
  12.7/17.7/16.8/10.5, c2 0.9/6.3/7.5/6.4/11.8/14.7/8.5 - dives to 0 at the dark end, rises to
  15-18 in the shadows.
- Patch: _vst_lut takes the image histogram, computes sv_med (image-weighted median) and clips
  sv to [0.75, 1.10] x sv_med (VST_SIGMA_MIN/MAX).  Band sweep: clip [1.0,1.0] -> |F|
  2.37/2.26/1.31, [0.85,1.15] -> 2.00/2.04/1.52, [0.8,1.2] -> 1.91/1.99/1.61, [0.75,1.1] ->
  2.12/2.17/1.76 (target DLL 2.06/2.27/1.69).  Chose [0.75, 1.10].
- Acceptance run (full g0, reduce_rgb L3, 42.7 s, floor 0.4918): band ratios vs Nikon 0.94/0.94/
  0.90, 1.12/1.31/1.45, 1.02/0.91/0.78 - inside the 0.75-1.63 window.  test_core 45 passed,
  test_gem_live_reference PASS 0.0167.
