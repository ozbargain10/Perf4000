# Perf4000 - reference

The details behind the [README](../README.md): every `scan` option, what the
targets and codecs write, how exposure and HDR behave, and the safety rules
for files that land on disk.

| section | |
|---|---|
| [scan options](#scan-options) | every flag of `perf4000 scan` |
| [Clipping, exposure and HDR](#clipping-exposure-and-hdr) | what the clip guard reads and what HDR can and cannot recover |
| [Live preview while a frame scans](#live-preview-while-a-frame-scans) | the `--live` canvas, Show as positive, Rotate |
| [Compression](#compression---compress) | `none` / `deflate` / `zstd` / `lzma` / `jxl`, readership and sizes |
| [Targets](#targets---target) | `negpy`, `nlp`, `dng` - files and IR handling |
| [Safety of what gets written](#safety-of-what-gets-written) | atomic writes, overwrite refusal, SHA-256, smear check |
| [The background writer](#the-background-writer-overlapped-save) | the overlapped save thread and its timings |
| [Files](#files) | what is in `perf4000/` |

## `scan` options

| option | default | meaning |
|---|---|---|
| `--plan PLAN` | required | the plan from `preview` |
| `--out DIR` | `scan` | output directory (with `--roll` it is `<root>/<roll>/`) |
| `--basename` | `frame` | file stem when not using a roll |
| `--roll ROLL` `--strip N` | none | roll id and strip number; files are `<roll>_s<N>_f<NN>`, plus `<roll>.json` manifest. `0` or absent takes the next strip; a strip already on disk appends as a new strip unless `--overwrite` |
| `--root DIR` | `~/Pictures` | where rolls live |
| `--dpi` | 4000 | scan resolution |
| `--samples` | 1 | samples per pixel, 1-16. Measured: 2 and 4 samples gave no noise gain on colour negative (film grain dominates) - may be useless |
| `--out-dpi` | 4000 | 4000 as captured, or 3000 (Lanczos downsample on save; the unit has no 3000 step) |
| `--compress` | jxl | `none`, `deflate`, `zstd`, `lzma`, `jxl` – see below. `nlp` falls back to `lzma` (jxl is refused there) |
| `--target` | negpy | `nlp`, `negpy`, `dng` – see below |
| `--ir` / `--no-ir` | on | scan the IR plane |
| `--clean` / `--no-clean` | off | **hardware** Digital ICE in the scanner; measured ~40% loss of fine detail - leave off |
| `--ir` / `--no-ir` | target rule | take the infrared pass and save `<stem>_IR.tif` beside the RGB. Left out, the CLI decides: on for the targets that need it (negpy, nlp, dng) or when `--clean` or `--dust` is on. In the GUI: the **IR plane** checkbox |
| `--dust` / `--no-dust` | on | our own dust removal from the IR plane (inpaints only the dust pixels); skipped for mono film and when `--clean` is on |
| `--gem L` | 0 (off) | our own Digital-GEM grain reduction, slider 0-4, applied to each frame after dust removal on the way to the TIFF (the scan keeps 16-bit, no extra pass). In the GUI: the **GEM** dropdown |
| `--roc L` | 0 (off) | Digital ROC colour restoration, slider 0-10, applied after GEM on the way to the TIFF. In the GUI: the **ROC** dropdown |
| `--lock-ae` / `--no-lock-ae` | on | lock auto-exposure across the strip |
| `--exposure F` | 1.0 | exposure multiplier (0.5 = one stop down) |
| `--clip-guard` / `--no-clip-guard` | on | lower exposure per frame if the measure pass saw clipping |
| `--passes N` | 1 | scan each frame N times and average (multi-pass); measured: 4 passes gave no noise gain - may be useless |
| `--hdr STOPS` | 0 | bracket ±STOPS EV, align and fuse (`1.0` = ±1 EV) |
| `--superfine` | off | single-line CCD mode on a multi-line unit; measured: no noise gain - may be useless |
| `--focus MODE` | hold | how to focus each frame: `hold` (default: leave the lens where the measure pass put it - the film plane is flat, autofocus landed at 223-228 across a strip), `auto` (autofocus each frame) or a lens position number |
| `--meter-crop FRAC` | 0 | meter a smaller centred area: the fraction cut off the width and height of the native metered area (0 = full native area, which is Nikon Scan's for the adapter/film/format) |
| `--wb-lock` / `--no-wb-lock` | per film type | hold the three colour channels on one shared exposure (`lock`); default is per film type: **off for negatives**, on for slides/positive |
| `--ice-leakage F` | calibrated | dye→IR crosstalk for dust removal; default is calibrated per frame |
| `--ice-frac F` | 0.40 | dust threshold as a fraction of the clear-film IR level. 0.40 takes ~2.5× the dust of the old 0.25 with no grain loss; above ~0.45 the mask starts to catch grain (0.50 is the limit). In the GUI: the **Dust removal** dropdown (gentle / light / default / stronger / max) |
| `--film-stock NAME` | none | written to the sidecar and XMP |
| `--frames LIST` | all | which frames to scan: `1`, `1,4`, `1-2,4` (ranges are inclusive). Omitted frames are not touched |
| `--offset MM` | per-frame | override the frame offset |
| `--force` | off | scan even if the strip fingerprint changed |
| `--scan-blank` | off | also scan frames flagged blank |
| `--overwrite` | off | replace an existing output file of the same name; the default is to **refuse** before the scanner moves |
| `--allow-smear` | off | keep a frame the smear check flagged as stopped-transport smear (default: refuse and do not write it) |
| `--resume` / `--no-resume` | on | skip frames already on disk |
| `--live` | off | write the frame being scanned to a live canvas as it fills (`/dev/shm/perf4000-live.bin`); the window passes it and paints it in the strip pane. A terminal scan pays nothing for a canvas nobody reads |

#### Clipping, exposure and HDR

A negative scan is raw linear light: the **shadows of the picture** are the thin
part of the film and pile up at the ceiling of the raw (>= 0.99 of full scale);
the highlights are the dense part and sit near the floor.  A pixel at the ceiling
has recorded nothing - no exposure, tone curve or merge brings it back.

- **Clipped shadows: lower `--exposure`** (or let Clip guard do it per frame from
  the Measure reading) **and keep the bracket** - e.g. `--exposure 0.65 --hdr 1.0`
  gives passes at 0.33 / 0.65 / 1.3 of the meter.
- `--hdr` on its own is not a recovery for a frame that already clipped: `hdr.fuse`
  weights the bright (+EV) pass for the dense end; the dark pass only protects
  itself, and the metered pass stays in the blend, so its clipped pixels stay
  clipped.
- The dark pass is clamped at 0.4x the metered exposure (`CLIP_GUARD_MIN`), so
  `--hdr` above about 1.3 EV is asymmetric: the bright side keeps going.
- In the window the preview frame boxes say the same thing: **green** ok,
  **orange** from 1 % of a channel at the ceiling, **red** from 5 %.  After
  Measure the frame row shows the reading and the action the guard will take
  (`clip 31.0% -> x0.5`), and the scan prompt lists every frame that will be
  exposed lower.  Without a Measure pass the prompt says so - the guard has no
  reading to act on.

#### Live preview while a frame scans

With `--live` - on `scan`, `auto`, `preview` and `measure` (the window always
passes it) - the CLI hands nkscan's `live` callback a small RGB8 canvas that
fills from left to right as the decoder unscrambles the frame or the strip:
`perf4000/liveframe.py` averages each band down by one integer factor for both axes
(7 at 4000 dpi: 5959x3946 -> 852x564, so the canvas keeps the frame's shape) and
writes it into a file under `/dev/shm`; the strip pane maps that file on its 500 ms tick and
paints the columns that have arrived. What is shown is the raw scan: the sensor's
own numbers, before deband, dust removal, GEM, ROC or the negative conversion, so a
negative looks orange and reversed.

**Show as positive** (a checkbox beside the strip zoom, off by default) inverts the
picture for a rough look at how the negative comes out. It applies to every picture
in the pane - the live canvas, the plan thumbnail, a landed frame, the final output.
It is a display toggle only: no saved file is touched.

**Rotate** (the button beside it) turns the picture a quarter turn at a time, also
for display only. It is greyed while a preview or measure runs, and while the boxed
thumbnail is on screen: the boxes are drawn in the picture's own columns and a turn
would move them off the frames they mark.

`live` is not in the PyPI nkscan: it is the patch carried by the fork
(`ozbargain10/nkscan`, branch `live-preview`, built into the venv as a local wheel).

#### Compression (`--compress`)

All lossless. The choice is per scan and can differ per target.

| value | TIFF codec | measured size, 4000 dpi 16-bit RGB frame (vs lzma) | encode | notes |
|---|---|---|---|---|
| `none` | uncompressed | 141.1 MB raw, 129% | 0 s | baseline |
| `deflate` | zlib + predictor | 117.7% | ~0.5 s | what negpy writes; baseline TIFF |
| `zstd` | zstd + predictor | 118.7% | ~0.2 s | needs imagecodecs; falls back to deflate |
| `lzma` | LZMA (34925) | 100% (109.6 MB) | 5-7 s | the previous default and the `nlp` fallback; baseline TIFF readers fine |
| `jxl` | JPEG XL, tag 52546 (DNG 1.7) | **85.9%** (94.2 MB) | ~10 s | **default**; ~14% smaller than lzma; needs imagecodecs + tifffile reader; refused for `nlp` |

`jxl` in detail:

- Lossless JPEG XL (`distance=0`) inside the TIFF, compression **tag 52546** (the DNG 1.7
  code; 50002 is the older GDAL value), encoder effort 7, `rowsperstrip=256`
  (at the 7-row default JXL loses ~2.4%).
- **Who can read it:** `tifffile` / `imagecodecs` readers – which is NegPy's loader, so
  NegPy reads these files unchanged (RGB, ICC, dpi, XMP and the `_IR.tif` sidecar all
  intact). **Not** libtiff (`tiffinfo` shows the directory, `tiffcp` cannot decode),
  not Pillow, and therefore not Lightroom.
- **`jxl` is refused with `--target nlp`** (Negative Lab Pro opens files in Lightroom,
  whose TIFF reader cannot decode tag 52546). The refusal is checked before the scanner
  starts, in the CLI and in the GUI.
- `rowsperstrip=256` and effort 7 are fixed in `perf4000/outputs.py` (`JXL_EFFORT`,
  `JXL_ROWS_PER_STRIP`).

#### Targets (`--target`)

| target | writes | IR | notes |
|---|---|---|---|
| `nlp` | `<stem>.tif` only | dust removal applied on the way out (`--dust`, default on), IR not kept | Negative Lab Pro layout |
| `negpy` | `<stem>.tif` + `<stem>_IR.tif` | separate sidecar file | the NegPy scanner layout; dust removal is applied by default (`--no-dust` to skip), IR sidecar kept |
| `dng` | `<stem>.dng` (one 4-sample LinearRaw DNG: RGB + IR) | inside the DNG | DNG 1.4, XMP embedded; negpy and OpenCoolScan read it |

Every frame also gets `<stem>.json` (the sidecar: how, when and with what it was made) and
with `--roll`, an entry in `<root>/<roll>/<roll>.json`. TIFF targets also embed a small XMP
packet (tag 700) and a description (tag 270).

The files themselves carry the standard make/model/software/date tags - 271 `Nikon`,
272 the scanner (`Super Coolscan 4000 ED`), 305 `Perf4000 <version>`, 306 the local time -
and an XMP packet (tag 700, under 2.5 KB, skipped fields never written) with the scan's
provenance: film, stock, roll/strip/frame, scanner, dpi, out dpi, target, samples,
exposure factor, passes, HDR stops, offset, rect x0,y0,x1,y1, rows, cols, clip guard and
clip fraction per channel, lead/trail margins mm, dust removal (masked fraction, clear
level, frac), GEM (level, k), ROC level (or `off`), smear verdict and focus score. The
sidecar `.json` stays the full record and the roll manifest stays roll state; the sha256
is only ever in the sidecar, never inside the file.

#### Safety of what gets written

A frame on disk is the only copy until the backup, so the writer is careful about it.

- **Atomic writes.** Every output (TIFF, IR TIFF, DNG, sidecar `.json`, roll manifest,
  `scan_report.json`) is written to a temp file beside the target, `fsync`ed, then
  `os.replace`d into place and the folder `fsync`ed. A crash, a full disk or a kill leaves
  a dot-prefixed temp file, never a truncated frame under the real name. Both files of an
  RGB+IR pair are staged and committed together; a failure leaves the old pair untouched.
- **Overwrite refusal.** `scan` and `auto` refuse to run when an output file of the same
  name already exists – checked before the scanner moves, with the count and first clashing
  path named. `--overwrite` (the `Overwrite` tick in the GUI's options row) lifts it for
  that run. The GUI defaults to refusal as well.
- **SHA-256 per file.** The sidecar records `sha256: {<file>: <digest>}` for every file the
  frame wrote, and the roll manifest keeps the same map per frame. That is the integrity
  baseline for later checks (cold archives, bit-rot passes) without re-reading the frame.
- **Stopped-transport smear.** A transport that stalls part way down a frame keeps feeding
  the last scanned line, so the tail of the image is a run of near-identical rows – the
  margins and `complete` flag do not see that. `perf4000/qc.py:assess_smear` walks up from the
  last row while consecutive rows match (RMS < 150, correlation > 0.9999, central 90% of
  the row sampled to ~512 columns), and calls it a **smear** when the run is at least
  `0.016 * dpi` rows (64 at 4000 dpi), sits after an abrupt row-change boundary
  (preceding rows change 4x more) and the repeated row has real texture (span >= 2048).
  Otherwise `clean`, or `indeterminate` when the evidence is too weak to say. A **smear**
  stops the scan and the frame is not written; `--allow-smear` keeps it anyway. The verdict
  and measurements are in the sidecar and the report either way.
- **Focus detail.** `focus_detail` is an exposure-normalised gradient score (4x subsampled
  grey, 5-95 percentile stretch, RMS of horizontal and vertical differences). Informational
  only, never a gate: compare frames within one roll to spot the soft one after the fact.

Both checks follow the design and thresholds of [coolscanpy](https://github.com/rohanpandula/coolscanpy)
`receipts/quality.py`; the code here is an independent implementation.

Not implemented, because the library does not expose it: coolscanpy keeps the 285 dpi
meter raster the scanner captures during auto-exposure as `Frame.meter_rgbi`, as evidence
and as the prepass for the ICE comparison. `nkscan` 0.24.1 `meter_frame()` returns only
the exposure numbers, so there is no raster to keep here.

Capture-side noise reduction is multi-pass averaging (`--passes 4`), same as coolscanpy and
VueScan: four exposures averaged per frame, about four times the capture time, less
sensor noise and no effect on film grain itself. There is no separate grain filter in the
scanner; grain is left to the downstream app.

#### The background writer (overlapped save)

`perf4000/writer.py` – `OutputWriter`, one worker thread with a depth-1 queue. While the
scanner captures frame N+1, the previous frame is dust-cleaned, GEM/ROC'd, saved,
measured, sidecar'd and recorded on the worker thread (`cli._process_and_finish` then
`_finish_frame`). Order is strict (disk order = scanner order) and the depth-1 queue is
backpressure: at most two frames are in memory (one being captured, one being processed).
`submit()` blocks only if the worker is still busy with the previous frame; `close()`
joins and re-raises any failure. `cmd_scan` wraps the whole loop in try/finally and
calls `abort()` on a capture error so the worker never hangs the process.

Effect: nothing but the capture itself runs between frames. Measured on a 5917x3946
frame at 4000 dpi with dust removal and GEM 1: `ice.clean` 22 s, `gem.reduce_rgb` 54 s
(53 s at GEM 4), `--compress jxl` 13 s — ~90 s that used to leave the scanner idle for
a minute now overlaps the ~94 s capture. Only the last frame's work lands after its
scan (`close()` waits for it). `gem.reduce_rgb` measures its three channels in a thread
pool (2.5x on the measurement phase; the reduction loop is unchanged and deterministic,
the output is bit-identical).

## Files

```
perf4000/  (with a tiny nkfilm/ shim that aliases it)
  cli.py        argparse + every command, the scan loop, --compress/--target validation
  api.py        the functions the GUI calls (same code paths as the CLI)
  gui.py        GTK 3 app
  session.py    nkscan session, cross-process lock, link-loss recovery
  measure.py    margins, blank detection, suggest_mm, clip fraction
  exposure.py   clip guard (exposure multiplier from measured clipping)
  hdr.py        bracket + align + fuse for --hdr
  ice.py        our IR dust removal (mask + inpaint), calibration
  gem.py        Digital-GEM-style grain reduction (see GEM.md)
  roc.py        Digital ROC (DRAGNKL1 chain port; roc_models.py)
  offline.py    Process TIFF: dust / GEM / ROC on a saved frame, no scanner
  dllmeasure.py the DLL's own noise table / VST inlut models (not shipped, see GEM.md)
  outputs.py    TIFF/DNG writers, targets, compression map, XMP, sidecar, atomic write
  qc.py         stopped-transport smear and focus detail checks, SHA-256 digests
  writer.py     OutputWriter: the background save thread
  rolls.py      roll manifests
  safety.py     stop file (/tmp/perf4000-stop), service reminders
  progress.py   live progress for the GUI and `perf4000 progress`
  logfile.py    the rotating log file (~/.local/state/perf4000/perf4000.log)
  debuglog.py   the debug trace (~/.local/state/perf4000/debug.jsonl, 48 h)
                and the command folder the window polls debug_cmd/
  fake.py       a simulated scanner for tests (PERF4000_FAKE=1)
tests/test_core.py   the suite (see Tests)
vuescan_frame_align.py   VueScan offset helper (no scanner access)
```


## Progress records, cancel files and state

- **Progress:** a running preview / measure / scan writes its state (phase, frame,
  percent, bytes) to `/tmp/perf4000-progress.json` (`PERF4000_PROGRESS`, or the old
  `NKFILM_PROGRESS`; the old `/tmp/nkfilm-progress.json` is still read when the new
  file is absent). `perf4000 progress [--json]` prints it - the same data the window's
  progress rows read. Only a Perf4000 process may drive the window, and the test suite
  points the variable at a private temp file so a test run can never take over a real
  scan's progress. The landed frame is recorded beside the writer part of the object -
  `"last": {output, frame, frames_total, frames_done}` - written by
  `progress.write_last()` and kept by `progress.write()` / `progress.write_writer()`;
  only a new command or `progress.clear()` removes it. A field in the scan part itself
  would be wiped within milliseconds by the next frame's capture callbacks.
- **Cancel:** a terminal scan honours `/tmp/perf4000-cancel` (`PERF4000_CANCEL`
  overrides it); touch it with `now` to stop that scan mid-frame. The window's pink
  **Stop now** uses the same file.
- **Live canvas:** `/dev/shm/perf4000-live.bin`, one small RGB8 canvas (about 900 px
  wide) written band by band as the decoder unscrambles the frame (`--live`).
- **Save steps:** the saving bar is step-weighted (ice 22 %, gem 70 %, roc 76 %,
  encode 91 %, measure 96 %, hash 100 %), because the steps themselves report no
  percentages.
- **Rolls and settings:** roll-name history in `~/.config/perf4000/rolls.db`
  (`PERF4000_ROLLS_DB`), presets in `~/.config/perf4000/presets.json`,
  `last_session` + `scan_root` in `~/.config/perf4000/config.json` (`XDG_CONFIG_HOME`
  honoured). Log file: `~/.local/state/perf4000/perf4000.log` (`XDG_STATE_HOME`).
