# Digital GEM in Nikon Scan 4: what the binary actually does

Reverse engineering notes for `DRAGNKL1.dll` (Nikon Scan 4.0.3, LS-1
generation: Coolscan V / LS-50 / LS-4000 / LS-8000), the plugin that runs
Digital GEM and Digital ROC host-side. Written so another developer can pick
this up without redoing the ground work.

Everything here was established against the shipping binary, by disassembly,
decompilation (Ghidra 11.3.2), and a harness that loads the DLL under Wine on
Linux and drives its exported API. Where something is not yet established it
says so.

Date: 2026-12-26 (Australia/Melbourne).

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
- `FUN_100167c0` / `FUN_10012850` compute the block mean
  (`* 1/256`, constant 0x10059bd4), subtract it, and multiply by a 16x16
  window LUT (`DAT_1032a620`), then run `FUN_1001f4e0`: sixteen 16-point row
  transforms (`FUN_1001e7e0`) followed by sixteen column transforms
  (`FUN_1001ed60`).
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
feeds p4. `FUN_100194b0` / `FUN_100195b0` turn the
histogram into the grain curve and - this is the part worth reading - into
**inter-channel cross-correlations**: `FUN_100195b0` normalises the dot
product of each pair of channels' spectra by their magnitudes and accumulates
a 3x3 correlation matrix, plus second-order terms. The grain model is
genuinely multi-channel, the same idea as Shekter's subband coring
(CA2309002A1): grain is correlated between layers, real detail is not.

## 5. The coring arithmetic

`FUN_10013dd0` dispatches by the operating mode (`DAT_1032ae20`) and then
mirrors the spectrum (conjugate copy) for the inverse transform. The
reduction sequence per block, from opcode 0x0a:

```
FUN_10013f40  gather 16x16 per channel
FUN_100167c0  mean, window, prepare
FUN_10012850  forward FFT -> complex spectrum
FUN_10016dd0  multiply spectrum by weight LUT DAT_1032c188
FUN_10013dd0  the coring itself
FUN_10016dd0  multiply back by DAT_1032cf14
FUN_10012ad0  inverse FFT, synthesis window, restore mean
FUN_10013f90  write block back
FUN_10018780  scatter rows to the host
```

`FUN_10012da0` is the coherence estimator; `FUN_10013520` is the magnitude gain;
`FUN_10013cc0` is the cross-channel blend. Read in that order they are the
whole coring.

**The per-bin weight** (`FUN_10012c10`) is a radial Lorentzian on the 17x17
magnitude grid, DC at (8, 8):

```
w[i,j] = 1 / (1 + 0.04 * ((i-8)^2 + (j-8)^2))
```

0.04 is 0.2 squared (0x10059ba8 is the double 0.2). It is about 0.24 at
Nyquist and **0 at DC** -- the DLL writes a zero there; the 153-bin table
dumped from a live run has w[8,8] = 0.0 and agrees with this formula in
every other bin to the bit. The same routine also builds two radial tables used by the
gain: `0.5 * (1 - r)` clamped at 0.3, and `1 + r`, with
`r = c * sqrt(((i-8)^2 + (j-8)^2) / 64)` (1/64 is 0x10059be8, so r =
c*sqrt(dx^2+dy^2)/8) and a mode-dependent c (1.0 for the GEM modes; 0.6 is
the fallback at 0x3f19999a). Note the cap table is `1 + r`, not `1 + T1`:
`fstps` pops the scaled value, so the `faddl 1.0` that follows adds to the
radius still on the stack. Both tables were dumped from a live run and
match these formulas exactly, as does the coherence weight table.

**The estimator** (`FUN_10012da0`) reads the three channels' complex bins in
parallel (interleaved re/im, one 0x908-byte block each) and, per bin, forms
the two cross products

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

with (a, b) from the mode table: (0.36, 0.5) for the GEM-family modes
6, 7, 8, 0xc, 0xd, 0xe, 0x11, 0x12 and 10, (0.36, 0.4) for mode 2, and the
(0.1, 1.0) fallback for modes 0, 1, 3, 4, 5, 0xb. Thence p3 is in
(a, a*(1+b)): 0.36..0.54 for GEM. The `1.0` is the register at 0x10059b88,
summed 187 times, and the `+ 1` denominators are the same literal.

The same routine also writes a **coherence-corrected magnitude** per channel
into its output arrays, which is the magnitude the gain stage then uses:

```
raw01 = w * dot01 / (|R||G| + 1)      raw02 = w * dot02 / (|R||B| + 1)
rat12 =     dot12 / (|G||B| + 1)              (no w on the G-B term)

|R|' = |R| + 0.9*raw01 + 0.7*raw02
|G|' = |G| + 0.7*raw01 + 0.9*rat12
|B|' = |B| + 0.7*raw02 + 0.9*rat12
```

(0.9 at 0x10059bfc, 0.7 at 0x10059c00, both as floats; negative results are
clamped to 0.)

**The gain** (`FUN_10013520`), per bin per channel, with M the
coherence-corrected magnitude from the estimator:

```
g = min(p4 * 0.5*max(1 - r, 0.6) * M, 1 + r)      then   g = g*(1 - p3) + p3
if 0 <= g < 1: multiply the complex bin by g
```

(p4 is the per-level grain strength the measurement stages produce, p3 is
the estimator's scalar, and 0.6 is the clamp at 0x10059be0.) The blended
gain is the floor: it can only attenuate, never amplify.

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
(0x10059c00 and 0x10059c30 as floats, read from the section bytes rather
than inferred, and both `fmuls` inside `FUN_10013cc0`'s range). A 0.9 literal
sits at 0x10059bfc; it belongs to a sibling branch reached for other modes,
not to the GEM blend, and is the reason an early reading of this routine had
the weights wrong.

### What the GEM modes actually run: FUN_100136a0

The sequence above (`FUN_10012da0` -> `FUN_10013520` -> `FUN_10013cc0`) is the
*other* family. `FUN_10013dd0` tests the mode first and branches:

```
if mode in {4,5,0xb, 6,7,8,0xc,0xd,0xe, 10,0x11,0x12}:  FUN_100136a0
else:  FUN_10012da0; FUN_10013190; FUN_10013320; FUN_10013520; FUN_10013cc0
```

GEM is modes 6, 7, 8, 0xc, 0xd, 0xe, so the single function `FUN_100136a0`
is the whole GEM coring, and it does not call the estimator, the gain or
the blend. It reads 153 bins (centred rows 0..8 x 17 columns, loop bound
0x264 = 612 bytes), not the 187 the estimator walks, and it works on all
three channels together:

```
cAB = dot(A,B) * w / (|A||B| + 1)     A = R, B = G, C = B, G is the reference
cAC = dot(A,C) * w / (|A||C| + 1)
cBC = dot(B,C)       / (|B||C| + 1)          (no w on the G-B term)

|A|' = |A| + 0.9*cAB + 0.7*cAC
|B|' = |B| + 0.9*cBC + 0.7*cAB
|C|' = |C| + 0.9*cBC + 0.7*cAC        each clamped at 0
```

The block scalar is the same shape as the estimator's, but the accumulator
is the *unnormalised* cross product and it is clamped at 1.0 before scaling:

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
mode pointer (`&DAT_1032ae20`), i.e. `DAT_1032ae40`. The alternative reading,
`descriptor + 0x20`, is wrong: GetDRAGProcessInstructions leaves that field
untouched for the 0x0a descriptor (it is an image-size field in other
descriptor variants) and the harness confirms it is never populated.

Not transcribed: the packed real-FFT index permutation in `FUN_1001d090`.

**The scale the coring sees.** Ported literally (nkfilm/gem.py,
`dll_gem_coring`) the coring on a real GEM-0 frame tops out at 72.3 % hi-band
retention (strength 0.12) and rises again above that (97 % at 0.0 because
`a` drops to 0.125 below the 0.1 knee).  Nikon's measured ladder is
79 / 60 / 46 / 20, so strengths below 60 % are unreachable with these
magnitudes.  The spectrum the coring reads is scaled first: see the weight
subsection above for the rule (w = max(ratio * noise, 1), lifted and put
back by the two FUN_10016dd0 calls).  What remains open is the
normalisation of the `noise` array at ctx+0x9c, built by FUN_100184c0 --
until that is transcribed the per-level strength is a stand-in.

## 6. Measured behaviour

A GEM ladder was scanned on a real frame (Nikon Scan 4.0.3, LS-4000, 4000 dpi
8-bit RGB, 5959x3946, ROC fixed at 5, slider 0..4, auto exposure and auto
focus off). Band power of the green channel, 2000x2000 crop, radial bands
200-600 and 600-1000 cycles per crop:

| GEM | hi power | vs GEM 0 | vhi power | vs GEM 0 |
|---:|---:|---:|---:|---:|
| 0 | 268.7e6 | 100% | 88.6e6 | 100% |
| 1 | 213.0e6 | 79% | 137.6e6 | 155% |
| 2 | 160.4e6 | 60% | 90.6e6 | 102% |
| 3 | 123.5e6 | 46% | 58.3e6 | 66% |
| 4 |  53.9e6 | 20% | 18.9e6 | 21% |

The five are separate scans and not pixel-registered, so only the ratio is
usable; the GEM 1 very-high band reading is above the GEM 0 one and should
not be over-read. Overall mean and standard deviation barely move (std
72.3-73.4 counts): the filter targets the fine-grain band, not the tonal
structure.

## 7. Reproducing this

- Unpacked install: `unshield` on the retail ISO, `Twain_Source/DRAGNKL1.dll`.
- Decompile: Ghidra 11.3.2 headless, `-import` the DLL, run
  `DumpDecomp.java` (dumps all 624 functions to one C file). No symbols, no
  PDB, but the jump table at 0x10011438 and the descriptor names make the
  interpreter trivial to navigate.
- Runtime: Wine 32-bit prefix on Linux loads the DLL for real; the harness
  calls `DRAGNew(2)`, `DRAGInit`, `DRAGBegin`, then loops
  `DRAGProcess` / `DRAGComplete` and finishes with `DRAGEnd(obj, &err)`.
  This is how the descriptors in section 2 were read out of a live run.
- The measured ladder: five scans through the Windows-only Nikon Scan 4 GUI,
  which is the only way to get a GEM-0..4 ladder from the real product.


### The weight either side of the coring

The 0x0a opcode runs (DRAGCore, case '\n'):

```
FUN_10013f40    forward FFT of the block
FUN_100167c0    unpack to the 17x17 centred grid
FUN_10012850    magnitudes and phases
FUN_10016dd0  x DAT_1032c188      scale the complex spectrum
FUN_10013dd0    the coring (FUN_100136a0 for GEM)
FUN_10016dd0  x DAT_1032cf14      scale back
FUN_10012ad0    repack, inverse FFT
```

`FUN_10016dd0` is an elementwise multiply: `spec[k] *= w[k]` for 289
bins per channel.  The two tables are context fields, not symbols with
their own storage: `DAT_1032c188 = ctx + 0xe28` and `DAT_1032cf14 =
ctx + 0x1bb4` (ctx = the 0x1032b360 block), which is why neither is ever
written under its own name.  `FUN_100185f0` fills the first and
`FUN_100186c0` the second, the latter as `1/w` for every bin except DC
(which it leaves at 0).

The rule, read from the code and then confirmed by calling `FUN_100185f0`
directly under Wine and dumping the result (probe81/probe82):

    w[k] = max(ratio * noise[k], 1.0)         ratio = ctx+0x12 / ctx+0x10

checked exactly over all 867 bins at ratio 1 (max error 0.0) and at
ratio 0.5, where every bin falls back to 1.0.

`noise` is `FUN_100184c0`'s, and it is not the frame's PSD.  The disassembly
gives `noise[k] = ST1 / max((u_k * C * sqrt(...))^2, floor)` with the two
x87 operands the decompiler calls extraout_ST0/ST1; ST1 turns out to be the
same quantity for the reference bin.  So

    noise[k] = (u[0] / u[k])^2        u[k] = round(T[ch][perm[k]])

with `T` the 3x289 table at 0x100bf520 (written at 0x10018340 by scanning
the 500-entry per-bin measurement, i.e. the histogram bin index of the
grain magnitude in each bin) and `perm` the 289-entry index permutation at
0x1005dd78.  Verified against the live ctx dump: max error 5e-8 over all
867 bins, i.e. float rounding.  Over the 17x17 centred grid that is simply
the reciprocal square of the measured magnitude, referenced to flat index
0 -- not the power-spectrum shape.

`ratio` is set outside the DLL: `InitDRAGImageProcess` copies it from its
argument struct at +0x10, and the harness leaves it at 0, which makes w = 1
for every bin.  It is not derivable from the DLL alone.

Implemented in `native/gem.py` as `WEIGHT_RATIO` (default 0.0, which makes
w = 1 and the stage a no-op), with `noise` built by that rule from
`measure_noise_psd` (`_psd_centred` puts it on the 17x17 grid).  Swept at
the 500-px crop: 82.0 / 69.5 / 62.3 / 82.6 at ratio 1, 90.7 / 83.2 / 77.6 /
63.9 at ratio 6.  The stage is real and moves the ladder, but since the
ratio itself comes from the host, it cannot be the whole story of the
79 / 60 / 46 / 20 fit.



### Where the strength comes from

`FUN_10013dd0` is not the descriptor dispatcher: its argument is the **mode**
block `0x1032ae20`, and the word it switches on is the mode (4,5,0xb,6,7,8,
0xc,0xd,0xe,0xa,0x11,0x12 all take `FUN_100136a0`; everything else takes the
`FUN_10012da0` family). The 4th argument it passes is `*(float*)(mode+0x20)`
= **0x1032ae40**, which the exported `SetGrainResidue` writes as
`(n & 0xff) * 0.01` (0..2.55). So strength is the "grain residue" the host
sets; nothing in the DLL chooses it.

The 0x0a opcode runs, in order: `FUN_10013f40` (forward FFT) -> `FUN_100167c0`
(input LUT) -> `FUN_10012850` (unpack to magnitudes) -> `FUN_10016dd0`
(multiply by w) -> `FUN_10013dd0` (coring) -> `FUN_10016dd0` (divide by w) ->
`FUN_10012ad0` (rebuild) -> `FUN_10013f90` (inverse FFT) -> `FUN_10018780`.

The constants are **doubles**, which is why reading them as floats returned 0
or 1e-8: 0.125 (0x10059b30), 0.5 (b38), 0.25 (b40), 3 (b48), 1.0 (b50),
1.2 (0x10059c08), 10 (0x10059c20), 0.1 (0x10059c28), 0.01 (0x10059b58).
That makes the mode-6 `a` coefficient a blend rather than a constant:

    a = s*10*0.36 + (1 - s*10)*0.125      for s < 0.1
    a = 0.36                              otherwise

### The GEM path is the mode-3 chain, not FUN_100136a0

`FUN_10013dd0` dispatches on the mode block (0x1032ae20):

- modes 4, 5, 0xb, 6, 7, 8, 0xc, 0xd, 0xe, 10, 0x11, 0x12 call **FUN_100136a0**
  and nothing else;
- every other mode (0, 1, 2, 3) runs the five-function chain
  **FUN_10012da0** (coherence estimator, returns p3) -> **FUN_10013190** ->
  **FUN_10013320** -> **FUN_10013520** (gain) -> **FUN_10013cc0**
  (cross-channel blend).

Case 3 of the instruction-string builder is `Apply_grain_reduction_only`, and
the info blob captured from a real Nikon Scan GEM session has mode = 3.  So
Digital GEM on its own is the chain, with (a, b) = (0.1, 1.0) from
FUN_10012da0's table.  FUN_100136a0 is the GEM-plus-something paths.

### Two bugs the chain turned up

1. **The gain was only applied to half the spectrum.**  Both the coring and
   the gain walk 153 bins (9 rows of the 17-column centred grid, loop bound
   0x264 = 612 bytes).  Rows 0..8 were written into the 17x17 gain map and
   rows 9..16 left at 1.0, so every frequency with positive fy escaped the
   filter.  The DLL restores Hermitian symmetry by conjugation after the call
   (`FUN_10013dd0`'s `puVar3[1] = -(float)puVar2[1]` copy loop); the gain map
   has to be mirrored the same way, row 8+k = row 8-k.
2. **FUN_10013520's amplitude multiplier is a descriptor field**, not derived:
   `g = min(p4 * T1 * M, T2); g = g*(1-p3) + p3; apply where g < 1`.  With
   the mirror in place and the VST domain, the four GEM levels land on
   Nikon's measured ladder with p4 = 5.9 / 4.26 / 3.23 / 1.40.

### The ladder, crop 400, green, band 100..300 cycles

    GEM   hi%    Nikon   p4
      1   78.6    79     5.85
      2   59.9    60     4.25
      3   45.6    46     3.20
      4   20.0    20     1.40

Standard deviation rises slightly (43.44 -> 44.95 at GEM 1), the same
direction as Nikon's own ladder (72.3 -> 73.4 over GEM 0..4): the
cross-channel blend re-admits a little variance.

`nkfilm/gem.py` now defaults to `domain="vst"`, `COH_MODE = 3` (the chain),
mirrors the gain map, and carries `LEVEL_P4` per level.  `--domain vst` is
the CLI default; `--domain density` keeps the old path for comparison.

## 6. Measured behaviour

A GEM ladder was scanned on a real frame (Nikon Scan 4.0.3, LS-4000, 4000 dpi
8-bit RGB, 5959x3946, ROC fixed at 5, slider 0..4, auto exposure and auto
focus off). Band power of the green channel, 2000x2000 crop, radial bands
200-600 and 600-1000 cycles per crop:

| GEM | hi power | vs GEM 0 | vhi power | vs GEM 0 |
|---:|---:|---:|---:|---:|
| 0 | 268.7e6 | 100% | 88.6e6 | 100% |
| 1 | 213.0e6 | 79% | 137.6e6 | 155% |
| 2 | 160.4e6 | 60% | 90.6e6 | 102% |
| 3 | 123.5e6 | 46% | 58.3e6 | 66% |
| 4 |  53.9e6 | 20% | 18.9e6 | 21% |

The five are separate scans and not pixel-registered, so only the ratio is
usable; the GEM 1 very-high band reading is above the GEM 0 one and should
not be over-read. Overall mean and standard deviation barely move (std
72.3-73.4 counts): the filter targets the fine-grain band, not the tonal
structure.

## 7. Reproducing this

- Unpacked install: `unshield` on the retail ISO, `Twain_Source/DRAGNKL1.dll`.
- Decompile: Ghidra 11.3.2 headless, `-import` the DLL, run
  `DumpDecomp.java` (dumps all 624 functions to one C file). No symbols, no
  PDB, but the jump table at 0x10011438 and the descriptor names make the
  interpreter trivial to navigate.
- Runtime: Wine 32-bit prefix on Linux loads the DLL for real; the harness
  calls `DRAGNew(2)`, `DRAGInit`, `DRAGBegin`, then loops
  `DRAGProcess` / `DRAGComplete` and finishes with `DRAGEnd(obj, &err)`.
  This is how the descriptors in section 2 were read out of a live run.
- The measured ladder: five scans through the Windows-only Nikon Scan 4 GUI,
  which is the only way to get a GEM-0..4 ladder from the real product.


### The weight either side of the coring

The 0x0a opcode runs (DRAGCore, case '\n'):

```
FUN_10013f40    forward FFT of the block
FUN_100167c0    unpack to the 17x17 centred grid
FUN_10012850    magnitudes and phases
FUN_10016dd0  x DAT_1032c188      scale the complex spectrum
FUN_10013dd0    the coring (FUN_100136a0 for GEM)
FUN_10016dd0  x DAT_1032cf14      scale back
FUN_10012ad0    repack, inverse FFT
```

`FUN_10016dd0` is an elementwise multiply: `spec[k] *= w[k]` for 289
bins per channel.  The two tables are context fields, not symbols with
their own storage: `DAT_1032c188 = ctx + 0xe28` and `DAT_1032cf14 =
ctx + 0x1bb4` (ctx = the 0x1032b360 block), which is why neither is ever
written under its own name.  `FUN_100185f0` fills the first and
`FUN_100186c0` the second, the latter as `1/w` for every bin except DC
(which it leaves at 0).

The rule, read from the code and then confirmed by calling `FUN_100185f0`
directly under Wine and dumping the result (probe81/probe82):

    w[k] = max(ratio * noise[k], 1.0)         ratio = ctx+0x12 / ctx+0x10

checked exactly over all 867 bins at ratio 1 (max error 0.0) and at
ratio 0.5, where every bin falls back to 1.0.

`noise` is `FUN_100184c0`'s, and it is not the frame's PSD.  The disassembly
gives `noise[k] = ST1 / max((u_k * C * sqrt(...))^2, floor)` with the two
x87 operands the decompiler calls extraout_ST0/ST1; ST1 turns out to be the
same quantity for the reference bin.  So

    noise[k] = (u[0] / u[k])^2        u[k] = round(T[ch][perm[k]])

with `T` the 3x289 table at 0x100bf520 (written at 0x10018340 by scanning
the 500-entry per-bin measurement, i.e. the histogram bin index of the
grain magnitude in each bin) and `perm` the 289-entry index permutation at
0x1005dd78.  Verified against the live ctx dump: max error 5e-8 over all
867 bins, i.e. float rounding.  Over the 17x17 centred grid that is simply
the reciprocal square of the measured magnitude, referenced to flat index
0 -- not the power-spectrum shape.

`ratio` is set outside the DLL: `InitDRAGImageProcess` copies it from its
argument struct at +0x10, and the harness leaves it at 0, which makes w = 1
for every bin.  It is not derivable from the DLL alone.

Implemented in `native/gem.py` as `WEIGHT_RATIO` (default 0.0, which makes
w = 1 and the stage a no-op), with `noise` built by that rule from
`measure_noise_psd` (`_psd_centred` puts it on the 17x17 grid).  Swept at
the 500-px crop: 82.0 / 69.5 / 62.3 / 82.6 at ratio 1, 90.7 / 83.2 / 77.6 /
63.9 at ratio 6.  The stage is real and moves the ladder, but since the
ratio itself comes from the host, it cannot be the whole story of the
79 / 60 / 46 / 20 fit.



### Where the strength comes from

`FUN_10013dd0` is not the descriptor dispatcher: its argument is the **mode**
block `0x1032ae20`, and the word it switches on is the mode (4,5,0xb,6,7,8,
0xc,0xd,0xe,0xa,0x11,0x12 all take `FUN_100136a0`; everything else takes the
`FUN_10012da0` family). The 4th argument it passes is `*(float*)(mode+0x20)`
= **0x1032ae40**, which the exported `SetGrainResidue` writes as
`(n & 0xff) * 0.01` (0..2.55). So strength is the "grain residue" the host
sets; nothing in the DLL chooses it.

The 0x0a opcode runs, in order: `FUN_10013f40` (forward FFT) -> `FUN_100167c0`
(input LUT) -> `FUN_10012850` (unpack to magnitudes) -> `FUN_10016dd0`
(multiply by w) -> `FUN_10013dd0` (coring) -> `FUN_10016dd0` (divide by w) ->
`FUN_10012ad0` (rebuild) -> `FUN_10013f90` (inverse FFT) -> `FUN_10018780`.

The constants are **doubles**, which is why reading them as floats returned 0
or 1e-8: 0.125 (0x10059b30), 0.5 (b38), 0.25 (b40), 3 (b48), 1.0 (b50),
1.2 (0x10059c08), 10 (0x10059c20), 0.1 (0x10059c28), 0.01 (0x10059b58).
That makes the mode-6 `a` coefficient a blend rather than a constant:

    a = s*10*0.36 + (1 - s*10)*0.125      for s < 0.1
    a = 0.36                              otherwise

### The domain is the input LUT, and it is the missing piece

`FUN_100167c0` replaces every 16-bit sample with `LUT[ch][v]` before the block
is transformed; `FUN_10013f40` is only a copy.  The LUT is built by
`FUN_100184c0` as the integral of the reciprocal grain variance in value units
(a variance-stabilising transform):

    LUT[0] = 0
    LUT[v] = LUT[v-1] + 0.5*(f(v-1) + f(v)),    f(v) = 1 / (noise(v)*s)^2

with `noise(v)` a 256-entry per-channel table (0x10327860, read by
`FUN_100176b0`) and `s = round(T[ch][k]) * (1/499) * sqrt(0.4*ctx+0x2c)`.
`_DAT_10059bd4` = 1/256 is only the block-mean divisor in `FUN_10012850`;
nothing else scales the spectrum between the LUT and the coring.

Measured on the 400-px crop, green channel, band 100..300 cycles:

    domain                  s=1.0  s=0.75  s=0.5   s=0.25  s=0.0
    density (the old port)  100.0   84.6    73.7    67.2   122.3
    DLL's LUT (slope 0.00127)100.0  76.4    58.6    46.7    40.6
    native VST LUT           100.0  79.5    65.9    58.8    63.2
    linear 0.763*v (wrong)   100.0 100.0   100.0   100.0    99.9

The DLL's LUT for this scan is nearly linear (its noise table is flat at 184),
and in that domain the ladder lands on Nikon's within a few points:

    GEM 1: 76.4 (target 79)   GEM 2: 58.6 (60)
    GEM 3: 46.7 (46)          GEM 4: 40.6 (20)

GEM 4 still does not reach 20: at strength 0 the `a` blend gives p3 = 0.1875
and the gain can only fall to that floor.

The earlier `0.763*v` guess was 800x too large because the LUT is indexed by
value and tops out at 83, not 49150 - in that domain the coring is a no-op.

`nkfilm/gem.py` now builds the native VST LUT (`_vst_lut`) and takes
`domain="vst"` in `reduce_rgb` and `--domain vst` on the CLI.  The density
default is unchanged so existing tests and outputs keep working.

## 6. Measured behaviour

A GEM ladder was scanned on a real frame (Nikon Scan 4.0.3, LS-4000, 4000 dpi
8-bit RGB, 5959x3946, ROC fixed at 5, slider 0..4, auto exposure and auto
focus off). Band power of the green channel, 2000x2000 crop, radial bands
200-600 and 600-1000 cycles per crop:

| GEM | hi power | vs GEM 0 | vhi power | vs GEM 0 |
|---:|---:|---:|---:|---:|
| 0 | 268.7e6 | 100% | 88.6e6 | 100% |
| 1 | 213.0e6 | 79% | 137.6e6 | 155% |
| 2 | 160.4e6 | 60% | 90.6e6 | 102% |
| 3 | 123.5e6 | 46% | 58.3e6 | 66% |
| 4 |  53.9e6 | 20% | 18.9e6 | 21% |

The five are separate scans and not pixel-registered, so only the ratio is
usable; the GEM 1 very-high band reading is above the GEM 0 one and should
not be over-read. Overall mean and standard deviation barely move (std
72.3-73.4 counts): the filter targets the fine-grain band, not the tonal
structure.

## 7. Reproducing this

- Unpacked install: `unshield` on the retail ISO, `Twain_Source/DRAGNKL1.dll`.
- Decompile: Ghidra 11.3.2 headless, `-import` the DLL, run
  `DumpDecomp.java` (dumps all 624 functions to one C file). No symbols, no
  PDB, but the jump table at 0x10011438 and the descriptor names make the
  interpreter trivial to navigate.
- Runtime: Wine 32-bit prefix on Linux loads the DLL for real; the harness
  calls `DRAGNew(2)`, `DRAGInit`, `DRAGBegin`, then loops
  `DRAGProcess` / `DRAGComplete` and finishes with `DRAGEnd(obj, &err)`.
  This is how the descriptors in section 2 were read out of a live run.
- The measured ladder: five scans through the Windows-only Nikon Scan 4 GUI,
  which is the only way to get a GEM-0..4 ladder from the real product.


### The weight either side of the coring

The 0x0a opcode runs (DRAGCore, case '\n'):

```
FUN_10013f40    forward FFT of the block
FUN_100167c0    unpack to the 17x17 centred grid
FUN_10012850    magnitudes and phases
FUN_10016dd0  x DAT_1032c188      scale the complex spectrum
FUN_10013dd0    the coring (FUN_100136a0 for GEM)
FUN_10016dd0  x DAT_1032cf14      scale back
FUN_10012ad0    repack, inverse FFT
```

`FUN_10016dd0` is an elementwise multiply: `spec[k] *= w[k]` for 289
bins per channel.  The two tables are context fields, not symbols with
their own storage: `DAT_1032c188 = ctx + 0xe28` and `DAT_1032cf14 =
ctx + 0x1bb4` (ctx = the 0x1032b360 block), which is why neither is ever
written under its own name.  `FUN_100185f0` fills the first and
`FUN_100186c0` the second, the latter as `1/w` for every bin except DC
(which it leaves at 0).

The rule, read from the code and then confirmed by calling `FUN_100185f0`
directly under Wine and dumping the result (probe81/probe82):

    w[k] = max(ratio * noise[k], 1.0)         ratio = ctx+0x12 / ctx+0x10

checked exactly over all 867 bins at ratio 1 (max error 0.0) and at
ratio 0.5, where every bin falls back to 1.0.

`noise` is `FUN_100184c0`'s, and it is not the frame's PSD.  The disassembly
gives `noise[k] = ST1 / max((u_k * C * sqrt(...))^2, floor)` with the two
x87 operands the decompiler calls extraout_ST0/ST1; ST1 turns out to be the
same quantity for the reference bin.  So

    noise[k] = (u[0] / u[k])^2        u[k] = round(T[ch][perm[k]])

with `T` the 3x289 table at 0x100bf520 (written at 0x10018340 by scanning
the 500-entry per-bin measurement, i.e. the histogram bin index of the
grain magnitude in each bin) and `perm` the 289-entry index permutation at
0x1005dd78.  Verified against the live ctx dump: max error 5e-8 over all
867 bins, i.e. float rounding.  Over the 17x17 centred grid that is simply
the reciprocal square of the measured magnitude, referenced to flat index
0 -- not the power-spectrum shape.

`ratio` is set outside the DLL: `InitDRAGImageProcess` copies it from its
argument struct at +0x10, and the harness leaves it at 0, which makes w = 1
for every bin.  It is not derivable from the DLL alone.

Implemented in `native/gem.py` as `WEIGHT_RATIO` (default 0.0, which makes
w = 1 and the stage a no-op), with `noise` built by that rule from
`measure_noise_psd` (`_psd_centred` puts it on the 17x17 grid).  Swept at
the 500-px crop: 82.0 / 69.5 / 62.3 / 82.6 at ratio 1, 90.7 / 83.2 / 77.6 /
63.9 at ratio 6.  The stage is real and moves the ladder, but since the
ratio itself comes from the host, it cannot be the whole story of the
79 / 60 / 46 / 20 fit.



### Where the strength comes from

`FUN_10013dd0` is not the descriptor dispatcher: its argument is the **mode**
block `0x1032ae20`, and the word it switches on is the mode (4,5,0xb,6,7,8,
0xc,0xd,0xe,0xa,0x11,0x12 all take `FUN_100136a0`; everything else takes the
`FUN_10012da0` family). The 4th argument it passes is `*(float*)(mode+0x20)`
= **0x1032ae40**, which the exported `SetGrainResidue` writes as
`(n & 0xff) * 0.01` (0..2.55). So strength is the "grain residue" the host
sets; nothing in the DLL chooses it.

The 0x0a opcode runs, in order: `FUN_10013f40` (forward FFT) -> `FUN_100167c0`
(input LUT) -> `FUN_10012850` (unpack to magnitudes) -> `FUN_10016dd0`
(multiply by w) -> `FUN_10013dd0` (coring) -> `FUN_10016dd0` (divide by w) ->
`FUN_10012ad0` (rebuild) -> `FUN_10013f90` (inverse FFT) -> `FUN_10018780`.

The constants are **doubles**, which is why reading them as floats returned 0
or 1e-8: 0.125 (0x10059b30), 0.5 (b38), 0.25 (b40), 3 (b48), 1.0 (b50),
1.2 (0x10059c08), 10 (0x10059c20), 0.1 (0x10059c28), 0.01 (0x10059b58).
That makes the mode-6 `a` coefficient a blend rather than a constant:

    a = s*10*0.36 + (1 - s*10)*0.125      for s < 0.1
    a = 0.36                              otherwise

### The domain matters more than the strength

The coring is validated against the DLL on its own vectors, so any remaining
difference is in the spectrum handed to it. Three domains on the 400-px crop:

    domain              s=1.0  s=0.75  s=0.5  s=0.25  s=0.0
    density (port)      100.0   84.6    73.7    67.2   122.3
    sqrt (VST-like)     100.0   98.0    96.1    94.4    63.0
    linear 0.763*v      100.0  100.0   100.0   100.0    99.9

The s=0 density figure is the dark-pixel spike, not attenuation; the sqrt run
uses a median reference instead of the density one, so its absolute numbers
are not comparable, only its shape (monotone, no blow-up, max diff 30).

In the DLL's own linear LUT domain (0.763*v) the gain is pinned at 1+r, so the
coring does nothing at all: |A|' is ~100x the `+1` in the coherence denominator.
In density, dark pixels blow up: a 42 -> 795 spike at s=0 gives a spurious
122 % band reading (the gain itself never exceeds 1).

Measured retention against strength on the 400-px crop (GEM 0 frame, green,
band 100..300 cycles):

    s    1.0  0.9  0.8  0.7  0.6  0.5  0.4  0.3  0.2  0.1
    hi% 100.0 93.3 87.3 82.0 77.5 73.7 70.5 68.1 66.4 65.4

Monotonic, and its floor is ~65 %: the gain is applied only where it is below
1, so a majority of bins keep full amplitude at any strength. Nikon's ladder
(79/60/46/20) is not reachable by moving this one number.

### Per-block strength is not wired

The strength the coring uses is a scalar per call: `FUN_100136a0`'s
`param_4` comes from `0x20(%ebp)` at the call site (0x10013ee6), i.e. a field
of the descriptor DRAGCore is running, and the DLL's own `SetGrainResidue`
writes it as `(param & 0xff) * 0.01` into 0x1032ae40. It is **not** per-block:
the density curve produces a per-pixel sigma, and in the port that sigma is
computed (`sblk`) and then never used. That is the remaining structural gap:
the density measurement has no path into the gain.

## 8. The native implementation in this repo

`native/gem.py` follows the binary. Measurement: density domain, a grain
strength vs density curve per frame against a median-filtered downsized
reference (stage 6), a per-bin noise PSD measured through the same 16x16
windowed transform. Reduction: 16x16 blocks, hop 8, all three channels in
lockstep, then the single function `dll_gem_coring` — the transcription of
`FUN_100136a0` described in section 5 (153 bins, coherence terms, the p3
scalar, the strength floor). The `FUN_10012da0`/`FUN_10013520`/`FUN_10013cc0`
chain is implemented in the module too (`coherence_scalar`, `_dll_gain`,
`cross_channel_blend`) because it is what the non-GEM modes run, but GEM does
not go through it.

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

### The slider, and what is still missing

`LEVEL_STRENGTH` is the one input still calibrated rather than taken from the
binary (per slider level, a single scalar standing in for the per-block value
the 500-bin histogram curve fit produces). With the verified coring the
ladder at the 2000-px crop is

```
lvl   hi%   target
  1   80.5    79.0
  2   65.3    60.0
  3   54.4    46.0
  4   44.3    20.0
```

monotonic now, and level 1 lands. Levels 2 and 3 sit high, and level 4
cannot be reached by any strength: at strength 0 the `a`-blend pins p3 at
0.1875 and the gain stops short.

The likely reason is the scale the spectrum is on when the coring reads it:
the gain is compared against absolute thresholds (`|A||B| + 1`, the `1 + r`
cap), and the 0x0a opcode shows the FFT is not fed raw pixels.

### The input transform (`FUN_100167c0`, ctx+0x2940)

Every 16-bit sample is replaced by `LUT[channel][value]` before the block is
gathered for the FFT. The LUT is a 65536-entry float table per channel and it
is a variance-stabilising transform: `FUN_100184c0` fills it as a trapezoid
sum of the reciprocal square of the per-level noise,

```
LUT[0]   = 0
LUT[v]   = 0.5*(f(v-1) + f(v)) + LUT[v-1],   f(v) = 1 / (noise(v) * s)^2
```

where `noise(v)` is a 256-entry per-channel table at 0x10327860, read by
`FUN_100176b0` as a linear interpolation over a clamped v (the clamp is
ctx+0x44 / ctx+0x48), and `s` is a scale. Two scalars are stored per channel:
ctx+0x58 = k/LUT[65535] and ctx+0x4c = its reciprocal.

Dumped from a live run (`harness/probe85.c`, `testdata/noisetab.bin`,
`testdata/lut_1.bin`): the noise table is flat at 184 for the test scan, and
the LUT is then linear, slope 0.00139843, LUT[65535] = 83.2411, ctx+0x58 =
544.152, ctx+0x4c = 0.00183772.

The scale `s` is recoverable from the disassembly even though the
decompiler lost it. At `FUN_100184c0`'s entry the x87 stack is left holding
`sqrt(0.4 * ctx+0x2c)` (0.4 is the float at 0x10069260), and the loop
multiplies `round(T[ch][k])` by 0.002004008 (0x10059c84, i.e. 1/499) and by
that square root:

```
s = round(T[ch][k]) * (1/499) * sqrt(0.4 * ctx+0x2c)
```

0.4 and 1/499 are the same two constants as in the histogram bin formula
above, so `noise(v) * s` is the grain magnitude in the histogram's units and
`f(v) = 1 / magnitude^2`.

The LUT is scaled back to pixel range by ctx+0x58 before the sample is used:
`value = LUT[v] * ctx+0x58` maps 0..65535 onto 0..49150 (0.76x, and 49150 is
itself one of the DLL's float constants). The port's own density step is
relative, so a 0.76x rescale of the input leaves its ladder unchanged
(88.3 / 80.6 / 76.8 / 166.3 at 800 px, scale 1.0 vs 0.763).

Running the port in that domain with the inverse LUT applied at the end is
the natural next experiment and it is **not** yet a match: through the
dumped LUT the port's reduction comes back a no-op (hi band 100 % at every
strength), most likely because the port's density domain takes its film base
from the frame's own minimum and the LUT-domain values are three orders of
magnitude below the pixel range it expects. Wiring the density step to the
LUT domain, rather than through the port's own density curve, is the next
piece of work.

Not implemented: the ROC-side modes (sections 1 and 5), the `FUN_1001d090`
packed-FFT permutation, and the density domain's film-base offset, which is
taken from the frame's own minimum.
