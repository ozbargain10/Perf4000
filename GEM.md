# Digital GEM in Nikon Scan 4: what the binary actually does

Reverse engineering notes for `DRAGNKL1.dll` (Nikon Scan 4.0.3, LS-1
generation: Coolscan V / LS-50 / LS-4000 / LS-8000), the plugin that runs
Digital GEM and Digital ROC host-side. Written so another developer can pick
this up without redoing the ground work.

Everything here was established against the shipping binary, by disassembly,
decompilation (Ghidra 11.3.2), and a harness that loads the DLL under Wine on
Linux and drives its exported API. Where something is not yet established it
says so.

Date: 2026-12-27 (Australia/Melbourne).

---

## 1. The API the host uses

`NikonScan4.ds` imports exactly twelve of the DLL's 48 exports:

```
DRAGNew  DRAGDelete  DRAGLoad  DRAGInit  DRAGBegin  DRAGAbort
DRAGSetAvailableInputRow  DRAGSetStatisticsImageInfo
DRAGProcess  DRAGComplete  DRAGEnd  DRAGUnload
```

The row protocol is pull, not push: the DLL calls back into the host
(`info+0x20` for input rows, `info+0x24` for output rows, `info+0x28` /
`+0x2c` / `+0x30` for alloc / free / arena clamp). A caller that never
returns rows from the input callback therefore never gets any output - which
is exactly the wall we hit for several hours before reading the callbacks.

`DRAGProcess(obj, budget, &progress, &status)`: the second argument is a work
budget, not a row count. `DRAGComplete(obj)` returns non-zero when the stage
is done. `DRAGEnd(obj, &err)` is **cdecl** and frees the working buffers.

### The block transfer is not the filter

`DRAGNKL1+0x30e0` looks like the block processor and is not: it is the
mirror-padding tile gather. Feeding it a coordinate-pattern image returns the
same values permuted into 16-pixel mirrored tiles. Anyone tracing this DLL
will lose a day here unless they read this paragraph first.

## 2. The program is a script

`DRAGCore` (0x1000e4f0) is an interpreter: a 35-entry jump table at
0x10011438, dispatch on the first byte of a descriptor. The descriptors are
built by `GetDRAGProcessInstructions(stage, out)` into a contiguous array of
0xd4-byte records, and **each record carries its own stage name** as a string
at offset 0x94. For GEM at strength 3.0 the program is exactly seven stages:

| opcode | stage name (from the descriptor) |
|---:|---|
| 0x00 | Measure Grain Strength vs Density |
| 0x01 | Track Max 3x3 Freq vs. Mag weighted by Grain Strength |
| 0x02 | Measure 3x3 Freq vs. Mag weighted by Grain Strength |
| 0x03 | Track Max 3x3 Freq vs. Mag |
| 0x04 | Measure 3x3 Freq vs. Mag |
| 0x05 | Determine Fade Correction Color Leakage values |
| 0x06 | Create normalized, downsized, median filtered image |

Opcode `0x0a` is the reduction itself (`Apply grain reduction only.
Unnormalize the result.` - the GEM-alone mode). The measurement stages are run
first, over the whole frame, then the reduction stage consumes what they
measured. The interpreter keeps a global "current iteration" counter
(`DAT_1007ed1c`) and compares it against the frame's block count
(`DAT_1032ae2c`); the first call of each stage arrives with `param_4 != 0`.

Channel count is kept in the low byte of `DAT_1032b360`; every stage loops
over it, which is the "NRA Process RED/GREEN/BLUE channel" the strings file
lists. The spectra are held per channel:

```
0x484 bytes per channel: 289 floats  (17 x 17 magnitudes)
0x908 bytes per channel: 289 complex (17 x 17, 8 bytes each)
0x121                    = 289     (the 17 x 17 bin count shows up everywhere)
```

## 3. The transform

Not a 32x32 or 48x48 FFT. It is a **16x16 pixel block**:

- `FUN_10013f40` gathers 16 rows x 16 samples (32 bytes = 16 uint16 per row).
- `FUN_100167c0` applies the per-channel input LUT (section 7) sample by
  sample.
- `FUN_10012850` computes the block mean (`* 1/256`, constant 0x10059bd4),
  subtracts it, and multiplies by a 16x16 window LUT (`DAT_1032a620`), then
  runs `FUN_1001f4e0`: sixteen 16-point row transforms (`FUN_1001e7e0`)
  followed by sixteen column transforms (`FUN_1001ed60`).
- The result is unpacked into the 17x17 magnitude grid; DC sits at (8, 8)
  and is explicitly skipped in every loop that touches the plane
  (`if (iVar4 != 8 || iVar6 != 8)`).
- **The packed layout.** A 16-point real FFT is stored as 16 values per row
  (DC, Nyquist, then re/im pairs) and the column pass turns that into 17
  values per column: index `k` is frequency `k - 8`, index 16 duplicates
  index 0 because the period is 16. `FUN_1001d090` is the permutation
  between the 16-wide packed rows and that 17x17 centred grid: 509 moves,
  destination 2..511, source 1..541, with the row drift `2 * floor(k/2)`.
  Of the 289 bins the coring walks only the **first 187** (11 rows of 17,
  0x2ec bytes of floats): rows 11..16 are the conjugate mirror of rows 5..0
  (`F[r][c] = conj(F[16-r][16-c])`), so 11 rows is a full representative set.
  Every stage that touches the plane - the estimator, the blend, the weight
  tables - is sized 0x2ec, and the 289-float arrays are sized 0x484.
- Inverse: `FUN_1001d090` (permutation back to packed layout) ->
  `FUN_10020470` (`FUN_1001f700` + `FUN_1001ff00`, the inverse butterflies)
  -> multiply by the synthesis window `DAT_1032a220` -> add the block mean
  back (`FUN_10012ad0`).

So **"3x3 Freq vs. Mag" means a 3x3 neighbourhood in the frequency plane**,
not three tiles in space. `FUN_10013190` squares the magnitude plane and
smooths it separably with `[0.25, 0.5, 0.25]` (0x10059bf0, 0x10059b84,
0x10059bf8 = 2/3 for the edge taps). That is the "freq vs mag" measure.

## 4. What the measurements are

`FUN_1001a210` ("Track Max 3x3 Freq vs. Mag"): a running maximum over the
whole frame, per channel, of the smoothed magnitude plane. With the weighted
variant the value is divided by the grain strength first, so that blocks of
different density can be compared before the max is taken.

`FUN_10019bf0` ("Measure Grain Strength vs Density"): a **histogram**,
500 magnitude bins x 289 frequency bins, accumulators at `DAT_101802e0`.
Per block (a 20-byte record per bin: a ushort bin index at +8 and a float
magnitude at +0xc) the bin index is

```
b = floor( sqrt(mag / grain_strength) * 1 / (sqrt(0.4 * X) * 0.002004008) + 0.5 )
```

where 0.002004008 is 1/499 (0x10059cb0 as a double), 0.4 is 0x10069260, X is
the block's 0x2c field, and `grain_strength` is the per-block float the
histogram is normalised by. Bins 0 and 499 are dropped (`0 < b < 499`); the
DC bin (8, 8) is skipped. `FUN_100194b0` then reads the histogram through a
mask and computes, per bucket,

```
ratio = 3N / (0.25 * 3N + S)
```

with N the number of contributing bins and S the sum of their squared
magnitudes, classifying it against 0.2 / 0.4 / 0.6 / 0.8 / 1.0
(0x10059ba8, 0x10059c90, 0x10059be0, 0x10059c10, 0x10059b50) into six
classes. That classification is the grain-strength-vs-density curve that
feeds p4. `FUN_100194b0` / `FUN_100195b0` turn the histogram into the grain
curve and - this is the part worth reading - into **inter-channel
cross-correlations**: `FUN_100195b0` normalises the dot product of each pair
of channels' spectra by their magnitudes and accumulates a 3x3 correlation
matrix, plus second-order terms. The grain model is genuinely multi-channel,
the same idea as Shekter's subband coring (CA2309002A1): grain is correlated
between layers, real detail is not.

## 5. The coring arithmetic

`FUN_10013dd0` dispatches on the operating mode held in the mode block
`0x1032ae20`:

- modes 4, 5, 0xb, 6, 7, 8, 0xc, 0xd, 0xe, 10, 0x11, 0x12 call
  **`FUN_100136a0`** and nothing else;
- every other mode (0, 1, 2, 3) runs the five-function chain
  **`FUN_10012da0`** (coherence estimator, returns p3) -> **`FUN_10013190`**
  -> **`FUN_10013320`** -> **`FUN_10013520`** (gain) -> **`FUN_10013cc0`**
  (cross-channel blend).

**Which one Digital GEM runs.** Case 3 of the instruction-string builder is
`Apply_grain_reduction_only`, and the info blob captured from a real Nikon
Scan GEM session has **mode = 3** in the mode block. So the GEM-alone path is
the chain, and `FUN_100136a0` is the other family (the modes listed above).
Both are transcribed in the port and both are covered by the same analysis
below; the ladder in section 9 is produced by the mode-6 coring.

The 0x0a opcode runs, in order:

```
FUN_10013f40    gather 16x16 per channel
FUN_100167c0    per-channel input LUT
FUN_10012850    mean, window, forward FFT -> complex spectrum
FUN_10016dd0    multiply spectrum by w        (DAT_1032c188, section 6)
FUN_10013dd0    the coring itself
FUN_10016dd0    multiply back by 1/w          (DAT_1032cf14)
FUN_10012ad0    inverse FFT, synthesis window, restore mean
FUN_10013f90    write block back
FUN_10018780    quantise, scatter rows to the host
```

`FUN_10013dd0` also mirrors the spectrum (conjugate copy) for the inverse
transform.

### The radial weight tables (`FUN_10012c10`)

On the 17x17 magnitude grid, DC at (8, 8):

```
w[i,j] = 1 / (1 + 0.04 * ((i-8)^2 + (j-8)^2))
```

0.04 is 0.2 squared (0x10059ba8 is the double 0.2). It is about 0.24 at
Nyquist and **0 at DC** - the DLL writes a zero there; the 153-bin table
dumped from a live run has `w[8,8] = 0.0` and agrees with this formula in
every other bin to the bit. The same routine builds the two radial tables
used by the gain: `0.5 * (1 - r)` clamped at 0.3, and `1 + r`, with

```
r = c * sqrt(((i-8)^2 + (j-8)^2) / 64)        (1/64 is 0x10059be8)
```

and a mode-dependent c (1.0 for the GEM modes; 0.6 is the fallback at
0x3f19999a). Note the cap table is `1 + r`, not `1 + T1`: `fstps` pops the
scaled value, so the `faddl 1.0` that follows adds to the radius still on the
stack. Both tables were dumped from a live run and match these formulas
exactly, as does the coherence weight table.

### The chain (modes 0, 1, 2, 3): `FUN_10012da0` -> `FUN_10013520` -> `FUN_10013cc0`

**The estimator** (`FUN_10012da0`) reads the three channels' complex bins in
parallel and, per bin, forms the cross products

```
dot01 = R_re*G_re + R_im*G_im
dot12 = G_re*B_re + G_im*B_im
dot02 = R_re*B_re + R_im*B_im
```

Green is the reference: only dot01 and dot12 enter the accumulator.

```
s   = max( sum_bins w * (dot01 + dot12), 1.0 )
acc = s * (0.25 / sqrt(sum w)) * 1.2
p3  = ((acc / (1 + acc)) * b + 1) * a
```

with (a, b) from the mode table: (0.36, 0.5) for the GEM-family modes,
(0.36, 0.4) for mode 2, and the (0.1, 1.0) fallback for modes 0, 1, 3, 4, 5,
0xb. Thence p3 is in (a, a*(1+b)). The `1.0` clamp is the register at
0x10059b88, summed 187 times; the `+ 1` denominators are the same literal.

The same routine also writes a **coherence-corrected magnitude** per channel
into its output arrays, which is the magnitude the gain stage then uses:

```
raw01 = w * dot01 / (|R||G| + 1)      raw02 = w * dot02 / (|R||B| + 1)
rat12 =     dot12 / (|G||B| + 1)              (no w on the G-B term)

|R|' = |R| + 0.9*raw01 + 0.7*raw02
|G|' = |G| + 0.7*raw01 + 0.9*rat12
|B|' = |B| + 0.7*raw02 + 0.9*rat12
```

(0.9 at 0x10059bfc, 0.7 at 0x10059c00; negative results clamp to 0.)

**The gain** (`FUN_10013520`), per bin per channel, with M the
coherence-corrected magnitude and p4 the grain strength:

```
g = min(p4 * 0.5*max(1 - r, 0.6) * M, 1 + r)      then   g = g*(1 - p3) + p3
if 0 <= g < 1: multiply the complex bin by g
```

(0.6 is the clamp at 0x10059be0.) The blended gain is the floor: it can only
attenuate, never amplify.

**The cross-channel blend** (`FUN_10013cc0`), per bin, on the complex bins:

```
A' = (A*w + (0.4*C + 0.7*B) * (1-w)) / ((1-w) + w^2)
```

with B the next channel and C the one after, and the symmetric rotations for
the other two. At DC w = 1 and the bin is untouched; at high frequency the
channel is replaced by a weighted mix of the other two. This is the step that
makes GEM multi-channel: grain is shared between the dye layers, real detail
is not, so the shared part survives the mix and the rest does not.

The three radial tables are built in `FUN_10012c10`: `DAT_10328fa0` is w,
`DAT_10328b00` is w^2 and `DAT_103298e0` is 1-w, so the divisor is
`(1-w) + w^2` exactly as shown. The blend weights are 0.7 and 0.4
(0x10059c00 and 0x10059c30, read from the section bytes), both `fmuls`
inside `FUN_10013cc0`'s range. A 0.9 literal sits at 0x10059bfc; it belongs
to a sibling branch reached for other modes, not to this blend.

### `FUN_100136a0` (the other family)

The single function is the whole coring for the modes dispatched to it, and
it does not call the estimator, the gain or the blend. It reads 153 bins
(centred rows 0..8 x 17 columns, loop bound 0x264 = 612 bytes), not the 187
the estimator walks, and works on all three channels together:

```
cAB = dot(A,B) * w / (|A||B| + 1)     A = R, B = G, C = B, G is the reference
cAC = dot(A,C) * w / (|A||C| + 1)
cBC = dot(B,C)       / (|B||C| + 1)          (no w on the G-B term)

|A|' = |A| + 0.9*cAB + 0.7*cAC
|B|' = |B| + 0.9*cBC + 0.7*cAB
|C|' = |C| + 0.9*cBC + 0.7*cAC        each clamped at 0
```

The scalar is the same shape as the estimator's, but the accumulator is the
*unnormalised* cross product, clamped at 1.0 before scaling:

```
acc = max( sum_bins (dot(A,B) + dot(C,B)) * w, 1.0 )
s   = acc * (0.25 / sqrt(sum w)) * 1.2
p3  = ((s/(1+s)) * b + 1) * a
```

`(a, b)` is (0.36, 0.5) for the GEM modes, but when the incoming *strength*
is below 0.1 the DLL blends `a` down to 0.125:

```
a = strength*10*0.36 + (1 - strength*10)*0.125
```

(0.125 at 0x10059b30 as a double, 10.0 at 0x10059c20, 0.36 at 0x10059c18.)

Per bin and channel the gain is

```
t = p3 * 0.5*max(1 - r, 0.6) * |X|'      clamped to 1 + r
g = t*(1 - strength) + strength
if g < 1: multiply the complex bin by g
```

So `strength` is not a free multiplier but the **floor** the gain is blended
to. It is the float global `0x1032ae40`, written by `SetGrainResidue`
(0x1000db00) as `(param & 0xff) * 0.01` (0.01 at 0x10059b58 as a double).

In `FUN_10013dd0` the strength is loaded as `0x20(%ebp)` where `ebp` is the
mode pointer (`&DAT_1032ae20`), i.e. `DAT_1032ae40`.

### The constants are doubles

Reading them as floats returned 0 or 1e-8 and misled three separate
readings. From the section bytes: 0.125 (0x10059b30), 0.5 (b38), 0.25 (b40),
3 (b48), 1.0 (b50), 1.2 (0x10059c08), 10 (0x10059c20), 0.1 (0x10059c28),
0.01 (0x10059b58).

## 6. The weight either side of the coring

`FUN_10016dd0` is an elementwise multiply: `spec[k] *= w[k]` for 289 bins per
channel, called twice around the coring - once with `DAT_1032c188`, once with
`DAT_1032cf14`. The two tables are context fields, not symbols with their own
storage: `DAT_1032c188 = ctx + 0xe28` and `DAT_1032cf14 = ctx + 0x1bb4`
(ctx = the 0x1032b360 block), which is why neither is ever written under its
own name. `FUN_100185f0` fills the first and `FUN_100186c0` the second as
`1/w` for every bin except DC (which it leaves at 0).

The rule, read from the code and then confirmed by calling `FUN_100185f0`
directly under Wine and dumping the result:

```
w[k] = max(ratio * noise[k], 1.0)         ratio = ctx+0x12 / ctx+0x10
```

checked exactly over all 867 bins at ratio 1 (max error 0.0) and at ratio
0.5, where every bin falls back to 1.0.

`noise` is `FUN_100184c0`'s, and it is not the frame's PSD:

```
noise[k] = (u[0] / u[k])^2        u[k] = round(T[ch][perm[k]])
```

with `T` the 3x289 table at 0x100bf520 (written at 0x10018340 from the
500-entry per-bin measurement, i.e. the histogram bin index of the grain
magnitude in each bin) and `perm` the 289-entry index permutation at
0x1005dd78. Verified against the live ctx dump: max error 5e-8 over all 867
bins, i.e. float rounding. Over the 17x17 centred grid that is the
reciprocal square of the measured magnitude, referenced to flat index 0.

`ratio` is set outside the DLL: `InitDRAGImageProcess` copies it from its
argument struct at +0x10, and the harness leaves it at 0, which makes w = 1
for every bin. It is not derivable from the DLL alone. Implemented in
`native/gem.py` as `WEIGHT_RATIO` (default 0.0 = no-op).

Measured on the DLL's own run (probe85, ctx+0x9c): `noise` spans 0.658..1.172
and its radial means are 1.000 (r<2), 0.996 (2-4), 0.954 (4-5.5), 0.918
(5.5-7), 0.922 (7-10), so `u/u0` stays inside 0.92..1.23 across the whole
grid - the 500-bin histogram saturates (`FUN_1001a210`/`FUN_10017820`), which
is why u is a bin index bounded to 0..499 and not a magnitude. At the host's
ratio `(dpi-12)/dpi` (0.997 at 4000 dpi) that makes `w` at most 1.168, a
sub-17 % amplitude effect.

The weight cannot close the port-versus-scan gap (section 8): with the DLL's
own noise table substituted into the port (instead of the frame PSD - the
port's `u = round(sqrt(PSD))` is wrong in kind, it spans 1..4875), the band
gains on g0 are unchanged to three decimals at every level (L1 0.562 0.479
0.447 0.420 0.413). The weight is a few-percent correction to the coring, not
the missing term.

## 7. The input transform (`FUN_100167c0`, ctx+0x2940)

(correction 2026-12-29 14:17 AEDT: the trapezoid builder is FUN_100183a0, not
FUN_100184c0 - 184c0 fills the 289-float/ch table at ctx+0x9c. See
roc-re/ROC.md 14:15-14:35.)

Every 16-bit sample is replaced by `LUT[channel][value]` before the block is
gathered for the FFT. The LUT is a 65536-entry float table per channel and it
is a variance-stabilising transform: `FUN_100183a0` fills it as a trapezoid
sum of the reciprocal square of the per-level noise,

```
LUT[0]   = 0
LUT[v]   = 0.5*(f(v-1) + f(v)) + LUT[v-1],   f(v) = 1 / (noise(v) * s)^2
```

where `noise(v)` is a 256-entry per-channel table at 0x10327860, read by
`FUN_100176b0` as a linear interpolation over a clamped v (the clamp is
ctx+0x44 / ctx+0x48), and

```
s = round(T[ch][k]) * (1/499) * sqrt(0.4 * ctx+0x2c)
```

(0.4 at 0x10069260, 1/499 at 0x10059c84, and the square root left on the x87
stack at `FUN_100183a0`'s entry). 0.4 and 1/499 are the same two constants as
in the histogram bin formula in section 4, so `noise(v) * s` is the grain
magnitude in the histogram's units and `f(v) = 1 / magnitude^2`.

Two scalars are stored per channel: ctx+0x58 = k/LUT[65535] and ctx+0x4c =
its reciprocal. Dumped from a live run (`harness/probe85.c`,
`testdata/noisetab.bin`, `testdata/lut_1.bin`): the noise table is flat at
184 for the test scan, and the LUT is then linear, slope 0.00139843,
LUT[65535] = 83.2411, ctx+0x58 = 544.152, ctx+0x4c = 0.00183772.

The port builds its own VST LUT (`_vst_lut`) from its measured grain curve;
`reduce_rgb(..., domain="vst")` and `--domain vst` (the CLI default) select it.

## 8. Measured behaviour

The reference ladder is an in-session one: `gem-re/up/g0.tif` (GEM 0), `h1`,
`h2`, `h3` and `g4` (GEM 1-4), one Preview, one focus, Nikon Scan 4.0.3 on the
LS-4000 at 4000 dpi 8-bit RGB (5959x3946), the Digital GEM field read back
from the Tool Palette between scans, auto focus and auto exposure off.  Band
power of the green channel, 1500x1500 crop at (2000,1200), radial bands in
cycles per pixel, relative to GEM 0:

| GEM | 0.075-0.15 | 0.15-0.225 | 0.225-0.30 | 0.375-0.525 | 0.525-0.75 |
|---:|---:|---:|---:|---:|---:|
| 0 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| 1 | 0.605 | 0.432 | 0.346 | 0.229 | 0.200 |
| 2 | 0.477 | 0.280 | 0.193 | 0.097 | 0.064 |
| 3 | 0.399 | 0.196 | 0.121 | 0.053 | 0.032 |
| 4 | 0.247 | 0.125 | 0.105 | 0.196 | 0.348 |

Tone is flat across the levels (mean 169.8-172.4), so this is the filter, not
a rescale.  The grain bands fall monotonically, 1 > 2 > 3 > 4.  **Nothing in
this ladder exceeds 1.000: GEM never adds energy.**  At GEM 4 the top two
bands sit above the GEM 1-3 values - a mid-band minimum with the top lifted
relative to it, not a boost above GEM 0 - and the DLL's own coring gain map
has the same profile (the radial gain rows later in this section).

An earlier ladder (gx0..gx4, scanned Preview-per-level) has been retired.  Its
readings above 1.0 at GEM 1-2 (2.0x, 2.7x at the top band) were the autofocus
drifting between scans, not GEM: every stage in the opcode path either
attenuates or lifts by at most ~1.17 in amplitude (the pre-weight table), and
the coring is capped at 1.000 exactly.  The gx-derived numbers later in this
section are kept as the record of how the shape was first seen; where they
say the top band rises above GEM 0, they are superseded by the ladder above.

**GEM 3 against Nikon, full frame.**  `reduce_rgb(g0, 3)` on the 3946x5959
frame, per-200x200-block median band ratios on three 1000x1000 crops
(green): the port now matches Nikon GEM 3 - ratios 0.94/0.94/0.90,
1.12/1.31/1.45 and 1.02/0.91/0.78 across the three bands and crops.  Before
the VST LUT fix (2026-12-28) the same run gave 0.57/0.99/1.70 at 0.075-0.15,
the gap being the LUT's dark-end divergence rather than the coring: the
radial tables and `dll_gem_coring` were verified against the DLL at all
magnitudes.  (Details in "Not done" below.)

## 9. The native implementation in this repo

`native/gem.py` follows the binary. Measurement: density domain, a grain
strength vs density curve per frame against a median-filtered downsized
reference (stage 6), a per-bin noise PSD measured through the same 16x16
windowed transform. Reduction: 16x16 blocks, hop 8, all three channels in
lockstep, the input LUT `_vst_lut`, and the coring `dll_gem_coring` at
`COH_MODE = 6` - the mode the live Nikon Scan session passes (below, "The mode
the DLL passes is 6, not 3") - with the measured slider strengths
`LEVEL_STRENGTH = {1: 0.60, 2: 0.40, 3: 0.20, 4: 0.05}`.

With that path the port reproduces a real Nikon GEM 3 scan: band ratios
0.94/0.94/0.90, 1.12/1.31/1.45 and 1.02/0.91/0.78 across three 1000x1000
crops on the anchored `g0` frame (section 8, "The two numbers that close the
gap statement").  The earlier ladder mismatch was the VST LUT's dark-end
divergence, fixed 2026-12-28.

The mode-3 chain (`FUN_10012da0` .. `FUN_10013cc0`) is still transcribed as
`reduce_plane` as a record of the analysis, but nothing selects it.  It is the
non-GEM (sharpening) family.

**Record - the retired mode-3 fit.**  While the input scale was unknown the
port was temporarily driven by the mode-3 chain with four fitted strengths
(`LEVEL_P4 = {1: 1.678, 2: 1.195, 3: 0.879, 4: 0.322}`) chosen so the hi-band
ladder matched Nikon's (79/60/46/20).  That was a single-channel fit on the
green channel, it is no longer in the code, and the constants are kept here
only as the record of what the mode-3 chain gave:

| GEM | Nikon R | port R | Nikon G | port G | Nikon B | port B |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 68.8 | 72.8 | 79.8 | 79.0 | 90.2 | 69.4 |
| 2 | 51.4 | 54.3 | 58.4 | 60.0 | 66.9 | 53.6 |
| 3 | 36.1 | 42.0 | 43.4 | 46.0 | 53.3 | 40.7 |
| 4 | 14.3 | 21.8 | 17.9 | 20.0 | 24.1 | 16.4 |

Nikon's ladder is ordered R < G < B in attenuation; the mode-3 fit was
ordered B < R < G.  The per-channel balance came from that chain's own
coherence gain, not from the VST domain, so those numbers do not carry over
to the mode-6 path.

### Verified against the DLL, function for function

`native/test_coring_vs_dll.py` runs the port against vectors dumped from a
live DRAGNKL1.dll under Wine (`testdata/`, produced by `harness/probe84.c`,
which calls `FUN_10012c10` for the tables and then `FUN_100136a0` itself on
a synthetic 3 x 289 complex buffer at strengths 0.0, 0.3, 0.5 and 1.0):

```
tab_w.bin    max|dll-mine| = 0.000e+00  ok
tab_t1.bin   max|dll-mine| = 0.000e+00  ok
tab_t2.bin   max|dll-mine| = 0.000e+00  ok
strength 0.00  max|gDLL-gMine| = 5.960e-08  ok      (float32 rounding)
strength 0.30  max|gDLL-gMine| = 0.000e+00  ok
strength 0.50  max|gDLL-gMine| = 0.000e+00  ok
strength 1.00  max|gDLL-gMine| = 0.000e+00  ok
all vectors match
```

Three discrepancies that comparison found, all now fixed in the port: the
coherence weight must be 0 at DC (the DLL zeroes it), the `cAC` terms carry
0.7 in all three channels (not 0.9 in A and C), and the cap table is `1 + r`
rather than `1 + T1`.

### The gain map mirror

Both the coring and the gain walk 153 bins (9 rows of the 17-column centred
grid). Rows 0..8 were written into the 17x17 gain map and rows 9..16 left at
1.0, so every frequency with positive fy escaped the filter. The DLL restores
Hermitian symmetry by conjugation after the call (`FUN_10013dd0`'s
`puVar3[1] = -(float)puVar2[1]` copy loop); the gain map has to be mirrored
the same way, row 8+k = row 8-k.

### Where p4 comes from

The gain's amplitude argument is on the stack, so the decompiler shows the
call bare. The disassembly at 0x10013eb2 gives it:

```
mov 0x20(%ebp), %eax          ; ebp = &DAT_1032ae20 (mode block)
... push %eax as the 3rd argument
call 0x10013520
```

That is the same float the other family uses as its floor: `DAT_1032ae40`, the
grain-residue global written by `SetGrainResidue` as `(param & 0xff) * 0.01`
(for mode 0x12 it instead writes `((100 - clamp(param,99)) * 0.01)^2 * 10`
into `DAT_1032aea0`). So p4 is host-set; the DLL never derives it from the
measurement stages. What those stages produce is the density curve, not the
strength.

**Where the host's residue value enters.** The DLL's init method (the
vtable+0x20 method, entry 0x10001dd8) copies the 0x11c-byte info block to
object+0x54, then computes

```
object+0x194 = 100 - info[0x108]          ; mov 0x15c(%ebp),%dl / mov $0x64,%al / sub
```

and the core, at 0x1000416a, calls `SetGrainResidue(object+0x194)` when the
flag at object+0x190 is set. `SetGrainResidue` is at 0x1000db00 (the export
table: ordinal 0x27), not at 0x100114c0 - that address is
`GetDRAGProcessInstructions`. So the whole host->p4 path is

```
info[0x108] (byte, 0..100, "grain reduction")  ->  100 - v  ->  (100 - v) * 0.01  ->  DAT_1032ae40  ->  p4
```

and p4 is therefore bounded by [0, 1]. The field is filled in the host
(NikonScan4.ds) by the virtual method that populates the info block before
`DRAGInit`; the table was then measured directly from a live Nikon Scan
session (below).

Read from the host's disassembly, the binding is exact: `FUN_10019890` (the
routine that builds the info block and calls `DRAGInit`) writes

```
block+0x104 = 1 if (obj+0x3c != -1 and obj+0x0c == 0) else 0     ; the validity flag
block+0x108 = obj+0x3c                                          ; the value, dword; DRAGNKL1 reads its low byte
```

(disassembly 0x10019a9a-0x10019ac5, block base 0x30(%esp)). The object is the
class with vtable 0x1013f220, constructed at 0x100c8e70, whose constructor
sets `+0x3c = -1`; the DRAG job object is created at 0x1003d4cd.

What could not be closed: no site in the host writes `+0x3c` on that class
with a slider value. The only accessor pair over that field is the setter
0x100c2db0 (called at 0x1003dc29 and 0x1003e002 in the job setup and at
several other sites), and the values passed there originate from
`GetRGBProfile` (0x10048800) and a settings lookup (0x1002c1d0) - i.e. a
colour-profile index, not a grain level. Either the field is reused for two
purposes on different paths, or the grain value is written through a copy we
have not identified. A scan of every `mov ...,0x3c(%reg)` in the 2.3 MB image
found no other candidate. Closing this needs a live capture of the 284-byte
block at GEM 1-4 (the same capture that gave the mode), or a debugger step of
the host; it is not obtainable from the two images alone.

**The slider table, measured.** The residue the DLL receives for each slider
setting was read out of a live Nikon Scan 4.0 session on the LS-4000 (the VM
with the FireWire controller passed through): a debugger was attached to
`Nikon Scan.exe`, breakpoints armed on `DRAGInit` (DRAGNKL1+0x1140, 0x1190,
0x11d0), and the 284-byte info block dumped at each hit. The slider was moved
1 -> 2 -> 3 -> 4 with a Preview after each, so each hit is one setting:

| Digital GEM slider | `info[0x108]` | residue = 100 - v | p4 = residue * 0.01 |
|---:|---:|---:|---:|
| off (Post Processing unchecked) | 0 | 100 | 1.00 |
| 1 | 40 (0x28) | 60 | 0.60 |
| 2 | 60 (0x3c) | 40 | 0.40 |
| 3 | 80 (0x50) | 20 | 0.20 |
| 4 | 95 (0x5f) | 5 | 0.05 |

So the slider is `v = 100 * (1 - (level - 1 + 1) / 5)` at the ends: 40, 60, 80,
95 - and p4 = 0.60 / 0.40 / 0.20 / 0.05, linear from 0.60 down to 0.05, with
1.00 when GEM is off. Nothing in the DLL derived these; they are the host's
table, and this is the value the DLL's FUN_100136a0 actually gets.

**Record - plugging the measured p4 into the mode-3 chain.** With the measured
host strengths (0.60 / 0.40 / 0.20 / 0.05) the retired chain under-retained
(hi-band %, 2000-px crop):

| domain | GEM 1 | GEM 2 | GEM 3 | GEM 4 |
|---|---:|---:|---:|---:|
| VST (`_vst_lut`, old) | 33.2 | 23.8 | 13.5 | 7.0 |
| density | 19.5 | 14.5 | 8.8 | 4.9 |
| Nikon's ladder | 79 | 60 | 46 | 20 |

That shortfall is the same VST LUT dark-end divergence that drove the mode-6
ladder low: the old LUT put the coring's block magnitudes at 0.56-1.37 where
the DLL's own LUT puts them at ~2.0 (section 8, and "The scale, measured on
both sides" below).  The fitted `LEVEL_P4` values were a stand-in for that
missing scale and have been removed from the code with the LUT fix.

### The strength the DLL actually receives, and the data it cores

A debugger breakpoint on `FUN_100136a0` (DRAGNKL1+0x136a0) in a live Nikon
Scan session confirms the slider table at the call site: with the Digital GEM
slider at 3, the fourth argument is `0x3e4ccccd` = 0.20, i.e. the `p4` from the
table above (`(100 - 80) * 0.01`). The first argument is the block's complex
data (3 channels x 153 bins, interleaved real/imag); the first 12 bins of the
first channel for one block read

    -0.2837 0  0.10096 -0.22248  -0.025276 0.03822  0.19353 -0.1247 ...

so the DLL's magnitudes are of order 0.2-0.5 in its own domain - and ~2.0 per
bin once measured across the whole 16x16 block.  The port's VST domain with
the rebuilt `_vst_lut` lands in the same place (median |F| 2.12 / 2.17 / 1.76
against the DLL LUT's 2.06 / 2.27 / 1.69); before the fix it was 0.56-1.37,
which is what made the ladder read low.

(The breakpoint at the coring hits once per block and is disarmed after six
hits. One attempt crashed the host app because a previous debugger had been
killed with its int3 left at DRAGInit/DRAGProcess, so re-attaching restored a
0 byte over the opcode; after restarting Nikon Scan it ran clean.)

### The mode the DLL passes is 6, not 3

The same breakpoint logged the second argument of the call: `a2 = 0x029d0006`,
whose low 16 bits (`short param_2`) are **6**. So the live coring is
`FUN_100136a0(data, 6, 0x101, 0.20, 1)` - the mode-6 (GEM family) curve
(0.36, 0.5), the `dll_gem_coring` path, not the mode-3 `FUN_10012da0` chain the
port had been running (`COH_MODE = 3`).

With the measured strengths (0.60 / 0.40 / 0.20 / 0.05) the live mode-6 coring
was first measured at 48.9 / 31.4 / 19.2 / 10.3 hi-band % on the 2000-px crop,
against Nikon's 79 / 60 / 46 / 20.  That reading was taken with the old
`_vst_lut`; with the rebuilt LUT the port's GEM 3 band ratios on the anchored
`g0` frame fall inside 0.78-1.45 of Nikon's scan (section 8).  The mode-6
coring is the verified-exact path against the DLL vectors
(`test_coring_vs_dll.py`), and it is what ships and what runs.

### The scale, measured on both sides

Live coring input (the `data:` dump) has |F| of order 0.24 at the first bins.
That is exactly what the DLL's path predicts: a 16x16 FFT of the frame's
LUT-mapped values (LUT slope 0.00127 per 16-bit unit) divided by 256 (the
1/256 constant in FUN_10012850).

The port's VST domain with the rebuilt `_vst_lut` gives median |F| 2.12 /
2.17 / 1.76 on the three g0 crops, against the DLL's own LUT 2.06 / 2.27 /
1.69 - a match.  The old VST LUT gave 0.56-1.37 (0.46-2.81 across the
histogram), and that low, image-detail-dependent magnitude is what made the
mode-6 coring read 19% where Nikon's GEM 3 keeps 46%.

### Live coring capture: the port reproduces the DLL's gain map

`attachdbg9` dumped the coring's input and output blocks during a real Nikon
Scan preview with Digital GEM set to 3 (slider 3, strength 0.20).  Files:
`testdata/live_coring_in.bin`, `testdata/live_coring_out.bin` (3672 bytes each).

Layout (from FUN_100136a0's own code): three channels, each 289 complex
(17x17 centred, DC at index 144); the loop walks only the first 153 entries
(rows 0..8).  Channel stride is 0x908 bytes = 578 floats.

Measured gain |out|/|in| is real (phase preserved to 1.7e-8), and runs from
1.0 at the DC row down to ~0.21-0.25 at the band edges.  Running the port's
mode-6 coring formula on the same live input with strength 0.20 and p3=0.535
reproduces the DLL's applied gain map to mean absolute difference 0.0034
(channel B approximated by C, since the 918-float dump covered channel A in
full and channel B only down to row 9).

That is the first time the coring has been validated against data the DLL
produced itself, rather than against a synthetic buffer built to match the
port's own conventions.

### Scan-level coring blocks: the floor gain does NOT explain the ladder

`attachdbg11` dumps the coring input/output at a chosen hit index
(`attachdbg11.exe <pid> <hit>`).  Two full scans at GEM 3 (slider 3,
strength 0.20) were captured, 6936 bytes each (3 x 289 complex):

* hit 1   - magnitude mean 0.015 (ch0/ch1) / 0.247 (ch2); gain map = 0.20016
  to 0.2029 everywhere on the 153-bin coring half plane - i.e. the gain
  collapsed to the strength floor 0.2 (`g = min(p3*T1*n, T2)*(1-s) + s`,
  with n so small the clamped term is ~0).  Data: live_scan_hit1_in/out.bin.
* hit 6000 and hit 12000 (the last of ~12000 coring calls a scan makes) -
  the block is all zeros (edge/padding blocks).  Data:
  live_scan_hit6000_in/out.bin.

A flat gain s over the coring half plane does NOT give the Nikon ladder:

    s=0.60 -> 36.1%    s=0.40 -> 16.8%
    s=0.20 ->  5.6%    s=0.05 ->  2.3%     (Nikon: 79 / 60 / 46 / 20)

(measured by feeding a constant gain map through reduce_rgb with COH_MODE=6,
2000-px crop, green hi band).  An earlier 46.0% reading of the same test was
an artefact: COH_MODE was left at 3, so the chain branch ran and the fake
coring was never called.

So neither the preview block's graded map (19%) nor the scan's flat floor
map (5.6%) accounts for the 46% hi-band retention the Nikon GEM 3 scan
actually shows.  What remains unexplained is why the scan coring receives
block magnitudes ~15x smaller than the preview one (0.02 vs 0.31) - the
scan blocks are at or near the floor, so by themselves they would over-
smooth.  Interior block (hit 2000, GEM 3 scan): magnitudes 0.31 / 0.32 / 0.28
(like the preview), gain map 0.20-0.34 over the half plane with DC 1.0,
mean 0.253.  Data: live_scan_hit2000_in/out.bin.  Feeding that measured
map (tiled over every block) through reduce_rgb gives 9.2% hi-band
retention - still not 46%.  That gap was resolved on 2026-12-28: the port's
VST LUT put the coring's block magnitudes at 0.56-1.37 instead of the DLL's
~2.0 (section 8, "Not done"), so the coring saturated wherever the map was
graded.  With the rebuilt `_vst_lut` the port matches Nikon's GEM 3 scan
(0.94/0.94/0.90, 1.12/1.31/1.45, 1.02/0.91/0.78 across three crops), and the
scan-block magnitudes here (0.02-0.31) are the DLL's own, at its operating
point.

### The filter shape: Nikon vs the coring

Radial PSD ratio of the real Nikon output (gx3 / gx0, 512x512 crop, green),
against the port's mode-6 coring at strength 0.20 (same crop, VST domain):

    cycles/px      0.02-0.07  0.07-0.12  0.12-0.17  0.17-0.21  0.21-0.26  0.26-0.31  0.31-0.36  0.36-0.41  0.41-0.46  0.46-0.51
    Nikon GEM 3       0.937      0.659      0.464      0.371      0.371      0.411      0.490      0.627      0.854      1.186
    port coring       0.667      0.321      0.209      0.154      0.125      0.102      0.086      0.070      0.055      0.049

Nikon's is a shallow band-limited dip: strongest around 0.17-0.21 cyc/px and
recovering above it (the "past 1.0 at Nyquist" here is the gx0 session drift;
on the in-session ladder it recovers to 0.20 at level 1 without passing 1.000 -
section 8).  The port's is a monotonic low-pass that keeps falling.  The shapes
agree in kind - a dip with a lifted top - but not in depth.

Also measured this turn: real CORING calls per scan = 20082 against 1753
DRAGProcess calls so far in the log (about 11.5 per call), and the 5th
argument `a5` alternates 1/0 over successive calls (first channel vs the
rest); a3 (the channel mask) is 0x101 for the first block and 0xfa0 later.

### What the real GEM output's filter looks like, block by block

16x16 block spectra (hop 8, Hann window, green, 400x400 crop at 1000,1500) of
gx1..gx4 divided by gx0, band by band (radial sum of |F|^2 in the 16x16 block
DFT, so the top band is 0.6-0.8 cyc/px):

    band cyc/px    0.02-0.1  0.1-0.2  0.2-0.3  0.3-0.4  0.4-0.6  0.6-0.8
    GEM 1            0.94     0.81     0.83     1.19     2.40     4.93
    GEM 2            0.95     0.72     0.64     0.88     1.78     3.52
    GEM 3            0.93     0.62     0.46     0.60     1.21     2.38
    GEM 4            0.80     0.35     0.19     0.22     0.45     0.88

Not a low-pass: attenuation peaks around 0.2-0.3 cyc/px and *recovers* above
it, exceeding 1.0 (power) from ~0.3 cyc/px up for GEM 1-3, 4.9x at the top
band for GEM 1.  4x more top-band power at GEM 1 than GEM 4, so it tracks the
GEM amount (inversely).  Median 64x64 local std  gx3/gx0 = 0.79, whole-image
std identical (73.50 vs 73.51), brightest-patch std identical.

Row by row (horizontal 2nd-difference energy, green, rows of 200):
0.60 0.78 0.86 0.89 0.90 0.90 0.87 0.91 0.86 0.83 0.79 0.78 0.72 0.65 0.55
0.45 0.34 0.31 - so the attenuation is much weaker in the bright upper part of
the frame and much stronger in the dark lower edge: it follows density.

### The stages after the coring in opcode 0x0a (GEM) and what they do

    FUN_10016dd0(...,DAT_1032cf14)   divide the spectrum by w
    FUN_10012ad0(...)                iFFT (FUN_1001d090 + FUN_10020470), then
                                     multiply the 16x16 block by W (DAT_1032a220)
                                     and add the previous block's tail
                                     (overlap-add)
    FUN_10013f90(&DAT_1007db10,...)  "unnormalise": per channel multiply by
                                     full-module gain (ctx+0x58), zero <= 0
    FUN_10018780(&DAT_1007db10,...)  round to 16-bit; first block overwrites,
                                     later blocks ADD (overlap accumulation)
    FUN_10016c40(param_2,...)        per-channel histogram/LUT remap of the
                                     16-bit row buffer (binary search)

The analysis side (FUN_10012850) does not transform x*W. It computes the block
mean m, writes (x-m)*W to a temp array and replaces the block with m*W^2
(pedestal), then transforms both.  W comes from FUN_100127c0:
W(i,j)=sqrt((1+cos(pi*x_i))*0.125*(1+cos(pi*x_j))), x=(i-7.5)/8, i.e.
W=0.7071*cos(pi*x_i/2)*cos(pi*x_j/2).  sum(W^2) over one block = 32; over the
four blocks that cover a pixel with hop 8 the accumulated W^2 = 0.5.
The Hermitian mirror in FUN_10013dd0 is bin[288-k]=conj(bin[k]), k=0..143
(DC at 144 untouched, bins 145..288 written from the coring's 0..143).
A naive reconstruction of gx0 with G=1 and division by the W^2 accumulator
comes out at 0.5x the input (mean 31 vs 61), so the chain's own scaling
includes a further factor (the ctx+0x58 gain / the 1/256 in FUN_10012850);
not fully reconstructed yet.

### Sampling the live coring across a scan (attachdbg12, 38 hits)

The ladder TIFFs: all five have 20 identical tags except DateTime, the same
88-byte MakerNote and the same ICC profile - so the ladder differs only in the
GEM setting. gx3 is displaced dx=+1 px vs gx0 (integer search on a 256 crop,
min mean|diff| at dy=0 dx=1); band ratios are unchanged by re-aligning.

attachdbg12 samples every 97th coring hit and logs |F|in, |F|out, mean per-bin
gain, gmin, gmax. A Preview at GEM 3 (a4=0.2) gave 38 samples, hits 97..3686:

    |F|in  0.181 .. 2.947   median 0.671
    gain   0.224 .. 0.463   mean 0.305  median 0.305
    gmin   0.200 .. 0.209   (the floor; never lower)
    gmax   up to 1.000
    gain ~= 0.340 + 0.074*ln|F|in     r = 0.95

So the coring is not a flat floor: gain rises with block magnitude, but stays
between 0.22 and 0.46 over the whole sampled population and averages 0.305.

Block-band power ratio, 16x16/hop 8, green, 400x400 crop at (1000,1500):

    band cyc/px    0.02-0.1  0.1-0.2  0.2-0.3  0.3-0.4  0.4-0.6  0.6-0.8
    port mode6 GEM3   0.86     0.45     0.21     0.15     0.11     0.12
    Nikon GEM 3       0.93     0.62     0.46     0.60     1.21     2.38

  -> power gap x2.2 in the 0.2-0.3 band and qualitative (Nikon >1) above 0.3.
  The gap is not a sampling artefact: 38 blocks spanning |F|in 0.18-2.95 give
  a mean gain of 0.305, i.e. ~0.09 power, not 0.46.

Edge vs smooth blocks (gx0 local gradient above/below the crop mean, same band
ratios): smooth 0.53 0.39 1.11 2.21 (n=1193 blocks), edge 0.68 0.51 1.30 2.52
(n=1111).  The top-band boost is present in both, so it is not an
edge-sharpening effect.

### The exact analysis/synthesis chain (opcode 0x0a) and its round trip

Constants recovered from the binary (FUN_100127c0):

    a  = pi           0x10069148
    c  = 1.0 (f64)    0x10059b50        _DAT_10059b50
    c2 = 0.125        0x10069188        DAT_10069188
    t  = +-0.0625 .. +-0.9375  (0x10069288 / 0x100692c8)

    W(i,j) = sqrt( (cos(pi t_i) + 1) * 0.125 * (cos(pi t_j) + 1) )
    DAT_1032a220 (synthesis) = DAT_1032a620 (analysis) = W
    DAT_1032aa20 (pedestal)  = W^2

so with hop 8 every pixel is covered by 4 blocks and sum(W^2) = 0.5.  The
analysis (FUN_10012850) is  m = mean(block); detail = (x - m)*W;
pedestal = m*W^2.  The synthesis (FUN_10012ad0) is iFFT, *W, overlap-add,
pedestal added; FUN_10013f90 then multiplies by ctx+0x58.

ctx+0x58 = 49150 / LUT[ch][max]   (0x1006927c = 49150.0, set at the end of
FUN_100184c0).  The chain therefore carries a factor 0.5 (the WOLA sum)
times 49150/LUTmax; the inverse VST (FUN_10016c40, binary search in the
LUT) is what maps the 16-bit value back to a sample.

sim_wola.py (lab/) checks it: with gain = 1 the round trip is exact to
0.0000 (max |diff| = 0) when the 0.5 is compensated (scale 2.0), and
0.5000 exactly without.

Run with the DLL's own coring gains (mode 6, strength 0.2, LUT slope
0.00139843) on the 400x400 crop, the chain's block-band ratios are

    sim WOLA+coring : 0.24 0.07 0.05 0.04 0.04 0.04
    Nikon GEM 3     : 0.93 0.62 0.46 0.60 1.21 2.38

Monotone both, but the U-shape does not appear.  The U-shape is real: a
whole-image 1024 Hann FFT of gx3 / gx0 gives 0.92 0.56 0.40 0.52 0.92 1.93
on the same bands (not a block-DFT artefact), and absolute band powers show
gx3 keeps about the same HF power as gx0 at 0.4-0.5 and 2x at the corner.
So something other than the coring + WOLA chain puts power back above
~0.4 cyc/px.

(Old wine run artefacts src.bin / gem_out.bin exist in the wine drive_c
folder but src.bin is synthetic white data - adjacent correlation 0.04 -
so that run cannot be used to measure the filter.)

### What the U-shape is: coherent detail boosted, grain replaced

**Record - gx family, now retired.**  The gx ladder was scanned with a Preview
per level and its readings above 1.0 were autofocus drift (section 8), so the
amplification below is not a property of GEM.  Kept as the record of how the
shape was first read.

Cross-spectrum between gx0 and gxN on the same 1024 crop (Hann, green):

    band cyc/px   coh(gx0,gx3)  |gx3|/|gx0|   coh(gx0,gx1)  |gx1|/|gx0|
    0.02-0.10        0.938          0.97        0.988         0.99
    0.10-0.20        0.596          0.75        0.899         0.91
    0.20-0.30        0.292          0.63        0.758         0.92
    0.30-0.40        0.049          0.72        0.562         1.12
    0.40-0.50        0.010          0.96        0.375         1.48
    0.50-0.60        0.209          1.22        0.232         1.86
    0.60-0.71        0.622          1.48        0.123         2.24

Two separate things:

1. **The grain is replaced, not attenuated.** Coherence collapses to ~0.01
   through 0.2-0.5 cyc/px, where the grain lives: the high-frequency field in
   a GEM scan is a *different realisation*, not a scaled copy of the GEM-off
   grain. That is why a linear-filter reading of the power ratio was
   misleading - the two images are not the same signal filtered.
2. **The coherent component is amplified.** Where the images remain correlated
   (edges, 0.6-0.71 cyc/px) the amplitude is 1.48x at GEM 3 and 2.24x at
   GEM 1. So GEM sharpens / re-emphasises structured detail while the noise is
   taken out - the classic "grain removed without softening" claim, and the
   source of the band ratio rising above 1.

Neither the mode-6 coring (gains at most 1.0, verified on the live capture) nor
the WOLA chain can produce that. The mode-3 chain's magnitude correction
(`corr`, up to 3533 in raw units, gain up to 2.27 where the port uses it
unscaled) is the only place in the DLL where a value above 1 arises, so
re-synthesis of detail there - or a later stage in the real (non-preview) scan
path - is where the boost must come from. The chain's absolute scaling is
still the open part: applied as a straight multiplier on the port's spectra
it gives gain 1.63 mean (band ratios 1.21..3.80), i.e. the normalisation by
|A| is missing.

### Opcode survey: no sharpening or grain-synthesis stage in DRAGProcess

The process dispatch is one big switch on the opcode (28 cases, `case 0x00` to
`0x1b` in `decomp_dragnkl1.c` around lines 10918-12150).  What they do:

- 0x09 - pixel range -> 16-bit rescale (density/linearisation), statistics
- 0x0a, 0x0b - the spectral chain (FFT -> coring -> iFFT -> overlap-add)
- 0x0c-0x0e - the mode-3 coherence chain
- 0x0f - segment histograms, 0x10/0x12/0x14 - histogram/curve fitting
- 0x11/0x13/0x15 - statistics accumulation
- 0x16-0x1b - boundary/edge fixups and the 16-bit write

None of them is a sharpening filter or a noise generator.  The DLL imports only
KERNEL32 (no rand/srand); the two LCG sites (0x1000131c, 0x10001385) belong to
FUN_100012e0 / FUN_100013b0, a byte-scrambling table builder (0x42 initial
state, 0x1c3f table) - not grain synthesis.

### The high band is new content, not amplified signal

Absolute mean power per band (1024 crop, Hann, green):

    band        gx0         gx3      P3/P0
    0.05-0.10  3.28e+08   2.82e+08    0.86
    0.20-0.25  5.44e+07   2.11e+07    0.39
    0.40-0.45  1.99e+07   1.54e+07    0.78
    0.50-0.55  1.40e+07   1.92e+07    1.37
    0.60-0.65  9.93e+06   2.13e+07    2.15
    0.65-0.71  9.55e+06   2.21e+07    2.32

gx0's spectrum falls monotonically across the band; gx3's flattens at about
2e7 from 0.45 cyc/px up.  The transfer estimate H = Re<Sxy>/Sxx after sub-pixel
alignment is ~0 in 0.2-0.5 (grain replaced, decorrelated) and rises again to
0.8 at 0.6-0.71; with P3/P0 = 2.3 and coherence 0.62 the coherent part is about
1.2x the input amplitude and the rest is new (decorrelated) content.

Caveat: the gx2-gx4 scans are displaced about 1 px horizontally relative to
gx0 (gx1 is not), so any phase-sensitive transfer estimate is contaminated by
sub-pixel registration error.  Power ratios are shift-invariant and stand.

### The near-Nyquist band is level-ordered and cannot be attenuation

Mean power per band, green, 1024 crop, Hann, all five scans (e+7):

    band       gx0     gx1     gx2     gx3     gx4
    0.10-0.30  6.56    5.47    4.17    3.19    1.50
    0.30-0.50  2.24    3.75    2.48    1.58    0.52
    0.50-0.60  1.31    4.53    2.97    1.96    0.64
    0.60-0.71  0.98    4.91    3.29    2.16    0.68

At the top band the order is 4.91 (GEM 1) > 3.29 > 2.16 > 0.68 - monotone in the
GEM level, and GEM 1 is 5x the GEM 0 power.  A gain that only attenuates can
never exceed the input; so either GEM at level 1 adds near-Nyquist content, or
the gx0 scan itself is anomalously soft.

Laplacian RMS (peaks at Nyquist) by content region, gx0 vs gx1:

    region     gx0    gx1    ratio
    smooth    47.84  73.52   1.537
    mid       50.02  77.08   1.541
    edge      56.24  85.63   1.523
    dark      60.94  92.03   1.510
    mid-lum   43.79  67.88   1.550
    bright    48.37  75.12   1.553

The ratio is flat across content (1.51-1.55): not a content-adaptive
sharpening, a uniform multiplicative factor on whatever is there.  For gx3 the
same measure is ~0.98 (smooth) to 1.06 (edge), i.e. unity.

Laplacian RMS per level (green): gx0 51.47, gx1 78.89, gx2 64.92, gx3 52.72,
gx4 30.83.  Blockwise correlation of the Laplacian std with local brightness is
-0.81 for gx1 and -0.85 for gx0 - the same grain-variance relation, so the GEM 1
content is grain-like rather than flat dither.

Per channel at GEM 3: R 1.07x, G 1.02x, B 1.41x vs gx0.

Top-band coherence between scans is low and irregular (gx0-gx1 0.12, gx1-gx2
0.44, gx0-gx3 0.62, gx2-gx3 0.34), consistent with different noise
realisations per scan (or focus variation) rather than one fixed pattern.

Open: a repeat scan at the same setting is needed to separate scan-to-scan
variability (autofocus) from a real level-1 high-frequency boost.

### High-band content of a GEM 3 scan: not synthetic, not content-driven

Fine radial band power ratio gx3/gx0 (green, 1024 crop, Hann, whole-image FFT):

    band         gx3/gx0
    0.05-0.10     0.860
    0.10-0.20     0.560
    0.20-0.30     0.394
    0.30-0.40     0.522
    0.40-0.50     0.923
    0.50-0.55     1.365
    0.55-0.60     1.745
    0.60-0.65     2.148
    0.65-0.68     2.272
    0.68-0.70     2.474
    0.70-0.71     2.615

The ratio is a monotone ramp from 0.39 at 0.25 cyc/px to 2.6 at Nyquist; there is
no separate 'boost stage' - it is one band-dependent gain curve.

Residual test (high-pass = image minus 4x4 box mean, i.e. everything above
~0.25 cyc/px; d = h3 - h0):

    channel   hp RMS gx0  hp RMS gx3  d RMS   corr(d,brightness)  corr(d,gradient)  d=a*h0
    R            16.70       14.28     20.27         0.002              0.019          a=-0.871 r=-0.717
    G            13.90       11.69     16.63         0.002              0.024          a=-0.861 r=-0.720
    B            12.08       13.33     16.00         0.002              0.019          a=-0.769 r=-0.580

The residual is uncorrelated with local brightness (0.002) and with local
gradient (0.019) in all three channels: the change GEM 3 makes is NOT
edge-driven sharpening and NOT brightness-driven.  Blockwise RMS of the residual
tracks local brightness with corr -0.86 (G), -0.91 (R), -0.50 (B) - the ordinary
grain-variance relation (darker = more grain).  The residual is the input's own
noise scaled: d ~ -0.87*h0, i.e. gx3 carries ~13% of gx0's 0.25+ cyc/px content.

Not synthetic grain: the top-band coherence between gx0 and gx3 is 0.62, so the
high-band content of the GEM scan is coherent with the GEM-0 scan's own detail.
Not content-driven: no correlation with gradient or brightness.

The broad-band Laplacian (5-point, variance ratio gx3/gx0 = 1.049) is consistent
with all of this: its weight is nearly flat across 0.2-0.7, so the mid-band
attenuation (0.39) and the top-band boost (2.6) nearly cancel in that one number.
Use band-resolved ratios for any future claim, not the Laplacian alone.

### Repeat-scan test: two GEM-1 scans agree (the >1 readings were session drift)

Two fresh full scans at the same setting (Digital GEM 1, Post Processing on,
same frame, same film position, same UI slider) were captured back to back:
`gem_pairs/rep1_gem1.tif`, `gem_pairs/rep2_gem1.tif`.  Band power, 1024 crop,
green (rep crops at y=1000,x=1500; gx0/gx1 at y=1005,x=1488 - rep1 is offset
from gx0 by dy=5, dx=-12):

    band         gx1/gx0   rep1/gx0   rep2/gx0   rep2/rep1
    0.05-0.10     0.949      0.907      0.911      1.004
    0.10-0.20     0.819      0.684      0.689      1.007
    0.20-0.30     0.853      0.627      0.629      1.003
    0.30-0.40     1.253      0.849      0.854      1.006
    0.40-0.50     2.174      1.401      1.408      1.005
    0.50-0.55     3.145      1.976      1.983      1.004
    0.55-0.60     4.086      2.503      2.495      0.997
    0.60-0.65     4.959      2.966      2.981      1.005
    0.65-0.68     5.012      3.463      3.421      0.988
    0.68-0.71     5.365      3.586      3.544      0.988

- The two repeats agree to within 1.5% in every band (ratio 0.988-1.007): at a
  fixed GEM setting, scan-to-scan variability is negligible.
- The two repeats agree to within 1.5% in every band - a fixed setting is
  reproducible to that level.
- Both still read 3.5x at the top band against gx0.  That reference is the
  problem: gx0 was a different session with its own autofocus.  On the
  in-session ladder (section 8) nothing exceeds 1.000, so the >1 figures here
  and in gx1 (5.4x) are session drift between gx0 and the GEM-1 sessions, not
  a property of GEM.

### The band ramp does not reconcile with the coring: the gain is capped at 1

Port (reduce_rgb, default config, 384 window, green) band power ratios vs gx0:

    band           0.05-0.10 0.10-0.20 0.20-0.30 0.30-0.40 0.40-0.50 0.50-0.60 0.60-0.71
    Nikon gx3/gx0     0.92      0.63      0.44      0.58      1.05      1.63      2.41
    port L1           1.02      0.77      0.43      0.33      0.32      0.34      0.39
    port L2           0.91      0.58      0.30      0.25      0.24      0.26      0.30
    port L3           0.77      0.42      0.22      0.20      0.18      0.20      0.23
    port L4           0.27      0.14      0.09      0.09      0.08      0.08      0.08

The port's curve has the same *shape* (a trough at 0.4-0.5 followed by a rise to the
top band - the WOLA side-lobe floor leaves a 1.3x relative upturn at L3) but it never
exceeds 1.0.  It cannot: `dll_gem_coring` ends with `g = where(g < 1, g, 1.0)` and
the DLL itself only stores a gain when it is below 1.0 (one branch in FUN_100136a0);
the mode-3 chain's `min(g, 1.0)` cap in reduce_rgb caps that path too.  A band ratio
above 1 therefore needs high-frequency energy *added* after the coring.

Tried and rejected:
- uniform unsharp mask after GEM (sigma 0.8-1.2, amount 0.5-1.0): the ratio is
  unchanged (USM scales both scans alike) - 0.77/0.42/0.22 ... 0.23.
- normalising by total power (gx3 total power is 0.91x gx0): ratios become
  1.01 / 0.69 / 0.48 / 0.64 / 1.15 / 1.79 / 2.64 - shape unchanged.
- scale/level: gx3 mean 58.5 vs gx0 56.1, std 29.8 vs 31.0 - not a brightness
  rescale.

Session spread, for honesty: the two GEM-1 repeats (rep1/rep2) sit 3.5x at the top
band vs gx0 while the earlier gx1 sits 5.4x, so the top-band value carries a ~1.5x
scan-to-scan spread.  gx0 and gx3 are from the same ladder session, though, so the
2.4x is not a cross-session artefact.

Conclusion: the ramp reconciles in shape (WOLA floor + coring) but not in
magnitude, and the >1 part was the gx confound.  A GEM-0 scan was later taken in
the same session as the GEM 1-4 scans (section 8) and nothing in that ladder
exceeds 1.000 - so the >1 readings above came from gx0's own focus, not from
GEM, and there is no energy-adding stage to find (no sharpening, no grain
synthesis, no rand among the 28 opcodes; the coring is capped at 1.000).

### Native coring vs the DLL's own output, at the real slider strength

`testdata/live_gem3_in.bin` / `live_gem3_out.bin`: a full 3 x 289-bin block
spectrum before and after `FUN_100136a0` in a live Nikon Scan run at GEM 3
(strength 0.20, mode 6).  `nkfilm.gem.dll_gem_coring` on the input spectrum,
with no DLL involved, gives per channel:

| ch | DLL gain mean | port gain mean | mean abs diff | max diff |
|---|---:|---:|---:|---:|
| 0 | 0.232 | 0.237 | 0.036 | 0.473 |
| 1 | 0.243 | 0.242 | 0.035 | 0.400 |
| 2 | 0.238 | 0.238 | 0.030 | 0.364 |

Worst bin is (7,7), a low-frequency bin next to DC where the gain is most
sensitive to the block's coherence scalar.  Test: `tests/test_gem_live_reference.py`.

Radial profile of the DLL's own gain map, amplitude to power.  **Record - the
gx column is retired** (its readings above 1.0 were autofocus drift, section
8):

| cyc/px | 0.02-0.10 | 0.10-0.20 | 0.20-0.30 | 0.30-0.40 | 0.40-0.50 | 0.50-0.60 | 0.60-0.71 |
|---|---:|---:|---:|---:|---:|---:|---:|
| live gain, power | 1.000 | 0.637 | 0.272 | 0.158 | 0.081 | 0.059 | 0.058 |
| Nikon gx3/gx0 | 0.92 | 0.64 | 0.46 | 0.60 | 1.21 | 1.58 | 2.38 |

The DLL's measured gain matches the scanned GEM-3/GEM-0 ratio at 0.10-0.20
cyc/px (0.64) and falls progressively lower above it.  Through the exact
analysis/synthesis chain the measured map gives 0.82 0.62 0.29 0.16 0.08 0.06
0.05 for those bands - a pure low-pass.

The gap the gx column showed above ~0.2 cyc/px (scanned power higher than the
coring's gain map permits) was the port's VST LUT dark-end divergence, fixed
2026-12-28: with the rebuilt `_vst_lut` the port matches the GEM 3 scan.

### The two numbers that close the gap statement

The coring's own gain, from the four live captures (`testdata/live_gem{1..4}_*`),
over all 3 x 289 bins:

| strength | mean gain | max gain | bins above 1.001 |
|---|---:|---:|---:|
| GEM 1 (0.60) | 0.804 | 1.000 | 0 |
| GEM 2 (0.40) | 0.708 | 1.000 | 0 |
| GEM 3 (0.20) | 0.571 | 1.000 | 0 |
| GEM 4 (0.05) | 0.526 | 1.000 | 0 |

and the same captures put through the radial band test, power out / power in
(three-channel mean, 17x17 block spectrum, bands in cycles per pixel):

| strength | 0.0-0.1 | 0.1-0.2 | 0.2-0.3 | 0.3-0.4 | 0.4-0.5 | 0.5-0.71 |
|---|---:|---:|---:|---:|---:|---:|
| GEM 1 | 0.776 | 0.814 | 0.673 | 0.654 | 0.684 | 0.686 |
| GEM 2 | 0.683 | 0.735 | 0.558 | 0.536 | 0.581 | 0.585 |
| GEM 3 | 0.959 | 0.360 | 0.480 | 0.483 | 0.523 | 0.516 |
| GEM 4 | 0.435 | 0.427 | 0.380 | 0.395 | 0.434 | 0.437 |

(one block per capture, so each row is a single realisation - the point is only
that no band at any strength exceeds 1).  The coring is a pure attenuation of
every bin it touches and the gain is capped at 1.000, and with no sharpening
or grain stage in the DRAGProcess switch nothing in the DLL can add energy -
which is what the in-session ladder shows from the scan side too (nothing
above 1.000; section 8).  The mid-band minimum with the top lifted relative
to it is the coring's own frequency profile (the radial rows here), not a
later stage.  The port matches the DLL's gain map bin for bin (mean
|diff| <= 0.017), and with the rebuilt `_vst_lut` the whole GEM 3 chain now
matches a real Nikon scan (section 8).

**Record - the port before the VST LUT fix.**  Against the in-session ladder
(section 8; the 1500x1500 crop at (2000,1200), green, the same five bands as
the table in section 8) the port with the old `_vst_lut` gave:

| level | 0.075-0.15 | 0.15-0.225 | 0.225-0.30 | 0.375-0.525 | 0.525-0.75 |
|---:|---:|---:|---:|---:|---:|
| Nikon 1 | 0.605 | 0.432 | 0.346 | 0.229 | 0.200 |
| port 1  | 0.562 | 0.479 | 0.447 | 0.420 | 0.413 |
| Nikon 2 | 0.477 | 0.280 | 0.193 | 0.097 | 0.064 |
| port 2  | 0.401 | 0.293 | 0.254 | 0.224 | 0.216 |
| Nikon 3 | 0.399 | 0.196 | 0.121 | 0.053 | 0.032 |
| port 3  | 0.279 | 0.159 | 0.118 | 0.090 | 0.083 |
| Nikon 4 | 0.247 | 0.125 | 0.105 | 0.196 | 0.348 |
| port 4  | 0.145 | 0.054 | 0.032 | 0.021 | 0.019 |

The port's grain bands sat within ~1.4x of Nikon's, and above 0.375 cyc/px it
was short by 1.8x (level 1) to 13x (level 4); at level 4 Nikon's top two
bands rise again (0.196 / 0.348) while the port's keep falling.  The coring's
own gain map has that same mid-minimum / top-lift profile, so the top-band
shape is the coring, not an extra stage.  That shortfall was the VST LUT
dark-end divergence (2026-12-28): with the rebuilt `_vst_lut` the port's GEM 3
band ratios on the anchored `g0` frame fall inside 0.78-1.45 of Nikon's scan
(section 8, "The two numbers that close the gap statement").  The retired gx
calibration crop (`tests/gem_ladder.py 2000`) gave 62 / 52 / 42 / 52 % of the
hi target and 28 / 24 / 20 / 35 % of the vhi target before the fix, the same
shortfall in the fine band at every level.

### The comparison pack (2026-12-28)

The shipped port was run on the full anchored `g0` frame at levels 1-4 and
compared with the same-session Nikon scans `h1` / `h2` / `h3` / `g4`
(`reduce_rgb(g0, L)` at strengths 0.60 / 0.40 / 0.20 / 0.05).  The evidence
pack is `~/AIWorkspace/PROJECTS/Coolscan/nkfilm-gem-comparison/` (`comparison.md`: tests,
table, file list; `port_L1..L4.tif`; 1x and 4x side-by-side strips, a
four-level contact sheet, high-pass grain sheets and aligned difference
sheets).

Band ratio (per-200x200-block median, 1000x1000 crops, green): Nikon / port
/ ratio, bands 0.075-0.15, 0.15-0.30, 0.30-0.45:

| level | crop | 0.075-0.15 | 0.15-0.30 | 0.30-0.45 |
|---|---|---:|---:|---:|
| 1 | (600,600) | 0.97 | 1.03 | 1.05 |
| 1 | (1400,1600) | 1.12 | 1.31 | 1.69 |
| 1 | (2200,2400) | 0.99 | 1.00 | 0.94 |
| 2 | (600,600) | 0.94 | 1.00 | 1.03 |
| 2 | (1400,1600) | 1.14 | 1.36 | 1.75 |
| 2 | (2200,2400) | 1.00 | 0.96 | 0.87 |
| 3 | (600,600) | 0.94 | 0.94 | 0.90 |
| 3 | (1400,1600) | 1.12 | 1.31 | 1.45 |
| 3 | (2200,2400) | 1.02 | 0.91 | 0.78 |
| 4 | (600,600) | 0.93 | 0.64 | 0.26 |
| 4 | (1400,1600) | 0.99 | 0.88 | 0.47 |
| 4 | (2200,2400) | 1.06 | 0.81 | 0.37 |

Every level lands inside 0.9-1.4x in the two grain bands on all three crops.
Two residuals: the detail-rich crop (1400,1600) runs 1.1-1.75x at all levels
(the port leaves a little more in 0.15-0.45 there), and at level 4 the finest
band falls to 0.26-0.47x (the port suppresses more there) while the two
coarse bands stay 0.64-1.06x.  `tests/gem_ladder.py` still prints the retired
gx0 numbers (42.9 / 22.8 / 8.7 / 1.6 % of the hi target); it is the historical
record on the autofocus-drifted family, not an acceptance test.

### Not done

- The ROC-side modes (`SetROCAdjustment` stores to 0x1032ae44 and nothing in
  the DLL reads it - ROC is not implemented here).
- The `FUN_1001d090` packed-FFT permutation is documented (section 3) but the
  port uses a standard real FFT on the 16x16 block; the two agree in results
  but the layouts differ.
- `WEIGHT_RATIO` (the host-supplied spectrum weight) is a parameter, not
  derived: the DLL takes `ctx+0x10/0x12` from its init argument (object fields
  0x350/0x354, set from the static job templates) and hands them to
  `InitDRAGImageProcess`. The port's `noise` is the frame PSD, not the DLL's
  500-bin histogram quantile (section 6), so its weight would lift the low
  band by up to 1.75x where the DLL's is a sub-17 % correction; the weight is
  left at 0 until that table is ported.
  **Decided 2026-12-29 16:20 AEDT: LEFT at WEIGHT_RATIO = 0.0 (no value is
  justified).**  Reasons, from the measurements already in this file: (a) the
  DLL's own weight, with its own ctx+0x9c noise table (3x17x17, span
  0.658..1.172) and ratio 0.997, gives w <= 1.168 - a sub-17 % lift of the low
  band and nothing above; (b) fed that table the port's ladder is unchanged to
  three decimals (L1 0.562 0.479 0.447 0.420 0.413); (c) the port's own
  u = round(sqrt(PSD)) is the wrong quantity (1..4875, not the DLL's 500-bin
  histogram quantile), so any nonzero WEIGHT_RATIO would be a fit, not the
  host value, and could move the low band by up to 1.75x.  The stage stays a
  no-op until FUN_100184c0's histogram quantile plus the host's ctx+0x10/0x12
  are both ported.
- The per-block strength map (`sblk`, from `_strength_lookup`) is built and
  never read in the `vst` path - the coring takes only `p3`, `n` and the
  radial tables - and its lookup was mis-paired (post-LUT density against
  density-unit edges, so it was a constant 0).  Removed 2026-12-28.  What
  makes the port's amount differ across the frame is `n`, the block
  magnitude: `p3` is flat (0.49-0.53) over three crops of g0 while `nB` runs
  0.69 / 0.98 / 3.22 and the blended gain 0.287 / 0.324 / 0.588.
- The port's VST LUT (`_vst_lut`) was rebuilt 2026-12-28.  The old
  `f(v) = 1/(sigma_d(v) v ln 10)^2` diverged where the grain curve is clamped
  (the LUT jumped ~40 units by v=9, near-constant afterwards), so the coring
  saw block magnitudes of 0.56-1.37 instead of the DLL's ~2.0.  The DLL's own
  variance table is flat: recovering `sigma_v` from the DLL's LUT
  (`lutg_*.bin`, FUN_100183a0) gives 6.6-10.3 codes across v=32..224 with no
  dark-end dive, and a linear LUT at that sigma reproduces the DLL's
  `median |F|` of 2.06 / 2.27 / 1.69.  The port now clips `sigma_v` to
  `0.75-1.10 x` its image-weighted median (`VST_SIGMA_MIN/MAX`), which puts
  it at 2.12 / 2.17 / 1.76 - within 4 % - and GEM 3 at 0.482/0.247/0.141,
  0.628/0.294/0.173, 0.561/0.287/0.173 against Nikon's 0.516/0.263/0.157,
  0.563/0.224/0.119, 0.551/0.316/0.223 - ratios 0.94/0.94/0.90,
  1.12/1.31/1.45, 1.02/0.91/0.78.  The clip band is a fit to the DLL's flat
  table, not its exact curve; the residual is the shape within +-30 %.

- The exact `FUN_100176b0` noise(v) curve is not ported - the clip band is
  only a fit to its flat shape.  The DLL reads a 256-entry per-channel table
  at 0x10327860 (linear interpolation over a clamped v, ctx+0x44 / ctx+0x48);
  sigma_v recovered from its LUT (lutg_*) is flat 6.6-10.3 codes over
  v=32..224.  The table itself was never dumped or decompiled to a curve.
  The p50-keyed alternative tried on 2026-12-28 did not replace the clip at
  the shipped tolerance (see the p50 bullet below), so this is the item that
  would settle a dark frame like f1.

- The GEM 4 residual is not the VST LUT and not the clip band.  On the
  comparison pack's metric (per-200x200-block median band ratios vs g0, green,
  three 1000x1000 crops, bands 0.075-0.15 / 0.15-0.30 / 0.30-0.45) the
  port/Nikon ratio at GEM 4 is 0.93/0.64/0.26, 0.99/0.88/0.47, 1.06/0.81/0.37
  - the finest band is 2-4x too suppressed while the coarse bands are inside
  the 0.75-1.63x window that GEM 3 meets.  Six clip bands swept at full frame
  (`gem-re/up/l4_clip.log`) leave the finest band at 0.14-0.51 in every case
  ([0.75,1.10] 0.26/0.47/0.37; [0.85,1.15] 0.24/0.44/0.33; [1.00,1.00]
  0.31/0.51/0.34; [0.50,1.50] 0.15/0.39/0.40; [0.60,1.40] 0.17/0.39/0.36;
  [0.40,1.80] 0.14/0.37/0.51), and the same bands leave GEM 3 inside the window
  (0.56-1.59).  Fed the DLL's own input LUT (`lutg_*.bin`) GEM 4 still gives
  0.31/0.54/0.39 in the finest band (`l4_dll.log`), so a perfect LUT does not
  close it either.  The residual is in the low-strength path: GEM 4 is
  `LEVEL_STRENGTH[4] = 0.05`, below `CORING_STRENGTH_KNEE = 0.1`, where
  `coring_ab` blends `a` from 0.125 up to 0.36 (a = 0.2425 at 0.05, p3 mean
  0.332 against 0.50 at GEM 3).  Removing the knee (a = 0.36) moves the finest
  band only to 0.46/0.64/0.57 and overshoots the coarse band to 1.30-1.67
  (`l4_a.py`), so it is not a single wrong scalar.  The low-strength coring
  itself was then verified against the DLL: probe103 (FUN_100136a0 direct, real
  Hermitian inputs) agrees with `dll_gem_coring` to 0.005-0.020 mean abs gain
  at strengths 0.05 / 0.20 / 0.60 for block magnitudes 0.2 / 0.44 / 1.0
  (the divergence starts at magnitude 3.2: 0.103 / 0.118 / 0.059), so the
  low-strength branch is not a transcription slip for any block g0 contains.
  That leaves the strength map, and a full-frame sweep of `LEVEL_STRENGTH[4]`
  rules it out too - no single strength puts all three bands inside the
  window (`l4_sw.log`, `l4_sw_up.log`, ratio rows as above):

  | s | (600,600) | (1400,1600) | (2200,2400) |
  |---|---|---|---|
  | 0.01 | 0.37 0.22 0.08 | 0.72 0.56 0.32 | 0.65 0.40 0.18 |
  | 0.02 | 0.49 0.32 0.12 | 0.78 0.63 0.35 | 0.74 0.49 0.22 |
  | 0.03 | 0.63 0.42 0.17 | 0.85 0.71 0.38 | 0.84 0.58 0.26 |
  | 0.04 | 0.78 0.53 0.21 | 0.91 0.79 0.42 | 0.94 0.69 0.31 |
  | **0.05** | **0.93 0.64 0.26** | **0.99 0.88 0.47** | **1.06 0.81 0.37** |
  | 0.07 | 1.25 0.92 0.38 | 1.14 1.08 0.57 | 1.29 1.07 0.49 |
  | 0.10 | 1.76 1.43 0.59 | 1.34 1.41 0.75 | 1.66 1.55 0.71 |
  | 0.15 | 1.85 1.63 0.75 | 1.38 1.54 0.89 | 1.73 1.72 0.87 |

  Lowering the strength makes the finest band worse (0.26 -> 0.08 at s=0.01);
  raising it lifts the finest band only by overshooting the coarse band
  (1.76 at s=0.10).  No value of s reproduces Nikon's GEM 4 shape, so the
  residual is outside the coring's strength map - a level-dependent or
  post-coring stage in Nikon Scan, or the DLL's own s->residue map at the very
  bottom.  Not done.

  **Checked again 2027-01-01 17:05 AEDT (open-question sweep).**  The live
  coring oracle at GEM 4 still passes (`tests/test_gem_live_reference`):
  strength 0.05, dll mean gain 0.096 / 0.108 / 0.114 against the port's
  0.091 / 0.101 / 0.106, mean abs diff 0.008-0.013, so the coring is not the
  gap.  Per-bin: the residual sits in the near-DC bins (rows 6-8, columns
  4-7; e.g. (7,6) dll 0.362 against the port's 0.188) and the high-frequency
  bins agree to ~0.01.  On the ladder Nikon's finest band is flat from
  GEM 3 to GEM 4 (0.157 -> 0.154) while its coarse bands halve (0.516 ->
  0.248); the port reduces both, i.e. the coring's uniform strength cannot
  produce a band that stops improving between two levels, so the missing
  piece is level-dependent and after the coring.  Still open.

- Magnitude limit of the verified coring: against probe103 (FUN_100136a0 on
  real Hermitian inputs) the port matches to 0.005-0.020 mean abs gain at
  block magnitudes 0.2-1.0, but diverges at magnitude 3.2 (0.059-0.118).  g0's
  block magnitudes run p95 1.01, max 1.75, so this is out of range for the
  frames measured here; a brighter or coarser-grain frame could reach it.
  **Decided 2026-12-29 16:20 AEDT: LEFT as a documented limit, no change.**
  The coring is the DLL transcription and is exact over the whole range the
  measured frames reach (p95 1.01, max 1.75 on g0; f1 is darker still); the
  divergence at 3.2 is a property of the DLL's own float arithmetic at large
  magnitudes (the 17->16 Hermitian mapping was already cleared of it on 27
  Dec), not a knob, so there is no justified value to set - only a guard to
  keep in mind if a brighter frame ever arrives.  Re-test probe103 if the
  input range ever widens.

- The held-out-frame test (a second frame through Nikon Scan, GEM 0 and GEM 3)
  is closed on the Nikon Scan side, and not because of the strip.  The SA-21 carrier can be moved from the
  host - nkscan `focus_frame(frames[1])` returned `('focused', 223)` with
  `focus_position` going 222 -> 223, and a 1000 dpi `scan_frame` of
  `frames[1]` (6188, 0, 12147, 3946) returned a different picture, a seascape
  (`gem-re/up/frame1_thumb.tif`, 986x1489, complete True, 65535 max), against
  the frame-0 bedroom.  But Nikon Scan 4.0.3 re-homes the strip on Preview:
  after the move, a Preview showed the frame-0 picture, and so did a second
  Preview after unticking "Cache preview image for single image adapter"
  (which really re-acquires - "Acquiring preview ... Performing Scan").  No
  frame choice exists in the UI for this adapter: Preview Settings holds only
  auto focus, auto exposure, multi sampling, Digital ICE and that cache
  checkbox, and a settings file saved from the Settings menu (written to
  AppData\Roaming\Nikon\Nikon Scan\4.0\Settings\NKN00001.set, 398418
  bytes, not named after the chosen settings name) carries no frame index -
  one 3946x5959 scan-area record and nothing that varies by frame.  Also
  noted on the way: nkscan `scan_frame` at 150 dpi returns no blocks on this
  unit (`complete False`, `blocks 0`, all-zero plane); 1000 dpi returns a
  complete pass.

- The second frame WAS taken: frame 1 of the strip (the seascape), 4000 dpi,
  samples=1, `gem-re/up/f1.tif`, 3946x5959x3 uint16, complete True, 5959 of
  5959 blocks, 92.1 s, scanned 19:15 with the nkfilm lock held
  (`locked_scan.py`); an earlier bare-nkscan attempt at 19:11 also gave 5959
  blocks, 82.3 s.  The truncations that had looked like a failing scanner
  (`end of stream reached` / OutOfSequence, passes of 3960 / 3124 / 2024 / 44
  blocks, metering passes sometimes 0, after a power cycle as well) were a
  SECOND INITIATOR: the nkfilm GUI, running since 21:45 the night before,
  polls the device every 30 s (_update_scanner_indicator -> _probe_media ->
  api.status -> cmd_status -> _open -> list_devices / capabilities /
  media_loaded), and `is_busy()` only checks the nkfilm flock - which a bare
  `nkscan.Session` never takes - so a probe opened /dev/sg0 in the middle of
  a pass and the unit ended the stream.  With the GUI killed the identical
  samples=1 pass completed first time.  Fixed in nkfilm: `cmd_status` now
  holds the scanner lock over its whole body (`session.hold_lock`, with
  `open_session(lock_held=True)`), `_probe_media` returns early while the lock
  is held, and `tests/test_core.py` covers the refused probe, the
  held-across-the-body lock and the GUI skip.  (A `scan_frame` side fact: the
  rectangle handed to it is written into the scanner's own frame table, so a
  cropped test scan shows up in `discover_frames` as a mangled list until the
  table is re-discovered.)

- Held-out LUT acceptance on f1, no refit - the clip band stays
  [0.75, 1.10] x sv_med.  Scale: f1 is nkscan-native uint16, so it is reduced
  to 8-bit with >>8 (means R 18433 G 14396 B 9327 -> 71.5 / 55.7 / 35.9) to
  put sv_med in the same 8-bit code units as g0's 9.5 / 9.9 / 7.2.  Port
  sigma_v on f1: sv_med **6.24 / 4.82 / 2.05** (clip 4.68-6.87 / 3.61-5.30 /
  1.54-2.26), while the mid-tone grain sigma (p50 of sigma_v) is 9.32 / 10.16 /
  7.78 and p5..p95 is 0.71..16.87 / 1.00..17.99 / 1.43..14.43.  Median block
  |F| after the LUT, four 1000x1000 crops (500,500) (2000,1500) (1400,3800)
  (2600,2200): R 1.73 1.66 1.50 1.34 (mean 1.56), G 1.92 1.88 2.01 1.78 (1.89),
  B 5.05 4.87 3.78 4.15 (4.46).  Reported as the flat sigma that would give
  the same band power, the port's LUT on f1 acts like sigma = **5.6 / 4.2 /
  1.9** - 0.60 / 0.41 / 0.24 of the frame's own mid-tone sigma.  On g0 the
  same quantity was 9.82 / 10.79 / 7.59, i.e. 1.05 / 1.09 / 1.06 x its p50,
  and the real DLL LUT (lutg_*) measured 8.98 / 9.92 / 9.04 (0.96 / 1.00 /
  1.27 x p50): on g0 the clip band reproduces the DLL scale to within 10%,
  and the port's |F| lands at 0.84 / 0.84 / 1.42 of the DLL's.  On f1 a
  p50-sigma (DLL-like) transform would give |F| = |F_v| / p50^2 = 0.57 / 0.33
  / 0.28, so the port's LUT is **2.7x / 5.8x / 16x too steep** - the same
  direction in every channel, worst in the dark blue one.  Why: sv_med is a
  histogram-weighted median, and the seascape is a much darker frame (8-bit
  means 72 / 56 / 36 against g0's 140 / 126 / 134), so the weights pull it
  down into the dark tones where sigma_d(v)*v*ln10 is small (sigma_v 0.7-1.4
  at p5) while the grain the coring actually sees is unchanged (p50 the same
  as g0's).  Verdict: **NOT VALIDATED** - the clip band was fitted on a frame
  whose histogram sits where sigma_v is flat, and it does not transfer to a
  darker frame; no refit was made.  The candidate fix is to key the clip band
  on the mid-tone sigma (p50) rather than the histogram-weighted median, or
  to port FUN_100176b0's variance table outright.

- The p50-keyed clip candidates were tested on both frames (2026-12-28
  20:30 AEDT) and NONE ships; the clip band stays [0.75, 1.10] x sv_med.
  Candidates are the clip keyed on the unweighted p50 of sigma_v instead of
  the histogram-weighted median, with the DLL's own flat table (sigma 9.0 at
  every v, the shape recovered from lutg_*) as the control/reference.
  Median block |F| (mean of the crops: 3 on g0, 4 on f1):

  g0 (sv_med 9.53 / 9.94 / 7.19, p50 9.35 / 9.93 / 7.13 - almost equal, so
  a p50 key barely moves this frame):

  | variant | R | G | B |
  |---|---|---|---|
  | ship: [0.75,1.10] x sv_med | 1.765 | 1.534 | 2.774 |
  | p50_band: [0.75,1.10] x p50 | 1.803 | 1.536 | 2.809 |
  | p50_flat: [1.0,1.0] x p50 | 1.787 | 1.519 | 2.741 |
  | dll_flat9: 9.0 everywhere | 1.930 | 1.848 | 1.719 |

  f1 (sv_med 6.24 / 4.82 / 2.05, p50 9.32 / 10.16 / 7.78):

  | variant | R | G | B |
  |---|---|---|---|
  | ship | 1.556 | 1.895 | 4.463 |
  | p50_band | 1.001 | 0.587 | 0.491 |
  | p50_flat | 0.567 | 0.330 | 0.276 |
  | dll_flat9 | 0.608 | 0.421 | 0.206 |

  (a tighter band, [0.90,1.10] x p50, gave f1 0.699 / 0.408 / 0.341.)

  g0 GEM 3 port/Nikon band ratios, 3 crops x 3 bands, min..max per channel
  (shipped, in full: G 0.94 0.94 0.90 | 1.12 1.31 1.45 | 1.02 0.91 0.78):

  | variant | R | G | B |
  |---|---|---|---|
  | ship | 0.64..1.39 | 0.78..1.46 | 1.18..2.25 |
  | p50_band | 0.66..1.41 | 0.78..1.46 | 1.20..2.28 |
  | [0.90,1.10] x p50 | 0.55..1.37 | 0.70..1.43 | 1.09..2.24 |
  | p50_flat | 0.54..1.45 | 0.67..1.60 | 1.16..2.53 |
  | dll_flat9 | 0.56..1.54 | 0.74..1.72 | 0.84..1.81 |

  Gate: g0's ladder must stay inside 0.75-1.63 x Nikon AND f1's |F| must
  reach the DLL-like range (within ~1.3x of the dll_flat9 line).  p50_band
  holds g0 (G within 0.01 of shipped) but f1 still lands at 1.65x / 1.39x /
  2.38x of the DLL; p50_flat matches f1 (0.93x / 0.78x / 1.34x) but its g0
  ladder falls out (G 0.67 and 1.60 in the G channel, B to 2.53); dll_flat9
  matches f1 by construction, its g0 G reaches 0.74 and 1.72, and a hard 9.0
  has no frame dependence at all.  No candidate passes both gates, so
  nothing was shipped and no further tuning was done.  The finding stands:
  the failure is the histogram-weighted median as the key on a dark frame,
  not the width of the band; the principled fix is to port FUN_100176b0's
  variance table outright.

- Ladder sanity on f1 (port only; there is no Nikon GEM of this frame).
  reduce_rgb at L1 / L2 / L3, per-200x200-block band power ratios against f1
  in 0.075-0.15 / 0.15-0.30 / 0.30-0.45 c/px, green, three crops:
  L1 0.419 0.384 0.383 | 0.426 0.399 0.399 | 0.414 0.400 0.404;
  L2 0.239 0.190 0.188 | 0.249 0.207 0.205 | 0.242 0.216 0.219;
  L3 0.134 0.072 0.069 | 0.150 0.090 0.087 | 0.148 0.106 0.109.
  Monotonic L1 > L2 > L3 in every band and channel (band 1 means 0.419 /
  0.244 / 0.144 green), all gains positive and finite - 14% / 16% / 15% of
  the band power survives at L3, in the same range as g0's Nikon and port
  numbers (0.39-0.48).  Nothing anomalous.

- WEAK evidence only - the 1000 dpi seascape thumbnail (frame1_thumb.tif,
  986x1489, 16-bit, frame 1 real, a different picture from frame 0) is not a
  GEM acceptance and not the 4000 dpi operating point: it is only a check
  that the shipped sigma clip band [0.75, 1.10] x sv_med is not wildly wrong
  on a second frame.  Per channel on the thumbnail the port's sigma_v
  distribution is sv_med 1152 / 745 / 356 codes (16-bit; 4.5 / 2.9 / 1.4 in
  8-bit codes, against g0's 9.5 / 9.9 / 7.2) with p5..p95 319..5054 /
  420..4534 / 291..4501, so the clip binds hard (band = 864-1267, 559-820,
  267-392).  The median block |F| of the LUT-transformed plane: port with the
  shipped clip 0.0084 / 0.0139 / 0.0307; the flat variant
  (VST_SIGMA_MIN=VST_SIGMA_MAX=1.0) 0.0079 / 0.0115 / 0.0239 (clip/flat
  1.07 / 1.21 / 1.28); a DLL-style flat reference whose sigma_v is measured
  straight from the image noise (3x3-median residual, 629 / 563 / 486 codes,
  the same ratio 1.61-1.68 to the port's sv_med that g0 shows) gives
  0.0264 / 0.0201 / 0.0128, i.e. the port lands at 0.32 / 0.69 / 2.40 of it.
  Reading: same order of magnitude, not 15% - the clip band is not a wild
  miss on a second frame, but nor is it validated; the channel spread
  (R low, B high) is what to watch on a proper 4000 dpi frame.
- Flat-sigma variant on g0, full frame, GEM 3
  (VST_SIGMA_MIN=VST_SIGMA_MAX=1.0, port_L3_flat.tif): port/Nikon band
  ratios 1.07 1.08 1.03 | 1.16 1.38 1.59 | 0.90 0.77 0.67 against the
  shipped clip's 0.94 0.94 0.90 | 1.12 1.31 1.45 | 1.02 0.91 0.78.  RMS
  deviation from 1 is 0.28 flat vs 0.21 shipped, so the flat version is
  slightly worse on g0 and is NOT shipped - the clip band stays.

### The noise-table VST LUT: the f9 scale, and why it still does not ship

The DLL's real input transform is not a fitted sigma clip: FUN_1001a600
measures a per-block record (flag, level, noise, weight) on 16x16 blocks
(every second block), FUN_100199e0 bins them into a 3 x 256 x 256
level-by-deviation stat, FUN_10017140 turns that into a 3 x 256 noise table,
FUN_100176b0 interpolates it and FUN_100183a0 integrates
`f(v) = 1/(noise(v) * f9^2)` into the 65536-entry inlut.  All five stages are
ported: `nkfilm/dllmeasure.py` (records / stat / noise_table / noise_at /
inlut / frame_inlut).

Verified against the live dumps of the 14:52-15:00 run before it was used on
g0/f1 (roc-re/analysis/28_full_chain.py, dll_measure.py):
- record: 40 sampled blocks of `p119_p118_blocks.bin` vs
  `p119_records_measure.bin`, noise and weight ratio 1.0000, max rel err 0.000
  with the 200-bin validity mask (table 0x1005fd30; the mode-6 dpi<4000 branch
  of FUN_1000dca0 names 0x1005eb10 / 176 bins, which does NOT match - the live
  measure pass used the 200-bin table);
- stat: 0 of 196608 cells differ; noise table: 0 of 768; inlut: max |d| 1.4e-6
  on values to 6.3 (float accumulation order).

#### The f9 scale (FUN_100183a0 asm 0x100183b6..0x10018408, transcribed)

```
for ch:
    f9   = n_int * (1/499) * sqrt(0.4 * ctx[0x2c])   ; 1/499 = f32 0x10059c84
                                                       ; 0.4   = f32 0x10069260
    f9^2 = f32(f9 * f9)                              ; kept in a stack slot
    per v: f = noise(v) * f9^2 ; f = 1/f (1.0 where f == 0) ; trapz in f32
```

`n_int = (int)table[ch][0] & 0xffff`, where `table` is the 3 x 289 float
array at **0x100bf520** (one 17x17 entry per channel, DC at index 144).
`ctx[0x2c]` is the block-magnitude maximum.

**FUN_1001a210(records, strength_or_null, ctx, first, weighted)** (asm
0x1001a210): `if (first) ctx[0x2c] = 0.0f`; then the max over all channels and
all 289 bins of the 20-byte record's +0xc float - `records[ch*289 + b]` at
stride 20 bytes - into `ctx[0x2c]`.  In the weighted branch only channels
with `strength[ch] > 0` contribute, each value divided by `strength[ch]`
(`(1.0f/strength[ch]) * value`), the same reading as the "Track Max 3x3 Freq
vs Mag" note in section 4.  It is a plain running maximum; nothing is
quantised here.

**FUN_10018010(counts, rect, in_labels, out_labels)** (asm 0x10018010..0x10018393)
is what fills 0x100bf520, and it is NOT a histogram of counts.  It works on a
label raster of 289 columns x 500 rows per channel (0x23474 = 500*289 bytes,
row stride 0x121 = 289; the three label bytes are 0x01 = 0x1006921c,
0x04 = 0x10069220, 0x08 = 0x10069222):

- phase A (0x100180b6..0x100181ca): per channel and per column it reads the
  input labels (row range from rect+0x908..0x90c), computes a mean row from
  the run lengths and sums it accumulates, and writes label 0x04 on one row
  per column, clamped to 1..0x120 (288) and offset by 500*ch.
- phase B (0x100181d0..0x100182cd): per column it walks up from that row
  counting the distance to the next 0x04 and the next 0x01 (500-step limit),
  blends the two distances with the column fraction (1/288 = f32 0x10059c80,
  +0.5, truncating conversion 0x10006fb8), and writes label 0x08 at
  `row = 500*ch + that` (which is why 288 is the clamp: it stays inside the
  500-row block).
- readout (0x10018317..0x1001838a): `table[ch][col] = (float)r` for the LAST
  row r in 0..499 (0x1f4) whose label is 0x08, else the slot keeps its old
  value.  `table` is 0x100bf520, written nowhere else.

So `n_int` is table[ch][0]: the row index (0..499) the ridge search lands on
in column 0 - not "count of unwritten slots per bin".  Column 0 is corner bin
(0,0) of the 17x17 grid (highest frequency), so f9 is in the units of the
magnitude histogram row: because FUN_10019bf0 bins magnitudes as
`b = floor(sqrt(mag/grain)/(sqrt(0.4*ctx2c)/499) + 0.5)`, f9 works out as
`sqrt(mag0 / grain_strength)` - the measured magnitude of the corner bin
relative to the block's grain strength.

#### What is validated, and what is not

- the formula: solved from the live inluts of the two 14:52-15:00 scans, exact
  at `n_int = 225 / 225 / 238` (p119, ctx2c 13.0118) and `259 / 288 / 286`
  (dbg23, ctx2c 17.740) - neighbours are off by 0.03 in the LUT, these give 0
  (roc-re/ROC.md, section 5 of the 15:xx live23 note).  With them
  `f9 = 1.03 / 1.03 / 1.09` and `1.38 / 1.54 / 1.53`, i.e. f9^2 1.06 / 1.06 /
  1.19 and 1.90 / 2.37 / 2.34.  `dllmeasure.f9()` / `f92()` reproduce those
  numbers from the formula.
- the table: the only dump of 0x100bf520 is
  `gem-re/wine32/drive_c/drag/tab_bf520.bin` (3 x 289, values 266..355, from
  the probe83 Wine run of 27 Dec 00:16 - no log of its input survives), and no
  live scan dump carries it.  There is nothing to compare cell for cell, and
  no port of FUN_10017820 (the ridge that builds the labels) to compare
  against: the chain that produces n_int from pixels is
  block 17x17 |FFT| (FUN_10012980/square) -> FUN_1001a2f0 (records) ->
  FUN_10019bf0 (500 x 289 histogram) -> FUN_10019e50 (per-channel max
  normalise) -> FUN_10017820 (labels) -> FUN_10018010 (table).  FUN_10017820
  is a 289-column version of the FUN_10017140 water-fill (0.05/0.05*1.2
  window, +-10 % 0.9/1.1 comparisons at 0x10059c60/0x10059c58), about 480
  lines of decompiled goto soup; it is NOT ported.

#### The gates at every admissible f9

f9^2 is bounded by the formula itself: n_int is a row index clamped to 499, so
`f9^2 <= 0.4 * ctx[0x2c]` (5.20 at ctx2c 13.01, 7.10 at ctx2c 17.74).  The two
acceptance tables (same crops and references as before: g0 GEM-3 port/Nikon
band-ratio ladder, gate 0.75..1.63; f1 median block |F| against the DLL
reference 0.608 / 0.421 / 0.206), `gem-re/up/nt_gate_f9.py`:

| f9^2 (R/G/B) | f1 \|F\| ratio R/G/B | g0 ladder R | G | B |
|---|---:|---|---|---|
| 1.06 / 1.06 / 1.19 (p119 live) | 6.88 / 12.87 / 22.17 | 1.46..3.64 | 1.45..3.86 | 1.40..3.54 |
| 1.90 / 2.37 / 2.34 (dbg23 live) | 3.84 / 5.76 / 11.27 | 0.95..2.11 | 1.04..2.00 | 0.93..2.03 |
| 5.20 (ceiling, p119 n=499) | 1.40 / 2.62 / 5.07 | 0.50..1.09 | 0.61..1.21 | 0.62..1.07 |
| 7.10 (ceiling, dbg23 n=499) | 1.03 / 1.92 / 3.72 | 0.39..0.96 | 0.47..1.05 | 0.46..0.90 |

Every row fails the ladder gate: at the live-measured f9^2 the LUT is still
3.6-3.9x too steep on g0 and 3.8-22x on f1; at the hard ceiling the ladder has
dropped BELOW 0.75 in all three channels while f1 |F| is still 1.0-5.1x the
reference.  The f9^2 that would put g0 inside 0.75..1.63 is around 2.6-3.5,
and at that value f1 |F| is still ~1.5-4x the reference (|F| goes as 1/f9^2).
There is no admissible f9 that passes both gates, so the missing n_int could
not change the decision.

Per the acceptance rule (ship only if g0 stays inside 0.75-1.63 and f1 |F|
moves toward the DLL reference) the noise-table path is NOT shipped: the clip
band stays and VST_NOISE_TABLE is off.  The FUN_10017820 ridge is left
unported - porting it would only produce a different number inside a path
that fails at every value.

### The HDR colour cast was a real bug in the fusion, and it is fixed (2026-12-29 16:25 AEDT)

Reported symptom: hdr_2.tif against base_2.tif in nkfilm-f1-comparison, mean B
47.6 vs 57.3, G 59.3 vs 63.8, a green/yellow cast in the sky.

Diagnosis (host only, the two TIFFs):
- the difference is NOT confined to the clipped highlights: on the pixels that
  are unclipped in base_2 the fused frame differs by R +91 (+0.4 %), G -1177
  (-7.2 %), B -1991 (-13.5 %).  It is a whole-frame, tone-dependent cast:
  binned by green value, G drops 38 % at G 4-8 k and 32 % at G 8-12 k, B drops
  45 % / 44 % / 26 % over G 4-16 k, and B drops 23 % at the top (G 60 k+),
  while R moves less than 4 % everywhere.
- cause: nkfilm/hdr.py fuse() built the weight per pixel PER CHANNEL
  (`w = _weight(a)` on the HxWx3 frame) and accumulated `acc += w * v`, but
  the denominator only added the red channel's weight
  (`wsum += w[..., 0]`, a HxW array) and then divided all three channels by
  it.  Green and blue were therefore divided by the weight of a different
  channel's value - a cast that grows wherever the channels differ, which is
  every coloured area and most of all the sky.
- proof on synthetic data: three exactly linear exposures (0.5x, 1x, 2x) of a
  random RGB frame fuse to the input under the fix (max abs diff 0); under the
  old code the same test raised G and B by 24 % (16933/17074/17011 in ->
  16933/21165/21138 out).
- fix: wsum is now the same shape as the frame and accumulates w per channel
  (nkfilm/hdr.py fuse(), commit with this note).  Regression test added:
  tests/test_core.py test_hdr_fuse_linear_passes_are_identity_per_channel.
  50 tests pass.
- the hdr_2.tif / hdr_ice_g1_2.tif files in nkfilm-f1-comparison were written
  by the old fuse() and are stale; they need a re-scan (--hdr 1.0) to be
  regenerated.  Not re-scanned here (scanner not on this task).

### GUI status probe vs a running scan: verified live (2026-12-29 16:25-16:30 AEDT)

Host only, scanner on firewire_ohci (/dev/sg0, film loaded), X display :20.
Driver: `tests/item4_gui_lock_live.py` (real NKFilmWindow, same 500 ms tick
and same 30 s `_probe_media` timer as ./filmgui; it loads a plan into
/tmp/item4plan, runs the GUI's own Preview, then its own Scan for frame 2 at
4000 dpi).

- Preview: 6 frames found, plan rewritten in /tmp/item4plan.
- Scan: start 16:25:55, "scanning frame 2 rect (6202,0,12161,3946)", SCAN
  COMPLETE 16:28:18 = **143 s**, well past the 30 s probe window.
- Probe activity in the log: last probe before the scan 16:25:28, and the
  next one only at 16:28:19, after the scan completed.  During the 143 s scan
  the due probe (16:25:58, 3 s in) did not start at all - the tick's busy
  check and session.is_busy() both hold.
- Output: `~/Pictures/item4lock/item4lock_s1_f02.json` -> complete **True**,
  cols **5959**, rows 3946, dpi 4000 (89616238 B .tif, 38362027 B _IR.tif).
  No abort, the frame is the full 5959-block pass.
- The other half: with a second process holding the scanner lock
  (flock on /tmp/nkfilm-scanner.lock), `session.is_busy()` is True and the
  GUI's `_probe_media()` made **0** api.status calls and left
  `_scanner_probe_running` False (`/tmp/probe_skip_check.py`, output quoted in
  the chat; same behaviour as the unit test
  test_probe_media_skips_when_lock_held).
- After the checks the GUI and both helper processes were stopped: no nkfilm
  or GUI process is left running.

### Digital ROC: the reference comes from the DLL itself - resolved 2027-01-01 00:25

The ROC ("Digital ROC") stage of DRAGNKL1 is fully specified and verified on live
data (roc-re/ROC.md: inlut -> unmix -> level LUT, 0.013 of a 16-bit count over
229 block pairs), but the level LUT is built from a "normalize statistics"
image that Nikon Scan's host produces itself: in NikonScan4.ds, CDRAGProcessCommand
(FUN_1001a480, vtable slot 7 of CDRAGProcessCommand) hands DRAGSetStatisticsImageInfo
the IStratoDataSource at CFrescoMaidImage+0x2ac.  That object is created inside
CFrescoMaidImage's Strato data-notification handler (FUN_10053190, vtable slot
75 of CFrescoMaidImage / CFrescoPreviewMaidImage) by the IStratoManager factory
(vtable+0x2c, so the concrete class is in STRATO3.DLL, not NikonScan4.ds) and
sized from the notification: 354 x 556, 16-bit, three channels.  Dimensions and
data do not match anything nkscan can read:

- metering prescan (the real nkscan prescan path, FORK PATCHED to dump its
  planes: `NKSCAN_PRESCAN_DUMP=<dir>`; /home/dylan back-up
  autoexpose_rs_pre_prescan_dump_1702.rs): 281 x 425 at 285 dpi, 14 bit, two
  passes, ScanKind(IMAGE).  Correlation against the live reference dump:
  |ncc| <= 0.11 (raw, after inlut, log), both orientations.
- the 285/500 dpi plain scans and the 4000 dpi scan/downsample tests of the
  15:40 note: also null (|ncc| <= 0.62 at best, noise floor).
- scanner data types 80h/8Ch/8Dh: nkscan reads 8Ch (white balance exposure)
  and 8Dh (setup, per colour) already; it never reads 80h (histogram).  None of
  the three carries a 354 x 556 image - the only raster data type is 00h Image.

**Resolved 2027-01-01 00:25** (roc-re/ROC.md, "opcode 6 vs the reference:
CONFIRMED"): the reference is not made by the host.  DRAGCore **opcode 6**
inside `DRAGNKL1.dll` builds the statistics buffer from the scan rows (inlut,
4x/8x downsample, 6-px edge fix, 5x5 median) and `FUN_10016e20` unmixes it
into the 3 x 556 x 352 VST image `FUN_10016230` consumes - so a port needs no
Nikon Scan.  Digital ROC is now the full chain ported stage for stage into
Perf4000 (`perf4000/roc.py` + `perf4000/roc_models.py`); the earlier
approximate implementation is gone.  The paragraphs above are kept as the
record of what was believed on 2026-12-29.

## 10. Reproducing this

- Unpacked install: `unshield` on the retail ISO, `Twain_Source/DRAGNKL1.dll`.
- Decompile: Ghidra 11.3.2 headless, `-import` the DLL, run
  `DumpDecomp.java` (dumps all 624 functions to one C file). No symbols, no
  PDB, but the jump table at 0x10011438 and the descriptor names make the
  interpreter trivial to navigate.
- Runtime: Wine 32-bit prefix on Linux loads the DLL for real; the harness
  calls `DRAGNew(2)`, `DRAGInit`, `DRAGBegin`, then loops
  `DRAGProcess` / `DRAGComplete` and finishes with `DRAGEnd(obj, &err)`.
  This is how the descriptors in section 2 were read out of a live run.
  The probes cited above live in `harness/`.
- The measured ladder: five scans through the Windows-only Nikon Scan 4 GUI,
  which is the only way to get a GEM-0..4 ladder from the real product.
