# Changelog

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
