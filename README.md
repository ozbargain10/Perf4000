status: live – the Nikon LS-4000 scanner app (perf4000-gui, formerly nkfilm-gui) and vuescan_frame_align.py.

# Perf4000

<img src="docs/logo.svg" width="96" alt="Perf4000">

*(formerly nkfilm — as of 0.4.3 the package, commands, config folder and deb are all `perf4000`; the old `nkfilm` command and `import nkfilm` still work as aliases)*

Drive a Nikon Coolscan over FireWire, find the frames on a strip, scan them to
16-bit TIFF (or DNG), and hand the frames to a negative converter (NegPy, Negative Lab Pro).

![Perf4000 GUI](docs/screenshot.png)

*The desktop app on a simulated strip (`PERF4000_FAKE=1`): preview with the six frames found,
frame offsets, log, and the settings column.*

## Your first roll

Five steps from a strip in the scanner to files on disk. Nothing here is
destructive: the scanner only reads the film, and a frame that already exists is
never overwritten without asking.

**1. Open Perf4000 and name the roll.** Start the app (`perf4000-gui`, or
`./filmgui` in this folder) and type a name in **Roll** - the field offers the
rolls you have used before. The name becomes the start of every file name and
the folder they go in, so `roll01` gives `roll01_s1_f01.tif`. Put the strip in
the scanner, film holder latched, and press **Status**: it should say the film
is loaded.

**2. Find the frames.** Press **Preview strip**. A few seconds later the strip
picture appears with a box round every frame it found, and each box is listed
on the right with the frame's lead and trail margins and the offset it
suggests.

![Preview strip with the frames found](docs/quickstart-preview.png)

*Preview strip: the six frames found, a green box on each, the frame list with
the suggested offsets, and the blank frame (the 6th) boxed in yellow. The
frame list scrolls when there are more rows than fit.*

**3. Check the boxes.** If a box sits off the picture, drag it along the strip
(or click its row to light it up and see where it is) - the number beside the
frame is the shift in millimetres and is what the scan will use. If the margins
look wrong or the offsets are clearly off, press **Measure** for a quick
low-resolution pass that looks for the real frame edges; **Apply all
suggestions** puts every measured offset in at once.

**4. Choose what the files are for, and scan.** Leave **Target** at `negpy` - it
saves an RGB TIFF plus the matching `_IR.tif` infrared file and its own dust
cleaning uses that file - set **Compress** to `jxl` unless you need a TIFF that
other programs can read more easily (`deflate`), then press **Scan strip**.
**Full auto** does preview, measure, scan and eject in one go with the measured
offsets. While it runs the header says what is happening in plain words.

![Scanning a strip](docs/quickstart-scan.png)

*Mid-scan: the header carries two labelled progress rows - **Scanner** (`frame 3
of 6`, 45 %) and **Saving** (`frame 2 of 6 - cleaning dust`, 60 %) - the preview
keeps the last finished frame on screen and says so in its caption, and **Stop
after frame** / **Stop now** end the run safely.*

**5. Where the files land.** Everything goes in a folder named after the roll
under the **Scan folder** (default `~/Pictures`):

```sh
~/Pictures/roll01/roll01_s1_f01.tif        # the frame, 16-bit RGB TIFF
~/Pictures/roll01/roll01_s1_f01_IR.tif     # the infrared plane (negpy target)
~/Pictures/roll01/roll01_s1_f01.json       # that frame's sidecar: settings, margins, cleaning
~/Pictures/roll01/roll01.json              # the roll manifest: which strips and frames are done
```

`roll01_s1_f01` reads as roll, strip, frame. A second strip becomes
`roll01_s2_f01` and carries on with the next frame numbers, so a roll can be
scanned over several sittings. The same files can be produced from a terminal -
see **The normal workflow** below for the commands.

Two front ends over one engine:

- `python -m perf4000 <command>` – the CLI (all commands below).
- `python -m perf4000 gui` or `./filmgui` – the GTK 3 desktop app (same engine through
  `perf4000.api`).
- `./filmcli.py <command>` – alias for the CLI.
- `./bin/nkscan` – the nkscan 0.24.1 static CLI, for ad-hoc protocol checks; the venv's
  Python `nkscan` library is the same version.

`vuescan_frame_align.py` is a separate one-off helper: measure where a 35mm frame sits
inside a VueScan preview TIFF, and print the VueScan `Input | Frame offset` that would
centre it. It does not touch the scanner.

## Install / run

Everything runs from this folder against its venv (Python 3.13, `nkscan`, `tifffile`,
`imagecodecs`, `numpy`, `scipy`, `Pillow`, GTK 3 via PyGObject):

```sh
cd ~/AIWorkspace/PROJECTS/Coolscan/nkscan-film
./venv/bin/python -m perf4000 status
./filmgui                       # or: ./venv/bin/python -m perf4000 gui
```

Releases carry the built package as `perf4000_<ver>_amd64.deb` (built on **Debian 13
Trixie**, amd64; written for the **LS-4000 over FireWire**): `sudo apt install
./perf4000_<ver>_amd64.deb`. The package bundles the nkscan extension for the system
python, so the CLI and GUI run without the venv.

Debian package (CLI + GUI; bundles the nkscan extension and imagecodecs into `/usr/lib/perf4000`, so the system python can write zstd and jxl TIFFs):

```sh
scripts/make_deb.sh             # build -> build/perf4000_<ver>_amd64.deb
scripts/make_deb.sh --install   # build and install with apt
```

Only one process can own the scanner at a time. A cross-process lock
(`/tmp/perf4000-scanner.lock`, `PERF4000_LOCK_FILE` to move it) makes a second command wait
up to 5 s and then fail cleanly instead of fighting over the unit.

## The normal workflow

The GTK app (`perf4000-gui`; the `nkfilm-gui` name still works) follows the
same steps with buttons: Status, Preview strip, Measure (or Full auto), then Scan strip.
A plain-English word in the header says what the app is doing (`scanning`, `saving`,
`previewing the strip`, `measuring`), over the two **Scanner** / **Saving** progress rows; a
finished strip sends a desktop notification when the
window is not in front; with nothing previewed yet the strip pane shows
"Press Preview strip to find the frames". Clicking a row in the frame list lights and centres
its box on the strip; **Apply all suggestions** sets every measured offset at once; each row
also shows a small grey summary read from the frame's sidecar (`cleaned 0.7 % - GEM 1 - ROC off`).
At launch the app asks **Restore the settings from your last session?** (settings, roll and
scan folder are kept in `config.json` under `last_session`).

```sh
# 1. What is on the scanner? (device, dpi range, frames, loaded)
./venv/bin/python -m perf4000 status

# 2. Preview: find the frames on the loaded strip, write plan.json + a thumbnail
./venv/bin/python -m perf4000 preview --out ~/Pictures/roll01/plan --thumbnail

# 3. Measure: a 250 dpi pass over each frame for real margins and suggest_mm
./venv/bin/python -m perf4000 measure --plan ~/Pictures/roll01/plan/plan.json

# 4. Scan: frames from the plan, 4000 dpi, 16-bit, per-frame offsets, resumable
./venv/bin/python -m perf4000 scan --plan ~/Pictures/roll01/plan/plan.json \
    --roll roll01 --strip 1 --target negpy --compress jxl

# 5. Check margins on a finished TIFF
./venv/bin/python -m perf4000 check ~/Pictures/roll01/roll01_s1_f01.tif

# Or all of preview/measure/scan/eject in one go:
./venv/bin/python -m perf4000 scan --help           # see scan --auto below
./venv/bin/python -m perf4000 auto --plan ~/Pictures/roll01/plan.json --roll roll01 --strip 1
```

`perf4000 progress [--json]` prints what a running preview / measure / scan is doing
(phase, frame, percent, bytes) – the same data the GUI progress bar reads. The record
lives at `/tmp/perf4000-progress.json` (`PERF4000_PROGRESS`, or the old `NKFILM_PROGRESS`; the old
`/tmp/nkfilm-progress.json` is still read when the new file is absent); only a Perf4000
process may drive the window, and the test suite points the variable at a private
temp file so a test run can never take over a real scan's progress.

The GUI (`./filmgui`) does the same steps with a strip view: Preview draws the frames over
the thumbnail, each frame has an offset spin box in millimetres (or drag a zoomed box),
mouse wheel zooms the strip picture in 0.25x steps from 1.0x to 5.0x (about the pointer),
a drag on the background scrolls the zoomed picture, and the Roll field completes from the
roll history - `~/.config/perf4000/rolls.db` (sqlite, `PERF4000_ROLLS_DB` overrides it), every
roll name a scan or auto run used, newest first - so a roll saved anywhere is one pick
away; free text is still allowed. The **Scan folder** picker in the same column sets where
the window reads and writes rolls (default `~/Pictures`); the choice is saved as `scan_root`
in `~/.config/perf4000/config.json` beside presets.json and used for scan, auto, the roll
folder, the manifest and the history lookup. The command line keeps its own `--root`
default. A strip whose
files are already on disk is appended after as a new strip instead of stopping with an
overwrite error (`--overwrite` replaces it deliberately),
Scan runs the strip into a roll, Stop after frame halts cleanly after the current one,
Stop now cancels the pass in the scanner at once, Eject hands the strip back. **Stop after
frame** and **Stop now** are the two stops: `Stop after frame` lets the frame in the scanner
finish, saves it and then stops at the safe point (its frames are skipped on the next run);
`Stop now` (pink) cancels the pass wherever it is - mid-frame pass, metering, preview,
measure, discovery - using nkscan's designed mid-pass cancel (the progress callback
returns False, the call raises `ScanCancelled`, the driver drains the unread remainder
itself; nothing is aborted or killed, the unit is left fine). The frame in the scanner is
discarded and the run stops; the writer is never touched, so frames already scanned and
queued still get cleaned, GEMd, ROCd, encoded, measured and saved. Both are greyed out
when the scanner is idle; `Stop after frame` is live during a capture, `Stop now` during
any scanner operation. A terminal scan honours the same cancel file `/tmp/perf4000-cancel`
(`PERF4000_CANCEL` overrides it); touch it with `now` to stop that scan mid-frame. A second, narrower progress bar sits beside the scan bar
and shows only while a frame is being post-processed and saved (dust removal, GEM, ROC,
the JXL encode, the margin measure, the sha256); it names the step, e.g. `saving frame 3
of 6 - encode`. The steps report no percentages, so the save bar is a step-weighted
estimate (ice 22 %, gem 70 %, roc 76 %, encode 91 %, measure 96 %, hash 100 %). While a
job runs, everything that would start another scanner operation is greyed out, as is
the settings panel and the presets; `Stop after frame` and `Stop now` are live only while
a scanner operation is in flight and `Eject` only while the scanner is idle and there is
film to hand back - which includes
the moment after the last frame is captured while the writer is still saving it
(`scan --eject-after` ejects the strip at that moment). The window refuses to close
while a save is still running, so the writer always drains. While a scan runs the strip pane deliberately keeps the PREVIOUS frame on screen once
one frame of the run has landed: the picture is not blanked while the next frame is
being scanned or the last one saved, and the caption says so and names it
(`SHOWING PREVIOUS FRAME 4 of 6`) followed by the live statistics of the frame the
scanner is on now (`SCAN frame 5 of 6 ...`). Before the first frame lands the pane is
blank as before; when the run ends the label goes. Preview and measure fill the pane
live as well (`--live`, see below), then show the finished thumbnail. The landed frame is recorded in its own part of the progress
object - `"last": {output, frame, frames_total, frames_done}`, beside `"writer"` - which
`progress.write()` and `progress.write_writer()` preserve and only a new command
(`cmd_preview`, `cmd_measure`, `cmd_scan`) or `progress.clear()` removes; a field in the
scan part itself would be wiped within milliseconds by the next frame's capture
callbacks. `progress.write_last(**fields)` sets it and `progress.last_of(p)` reads it. The **Frames** box beside Compress picks frames the way
VueScan's frame list does: blank for all, `3` for one, `1,4` for a list, `1-2,4` for a
range - frames left out are not touched. **WB** (white balance) is `default` (what the
film type normally wants: separate colour metering on negatives), `lock` (channels held
together on one exposure) or `unlock` (forced apart).

**Presets** sit at the top of the right-hand column: five slots (1-5). A slot holds a name
the user types and the scan settings showing when Save was pressed - target, dpi,
samples, measure dpi, out dpi, compress, frames, exposure, clip guard, HDR, IR plane, dust removal
and its strength, nkscan ICE, GEM, ROC, WB, film stock and overwrite. Frame offsets and
the output folder are deliberately not part of a preset. Click a slot to fill every
option from it; the chosen slot is shown pressed. They persist in
`~/.config/perf4000/presets.json` (`XDG_CONFIG_HOME` is honoured); a missing or corrupt
file reads as five empty slots. The code is `perf4000/presets.py`.

### Log file

Every line the window's log pane shows is also appended to
`~/.local/state/perf4000/perf4000.log` (`XDG_STATE_HOME` is honoured), each line
prefixed with a local timestamp and the pid; a failed command's output (and a
MediaError's sentence) goes there too, so an error can be read after the window
has closed. It rotates at 512 KB keeping one `.1` backup, and log files older
than 7 days are deleted at startup and once a day. The Log frame's tooltip
shows the path.

### A scanner media error (nonstandard film)

`nkscan.MediaError` (SA-21/SA-30, a nonstandard film or a mis-seated strip) is
reported as one plain sentence plus one hint line - eject the film, re-seat it
(check the orientation, trim the leader if a sticker or tape is at the end),
then Preview again - exit code 2, with no traceback. The progress record is
finished as `phase=error` on every failed command, so the window returns to
idle instead of staying greyed out. **Recover** (button beside Eject, or
`perf4000 recover`) ejects the film, takes it back in and stages it; it is live
whenever the scanner is idle, including right after an error.

### Diagnosing the unit: the only port is IEEE 1394

The LS-4000 ED service manual (VRA53501, in `../scanner-manuals/`) shows the
SE-40 main board has **no serial, UART, debug or service header and no labelled
test points**. The only way in is the 1394 link, so every diagnosis - the scan,
AF and init counters, adapter changes, sense data and the stored error contents,
the white-balance time - is a question asked over the same interface nkscan
already uses, or a reading of the main board's flash with a programmer. The
full connector list, the adapter ID table (AD SW + ID pins 0-2: which adapter,
including SA-21 vs SA-30 and why the strip length differs) and the power-on
init sequence are written up in `RESEARCH.md`, section "LS-4000 ED service
manual (VRA53501)". Two practical consequences: a fast-flashing LED with no
response on the interface is the main board's memory check failing before the
scanner ever opens the 1394 link, and the adapter tells the scanner what it is
(the ID table lists 36SA and 6SA among others), which is why the strip length
differs between adapters and is not a scanner-side limit.

### Cleanup and the IR plane

The Cleanup grid starts with **IR plane**: the scanner takes the infrared pass and
saves `<stem>_IR.tif` beside the RGB (default on). negpy's own dust slider reads that
sidecar, so the RGB is left clean for negpy to work on. The tick follows the target:
negpy, nlp and dng require the IR plane (ticked and locked); for negpy, **Dust removal**
and **nkscan ICE** are also unticked and locked, because a cleaning baked into the RGB -
or done by ICE - defeats the point of tuning negpy's slider. Any other target leaves all
four controls usable, and the user's own ticks are remembered while a forcing target is
selected and restored when it is left. In short: for target negpy, negpy owns the
cleaning. A preset carries the IR tick and the target's rules are re-applied after a preset
is loaded, so a preset cannot resurrect dust on a negpy run.

## Commands

| command | what it does |
|---|---|
| `status` | list scanners, capabilities, whether a holder is loaded |
| `progress [--json]` | the live progress of a running preview/measure/scan |
| `preview --out DIR [--film negative] [--format 135] [--thumbnail]` | discover frames, write `plan.json` and optionally `preview_thumbnail.tif` |
| `align --plan PLAN [--apply] [--max-shift MM]` | compute per-frame feed offsets from the plan margins; write them only with `--apply` |
| `measure --plan PLAN [--dpi 250] [--fast] [--frames 1,3]` | low-dpi pass: real margins, `suggest_mm`, clip fraction per frame |
| `scan --plan PLAN --out DIR [...]` | scan frames from the plan to 16-bit TIFF/DNG; see options below |
| `auto --plan PLAN [...]` | preview + measure + scan + eject in one go |
| `check TIFF` | measure margins on a finished TIFF |
| `ice --rgb RGB.tif --ir IR.tif [--out OUT.tif]` | dust removal from the IR plane → `<stem>_ICE.tif` |
| `gem --rgb RGB.tif [--level 0..4] [--out OUT.tif]` | Digital-GEM grain reduction on a saved frame, per channel → `<stem>_GEM.tif`; see `GEM.md` |
| `roc --rgb RGB.tif [--level 0..10] [--positive] [--out OUT.tif]` | Digital ROC colour restoration on a saved frame → `<stem>_ROC.tif`; see below |
| `process TIFF [TIFF ...] [--dust\|--no-dust] [--gem 0..4] [--roc 0..10] [--out-dir DIR]` | dust removal (from the `<stem>_IR.tif` beside the frame), GEM and ROC on one or more saved TIFFs, **no scanner involved** → `<stem>_proc.tif` + `<stem>_proc.json`; see "Processing saved TIFFs" |
| `roll list\|show\|remeasure\|adopt [roll]` | roll manifests: strips, frame numbers, file paths |
| `eject` | eject the loaded strip |
| `recover` | eject the film, take it back in and stage it - clears a media error (nonstandard film) without restarting |
| `calibrate` | re-measure the shading correction, as Nikon Scan's Calibrate button does; needs an empty unit (no film, no holder) and takes up to ~2 minutes. Run it if scans show bands after the unit has been on a long time |
| `gui [plan.json]` | the GTK 3 app, optionally opening a plan |

### `scan` options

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

### Clipping, exposure and HDR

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

### Live preview while a frame scans

With `--live` - on `scan`, `auto`, `preview` and `measure` (the window always
passes it) - the CLI hands nkscan's `live` callback a small RGB8 canvas that
fills from left to right as the decoder unscrambles the frame or the strip:
`perf4000/liveframe.py` averages each band down to about 900 px wide and writes it
into a file under `/dev/shm`; the strip pane maps that file on its 500 ms tick and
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

### Compression (`--compress`)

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

### Targets (`--target`)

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

### Safety of what gets written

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

### The background writer (overlapped save)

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
  fake.py       a simulated scanner for tests (PERF4000_FAKE=1)
tests/test_core.py   the suite (see Tests)
vuescan_frame_align.py   VueScan offset helper (no scanner access)
```

## Processing saved TIFFs

Dust removal, GEM and ROC are array operations; the scanner is not needed for
any of them.  `perf4000 process` (and the **Process TIFF...** button in the GUI)
applies the same three steps to a TIFF that already exists - one written by
perf4000, or by another scanner program - in the pipeline's own order:

```
perf4000 process roll01_s1_f01.tif --gem 2 --roc 5
```

- **Dust removal** reads the `<stem>_IR.tif` beside the RGB (the sibling the
  scan writes); without it that step is skipped with a note.  `--ir FILE` names
  one elsewhere; `--no-dust` leaves the dust alone; `--ice-frac` sets the
  threshold (default 0.40).
- **GEM** `--gem 0..4` and **ROC** `--roc 0..10` as for a scan.  The sidecar's
  `film` decides negative or positive for ROC; `--positive` overrides.
- Output is `<stem>_proc.tif` beside the source (or `--out FILE` / `--out-dir
  DIR`), 16-bit with the source's own dpi, plus a `<stem>_proc.json` sidecar
  recording the source name, the steps, their settings and the SHA-256.
  An existing output is not replaced without `--overwrite`.
- In the GUI the button uses what the Cleanup and ROC controls show (Dust
  removal tick, dust level, GEM, ROC); a file chooser selects one or more TIFFs
  and the results land beside them.

## Digital ROC

Digital ROC is the DRAGNKL1.dll 4.0.3 chain, ported stage for stage into
`perf4000/roc.py` + `perf4000/roc_models.py` from the clean-room transcription
in `../roc-re/` (thetalkingdrum's `feat/complete-roc-models` scripts, validated
there against live DLL dumps: records/stat/inlut bit-exact, level LUT r = 0.999,
MAE ~5/255):

1. per 16x16 block records and the 3 x 256 x 256 level-noise stat
2. noise table and the VST input LUT (`inlut`)
3. grain-coherence crosstalk `k6` (the six `k_ij` of opcode 5)
4. opcode 6 thumbnail (inlut, 4x or 8x downsample, 5x5 median)
5. unmix, level LUTs, apply

**Domain.** Like Nikon Scan (which forces download gamma 2.2 while ROC is on),
the chain works in the **positive, gamma-2.2** domain, not on the raw negative:
`roc.apply()` inverts a negative, encodes gamma 2.2, runs the chain and converts
back, so a negative in gives a negative out. Run flat on the linear negative the
result is a pale pink cast and a crushed sky; in the positive gamma domain it
is the only variant that improves the frame (level 5 leaves colour neutral to
within R/G 0.96, B/G 1.02).

A 4000 dpi frame (3946 x 5959) takes about 6 s and under 1 GB. The scanner
profile (LS-4000, LS-IV, LS-5000, LS-8000, LS-9000, LS-V) and the dpi are
parameters. The slider is Nikon's 0-10; the crosstalk gain is slider / 5.

## Upstream and licence

MIT, see `LICENSE`. Not affiliated with Nikon, Applied Science Fiction or Kodak.

- [nkscan](https://github.com/ozbargain10/nkscan) 0.24.1 fork (MIT OR Apache-2.0) – the Nikon Coolscan driver, built into the venv from our fork of [activexray/nkscan](https://github.com/activexray/nkscan). The fork adds one thing: `Session.scan_frame(..., live=callback)`, which hands the callback each band of feed columns as the decoder writes it (and `Progress.columns`/`rows`/`cols`, which say how much of the buffer is real). That is what the live preview above is painted from; the rest of 0.24.1 is upstream unchanged. 0.24.1 is the PyPI wheel; 0.24.0 added the `Discovery` return shape of `discover_frames()` (`d.frames`), and 0.24.1 is CLI-only fixes (no overwrite after a numbering gap, `--frames 0` errors). The `deband` work landed in 0.23.0: CCD-row banding removal (`Session.scan_frame(..., deband=True)`, `nkscan scan --no-deband`, the Perf4000 `--deband/--no-deband` flag, default on), faster batched dust cleaning and 3-6x faster CCD row-step measurement.
- [NegPy](https://github.com/marcinz606/NegPy) (GPL-3.0) – the negative converter the
`negpy` target is written for. `src/NegPy/` is a local checkout used for reading its
loader code and testing; it is not part of this repo and is not modified.
- Negative Lab Pro – commercial; the `nlp` target only produces files for it.

## Tests

```sh
./venv/bin/python tests/test_core.py          # 124 tests, no scanner needed
PERF4000_FAKE=1 ./venv/bin/python -m perf4000 scan ...   # run any command against the simulator
```

The simulator (`PERF4000_FAKE=1`) stands in for the LS-4000 and writes real TIFFs, so the
end-to-end paths (targets, compression, writer, manifest) can be tested with the scanner
off. `test_core.py` covers margins, offsets, ICE, exposure/HDR, the DNG target, the
writer's ordering and error propagation, and a full fake scan with `--compress jxl`.
It also runs a battery of bad inputs against the fake unit (dpi, samples, exposure, HDR,
passes, GEM/ROC, roll names, targets without IR, odd strip sizes): each one is refused
with a sentence and rc 2 before the scanner is driven.

`docs/MULTI-DEVICE.md` lists what running on the other Coolscan models would take.
