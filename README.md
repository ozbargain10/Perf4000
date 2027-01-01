# Perf4000

<img src="docs/logo.svg" width="96" alt="Perf4000">

*(formerly nkfilm — as of 0.4.3 the package, commands, config folder and deb are all `perf4000`; the old `nkfilm` command and `import nkfilm` still work as aliases)*

Drive a Nikon Coolscan over FireWire, find the frames on a strip, scan them to
16-bit TIFF (or DNG), and hand the frames to a negative converter (NegPy, Negative Lab Pro).

![Perf4000 GUI](docs/screenshot.png)

*The desktop app on a simulated strip (`PERF4000_FAKE=1`): preview with the six frames found,
frame offsets, log, and the settings column.*

## Contents

| | |
|---|---|
| [Your first roll](#your-first-roll) | five steps from a strip in the scanner to files on disk |
| [Install / run](#install--run) | the venv, the deb, the scanner lock |
| [The normal workflow](#the-normal-workflow) | CLI from a terminal, and what the window does |
| [Per-frame control](#per-frame-control) | per-frame exposure and offset, Measure's settings |
| [Commands](#commands) | every command, one line each |
| [Reference](docs/REFERENCE.md) | scan options, clipping/HDR, compression, targets, safety, files |
| [Processing saved TIFFs](#processing-saved-tiffs) | dust, GEM and ROC on a TIFF without the scanner |
| [Lab Mode](#lab-mode) | the window for adjusting a pre-scanned TIFF live: GEM, ROC, dust, IR, rotation, flip |
| [Digital ROC](#digital-roc) | the ported DRAGNKL1 chain |
| [Upstream and licence](#upstream-and-licence) | nkscan, NegPy, the licence |
| [Tests](#tests) | the suite and the simulator |
| [docs/MULTI-DEVICE.md](docs/MULTI-DEVICE.md) | what the other Coolscan models would take |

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
low-resolution pass that looks for the real frame edges; **Reset all to
measured** puts every measured offset back in at once.

**4. Choose what the files are for, and scan.** Leave **Target** at `negpy` - it
saves an RGB TIFF plus the matching `_IR.tif` infrared file and its own dust
cleaning uses that file - set **Compress** to `jxl` unless you need a TIFF that
other programs can read more easily (`deflate`), then press **Scan strip**.
**Full auto** does preview, measure, scan and eject in one go with the measured
offsets. While it runs the status dot beside the buttons says what the scanner is
doing (`LS-4000 ED connected: scanning & saving`).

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

A roll from the terminal - the same five steps as above, plus the one-liner:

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
./venv/bin/python -m perf4000 auto --plan ~/Pictures/roll01/plan.json --roll roll01 --strip 1
```

`perf4000 progress [--json]` prints what a running preview / measure / scan is doing
(phase, frame, percent, bytes) - the same data the window reads.

### In the window

The GTK app (`perf4000-gui`, or `./filmgui`) has the same steps as buttons: **Status,
Preview strip, Measure, Full auto, Scan strip**.

- **Status dot** (top right) names the scanner and what it is doing: `LS-4000 ED
  connected: scanning & saving`, `: saving`, `: idle - film loaded`, `: scan done`,
  `no scanner found`. When two things happen at once it says both.
- **Progress rows** under the buttons: **Scanner** (`frame 3 of 6`, %) and **Saving**
  (`frame 2 of 6 - cleaning dust`, %). While a scan runs the strip pane keeps the last
  finished frame on screen and says so (`SHOWING PREVIOUS FRAME 2 of 6`), with the live
  statistics of the frame being scanned after it.
- **Stop after frame** finishes the frame in the scanner, saves it and stops there (the
  rest of the selection is skipped next run). **Stop now** (pink) cancels the pass
  wherever it is - mid-frame, metering, preview, measure, discovery - and the frame in
  the scanner is discarded; frames already scanned and queued still get cleaned, GEMd,
  ROCd, saved. Both are grey while the scanner is idle.
- **Frame list.** Click a row to light and centre its box on the strip. Each row shows
  the margins, the clip reading after Measure (`clip 2.1%`), and the grey sidecar
  summary of a scanned frame (`cleaned 0.7 % - GEM 1 - ROC off`).
- **Per-frame control.** The section under the strip list (folded by default, click its
  title to open) holds the Exposure and Offset columns; the **Edit per frame** tick unlocks them (off by default: the list is then a
  read-only report of what Measure set). `auto` in From = set by Measure, `drag` = box
  moved on the strip, `manual` = typed here, `not set` = never measured. **↺** restores
  one frame's offset to the measured value; **Reset all to measured** does every frame.
  The Exposure dropdown on a clipping frame is `auto x0.8` (the clip guard's step) or a
  fixed multiplier for that frame only. See **Per-frame control** below.
- **Frames field** beside Compress: blank (or `all`) for every frame, `3` for one,
  `1,4` for a list, `1-3,5` for ranges; a frame the strip does not have is refused
  before anything moves. After a strip completes it goes back to `all` on its own, so
  a `1-3` chosen for one strip never carries over to the next.
- **Offsets survive**: a frame's offset and per-frame exposure live in the strip's
  plan. A fresh Preview, or the Preview step of Full auto, of the **same** strip
  (same fingerprint) keeps any offset you dragged, typed or Measure set; only Measure
  (for untouched frames) and the Reset buttons change them.
- **WB**: how the three colours are metered at capture, not a colour correction.
  `default` is what the film type wants: **negatives** meter each colour separately, so
  the film base lands at one common level (what removes an orange-masked base);
  **slides** share one exposure. `lock` puts all three on one exposure, keeping the base
  or a haze in the scan (more range, cast kept); `unlock` forces them apart. A cast that
  is not the base at all - a blue haze on a clear-base film such as Aerocolor - is
  levelled later, in the editor (NegPy's WB picker), on the positive.
- **Presets**: five slots at the top of the right-hand column; a slot is a name plus the
  settings showing when Save was pressed (not the offsets and not the folder).
- **Roll field and Scan folder**: the Roll box completes from every roll name a scan or
  auto run has used; **Scan folder** sets where the window reads and writes rolls
  (default `~/Pictures`).
- **Strip pane**: mouse wheel zooms in 0.25x steps up to 5.0x about the pointer; drag the
  background to scroll; drag a frame's edge to move its offset. **Show as positive**
  inverts the picture for viewing only; **Rotate** turns it a quarter at a time, also
  display only.
- **While a job runs** everything that would start another scanner operation is greyed
  out, as is the settings panel and the presets; **Eject** is live only when the scanner
  is idle and there is film to hand back.
- **Recover** (beside Eject) clears a media error: eject, take the film back in and stage it.
- At launch the app asks **Restore the settings from your last session?** Settings, roll
  and scan folder are kept in `config.json` under `last_session`.
- A finished strip sends a desktop notification when the window is not in front.

### Log file

Every line the window's log pane shows is also appended to
`~/.local/state/perf4000/perf4000.log` (`XDG_STATE_HOME` is honoured), each line
prefixed with a local timestamp and the pid; a failed command's output (and a
MediaError's sentence) goes there too, so an error can be read after the window
has closed. It rotates at 512 KB keeping one `.1` backup, and log files older
than 7 days are deleted at startup and once a day. The Log frame's tooltip
shows the path.

### Debug mode

The **Debug** tick box next to Lab Mode in the top bar is **on by default**. While
it is on the window writes a JSON line per event to
`~/.local/state/perf4000/debug.jsonl` (`XDG_STATE_HOME`): every pointer press
(widget name, label, position, button), every Log line, a state snapshot on
demand, and every backend command with its ok/error. Records older than **48
hours** are dropped - on start and at most every ten minutes while writing.
Turn it off to stop the trace; the choice is remembered.

The window can also be driven from a shell while debug is on (it polls the
command folder four times a second):

```
perf4000 debug tail --lines 60          # the trace as JSON lines
perf4000 debug send '{"cmd":"status"}'  # a state snapshot into the trace
perf4000 debug send '{"cmd":"click","name":"btn_preview"}'
perf4000 debug send '{"cmd":"set","name":"dpi_combo","value":"2000"}'
perf4000 debug send '{"cmd":"set_offset","frame":1,"value":0.5}'
perf4000 debug send '{"cmd":"preview"}' # or measure, scan, auto
perf4000 debug clear                    # wipe the file
```

`click` takes a widget attribute name (`btn_preview`, `offset_spins[1]`) or a
button's label (`"widget":"Preview strip"`); every command is answered with a
`cmd` record saying ok or the error.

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

### Per-frame control

The section under the strip picture is the per-frame settings for the loaded strip.
It is folded away at startup - click its title to open it; the Log frame beneath it
opens the same way. The right-hand column is the default for every frame; this list
can override per frame.

- **Edit per frame** (off by default). Unticked the list is a read-only report of what
  Measure set; ticked, the Exposure dropdown, the Offset spin and the ↺ button become
  editable. Everything is greyed while a scan is running.
- Each row: the margins and the clip reading, then **Exposure**, **Offset (mm)**,
  **From**, **↺**. `From` says where the offset came from: `auto` (Measure centred the
  window), `drag` (box moved on the strip), `manual` (typed), `not set` (never measured).
- **Offset** is where the scan window lands along the film. Measure sets it from the
  margins (`suggest_mm`); **↺** puts one frame back to the measured value, **Reset all to
  measured** does every frame, and the button is lit only when something differs.
  A re-Measure leaves a `drag`/`manual` offset alone and says so in the log.
- **Exposure** is a multiplier for that frame only: `auto` follows the global Exposure
  field and the clip guard (x0.8 at 1 % clipped, x0.65 at 5 %, x0.5 at 20 %), or a fixed
  x0.80 / x0.65 / x0.50 / x0.40 / x0.32 / x0.25.
- The legend under the list: box colours (green fine, orange clips >= 1 %, red >= 5 %,
  yellow blank) and what offset and exposure mean.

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
| `debug tail\|send\|clear\|path` | the GUI debug trace: read it back, or send the running window a command (see "Debug mode") |

## Reference

The full reference is in **[docs/REFERENCE.md](docs/REFERENCE.md)**:

| section | |
|---|---|
| [scan options](docs/REFERENCE.md#scan-options) | every flag of `perf4000 scan` |
| [Clipping, exposure and HDR](docs/REFERENCE.md#clipping-exposure-and-hdr) | what the clip guard reads, what HDR can and cannot recover |
| [Live preview while a frame scans](docs/REFERENCE.md#live-preview-while-a-frame-scans) | the `--live` canvas, Show as positive, Rotate |
| [Compression](docs/REFERENCE.md#compression---compress) | `none` / `deflate` / `zstd` / `lzma` / `jxl` |
| [Targets](docs/REFERENCE.md#targets---target) | `negpy`, `nlp`, `dng` |
| [Safety of what gets written](docs/REFERENCE.md#safety-of-what-gets-written) | atomic writes, overwrite refusal, SHA-256, smear check |
| [The background writer](docs/REFERENCE.md#the-background-writer-overlapped-save) | the overlapped save thread |
| [Files](docs/REFERENCE.md#files) | what is in `perf4000/` |
| [Progress records and state](docs/REFERENCE.md#progress-records-cancel-files-and-state) | progress json, cancel file, live canvas, settings paths |

`docs/MULTI-DEVICE.md` lists what running on the other Coolscan models would take.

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

## Lab Mode

**Lab Mode** in the menu bar opens a TIFF that is already on disk - from this
app or anywhere else - in a window of its own, and shows the effect of the
settings as you change them. Nothing here touches the scanner.

| control | what it does |
|---|---|
| **GEM** / **ROC** | as on a scan: 0-4 and 0-10, off at 0 |
| **Dust removal (IR plane)** | clean from the `<stem>_IR.tif` beside the file (greyed when there is none) |
| **Dust level** | the IR threshold: 0.25 gentle .. 0.50 (takes grain) |
| **Rotate** | 0/90/180/270 - applied to the picture on screen and to the saved file |
| **Flip** | none, mirror left-right, mirror top-bottom - saved with the frame |
| **TIFF compress** | JPEG XL lossless (default, as on a scan) / deflate / none - file size only, all lossless |
| **View IR plane** | shows the infrared plane instead of the picture - what the dust detector sees |
| **Show as positive** | on for a negative (the frame is inverted for viewing only) |
| **Also write the IR plane** | with Save, export the IR plane too as `<saved name>_IR.tif` |

- Each change re-runs dust -> GEM -> ROC on a **native-resolution crop**
  (a centred 1100 x 800 px window, so grain and dust are at their real size)
  in a background thread and redraws the picture; the status line names what
  was applied and the dust percentage.
- **Save new TIFF...** always writes a **new** 16-bit TIFF: default
  `<stem>_lab.tif` beside the source. GEM, ROC, dust, flip and rotation are
  **baked into the pixels of that new file**. The file you opened is never
  modified. Picking a name that already exists - or the opened file itself -
  asks for confirmation first (Cancel defaults). A `<stem>_lab.json` sidecar
  records source, dpi, steps, rotation, flip, compression and SHA-256.
- **Export IR plane...** writes the IR plane as its own 16-bit TIFF. The IR
  plane is always a separate file: it is only **read** (for dust removal) and
  never written into the RGB TIFF.
- The **What Save writes** frame in the window states the same rules, and the
  info line names the default output file for the open source.
- **Reset** puts every control back to off/0.
- The main window keeps working while the Lab window is open: **Lab Mode ->
  Show Lab window** raises it again.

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
./venv/bin/python tests/test_core.py          # the suite, no scanner needed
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
