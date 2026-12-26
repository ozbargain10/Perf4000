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
500 magnitude bins x 289 bins, accumulators at `DAT_101802e0`. Magnitudes are
scaled by `1 / (sqrt(0.4 * max) * const)` (0x10069260 = 0.4) before binning,
and the DC bin is excluded. `FUN_100194b0` / `FUN_100195b0` turn the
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

`FUN_10012da0` is the estimator. Per frequency bin it has the three
channels' complex coefficients; it computes each channel's magnitude, the
pairwise normalised cross-products, and then rebuilds each channel's
magnitude as

```
|c1|' = |c1| * (1 - w) + w * (cross(c1,c2)/|c2|) * 0.9 + w * (cross(c1,c3)/|c3|) * 0.7
```

(clamped at zero), with `w` the normalised grain-strength weight for that
bin. The blend weights 0.9 and 0.7 are literals at 0x10059bfc and 0x10059c00.
The per-block scalar that comes back out of `FUN_10012da0` is an LLMMSE-style
factor

```
g = ((r*s) / (1 + r*s)) * b + 1) * a
```

with `a = 0.36`, `b = 0.5` for modes 6/7/8/0xc/0xd (the GEM family), and
`a = 0.1`, `b = 1.0` for the ROC-side modes. `FUN_10012da0` also pins two
more per-mode constants, 0.36/0.5 and 0.1/1.0, on entry.

Not yet transcribed: the exact packed real-FFT index permutation in
`FUN_1001d090`, the two 16x16 LUTs (`DAT_1032a620`, `DAT_1032aa20`) once
they are built at runtime rather than loaded from `.rdata`, and the
`FUN_100136a0` branch used by modes 4/5/0xb..0x12.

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

## 8. The native implementation in this repo

`nkfilm/gem.py` follows the structure above: density domain, a grain
strength vs density curve measured per frame against a median-filtered
downsized reference (stage 6), a per-bin noise PSD measured through the same
16x16 windowed transform with the same 3x3 binomial smoothing, and a
per-block coring gain with a per-slider residual floor. `tests/gem_ladder.py`
reproduces the table in section 6 with the native filter applied to the GEM 0
frame:

```
lvl   hi%   target   mean0->1  std0->1
  1   78.9    79.0    132.6->132.2  56.77->56.64
  2   60.3    60.0    132.6->131.7  56.77->56.58
  3   45.6    46.0    132.6->131.3  56.77->56.61
  4   20.4    20.0    132.6->130.5  56.77->56.72
```

What it does not yet do, and section 5 explains: the cross-channel
prediction that mixes the other two channels' coefficients into each one.
That is the next piece of arithmetic to port, and the reason the notes above
are written down in this much detail.
