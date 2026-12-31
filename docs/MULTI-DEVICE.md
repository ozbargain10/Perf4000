# Perf4000 on the rest of the Coolscan family (1.0 readiness)

What stands between this program and the scanners nkscan supports, measured
against the code as of 0.4.14. Nothing here is implemented yet; it is the list
to work down before 1.0 calls itself a Coolscan front end rather than an
LS-4000 tool.

## What nkscan already handles for every unit

nkscan reads each unit's capability pages (DPI ranges, CCD lines, sample
limits, holder and adapter IDs, frame rectangles) instead of assuming a model,
so the driver side is largely done. The models and adapters it knows (its
README's support table):

| scanners | connection | status in nkscan |
|---|---|---|
| LS-5000 ED (Super Coolscan 5000) | USB 0x4002 | tested with SA-21, MA-20/21, SA-30 |
| LS-4000 ED (Super Coolscan 4000) | IEEE-1394 | tested with SA-21, SA-30 (this unit) |
| LS-50 ED (Coolscan V) | USB 0x4001 | tested with SA-21, IA-20/21, MA-20/21, SA-30, SF-210/200 |
| LS-40 ED (Coolscan IV) | USB 0x4000 | tested with SA-21, MA-20/21 |
| LS-8000 ED | IEEE-1394 | 120 film (835M/835S/869S/869G/869GR/869M/816/8G1) |
| LS-9000 ED | IEEE-1394 | 120 film, same holders |

Model quirks nkscan works around and we inherit for free: LS-50 reads a line
2–16 times without advertising `MULTI_READING`; LS-5000 and LS-9000 read the
infrared plane only in the first of several readings per line.

Film formats the protocol knows (nkscan `protocol/caps/film.rs`): 135 (a 5959
dot gate), 135 half, IX240 (APS), 16 mm, and the five 120 lengths (6×4.5, 6×6,
6×7, 6×8, 6×9 — LS-8000/9000 only, plus a custom length up to 83 mm).

## What Perf4000 assumes today, and what each assumption costs

| # | assumption in Perf4000 | where | what breaks on another unit | work |
|---|---|---|---|---|
| 1 | **4000 dpi is the maximum and the default** | `cli.py` defaults (`--dpi 4000`), GUI combo `("4000","2000","1333","1000")`, `--out-dpi` choices `(4000, 3000)`, `MEASURE_DPI = 250` | the Coolscan IV (LS-40) is a 2900 dpi unit; anything above the unit's `x_dpi_range` is refused only now that `_check_args` reads the range. `--out-dpi 3000` has no 4000 capture to downsample from, and measure at 250 is a different fraction of the gate on every unit. | Populate the DPI list from `caps.optical_dpi` and `x_dpi_range` (steps like optical/n as `MEASURE_DPI` already does); make `MEASURE_DPI` a fraction of optical, not a constant. |
| 2 | **film = negative, format = 135** | `cli.py` `--film`/`--format` defaults, `api.preview(film="negative", fmt="135")`, GUI has no format control at all | A slide in an MA-20 holder is `positive`; 120 film is `66`… and a 6×6 frame is 56.9 mm long against 36 mm for 135, so the frame slices, margin window (mm) and offset limit are all wrong for it. | A Format picker in the GUI (nkscan `caps.film_format` names what the holder fixes; a 6×9 holder accepts 66/67/68/69 and is the operator's choice). Pass `format` through every path — `preview`, `measure`, `scan`, `auto` already take it, the GUI does not set it. |
| 3 | **one strip = six 36 mm frames, fed by an SA-21** | `fake.py` defaults, strip/window logic, `rolls.frame_stem` strip numbering, README | SA-30 is a roll adapter (whole roll, not a strip); MA-20/21 hold one slide; the 869 holders hold one 120 frame per gate; the SF-210/200 feeder stacks slides. "Strip N" numbering has no meaning outside the strip adapters. | Rename the unit of work from "strip" to "session"/"holder load" in the UI text at least; a strip number is only meaningful when the adapter is a strip (SA-21/SA-30). `strip` range for clamping comes from the plan already. |
| 4 | **the scanner is called a Super Coolscan 4000 ED** | `outputs.MODEL_FALLBACK`, package docstring, README | The writer already takes the model from `caps.product` (`cmd_scan` sets `args.scanner`); the fallback is only for a plan written without a device. | Rename the project prose to "Nikon Coolscan (LS-4000 ED…)" and keep the fallback for the no-device case. No code change needed for the tag. |
| 5 | **GEM and ROC calibrated at 4000 dpi on LS-4000 frames** | `gem.py` (16×16 blocks, grain strength curve measured on the frame), `roc.py` | GEM's block transform is a pixel-frequency model; at 2900 dpi the same grain has different pixel statistics. Neither is offered in nkscan — they are ours. | Mark both as LS-4000/4000 dpi features until measured on another unit; disable or warn when `capture_dpi != 4000`. |
| 6 | **16-bit RGB + IR, three CCD rows** | decode path, `superfine` (single-row read), nkscan's `caps.multi_line` / `reads_lines_at_once` | `superfine` is only meaningful on a unit that advertises multi-line reads, and nkscan already exposes `multi_line` on the capabilities; the GUI offers it unconditionally. | Read `caps.multi_line` before offering superfine in the GUI. |
| 7 | **IR is always there** | dust removal on by default, negpy/dng targets require the IR plane (now refused cleanly) | A unit whose page says no IR (`caps` has no infrared feature flag on LS-40? — check `caps.other`) must skip dust and refuse negpy/dng with a different message. | Gate `--dust`, target rules and the IR checkbox on the unit capability. |
| 8 | **exposure in the unit's own terms** | `exposure.py` (10 ns units, metered value from `meter_frame`) | Exposure dictionaries are per-channel integers; a unit with different lamp/gain reports different meter values. Our clip fractions (0.99 of full scale) are unit-independent, the guard steps are heuristics from LS-4000 scans. | Re-measure the clip guard steps on each unit before quoting them; no code change. |
| 9 | **preview/margin constants in mm** | `measure.py` (`window_mm=8.0`, lead/trail bands, `suggest_offset`), `--max-shift` | The margins are fractions of a 135 frame; for 6×6 a "trail 0.75 mm" offset is 1.3 % of the frame against 2 % and the suggestions still work, but the blank threshold and the "band not found" cases need checking on 120. | Test on 120 film; make `window_mm` a fraction of the format length. |
| 10 | **one scanner, one initiator, USB only** | `session.py` lock, udev notes | LS-4000/8000/9000 are IEEE-1394; on Linux `nkscan` reaches them through the firewire stack, not `nusb`. Two units attached: `--device` exists but the GUI has no device picker. | A device picker in the GUI (`list_devices()` is already exposed); note that the lock is per host, so two units would want two lock files. |
| 11 | **roll numbering and manifest** | `rolls.py` (`<roll>_s<strip>_f<nn>`) | One roll across several strips fits SA-21/SA-30; slides in an MA-20 are single frames with no strip at all. | Allow strip-less naming (`<roll>_f01`) for non-strip holders. |
| 12 | **dpi-specific outputs** | `outputs.OUT_DPIS = (4000, 3000)`; DNG LinearRaw 4-sample | DNG at 2900 dpi is fine (the tag is written from the capture dpi); 3000 as an output choice only makes sense from 4000. | Offer `<capture dpi>` and halves/steps, not a fixed 3000. |
| 13 | **no hardware test hooks for non-LS-4000 geometry** | `fake.py` is an LS-4000 with 6 × 135 frames | Every test today runs against one simulated unit. | Add `PERF4000_FAKE_MODEL` knobs: `optical_dpi`, `max_samples`, `film_formats`, `lines`, frame count and format length, so the code paths above get tested without the hardware. |

## Suggested order

1. **Device facts first** (items 1, 4, 6, 7): read everything the unit advertises
   instead of the LS-4000 constants — dpi list, superfine, IR. This is small
   and makes the program honest on any unit it is pointed at.
2. **Format** (items 2, 9): a Format picker and format-aware measure constants.
   The most visible gap: today a 6×6 strip is measured as if its frames were
   36 mm.
3. **Naming** (items 3, 11): "strip" only where the adapter is a strip.
4. **Fake unit variants** (item 13) so all of the above can be tested in CI.
5. **Recalibrations** (items 5, 8): GEM, ROC and the clip-guard steps on another
   unit before claiming them for the family.

Until then Perf4000 should say what it is: built and calibrated for the
LS-4000 ED (SA-21 strip), running on other Coolscans through nkscan's
capabilities but not verified there.
