# Changelog

## 0.4.32 - 2027-01-01 20:52 AEDT

- fixed: **GEM was not bit-depth invariant.**  The VST input LUT is a sum over integer value steps, so the same pixels at 16 bits landed 257x lower than at 8 bits, and the coring's thresholds are absolute: on the 14-bit scan GEM 4 was cutting the coarse band 0.018 where the 8-bit path gives 0.385.  The LUT is now scaled to the 8-bit-calibrated units when white > 255 (8-bit unchanged).  Test: `test_gem_reduces_the_same_at_8_and_16_bit`.

## 0.4.31 - 2027-01-01 16:50 AEDT

- WB tooltip and README wording corrected: it describes scanner metering (per-channel metering puts an orange-masked base at one level), not a colour correction, and points a haze cast on a clear-base film at the editor.

## 0.4.30 - 2027-01-01 16:50 AEDT

- added: **Debug mode**, a tick box next to Lab Mode in the top bar (on by
  default).  While it is on the window writes one JSON line per event to
  `~/.local/state/perf4000/debug.jsonl`: every pointer press (widget name,
  label, position, button), every Log line, a state snapshot on demand, and
  every backend command with ok/error.  Records older than 48 hours are
  dropped (on start, and at most every ten minutes while writing).
- added: **driving the window from a backend**: `perf4000 debug send
  '{"cmd":"click","name":"btn_preview"}'` (also `status`, `set`,
  `set_offset`, `preview`, `measure`, `scan`, `auto`), `perf4000 debug tail`
  and `perf4000 debug clear`.  The window polls the command folder four times
  a second while debug is on.
- fixed: **a dragged frame box did nothing** after a preview or a plan load.
  `_show_plan_dir` drew the boxes itself and never called `_refresh_boxes`,
  so the pane never got its mm-per-column scale and every drag was silently
  dropped (`preview.mm_per_col` None); offsets, the plan and the next
  measure/scan all stayed at +0.00 mm.  It now calls `_refresh_boxes()`.
- fixed: **live canvas blanked between bands while measuring**: the reader's
  age guard was 2 s and a 1000 dpi measure feeds a band only every few
  seconds, so the pane fell back to the "measuring ..." text.  15 s now; the
  window only polls while a run is actually in progress.

## 0.4.29 - 2027-01-01 16:28 AEDT

- fixed: **Per-frame control and Log frames would not open** (collapsed by
  default since 0.4.23, the click showed an empty box).  `collapsible_frame`
  put `set_no_show_all(True)` on the content before `show_all()`; GTK skips a
  no-show-all widget *and its whole subtree* in `gtk_widget_show_all`, so the
  spin boxes and the log text view were never shown and nothing could be typed.
  Children are now shown first, then the flag is set.  While the panel was
  blank no offset could be set, which is why scans ran at offset 0.00 mm.
- test: the fold test now asserts the frame rows inside the opened panel and
  the log text view are visible.

## 0.4.28 - 2027-01-01 15:01 AEDT
- Live preview no longer squashes the picture: the canvas used ceil(cols/900) for columns and ceil(rows/700) for rows (7 and 6 at 4000 dpi), so 5959x3946 became 852x658 (aspect 1.295) instead of 852x564 (1.511). One integer factor now serves both axes.
- set_live() now sets the widget's size request to the new picture (was stale after a previous-frame view or the first tick), and the 1.0x fit uses the viewport page size rather than the scrolled window allocation, so a rotated or live picture is no longer drawn ~10 px taller than the pane and cut at the bottom.

## 0.4.27 - 2027-01-01 14:20 AEDT
- Mouse motion over an empty preview pane no longer raises AttributeError in _box_at (pixbuf is None before the first preview).

## 0.4.26 - 2027-01-01 14:17 AEDT
- Lab Mode: default TIFF compression is JPEG XL lossless, as elsewhere in the app.

## 0.4.25 - 2027-01-01 14:11 AEDT
- **Frames field** goes back to `all` when a strip completes (a `1-3` chosen for one
  strip no longer carries over to the next).
- **Offsets survive a re-preview**: a Preview (or the Preview step of Full auto) of
  the same strip keeps every frame's offset and per-frame exposure from the plan; a
  different strip (new fingerprint) starts from zero.
- **Lab Mode**: Save now always writes a NEW TIFF (`<stem>_lab.tif` by default) and
  asks before overwriting an existing file or the opened source; new Flip, TIFF
  compress (none/deflate/JXL) and "also write the IR plane" options; a "What Save
  writes" frame spells out that GEM/ROC/dust/flip/rotate are baked into the new file
  and the IR plane is always separate.

## 0.4.24 - 2027-01-01 13:50 AEDT
- **Lab Mode** in the menu bar: open a pre-scanned TIFF and adjust GEM, ROC,
  dust removal (from the IR sibling), rotation and IR-plane view live on a
  native-resolution crop; Save applies them to the full frame (16-bit TIFF +
  sidecar), Save IR exports the IR plane.

## 0.4.23 - 2027-01-01 13:15 AEDT
- Per-frame control and Log frames start collapsed (click the title to open); the
  frame content no longer reappears when the window is shown.

## 0.4.22 - 2027-01-01

- **Process saved TIFFs without the scanner.**  `perf4000 process FILE [FILE...]`
  (and a **Process TIFF...** button in the GUI toolbar, using the Cleanup and
  ROC settings) runs dust removal from the `<stem>_IR.tif` sibling, then GEM,
  then ROC on an existing TIFF - perf4000's own or another program's - and
  writes `<stem>_proc.tif` with a `<stem>_proc.json` sidecar.  New
  `perf4000/offline.py`; `--no-dust`, `--ice-frac`, `--leakage`, `--ir`,
  `--positive`, `--out`, `--out-dir`, `--overwrite`.  The ROC dropdown and the
  scan summary no longer say "(approx)".

## 0.4.21 - 2027-01-01

- **ROC now runs in Nikon Scan's domain: positive, gamma 2.2.**  The chain was
  being fed the raw linear negative, which came out pale pink with a crushed
  sky.  `roc.apply()` now inverts a negative (or takes a positive as is),
  encodes gamma 2.2, runs the chain and converts back, so a negative in gives a
  negative out; `roc --positive` marks a positive input file.  In the judged
  domain level 5 is colour neutral (R/G 0.96, B/G 1.02) and the only variant
  that improves the frame.  New `roc.to_roc_domain` / `from_roc_domain`, new
  domain test; 124 tests.

## 0.4.20 - 2027-01-01

- **Digital ROC is the real chain now, not the approximation.**  `perf4000/roc.py`
  runs the DRAGNKL1.dll 4.0.3 stages (block records and the level-noise stat,
  noise table, VST input LUT, grain-coherence crosstalk k6, opcode 6 thumbnail,
  unmix, the level LUTs, apply) in NumPy - `perf4000/roc_models.py` is the
  clean-room transcription from `roc-re/` (thetalkingdrum's
  `feat/complete-roc-models`).  Scanner profile and dpi are parameters; a 4000
  dpi frame takes ~5 s and < 1 GB.  The sidecar no longer writes
  `"approximate": true`.

## 0.4.19 - 2026-12-31

- **The status word lives on the status dot.**  The small "scanning" line above
  the progress bars is gone; the dot now reads "<model> connected: <status>",
  e.g. "LS-4000 ED connected: scanning & saving", "... previewing the strip",
  "... measuring", "... idle - film loaded", and the last message from an
  action ("... measured", "... scan done") while nothing runs.  Red on
  "no scanner found".  `progress.op_word` combines the scanner and the writer
  into one word when both run at once.

## 0.4.18 - 2026-12-31

- **The clip reading is taken from the picture only.**  The outer 5 % of the
  columns and 3 % of the rows of a frame (the clear rebate / leader) are
  dropped before the share at the sensor ceiling is counted, in both the
  measure pass and the scan (`exposure.clip_fraction`, `picture_slice`).
  Frame 1 of strip 7 read 2.1 % clipped with 100 % of it in the rebate, and
  the guard cost that frame 20 % of its exposure; the picture itself clipped
  0.12 % at x1.0.  Scan-side readings recorded in the sidecar use the same
  crop.
- **Per-frame control columns line up at any window width.**  The header row
  sits inside the frame list as a non-selectable row and shares a horizontal
  size group per column with the row widgets, so Exposure / Offset (mm) /
  From / undo sit over their controls when the window is maximised.
- **The window opens maximised** (`win.maximize()` on activate).


## 0.4.17 - 2026-12-31

- **Re-measure keeps a hand-set offset.**  A frame whose offset was dragged on
  the strip or typed in the panel (offset_source "drag" / "manual") is no
  longer moved by a re-measure: the fresh reading goes into `suggest_mm` only,
  so the revert button (or Reset all to measured) can still accept it.  Frames
  never touched, or last set by Measure, follow the new reading as before.
  The measure output says what was kept (`kept 2 offset(s) you set yourself
  (frames 2, 3)`), and the window shows it in the status line
  (`measured - kept 2 offsets you set yourself`).


## 0.4.16 - 2026-12-31

- **Per-frame control section** (was "Frame offset (mm)"): the one place the
  values that differ from frame to frame live.  The settings column stays the
  default for every frame; this list overrides per frame.  An **Edit per frame**
  switch keeps it read-only until ticked, so Measure's results can be read
  without any risk of changing them by accident.
- **Per-frame exposure.**  Each frame has an exposure combo: `auto` (the global
  Exposure field, lowered by the clip guard when the frame clips) or a fixed
  multiplier for that frame only (`x0.80`, `x0.65`, `x0.50`, ...).  Stored in
  the plan as `exposure_override`; `perf4000 scan` and Full auto honour it, and
  the sidecar records `exposure_source` (`global`, `clip guard`, `manual`).
- **Offset row wording.**  The spin is the applied value.  A tag beside it says
  where it came from (`auto` / `drag` / `manual` / `not set`), and a small
  revert button puts that frame back to the measured value.  "Apply all
  suggestions" became **Reset all to measured**: it is lit only while an offset
  differs from what Measure worked out.
- **Summary and legend.**  A one-line summary counts frames, measured, clipping
  and differing offsets; a short legend explains the box colours and what the
  offset and exposure columns mean.  Margin errors read "margins don't fit the
  36 mm frame" instead of "over-exposed".
- **Post-scan summary** now includes the window offset and the exposure factor
  actually used (`window +0.41 mm`, `exposed x0.8`).
- **Clip reading no longer inline as "clip 7.0% -> x0.65"**: the reading is the
  value, the exposure the guard would use is the combo's `auto x0.65`.


## 0.4.15 - 2026-12-31

- **Measure no longer fails on a stale plan.** When the plan in the temp preview
  folder belonged to a strip that is no longer loaded (its cache does not resume),
  `measure` now rediscovers the strip and writes a fresh plan, exactly as it does
  when no plan exists yet: clicking Measure without a preview completes preview +
  measure instead of exiting with "run preview again".
- **Fixed the crash that froze the window after a measured frame.** In the frame
  row builder the clip share was assigned to the same name as the margins dict,
  so the first frame with a `clip_fraction` (every frame after a Measure) raised
  in `populate_frames`; the rows never refreshed and the status stayed on the
  last progress readout. A worked example: `clip 7.0% → x0.65` now shows.
- **The scanner indicator names the unit**: `LS-4000 ED connected - film loaded`
  (the model is read from sysfs, so it names whichever Nikon is on the bus);
  `no scanner found` when none.
- **The dev track's temp plan folder is its own** (`perf4000-dev-<hash>_preview`),
  so a working-tree run can no longer overwrite the installed track's plan for a
  strip that is loaded.

## 0.4.14 - 2026-12-31

- **Bad numeric options are refused before the scanner is driven.** A fake-scanner
  battery found that `--dpi 0/9000`, `--samples 0/-1`, `--exposure 0/-1`, `--hdr -1`,
  `--passes 0`, `--out-dpi 0`, `--strip -1`, `--ice-frac -1`, `--gem 9`, `--roc 11`
  and a roll name with a path separator were all accepted (some crashed mid-scan in
  the writer). `cli._check_args` now refuses each with a sentence and rc 2, checks
  dpi and samples against the unit's own capabilities, and runs before the film
  moves in preview, measure, scan and auto.
- **Targets that write the IR plane refuse `--no-ir` cleanly.** `--target negpy
  --no-ir` and `--target dng --no-ir` used to print a note and then raise a
  ValueError inside the writer after the frames were scanned; now rc 2 before the
  scan. `--target nlp` with `--no-ir --no-dust` still works (RGB only).
- **Unicode roll names save.** A roll name outside ASCII made tifffile raise
  `TIFF strings must be 7-bit ASCII` mid-frame (the tag-270 description); TIFF
  ASCII fields are now transliterated, the XMP packet keeps the exact text.
  Roll names `a/b`, `.` and `..` are refused (they wrote into a different folder).
- `docs/MULTI-DEVICE.md`: what running on the rest of the Coolscan family
  (LS-40/50/5000/8000/9000, 120 film, slide and roll adapters) would take, and
  which LS-4000 assumptions each needs removed.
- Four fake-scanner battery tests added (116 total).

## 0.4.13 - 2026-12-31

- **Clip guard is visible before a scan.** The preview frame boxes are now
  green (ok), orange (1 % or more of a channel at the raw ceiling) or red (5 %
  or more) once Measure has read the frame.  The frame row carries the reading
  and the action the guard will take (`clip 31.0% -> x0.5`), and the scan
  prompt names every selected frame that will be exposed lower.  With no
  Measure pass the prompt says `Clip guard: off for this strip - Measure has not
  been run` instead of silently scanning at the Exposure above; the full-auto
  prompt says the Measure pass runs first.
- **Clipping, exposure and HDR documented** in the README and the Exposure and
  HDR tooltips: a negative's shadows sit at the raw ceiling, a clipped pixel is
  not recovered by HDR, lower Exposure (or the guard) and keep the bracket.
  `TODO.md` records the deferred HDR dark-pass clamp.
- The test runner block (`if __name__ == "__main__"`) was in the middle of
  `tests/test_core.py` and tests appended after it never ran; moved to the end
  (112 tests now run).

## 0.4.12 - 2026-12-31

- **Two tracks on one host.** A working tree can be run (and edited) while the
  installed package is in the middle of a scan. A run imported from a source
  checkout, or with `PERF4000_TRACK=dev`, uses its own progress record, live
  canvas, stop/cancel flags, log, config folder, roll history and default scan
  root, all tagged `perf4000-dev-<hash of the checkout>`; the installed .deb
  keeps the untagged names. The scanner lock stays shared on purpose: one unit,
  one initiator.
- The test suite runs under the installed track's layout (`PERF4000_TRACK=installed`);
  the dev track is covered by tests that spawn a subprocess with a clean env.

## 0.4.11 - 2026-12-31

- **Frames selection hardened.** `parse_frame_selection` (shared by the window
  and `--frames`) accepts any mix of numbers and inclusive ranges in any
  order or spacing: `1`, `1,4`, `1-3`, `1, 3-4, 6`, `1;4`, `1 - 3 5`, `01`,
  `3-1`, `1..3`, and `all` / empty for every frame. Duplicates collapse and
  the result is sorted. It refuses what it cannot read, naming the token and
  showing the syntax, and refuses a frame the plan does not hold, naming the
  frames that strip has (for example `frame 7 is not on this strip (this
  strip has frames 1-6)`).
- The window checks the Frames field before the scan confirmation: a bad
  choice goes to the log, outlines the field and stops, so no dialog opens.
  `--frames 7` on the CLI is the same clean error, before anything is scanned.
- The Frames tooltip and `--frames` help describe the full syntax.

## 0.4.10

- **The settings column hugs the right edge and stops growing.** The controls inside it hexpand,
  and GTK propagates that flag up to the sidebar's scroller, so the box was splitting the spare
  width between the two columns and leaving the settings stranded in the middle of the window.
  The scroller's hexpand is now cleared: the column holds its natural width (about 330 px, some
  70% of what a maximised window gave it before) and every extra pixel goes to the preview pane.

## 0.4.9

- **The settings column scales with the window.** It was a fixed 430 px box whose controls kept
  their natural width, so a wider window gave it blank space rather than wider fields (the example
  in the report). The column is now 28 % of the window width (360 px minimum, 640 px maximum),
  every control in the value column expands to fill it, the preset row does the same, and the
  column scrolls vertically when it is taller than the window.
- **Frame offset and Log can be minimised.** Their titles are now toggle buttons with a triangle
  (expanded by default: a small down triangle shown, a right one hidden): a click folds the panel away so the strip
  pane gets the height, and another click brings it back.

## 0.4.8

- **The strip-complete count is right again.** After a real strip the popup and the log said
  `0 frames` though every frame was saved: the window found saved files with a regex that
  required paths to have no spaces (`/\S+\.tif`), and a roll name like
  `2609 - XA2 - Aerocolor 100 (3)` has them. Paths are now read whole (`saved_frame_files`),
  the infrared sidecars are still left out, and the count prefers the CLI's own
  `frames saved: N` line (`saved_frame_count`), which `scan` now prints at the end. The same
  list feeds the per-frame summaries and the FINAL OUTPUT picture, so both come back too.

## 0.4.7

- **Clearer confirm prompts.** "Scan the strip now?" and "Run the whole strip unattended?" list one
  setting per line with its value in bold (`Roll: 2609 - XA2 - Aerocolor 100 (3)`, `Strip: 2`,
  `Target: NegPy`, ...) instead of running the settings together in sentences. Only settings that
  are on or off their default are listed. Built by `NKFilmWindow._summary_markup`, used by both
  dialogs.

## 0.4.6

- **Progress panel redesigned.** The two unnamed bars under the buttons are now two labelled rows,
  **Scanner** and **Saving**, each with its own bar and its own percent, and a word above says what
  the app is doing (`scanning`, `saving`, `previewing the strip`, `measuring`). The Scanner bar spans
  the whole run (frames finished plus this frame's share) and names its frame (`frame 3 of 6`);
  the Saving bar is the writer's step-weighted percent for its frame with the step beside it
  (`frame 2 of 6 - cleaning dust`). Each row hides when it has nothing to say. `progress.py` gains
  `op_word`, `scan_row` and `writer_row`.
- **Live view during preview and measure.** `preview --live` and `measure --live` (the window
  passes them) hand the `live` callback to `discover_frames` and to the measuring passes, so the
  strip preview and the measure pass fill the pane the same way a frame scan does.
- **Rotate button** beside the strip zoom: turns the picture a quarter turn; display only, the
  file is not touched. Greyed while a preview or measure runs, and while the boxed thumbnail is on
  screen (a turn would move the boxes off the frames they mark).
- **Show as positive** now applies to every picture in the pane, not only the live canvas: the plan
  thumbnail, a landed frame and the final output follow the checkbox. Still display only.
- Needs the second nkscan fork commit: `discover_frames(live=...)`.

## 0.4.5

- **Live preview now works on a real frame.** The sink assumed the sensor row count divided by the
  canvas row height (`_ky`); a 4000 dpi frame's 3946 rows at 6 rows per canvas row do not, the
  reshape raised, and `Sink.__call__` swallowed it, so the canvas was never written and the pane
  stayed on the previous frame. The last canvas row now averages the rows that exist. The sink
  also records its first error (`Sink.error`) and prints it once to stderr, so a silent preview
  says why in the log instead of failing quietly. Regression test at the real 3946 x 5959 geometry.

## 0.4.4

- **Live preview while a frame scans**: with `--live` (the window always passes it) the CLI hands
  nkscan the new `live` callback and paints the frame as the decoder fills it, left to right, in
  the strip pane (`perf4000/liveframe.py` averages it to a ~900 px canvas in `/dev/shm`, the pane
  maps it on its 500 ms tick). Raw scan only: before deband, dust removal, GEM, ROC or the negative
  conversion.
- **Show as positive** checkbox beside the strip zoom (off by default): inverts the live picture
  for a rough look at the negative. Display only; no saved file changes.
- **nkscan fork**: `Session.scan_frame(..., live=callback)` plus `Progress.columns/rows/cols`, and
  `samples` on the progress callbacks so a callback can read what is filled. Built into the venv
  from `ozbargain10/nkscan` (branch `live-preview`, based on v0.24.1) as a local wheel.
- `perf4000 scan --live` / `auto --live`; the simulator (`PERF4000_FAKE=1`) feeds the same bands.

## 0.4.3

- **Activity line** in the header, in plain words from the progress record: `scanning frame 4 of 6`,
  `saving frame 3 of 6 - cleaning dust`, `- grain reduction (GEM)`, `- colour restoration (ROC)`,
  `- encoding`, `- measuring`, `- checksum`; hidden while nothing runs. The status line and the
  activity line now sit on their own row under the buttons: in the button row, with both progress
  bars and the two stop buttons up, they were squeezed to a few pixels and neither could be read.
- **Strip-complete notification** (`notify-send`, "Perf4000 / Strip complete - N frames saved")
  when a scan or auto job finishes with frames and the window is not in front.
- **Empty-state hint** in the strip pane: "Press Preview strip to find the frames".
- **Frame list**: a row click lights its box on the strip and centres it; new
  **Apply all suggestions** button sets every frame's offset to its suggestion and writes plan.json.
- **Per-frame summary** from the frame sidecar in small grey text, e.g. `cleaned 0.7 % - GEM 1 - ROC off`.
- **Restore last session** prompt at launch (settings, roll and scan folder saved to `config.json`
  under `last_session`; Restore or Start fresh).
- **Tooltips** rewritten in plain words for every setting (Target corrected: `nlp` saves an RGB
  TIFF only and uses the infrared pass without keeping it, `dng` embeds it, `negpy` writes
  `<stem>_IR.tif`; the stale `vuescan` target line removed; no measured numbers or internal
  jargon).
- **README "Your first roll"** quickstart: five steps from a strip in the scanner to files on
  disk, with two fresh screenshots (`docs/quickstart-preview.png`, `docs/quickstart-scan.png`),
  rendered from the simulated scanner by `scripts/capture_quickstart.py`.
- The strip pane's caption bar sits 16 px clear of the bottom edge: the horizontal scrollbar is
  always on and was drawing over the descenders of the live caption line.
- **Rename finished**: the Python package is `perf4000`, commands `perf4000` / `perf4000-gui`,
  deb `perf4000_<ver>_amd64.deb` (Conflicts/Replaces nkfilm), `/usr/lib/perf4000`,
  `perf4000.desktop`, config `~/.config/perf4000` (migrated on first run), log
  `~/.local/state/perf4000/perf4000.log`, progress `/tmp/perf4000-progress.json` (the old file is
  still read). `PERF4000_*` env vars, `NKFILM_*` still honoured. A tiny `nkfilm/` shim package
  aliases `perf4000`, and `nkfilm` / `nkfilm-gui` remain as thin wrapper commands.

## 0.4.1

- Renamed the app to Perf4000 (display name, window title, new logo); repo ozbargain10/Perf4000.
- Strip pane: mouse wheel zooms 1.0x-5.0x in 0.25 steps about the pointer; drag the background
  to scroll a zoomed picture; zoom buttons use the same 0.25 steps.
- Roll field completes from the rolls already on disk (newest first).
- A strip whose files are already on disk is appended after as a new strip by default
  instead of the overwrite error (--overwrite replaces deliberately).
- Flat look: tooltip text is black on the white popup, scrollbars are visible again.

## 0.4.0

- **Flat, modern look** for the GTK app (CSS only, layout unchanged): white rounded cards,
  1px borders, flat buttons, filled fields, accent-coloured progress bars.
- **Releases carry the Debian package** (`nkfilm_<ver>_amd64.deb`), built on Debian 13
  (Trixie), for the Nikon LS-4000 ED over FireWire.
- Screenshot added to the README.

## 0.3.x highlights

- 0.3.22 – previous-frame picture stays on screen while the next frame scans (its own part
  of the progress record, so a scan in flight cannot wipe it); re-scanning to the same
  path displays again.
- 0.3.21 – "IR plane" checkbox (writes `<stem>_IR.tif`); Target `negpy` locks IR on and
  dust removal / nkscan ICE off (negpy's own slider does the cleaning); presets carry `ir`.
- 0.3.20 – a failed command finishes its progress record (no stuck grey UI); `MediaError`
  (e.g. *SA-21/SA-30 nonstandard film*) prints one plain sentence and a hint; new
  **Recover** button (`nkfilm recover`); log file `~/.local/state/nkfilm/nkfilm.log`
  with rotation.
- 0.3.19 – Stop now button toned from red to pink.
- 0.3.17 – **Stop now**: cancels the scanner mid-frame through nkscan's own cancel path,
  discarding only the frame in the scanner (the writer queue keeps saving).
- 0.3.16 – save/post-process progress bar; **Eject while saving** (`--eject-after`);
  buttons, settings and presets greyed out while a job runs.
- 0.3.15 – embedded metadata: TIFF/DNG tags Make/Model/Software/DateTime and a widened
  XMP provenance packet; sidecar JSON and roll manifest unchanged.
- 0.3.14 – five saved presets with names (`~/.config/nkfilm/presets.json`).
- 0.3.11 – post-processing (dust removal, GEM, ROC) moved to the writer thread, so the
  scanner starts the next frame as soon as the last one is captured.
- 0.3.0 – **approximate Digital ROC** (`nkfilm roc`, `--roc LEVEL`, GUI control).
