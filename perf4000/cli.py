"""perf4000 CLI - drive the Nikon LS-4000 ED from the command line.

  status   List scanner, capabilities and whether a holder is loaded.
  preview  Discover the frames on the loaded strip; write plan.json + thumbnail.
  align    Compute per-frame feed offsets from the preview margins.
  measure  Low-dpi pass over the strip; real margins and suggest_mm into the plan.
  scan     Scan frames from a plan to 16-bit TIFF (per-frame offsets, resume).
  check    Measure margins on an existing TIFF.
  ice      Dust removal from the saved IR plane, written to <stem>_ICE.tif.
  gem      Digital-GEM-style grain reduction on a saved frame, to <stem>_GEM.tif.
  roc      Digital-ROC tone/colour restoration on a saved frame (DRAGNKL1 chain port), to <stem>_ROC.tif.
  roll     Roll manifests: list / show / adopt / remeasure.
  recover  Eject the film and take it back in (clear a scanner media error).
  gui      The GTK application.
"""
from __future__ import annotations

import argparse
import base64
import functools
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

from . import env as _env, ice, gem, liveframe, logfile, measure, outputs, progress, qc, rolls, rollhist, safety, session, writer as writer_mod

MEDIA_ERROR_HINT = ("eject the film, re-seat it (check the orientation; trim the leader "
                    "if a sticker or tape is at the end), then Preview again")
DEFAULT_ROOT = _env.default_scan_root()
DUST_FRAC = 0.25
MEASURE_DPI = 250
# a super quick pass: the unit's lowest resolution step (its pitch is
# optical/n, so 4000/40 = 100 dpi); good enough to see a 1 mm band
MEASURE_FAST_DPI = 100


# ------------------------------------------------------------------ helpers

def _open(args, lock_held: bool = False):
    try:
        return session.open_session(getattr(args, "device", None),
                                    lock_held=lock_held)
    except (session.ScannerBusy, session.ScannerUnavailable) as exc:
        raise SystemExit(str(exc))


def _meter_area(args):
    """The `meter_area` rectangle for nkscan (top, left, bottom, right in
    fractions of the frame), from --meter-crop: the fraction cut off the width
    and height of the native metered area, centred. 0 (default) = None, the
    native area, which is Nikon Scan's for adapter/film/format."""
    crop = float(getattr(args, "meter_crop", 0.0) or 0.0)
    if crop <= 0.0:
        return None
    crop = min(crop, 0.98)
    h = crop / 2.0
    return (h, h, 1.0 - h, 1.0 - h)


def _focus_arg(args):
    """--focus as nkscan takes it: 'auto', 'hold' or an integer lens position."""
    f = getattr(args, "focus", None)
    if f in (None, "", "auto"):
        return None
    if f == "hold":
        return "hold"
    try:
        return int(f)
    except ValueError:
        raise SystemExit(f"--focus must be auto, hold or a lens position (got {f!r})")


def _close(s):
    try:
        s.close()
    except Exception:  # noqa: BLE001
        pass


# The writer's post-processing steps in order, and where each one leaves the
# save bar.  The steps report no percentages of their own, so the bar is a
# step-weighted estimate: ice to 22 %, gem to 70 %, roc to 76 %, the JXL
# encode to 91 %, the margin measure to 96 %, the sha256 to 100 % - roughly the
# wall-clock shares of a 4000 dpi frame.
WRITER_STEP_END = {
    "ice": 22, "gem": 70, "roc": 76, "encode": 91, "measure": 96, "hash": 100,
}


def _writer_step(step, idx, total):
    """Say what the writer thread is doing, for the GUI's save bar."""
    progress.write_writer(step=step, frame=idx, frames_total=total,
                          percent=WRITER_STEP_END.get(step, 0))


def _writer_job(fn, *a, **kw):
    """One writer job; the save bar is cleared whatever the job did."""
    try:
        return fn(*a, **kw)
    finally:
        progress.write_writer()


def _progress_cb(op, frame, total, done_frames=0):
    """nkscan progress callback -> perf4000.progress (bytes/total ~10 times a second).

    percent is OVERALL across the operation: whole frames already finished plus
    the fraction of this frame's bytes, so it never goes backwards.
    """
    def cb(phase, pass_no, done, total_bytes):
        frac = (done / total_bytes) if total_bytes else 0.0
        if total:
            pc = progress.percent(done_frames + frac, total)
        else:
            # discovery (preview / measure without a plan): there is no frame
            # count, so the byte fraction of this pass IS the overall figure
            pc = progress.percent(done, total_bytes)
        progress.write(op=op, frame=frame, frames_total=total, phase=str(phase),
                       done_bytes=done, total_bytes=total_bytes,
                       frames_done=done_frames, percent=pc,
                       frame_percent=progress.percent(done, total_bytes))
        # Stop now: returning False is nkscan's designed mid-pass cancel - the
        # pass fails with ScanCancelled and the unread remainder is drained by
        # the driver.  Stop after frame is a different flag and stays True here.
        return not safety.cancel_requested()
    return cb


def _rect_tuple(r):
    return tuple(int(x) for x in r)


_ALL_WORDS = ("all", "*", "every", "everything")


def _index_ranges(indices):
    """[1, 2, 3, 5] -> "1-3, 5" for a message."""
    nums = sorted(set(indices))
    spans = []
    for n in nums:
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(f"{a}" if a == b else f"{a}-{b}" for a, b in spans)


def parse_frame_selection(text, valid=None, what="--frames"):
    """Parse a frame selection into sorted frame numbers, or None for every frame.

    Accepts "1,3", "1-3, 5", "1 - 3 5", "3,1,2", "03", "1..3" and "all".
    Ranges are inclusive and may be written either way round (3-1 is 1-3);
    separators are commas, semicolons or any run of spaces; duplicate numbers
    collapse.  When `valid` is given (the frame numbers the plan holds) a
    number outside it is an error naming the valid frames.  A token that is
    not a number or a range is an error naming the token.  Raises ValueError
    with the message; callers turn it into a SystemExit (CLI) or a log line
    (window)."""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    low = s.lower()
    if low in _ALL_WORDS:
        return None
    # one spelling of the dash, and no spaces around it so "1 - 3" is a range
    for dash in ("\u2013", "\u2014", "\u2212", ".."):
        s = s.replace(dash, "-")
    s = re.sub(r"\s*-\s*", "-", s)
    out = []
    for part in re.split(r"[,;\s]+", s):
        if not part:
            continue
        if "-" in part:
            bits = part.split("-")
            if len(bits) == 2 and bits[0] == "" and bits[1].isdigit():
                raise ValueError(f"{what}: frame numbers start at 1: {part!r}")
            if len(bits) != 2 or not all(b.isdigit() for b in bits):
                raise ValueError(f"{what}: {part!r} is not a frame number or a range "
                                 f"like 1-3 (try 1, 1,4 or 1-3,5)")
            a, b = int(bits[0]), int(bits[1])
            if a < 1 or b < 1:
                raise ValueError(f"{what}: frame numbers start at 1: {part!r}")
            out.extend(range(min(a, b), max(a, b) + 1))
            continue
        if not part.isdigit():
            raise ValueError(f"{what}: {part!r} is not a frame number or a range "
                             f"like 1-3 (try 1, 1,4 or 1-3,5)")
        n = int(part)
        if n < 1:
            raise ValueError(f"{what}: frame numbers start at 1: {part!r}")
        out.append(n)
    picked = sorted(set(out))
    if valid is not None:
        allowed = sorted(set(int(v) for v in valid))
        missing = [n for n in picked if n not in allowed]
        if missing:
            has = (f"this strip has frames {_index_ranges(allowed)}"
                   if allowed else "this plan has no frames yet")
            raise ValueError(f"{what}: frame {_index_ranges(missing)} is not on "
                             f"this strip ({has})")
    return picked


def _parse_index_list(text, what="--frames", valid=None):
    """CLI form of parse_frame_selection: a bad choice is a clean exit, not a traceback."""
    try:
        return parse_frame_selection(text, valid=valid, what=what)
    except ValueError as exc:
        raise SystemExit(str(exc))


def _parse_offsets(text):
    """"1=0.2,3=-0.5" -> {1: 0.2, 3: -0.5}."""
    out = {}
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise SystemExit(f"--offset: expected FRAME=MM, got {part!r}")
        key, val = part.split("=", 1)
        try:
            out[int(key)] = float(val)
        except ValueError:
            raise SystemExit(f"--offset: bad FRAME=MM pair: {part!r}")
    return out


# ------------------------------------------------------------------ status

def cmd_status(args):
    """One probe of the scanner, holding the lock for the whole body.

    is_busy() alone is not enough: it takes and releases the lock, and a probe
    that slipped into that window opened the unit in the middle of somebody's
    scan pass - the scanner then ended the stream early (28 Dec, a 5959-block
    pass cut at 3960).  With the lock held from here to the last SCSI command
    a probe is either refused as busy or runs alone.
    """
    try:
        with session.hold_lock(wait=0.0):
            return _cmd_status(args)
    except session.ScannerBusy:
        print("busy: another perf4000 process holds the scanner (a scan or preview is running)")
        return 1


def _cmd_status(args):
    try:
        devices = session.list_devices()
    except session.ScannerUnavailable as exc:
        print(exc)
        return 1
    if not devices:
        print("no scanner found")
        return 1
    for d in devices:
        print(f"device  {d.location}  {d.name}")
    try:
        s = _open(args, lock_held=True)
    except SystemExit as exc:
        print(f"cannot open: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        # typically the device is held by a scan already running
        print(f"cannot open: {str(exc) or exc.__class__.__name__}")
        return 1
    try:
        caps = s.capabilities
        for k in ("vendor", "product", "revision", "optical_dpi", "x_dpi_range",
                  "y_dpi_range", "framing", "thumbnail", "max_frames",
                  "max_samples", "film_format", "multi_line"):
            print(f"{k:16s}{getattr(caps, k, '')}")
        try:
            loaded = s.media_loaded()
        except Exception as e:  # noqa: BLE001
            loaded = f"(error: {e})"
        print(f"{'media_loaded':16s}{loaded}")
    finally:
        _close(s)
    return 0


# ------------------------------------------------------------------ preview

def _discover_and_write_plan(s, out_dir, film, fmt, bright=None, blank_std=None,
                             op="preview", live=None):
    """Discover the frames on the loaded strip and write plan.json (+ thumbnail).

    Returns (discovery, plan, plan_path).  Used by preview, and by measure when
    no preview has been done yet: measuring needs the frame rectangles, so it
    does the discovery itself instead of refusing.  `op` is what the progress
    record calls the operation (preview, or measure when measure got here first).
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    progress.write(op=op, phase="discover", percent=0)
    live_kw = {"live": live} if live is not None else {}
    discovery = s.discover_frames(format=fmt, film=film,
                                  progress=_progress_cb(op, None, None), **live_kw)
    frames = discovery.frames
    report = []
    print(f"frames found: {len(frames)}")
    for i, rect in enumerate(frames, 1):
        m = measure.frame_margins(discovery, rect, bright=bright,
                                  blank_std=blank_std)
        blank = bool(m and m.get("blank"))
        # offset_source: None until the offset is set - by a drag on the strip
        # ("drag") or by the measuring pass ("measure").  The GUI shows no
        # offset for a frame whose source is None.
        entry = {"index": i, "rect": list(rect), "margins": m, "blank": blank,
                 "offset_mm": 0.0, "offset_source": None}
        bounds = measure.slice_bounds(discovery, rect)
        if bounds:
            entry["thumb_cols"] = [bounds[0], bounds[1]]
            entry["thumb_rows"] = [bounds[2], bounds[3]]
        if m and not blank and m.get("measured"):
            entry["suggest_mm"] = measure.suggest_offset(m["lead_mm"], m["trail_mm"])
        else:
            # a blank frame is uniform clear film, and a frame whose trailing
            # band was not found has a margin we did not measure: neither is a
            # basis for guessing an offset, so leave it null
            entry["suggest_mm"] = None
        report.append(entry)
        if m is None:
            print(f"  frame {i}  rect {tuple(rect)}  (no thumbnail margins available)")
        else:
            print(f"  frame {i}  rect {tuple(rect)}  lead {m['lead_mm']:.2f} mm  "
                  f"trail {m['trail_mm']:.2f} mm  std {m['std']:.1f}"
                  + ("  BLANK" if blank else "")
                  + (f"  {m['note']}" if m["note"] else ""))

    if discovery.thumbnail:
        panels = discovery.thumbnail
        if "green" in panels and len(panels) >= 3:
            arr = np.stack([panels[k] for k in ("red", "green", "blue")], axis=-1)
        else:
            arr = np.stack([panels[k] for k in list(panels)], axis=-1)
        outputs.save_tiff16(out_dir / "preview_thumbnail.tif", arr)

    fp = _strip_fingerprint(discovery)
    # a strip that is still the one the old plan describes keeps the offsets
    # and per-frame exposures the user set there: a fresh discovery (preview,
    # or the preview step of full auto) must not wipe them
    plan_path = out_dir / "plan.json"
    if plan_path.exists():
        try:
            old_plan = json.loads(plan_path.read_text())
        except (OSError, ValueError):
            old_plan = None
        if old_plan and old_plan.get("fingerprint") == fp:
            old_by_idx = {int(e.get("index", 0)): e
                          for e in old_plan.get("frames") or []}
            kept = 0
            for e in report:
                old_e = old_by_idx.get(int(e["index"]))
                if not old_e:
                    continue
                if old_e.get("offset_source") in ("drag", "manual", "measure"):
                    e["offset_mm"] = old_e.get("offset_mm", 0.0)
                    e["offset_source"] = old_e.get("offset_source")
                    kept += 1
                if old_e.get("exposure_override") is not None:
                    e["exposure_override"] = old_e["exposure_override"]
            if kept:
                print(f"kept {kept} frame offset(s) from the previous plan "
                      f"for this strip")
    plan = {
        "film": film,
        "format": fmt,
        "scanner": {"vendor": s.capabilities.vendor,
                    "product": s.capabilities.product},
        "frames": report,
        "fingerprint": fp,
        "cache": base64.b64encode(discovery.cache).decode(),
    }
    if discovery.column_addresses:
        plan["thumb_size"] = [len(discovery.column_addresses),
                               len(discovery.row_addresses or [])]
        plan["strip"] = [int(discovery.column_addresses[0]),
                         int(discovery.column_addresses[-1])]
    plan_path.write_text(json.dumps(plan, indent=2))
    print(f"plan   {plan_path}")
    return discovery, plan, plan_path


def _check_args(args, caps=None):
    """Refuse nonsensical numeric options before anything touches the scanner.

    Returns an error sentence, or None.  `caps`, when given, adds the scanner's
    own dpi range and sample limit (the same checks the unit would fail with
    later, moved to the front so the transport never moves).
    """
    bad = []
    dpi = getattr(args, "dpi", None)
    if dpi is not None:
        if dpi < 1:
            bad.append(f"--dpi {dpi} refused: the resolution must be positive")
        elif caps is not None:
            try:
                lo, hi = caps.x_dpi_range
                if not (lo <= dpi <= hi):
                    bad.append(f"--dpi {dpi} refused: this scanner scans {lo} to {hi} dpi")
            except Exception:  # noqa: BLE001
                pass
    samples = getattr(args, "samples", None)
    if samples is not None:
        if samples < 1:
            bad.append(f"--samples {samples} refused: at least 1 sample a line")
        elif caps is not None:
            try:
                mx = int(caps.max_samples)
                if mx and samples > mx:
                    bad.append(f"the scanner takes at most {mx} samples per line "
                               f"(--samples {samples} refused)")
            except Exception:  # noqa: BLE001
                pass
    passes = getattr(args, "passes", None)
    if passes is not None and passes < 1:
        bad.append(f"--passes {passes} refused: at least 1 pass")
    exp = getattr(args, "exposure", None)
    if exp is not None and not (exp > 0):
        bad.append(f"--exposure {exp} refused: it is a multiplier and must be above 0")
    hdr = getattr(args, "hdr", None)
    if hdr is not None and hdr < 0:
        bad.append(f"--hdr {hdr} refused: the bracket is in stops and cannot be negative")
    gem = getattr(args, "gem", None)
    if gem is not None and not (0 <= gem <= 4):
        bad.append(f"--gem {gem:g} refused: the GEM slider is 0 to 4")
    roc = getattr(args, "roc", None)
    if roc is not None and not (0 <= roc <= 10):
        bad.append(f"--roc {roc} refused: the ROC slider is 0 to 10")
    out_dpi = getattr(args, "out_dpi", None)
    if out_dpi is not None and out_dpi < 1:
        bad.append(f"--out-dpi {out_dpi} refused: the output resolution must be positive")
    strip = getattr(args, "strip", None)
    if strip is not None and strip < 0:
        bad.append(f"--strip {strip} refused: strip numbers start at 0 (0 = the next strip)")
    ice = getattr(args, "ice_frac", None)
    if ice is not None and not (0 < ice <= 1):
        bad.append(f"--ice-frac {ice} refused: a fraction of the clear-film IR level (0 to 1)")
    roll = getattr(args, "roll", None)
    if roll:
        from . import rolls as _rolls
        why = _rolls.name_error(roll)
        if why:
            bad.append(why)
    return "; ".join(bad) if bad else None


def cmd_preview(args):
    # a new command: the landed-frame record of any earlier scan is stale
    progress.write_last()
    s = _open(args)
    try:
        err = _check_args(args, s.capabilities)
        if err:
            print(err, file=sys.stderr)
            return 2
        if not s.media_loaded():
            print("no holder loaded - insert a strip and retry", file=sys.stderr)
            return 2
        s.stage()
        live_cb = liveframe.callback(args)
        discovery, plan, plan_path = _discover_and_write_plan(
            s, args.out, args.film, args.format,
            bright=args.bright, blank_std=args.blank_std, live=live_cb)
        if args.thumbnail and discovery.thumbnail:
            print(f"thumbnail saved to {Path(args.out) / 'preview_thumbnail.tif'}")
        if getattr(args, "measure", False) and plan["frames"]:
            dpi = int(getattr(args, "measure_dpi", None) or MEASURE_DPI)
            print(f"measuring margins at {dpi} dpi (samples 1, no IR)")
            _measure_frames(s, discovery, plan, plan_path, dpi,
                            args.film, args.format,
                            bright=args.bright, blank_std=args.blank_std,
                            live=live_cb)
        progress.write(op="preview", phase="done", percent=100)
        return 0
    finally:
        _close(s)


# ------------------------------------------------------------------ align

def cmd_align(args):
    plan_path = Path(args.plan)
    plan = json.loads(plan_path.read_text())
    frames = plan["frames"]
    shown = 0
    for entry in frames:
        m = entry.get("margins") or {}
        if not m:
            continue
        lead, trail = float(m.get("lead_mm", 0.0)), float(m.get("trail_mm", 0.0))
        if not m.get("measured", True) or entry.get("blank"):
            entry["suggest_mm"] = None
            print(f"  frame {entry['index']}: margin not measured"
                  + (" (blank frame)" if entry.get("blank") else "") + " - no suggestion")
            continue
        d = measure.suggest_offset(lead, trail)
        if args.max_shift is not None:
            d = max(-args.max_shift, min(args.max_shift, d))
        entry["suggest_mm"] = d
        if args.apply:
            entry["offset_mm"] = d
        shown += 1
        print(f"  frame {entry['index']}: lead {lead:.2f}  trail {trail:.2f} "
              f"-> offset {d:+.2f} mm" + ("  (applied)" if args.apply else ""))
    if args.apply:
        plan_path.write_text(json.dumps(plan, indent=2))
        print(f"plan   {plan_path}  updated")
    elif not shown:
        print("no margins in the plan; run preview first")
        return 1
    return 0


# ------------------------------------------------------------------ measure

def _measure_frames(s, discovery, plan, plan_path, dpi, film, fmt,
                    wanted=None, bright=None, blank_std=None, max_shift=None,
                    live=None):
    """Scan each frame at a low dpi and write real margins into the plan.

    A thumbnail is too coarse to find the inter-frame band (about 0.26 mm per
    column at 579 wide), so suggest_mm from a preview is usually null.  This
    scans each frame at a low dpi, measures the margins on the real pixels and
    writes suggest_mm into the plan.  Exposures are locked after frame 1 and
    focus is held, so each further frame costs a low-dpi pass only.
    """
    frames = plan["frames"]
    strip = plan.get("strip")
    if wanted:
        wanted = _parse_index_list(wanted, valid=[e["index"] for e in frames])
    print(f"measuring at {dpi} dpi, samples 1, no IR")
    exposures = None
    focus = "auto"
    todo = [e for e in frames if not wanted or e["index"] in wanted]
    done_n = 0
    kept = []
    for entry in frames:
        if safety.stop_requested():
            print("stopped on request; no further frames touched", file=sys.stderr)
            break
        idx = entry["index"]
        if wanted and idx not in wanted:
            continue
        off = float(entry.get("offset_mm", 0.0))
        rect = tuple(measure.shifted(entry["rect"], off)) if off else _rect_tuple(entry["rect"])
        rect = safety.clamp_rect(rect, strip, label=f"{idx}")
        print(f"measuring frame {idx}  rect {rect}  offset {off:+.2f} mm ...", flush=True)
        progress.write(op="measure", frame=idx, frames_total=len(todo),
                       phase="scanning", frames_done=done_n,
                       percent=progress.percent(done_n, len(todo)))
        live_kw = {"live": live} if live is not None else {}
        with safety.in_flight():
            result = session.call_with_recovery(
                s.scan_frame, rect, dpi=dpi, samples=1,
                infrared=False, clean=False, film=film, format=fmt,
                base_density=discovery.base_density, exposures=exposures,
                focus=focus, progress=_progress_cb("measure", idx, len(todo), done_n),
                **live_kw,
            )
        if exposures is None:
            exposures = result.exposures
            focus = "hold"
        cols = result.colors
        planes = [cols[k] for k in ("red", "green", "blue") if k in cols]
        arr = np.stack(planes, axis=-1) if planes else np.stack(list(cols.values()), axis=-1)
        m = measure.measure_array(arr, bright=bright, blank_std=blank_std)
        blank = bool(m["blank"])
        entry["margins"] = {
            "lead_mm": m["lead_mm"], "trail_mm": m["trail_mm"],
            "note": m["note"], "std": m["std"], "blank": blank,
            "measured": bool(m["measured"]), "at_dpi": result.dpi,
            "margin_reason": m.get("margin_reason"),
        }
        entry["blank"] = blank
        from . import exposure as exposure_mod
        entry["clip_fraction"] = exposure_mod.clip_fraction(arr)
        if m["measured"] and not blank:
            d = measure.suggest_offset(m["lead_mm"], m["trail_mm"])
            if max_shift is not None:
                d = max(-max_shift, min(max_shift, d))
            entry["suggest_mm"] = d
            src = entry.get("offset_source")
            if src in ("drag", "manual"):
                # a re-measure never moves a box the user placed by hand: the
                # reading goes into suggest_mm only, and the revert button can
                # still put it into offset_mm if that is what is wanted
                kept.append(idx)
                tail = (f"suggest {d:+.2f} mm  (kept your {src} offset "
                        f"{off:+.2f} mm)")
            else:
                # the measured offset IS the frame's offset from here on: what
                # the panel shows is what a scan uses, no separate apply step
                entry["offset_mm"] = d
                entry["offset_source"] = "measure"
                tail = f"suggest {d:+.2f} mm"
        else:
            entry["suggest_mm"] = None
            tail = "no suggestion" + (" (blank)" if blank else "")
        clip_now = entry["clip_fraction"]
        clip_txt = (f"  clip {clip_now['max'] * 100:.1f}%"
                    if clip_now["max"] > 0.005 else "")
        print(f"  -> {result.rows}x{result.cols} @ {result.dpi} dpi  "
              f"lead {m['lead_mm']:.2f}  trail {m['trail_mm']:.2f} mm  {tail}{clip_txt}")
        done_n += 1
        progress.write(op="measure", frame=idx, frames_total=len(todo),
                       phase="frame_done", frames_done=done_n,
                       percent=progress.percent(done_n, len(todo)))

    if kept:
        print(f"kept {len(kept)} offset(s) you set yourself "
              f"(frame{'s' if len(kept) != 1 else ''} "
              f"{', '.join(str(i) for i in kept)}): Measure left them where "
              f"they were; the measured value is the new suggestion "
              f"(the revert button accepts it)")

    progress.write(op="measure", phase="done", frames_total=len(todo),
                   frames_done=done_n, percent=100)

    plan["fingerprint"] = _strip_fingerprint(discovery)
    plan["measured_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    plan["measured_dpi"] = dpi
    plan_path.write_text(json.dumps(plan, indent=2))
    print(f"plan   {plan_path}  updated")
    return 0


def cmd_measure(args):
    """Low-dpi pass over the strip to measure real per-frame margins.

    If no plan exists yet (preview not run) the discovery is done here first,
    and the plan and thumbnail are written beside the plan path: measuring
    needs the frame rectangles, so measure prepares them rather than failing.
    """
    plan_path = Path(args.plan)
    progress.write_last()
    s = _open(args)
    try:
        err = _check_args(args, s.capabilities)
        if err:
            print(err, file=sys.stderr)
            return 2
        if not s.media_loaded():
            print("no holder loaded", file=sys.stderr)
            return 2
        s.stage()
        live_cb = liveframe.callback(args)
        plan = None
        discovery = None
        if plan_path.exists():
            plan = json.loads(plan_path.read_text())
            film = args.film or plan.get("film") or "negative"
            fmt = args.format or plan.get("format") or "135"
            cache = base64.b64decode(plan["cache"]) if plan.get("cache") else None
            if cache:
                discovery = s.resume_frames(cache, format=fmt, film=film)
                if discovery is None:
                    # the plan belongs to a strip that is no longer loaded:
                    # measure is asked to work from whatever is in the holder,
                    # so the strip is discovered again and the plan rewritten
                    print("plan cache is stale (film or holder changed): "
                          "rediscovering the strip", file=sys.stderr)
                    plan = None
            if plan is not None and discovery is None:
                discovery = s.discover_frames(format=fmt, film=film)
                print(f"rediscovered {len(discovery.frames)} frames", file=sys.stderr)
        if plan is None:
            film = args.film or "negative"
            fmt = args.format or "135"
            print("discovering the strip first (preview)")
            discovery, plan, plan_path = _discover_and_write_plan(
                s, plan_path.parent, film, fmt,
                bright=args.bright, blank_std=args.blank_std,
                op="measure", live=live_cb)
            print("plan written; measuring")

        dpi = MEASURE_FAST_DPI if args.fast else args.dpi
        return _measure_frames(s, discovery, plan, plan_path, dpi, film, fmt,
                               wanted=args.frames, bright=args.bright,
                               blank_std=args.blank_std, max_shift=args.max_shift,
                               live=live_cb)
    finally:
        _close(s)


# ------------------------------------------------------------------ scan

def _resolve_naming(args, plan_frames):
    """Work out output directory, stems and the roll manifest (or None)."""
    if not args.roll:
        out_dir = Path(args.out)
        stems = [f"{args.basename}_{e['index']}" for e in plan_frames]
        return out_dir, stems, None, None, None

    root = Path(args.root)
    roll = args.roll
    mpath = rolls.manifest_path(root, roll)
    if mpath.exists():
        manifest = rolls.load_manifest(root, roll)
    else:
        manifest = rolls.new_manifest(roll, film=args.film or "negative",
                                      fmt=args.format or "135")
    strip = args.strip
    if strip is None or int(strip) <= 0:
        strip = int(manifest.get("next_strip", 1))
    strip = int(strip)
    rdir = rolls.roll_dir(root, roll)
    known = manifest["strips"].get(str(strip))
    overwrite = bool(getattr(args, "overwrite", False))
    if known:
        first = int(known["first_frame"])
        stems = [rolls.frame_stem(roll, strip, first + i) for i in range(len(plan_frames))]
        # the strip is already on disk: append after it as a new strip instead
        # of refusing with the overwrite error (--overwrite replaces it)
        done = rdir.exists() and all(any(rdir.glob(st + "*")) for st in stems)
        if done and not overwrite:
            old_strip = strip
            strip, numbers = rolls.allocate_strip(manifest, len(plan_frames), None)
            first = numbers[0]
            print(f"strip {old_strip} is already on disk; appending as strip {strip} "
                  f"(frames {numbers[0]}-{numbers[-1]})", file=sys.stderr)
    else:
        strip, numbers = rolls.allocate_strip(manifest, len(plan_frames), strip)
        first = numbers[0]
    stems = [rolls.frame_stem(roll, strip, first + i) for i in range(len(plan_frames))]
    return rdir, stems, manifest, root, strip


def _strip_fingerprint(discovery):
    """A short fingerprint of the strip as discovery saw it (frames + span).

    The plan carries it, so a scan can tell that the film was moved or a
    different strip was loaded after the preview: the frame rectangles would
    no longer describe what is in the scanner.
    """
    import hashlib
    frames = [list(tuple(int(v) for v in r)) for r in discovery.frames]
    cols = list(discovery.column_addresses or [])
    span = [cols[0], cols[-1]] if cols else None
    blob = json.dumps({"frames": frames, "span": span}, sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def _capture(s, rect, args, base, film, fmt, infrared, clean, base_density,
             progress_cb=None):
    """One frame at the chosen exposure, passes and HDR bracket.

    Returns (colors dict, ir array or None, first ScanResult, exposures used).
    `base` is the metered exposure dict (or None to let the unit meter).
    """
    from . import exposure as exposure_mod, hdr as hdr_mod

    focus = _focus_arg(args)
    meter_area = _meter_area(args)
    # the picture the window fills in while this frame is scanned: None
    # unless --live was given, so a terminal scan pays nothing for it
    live_cb = liveframe.callback(args)

    def one(exposures, progress_cb, superfine):
        live = {"live": live_cb} if live_cb is not None else {}
        return session.call_with_recovery(
            s.scan_frame, rect, dpi=args.dpi, samples=args.samples,
            superfine=superfine, infrared=infrared, clean=clean,
            deband=getattr(args, "deband", True),
            film=film, format=fmt, base_density=base_density,
            lock_white_balance=getattr(args, "wb_lock", None),
            focus=focus, meter_area=meter_area,
            exposures=exposures, progress=progress_cb, **live)

    def planes_of(result):
        cols = result.colors
        out = {}
        for k in ("red", "green", "blue"):
            if k in cols:
                out[k] = cols[k].astype(np.float32)
        for k, v in cols.items():
            out.setdefault(k, v.astype(np.float32))
        return out

    def average(passes, exposures, progress_cb, superfine):
        acc = None
        irs = []
        first = None
        for pi in range(max(1, passes)):
            r = one(exposures, progress_cb, superfine)
            if first is None:
                first = r
            p = planes_of(r)
            acc = p if acc is None else {k: acc[k] + p[k] for k in acc}
            if r.ir is not None:
                irs.append(r.ir.astype(np.float32))
        n = float(max(1, passes))
        colors = {k: np.clip(np.rint(v / n), 0, 65535).astype(np.uint16) for k, v in acc.items()}
        ir = np.clip(np.rint(sum(irs) / len(irs)), 0, 65535).astype(np.uint16) if irs else None
        return colors, ir, first

    stops = float(getattr(args, "hdr", 0.0) or 0.0)
    passes = int(getattr(args, "passes", 1) or 1)
    superfine = bool(getattr(args, "superfine", False))

    if stops > 0.0 and base is not None:
        sets = hdr_mod.bracket(base, stops)
        imgs = []
        factors = []
        ir = None
        first = None
        for i, (f, ex) in enumerate(sets):
            colors, ir_i, r_i = average(passes, ex, progress_cb, superfine)
            arr = np.stack([colors[k] for k in ("red", "green", "blue")], axis=-1)
            imgs.append(arr)
            factors.append(f)
            if i == 1:
                first = r_i
                ir = ir_i
        fused = hdr_mod.fuse(imgs, factors, ref_index=1)
        colors = {k: fused[..., i] for i, k in enumerate(("red", "green", "blue"))}
        return colors, ir, first, sets[1][1]

    colors, ir, first = average(passes, base, progress_cb, superfine)
    return colors, ir, first, base


def _process_and_finish(args, out_dir, stem, idx, arr, ir_arr, result, icc, target, film,
                        fmt, strip, off, rect, eff, used_exposures, clip, results, manifest,
                        root, todo_n, smear, focus, dust, exposure_source="global"):
    """Dust removal, GEM and ROC, then _finish_frame - all on the writer thread.

    None of these steps touch the scanner, so the capture loop hands the raw
    frame over and starts the next scan at once: the post-processing runs
    while the scanner is already capturing the next frame, instead of the
    scanner sitting idle between frames.
    """
    ice_info = None
    _writer_step("ice", idx, todo_n)
    if dust:
        # our own dust removal, from the IR plane, on the way to the RGB
        if ir_arr is None:
            print(f"frame {idx}: no IR plane returned; dust removal skipped", file=sys.stderr)
        else:
            cleaned, _mask, ice_info = ice.clean(
                arr, ir_arr, leakage=getattr(args, "ice_leakage", None),
                frac=(getattr(args, "ice_frac", None) or ice.DUST_FRAC))
            arr = cleaned

    gem_info = None
    gem_level = float(getattr(args, "gem", 0.0) or 0.0)
    if gem_level > 0:
        _writer_step("gem", idx, todo_n)
        # our own Digital-GEM grain reduction, on the way to the TIFF
        arr, gem_info = gem.reduce_rgb(arr, gem_level)
        print(f"frame {idx}: GEM {gem_level:.1f} applied "
              f"({gem_info['k']}, mode {gem_info['coherence_mode']})", flush=True)

    roc_info = None
    roc_level = int(getattr(args, "roc", 0) or 0)
    if roc_level > 0:
        _writer_step("roc", idx, todo_n)
        # Digital ROC (perf4000/roc.py): the DRAGNKL1.dll chain ported
        # (records, stat, inlut, crosstalk, opcode-6 thumbnail, unmix,
        # level LUT).  Applied after GEM, Nikon's stage order.
        from . import roc as roc_mod
        arr = roc_mod.apply(arr, roc_level)
        roc_info = {"level": roc_level}
        print(f"frame {idx}: ROC {roc_level} applied", flush=True)

    pre_meta = {
        "stem": stem, "film": film, "format": fmt, "dpi": result.dpi,
        "out_dpi": args.out_dpi or result.dpi, "target": target,
        "samples": args.samples, "exposure_factor": eff,
        "passes": int(getattr(args, "passes", 1) or 1),
        "hdr_stops": float(getattr(args, "hdr", 0.0) or 0.0),
        "offset_mm": off, "written": outputs.now_iso(),
    }
    if getattr(args, "film_stock", None):
        pre_meta["film_stock"] = args.film_stock
    if roc_info:
        pre_meta["roc"] = roc_info
    if args.roll:
        pre_meta["roll"], pre_meta["strip"] = args.roll, strip
        pre_meta["frame"] = int(stem.rsplit("_f", 1)[1])
    _finish_frame(args, out_dir, stem, idx, arr, ir_arr, result, icc, target, film, fmt, strip,
                  off, rect, eff, used_exposures, clip, ice_info, gem_info, pre_meta, results,
                  manifest, root, todo_n, smear, focus, exposure_source)


def _finish_frame(args, out_dir, stem, idx, arr, ir_arr, result, icc, target, film,
                  fmt, strip, off, rect, eff, used_exposures, clip, ice_info, gem_info,
                  pre_meta, results, manifest, root, todo_n, smear=None, focus=None,
                  exposure_source="global"):
    """Write one scanned frame and record it.

    Runs on the writer thread once the capture loop has moved on, so every
    value it needs is passed in rather than read from the loop's variables.
    """
    if smear is None:
        smear = qc.assess_smear(arr, result.dpi)
    if focus is None:
        focus = qc.focus_detail(arr)
    # The embedded metadata (XMP + standard tags) goes into the file as it is
    # written, so everything it carries has to be known before the write; the
    # margins therefore come from the in-memory array, not from the file.
    try:
        embed_margins = measure.measure_like_file(arr, as_dng=(target == "dng"))
    except Exception:  # noqa: BLE001 - metadata must never stop a frame
        embed_margins = {}
    embed_meta = dict(pre_meta)
    embed_meta.update({
        "scanner": getattr(args, "scanner", None),
        "rect": list(rect), "rows": result.rows, "cols": result.cols,
        "clip_guard": bool(getattr(args, "clip_guard", False)),
        "clip_fraction": {"red": clip["red"], "green": clip["green"],
                          "blue": clip["blue"], "level": 0.99},
        "margins": {k: embed_margins.get(k) for k in ("lead_mm", "trail_mm")},
        "ice": ({k: ice_info[k] for k in ("masked_fraction", "clear_level", "frac")}
                if ice_info else None),
        "gem": ({k: gem_info[k] for k in ("level", "k")} if gem_info else None),
        "smear": smear, "focus_detail": focus,
    })
    _writer_step("encode", idx, todo_n)
    saved = outputs.save_outputs(out_dir, stem, arr, ir_arr, result.dpi, icc, target,
                                 out_dpi=args.out_dpi, compress=args.compress,
                                 meta=embed_meta,
                                 allow_overwrite=bool(getattr(args, "overwrite", False)))
    _writer_step("measure", idx, todo_n)
    m = measure.measure_tiff(saved[0])
    _writer_step("hash", idx, todo_n)
    hashes = {Path(f).name: outputs.sha256_file(f) for f in saved}
    files = [outputs.file_record(f) for f in saved]
    if smear["verdict"] == "smear":
        print(f"  transport smear: the last {smear['suffix_rows']} rows from row "
              f"{smear['start_row']} repeat; the bottom of this frame is not an image"
              f" (kept: --allow-smear)", file=sys.stderr)
    meta = {
        "stem": stem, "frame_index_in_strip": idx, "offset_mm": off, "rect": list(rect),
        "dpi": result.dpi, "samples": args.samples, "rows": result.rows, "cols": result.cols,
        "complete": bool(result.complete), "cleaned": result.cleaned, "target": target,
        "film": film, "format": fmt, "ir": bool(ir_arr is not None),
        "ice": ({k: ice_info[k] for k in ("masked_pixels", "masked_fraction", "clear_level",
                                          "leakage", "calibrated", "frac")}
                if ice_info else None),
        "gem": ({k: gem_info[k] for k in ("level", "k", "strength", "coherence_mode",
                                          "floor")}
                if gem_info else None),
        "roc": pre_meta.get("roc"),
        "clip_fraction": {"red": clip["red"], "green": clip["green"],
                          "blue": clip["blue"], "max": clip["max"],
                          "level": 0.99},
        "margins": {k: m[k] for k in ("lead_mm", "trail_mm", "note", "std", "blank")},
        "files": files, "sha256": hashes, "smear": smear, "focus_detail": focus,
        "out_dpi": args.out_dpi or result.dpi, "compress": args.compress,
        "exposure_factor": eff, "exposure_source": exposure_source,
        "exposures": used_exposures,
        "passes": int(getattr(args, "passes", 1) or 1),
        "hdr_stops": float(getattr(args, "hdr", 0.0) or 0.0),
        "superfine": bool(getattr(args, "superfine", False)),
    }
    if getattr(args, "film_stock", None):
        meta["film_stock"] = args.film_stock
    if args.roll:
        meta["roll"], meta["strip"] = args.roll, strip
        meta["frame"] = int(stem.rsplit("_f", 1)[1])
    outputs.write_sidecar(out_dir, stem, meta)

    results.append({"index": idx, **meta, "files": saved})
    if args.roll and manifest is not None:
        rolls.record_frame(manifest, {
            "frame": meta["frame"], "strip": strip, "index_in_strip": idx,
            "file": Path(saved[0]).name,
            "ir_file": (Path(saved[1]).name if len(saved) > 1 else None),
            "sha256": hashes,
            "smear": smear["verdict"],
            "dpi": args.out_dpi or result.dpi, "offset_mm": off,
            "margins": meta["margins"],
        })
        rolls.save_manifest(root, manifest)

    print(f"  -> {result.rows}x{result.cols} @ {result.dpi} dpi  complete={result.complete}  "
          f"cleaned={result.cleaned}  lead {m['lead_mm']:.2f}  trail {m['trail_mm']:.2f} mm",
          flush=True)
    for f in saved:
        print(f"     {f}", flush=True)
    progress.write(op="scan", frame=idx, frames_total=todo_n,
                   phase="frame_done", output=str(saved[0]),
                   frames_done=len(results),
                   percent=progress.percent(len(results), todo_n))
    # ... and the same frame in its own record part, which the capture thread's
    # progress callbacks cannot wipe while the next frame is being scanned
    progress.write_last(output=str(saved[0]), frame=idx, frames_total=todo_n,
                        frames_done=len(results))
    # this job is done: the save bar goes away until the next frame is handed
    # to the writer (write() keeps the writer record, write_writer() keeps the
    # scan record, so the two never erase each other)
    progress.write_writer()


def cmd_scan(args):
    # a new scan run: forget the previous run's landed frame, so the window
    # shows the frame of THIS run even when it lands on the same path
    progress.write_last()
    err = _check_args(args)
    if err:
        print(err, file=sys.stderr)
        return 2
    plan = json.loads(Path(args.plan).read_text())
    film = args.film or plan.get("film") or "negative"
    fmt = args.format or plan.get("format") or "135"
    frames = plan["frames"]

    offsets = {}
    if args.offset:
        offsets = _parse_offsets(args.offset)

    selected = None
    if args.frames:
        selected = _parse_index_list(args.frames,
                                     valid=[e["index"] for e in frames])

    is_mono = film.lower() in ("mono", "monochrome", "mononegative")
    clean = bool(args.clean) and not is_mono
    if args.clean and is_mono:
        print("film is monochrome: nkscan --clean off (silver grain reads as dust)", file=sys.stderr)
    # our own dust removal from the IR plane: on by default, not with hardware
    # ICE (the scanner has already rebuilt the dust) and not on mono film
    dust = bool(getattr(args, "dust", True)) and not clean and not is_mono

    target = args.target
    compress = getattr(args, "compress", None) or outputs.default_compress(target)
    args.compress = compress
    err = outputs.validate_compress(target, compress)
    if err:
        print(err, file=sys.stderr)
        return 2
    if args.ir is None:
        # negpy writes the IR plane as its own file; dng puts it in the file as
        # a 4th plane; dust removal (ours) needs it too
        want_ir = target in ("negpy", "nlp", "dng") or clean or dust
    else:
        want_ir = args.ir
    if target in ("negpy", "dng") and not want_ir:
        print(f"the {target} target needs the IR plane to write its layout "
              f"(--ir, or --target nlp for an RGB-only TIFF)", file=sys.stderr)
        return 2

    out_dir, stems, manifest, root, strip = _resolve_naming(args, frames)
    if manifest is not None and args.roll:
        # the Roll field's history: the name is remembered even when the roll
        # folder is somewhere other than ~/Pictures
        rollhist.record(args.roll)
    if not getattr(args, "overwrite", False):
        # refuse before the scanner moves: a capture is the only copy until the
        # backup, so an existing file is never silently replaced (overwrite)
        clash = []
        for i, entry in enumerate(frames):
            idx = entry["index"]
            if selected is not None and idx not in selected:
                continue
            if entry.get("blank") and not args.scan_blank:
                continue
            if args.roll and manifest is not None and args.resume:
                if rolls.is_done(rolls.find_frame(manifest, int(stems[i].rsplit("_f", 1)[1])),
                                 root, args.roll):
                    continue
            clash += outputs.existing_outputs(out_dir, stems[i], target)
        if clash:
            print(f"{len(clash)} output file(s) already exist, e.g. {clash[0]}: refusing to "
                  f"replace a capture (--overwrite to replace it)", file=sys.stderr)
            return 2
    out_dir.mkdir(parents=True, exist_ok=True)

    s = _open(args)
    writer = None
    try:
        # the scanner's own model name, for TIFF tag 272 and the XMP
        try:
            args.scanner = s.capabilities.product
        except Exception:  # noqa: BLE001
            args.scanner = None
        err = _check_args(args, s.capabilities)
        if err:
            print(err, file=sys.stderr)
            return 2
        if not s.media_loaded():
            print("no holder loaded", file=sys.stderr)
            return 2
        s.stage()
        cache = base64.b64decode(plan["cache"]) if plan.get("cache") else None
        discovery = None
        if cache:
            discovery = s.resume_frames(cache, format=fmt, film=film)
            if discovery is None:
                print("plan cache is stale (film or holder changed); rediscovering", file=sys.stderr)
        if discovery is None:
            discovery = s.discover_frames(format=fmt, film=film)
            print(f"rediscovered {len(discovery.frames)} frames", file=sys.stderr)

        # strip fingerprint: the film must be the one the plan describes
        fp = _strip_fingerprint(discovery)
        want_fp = plan.get("fingerprint")
        if want_fp and fp != want_fp and not getattr(args, "force", False):
            print(f"the strip in the scanner is not the one this plan was made for "
                  f"(plan {want_fp}, now {fp}): the film was moved or changed. "
                  f"Run preview again, or --force to scan at the plan's rectangles anyway",
                  file=sys.stderr)
            return 2

        icc = None
        try:
            icc = s.nikon_profile(film)
        except Exception:  # noqa: BLE001
            icc = None

        from . import exposure as exposure_mod
        locked_base = None      # metered exposures of the first frame metered
        results = []
        strip_range = plan.get("strip")
        todo_n = sum(1 for e in frames
                     if (selected is None or e["index"] in selected)
                     and not (e.get("blank") and not args.scan_blank))
        stopped = False
        cancelled = False
        # one frame encodes while the next is captured; see perf4000.writer
        writer = writer_mod.OutputWriter()
        for i, entry in enumerate(frames):
            if safety.stop_requested():
                stopped = True
                break
            idx = entry["index"]
            if selected is not None and idx not in selected:
                continue
            if entry.get("blank") and not args.scan_blank:
                print(f"frame {idx}: flagged blank, skipped (--scan-blank to force)")
                continue
            stem = stems[i]
            if args.roll and manifest is not None and args.resume:
                if rolls.is_done(rolls.find_frame(manifest, int(stem.rsplit("_f", 1)[1])), root, args.roll):
                    print(f"frame {idx}: {stem} already recorded, skipped (--no-resume to redo)")
                    continue

            off = offsets.get(idx, float(entry.get("offset_mm", 0.0)))
            base_rect = entry["rect"]
            rect = tuple(measure.shifted(base_rect, off)) if off else _rect_tuple(base_rect)
            rect = safety.clamp_rect(rect, strip_range, label=f"{idx}")

            # exposure: a per-frame value set by hand wins; otherwise the
            # global scalar, then the clip guard for this frame
            eff = float(getattr(args, "exposure", 1.0) or 1.0)
            clip_plan = entry.get("clip_fraction")
            guard_note = ""
            exposure_source = "global"
            manual_exp = entry.get("exposure_override")
            if manual_exp is not None:
                eff = float(manual_exp)
                exposure_source = "manual"
                guard_note = f"  set by hand for this frame (x{eff:g})"
            elif getattr(args, "clip_guard", False) and clip_plan is not None:
                g = exposure_mod.factor_for(clip_plan)
                if g < eff:
                    eff = g
                    exposure_source = "clip guard"
                    guard_note = f"  clip guard: x{eff:g} (measured clip {exposure_mod.clip_max(clip_plan) * 100:.1f}%)"

            print(f"scanning frame {idx}  rect {rect}  offset {off:+.2f} mm "
                  f"exposure x{eff:g}" + guard_note + " ...", flush=True)
            progress.write(op="scan", frame=idx, frames_total=todo_n,
                           phase="scanning", frames_done=len(results),
                           percent=progress.percent(len(results), todo_n))

            base = None
            if args.lock_ae and locked_base is not None:
                base = locked_base
            elif eff != 1.0 or args.lock_ae:
                with safety.in_flight():
                    base = session.call_with_recovery(
                        s.meter_frame, rect, infrared=want_ir or clean, film=film,
                        format=fmt, base_density=discovery.base_density,
                        lock_white_balance=getattr(args, "wb_lock", None),
                        meter_area=_meter_area(args))
                if args.lock_ae and locked_base is None:
                    locked_base = base
            exposures = (exposure_mod.scale_exposures(base, eff)
                         if (base is not None and eff != 1.0) else base)

            with safety.in_flight():
                try:
                    colors, ir_arr, result, used_exposures = _capture(
                        s, rect, args, exposures, film, fmt, want_ir or clean, clean,
                        discovery.base_density,
                        progress_cb=_progress_cb("scan", idx, todo_n, len(results)))
                except session.cancelled_exception() as exc:
                    # Stop now: the frame in the scanner is discarded by the
                    # driver's own cancel path.  The writer is NOT touched: the
                    # frames already queued still get cleaned, GEMd, ROCd,
                    # encoded and saved by writer.close() below.
                    print(f"stopped by Stop now - frame {idx} discarded, "
                          f"queue still saving ({exc})", file=sys.stderr, flush=True)
                    cancelled = True
                    break
            arr = np.stack([colors[k] for k in ("red", "green", "blue")], axis=-1)

            # Scan clip: per-channel share of PICTURE pixels at the sensor's
            # ceiling (0.99 linear, the same level negpy warns on). Once
            # clipped there is no density left to recover, so record it at
            # capture time.  The rebate border is dropped first (exposure.
            # clip_fraction), the same crop the measure pass uses.
            clip = exposure_mod.clip_fraction(arr)
            if clip["max"] > 0.01:
                print(f"  scan clip: red {clip.get('red', 0) * 100:.1f}%  "
                      f"green {clip.get('green', 0) * 100:.1f}%  "
                      f"blue {clip.get('blue', 0) * 100:.1f}% of the picture at sensor white",
                      file=sys.stderr)

            # Stopped-transport smear: a stall part way down a frame leaves a
            # run of repeated rows at the tail. Measured on the captured plane,
            # before any cleaning. Only an outright "smear" verdict refuses.
            smear = qc.assess_smear(arr, result.dpi)
            if smear["verdict"] == "smear":
                print(f"frame {idx}: stopped-transport smear - the last {smear['suffix_rows']} "
                      f"rows from row {smear['start_row']} repeat; the transport stalled "
                      f"before the frame finished. Frame not written "
                      f"(--allow-smear to keep it anyway)", file=sys.stderr)
                if not getattr(args, "allow_smear", False):
                    return 2
            focus = qc.focus_detail(arr)

            # Dust removal, GEM and ROC do not touch the scanner: they run on
            # the writer thread, in front of the encode, so the scanner is
            # already on the next frame while this one is being processed and
            # written.  See _process_and_finish.
            writer.submit(functools.partial(
                _writer_job, _process_and_finish, args, out_dir, stem, idx, arr, ir_arr,
                result, icc, target, film, fmt, strip, off, rect, eff, used_exposures,
                clip, results, manifest, root, todo_n, smear, focus, dust, exposure_source))

        # The film is the scanner's business: once the last frame is captured
        # the scanner is done with the strip, so hand it back now - before the
        # writer has finished the frames still in its queue.  An eject does not
        # wait for the queue and the queue does not wait for the scanner.
        if getattr(args, "eject_after", False) and not stopped and not cancelled:
            try:
                ok = bool(s.eject())
                print("ejected" if ok else "eject failed", flush=True)
            except Exception as exc:  # noqa: BLE001 - the write must still drain
                print(f"eject failed: {exc}", file=sys.stderr)
        _close(s)        # scanner released: the window may eject while we still write
        progress.write(op="scan", phase="saving", frames_total=todo_n,
                       frames_done=len(results),
                       percent=progress.percent(len(results), todo_n))
        writer.close()   # flush the last frame; raises an encode failure
        if args.roll and manifest is not None:
            rolls.save_manifest(root, manifest)
            note = rolls.note_service(manifest, len(results))
            if note is not None:
                print(f"service reminder: {note} frames scanned since the last clean - "
                      f"clean the SA-21 slot sensors (isopropanol) and the optics")
        outputs.write_text_atomic(out_dir / "scan_report.json", json.dumps(results, indent=2))
        progress.write(op="scan", phase="done", frames_total=todo_n, percent=100,
                       frames_done=len(results))
        print(f"frames saved: {len(results)}", flush=True)
        if stopped:
            left = todo_n - len(results)
            print(f"stopped after frame {len(results)} of {todo_n}; {left} frame(s) still to scan - "
                  f"run the same command again to resume (frames already recorded are skipped)",
                  file=sys.stderr)
        return 0
    finally:
        if writer is not None:
            # after a failed capture the worker would sit on an empty queue and
            # keep the process alive; abort() is a no-op once close() has run
            writer.abort()
        _close(s)


# ------------------------------------------------------------------ eject

def cmd_eject(args):
    s = _open(args)
    try:
        ok = bool(s.eject())
    finally:
        _close(s)
    print("ejected" if ok else "eject failed")
    return 0 if ok else 1


def cmd_recover(args):
    """Clear a media error (a nonstandard film, a mis-seated strip) without
    restarting anything: hand the film back, take it in again, and stage it.

    The scanner's business only: the writer queue of a finished scan is not
    touched.  Prints media_loaded so a caller can tell whether the unit saw
    the film come back.
    """
    s = _open(args)
    try:
        try:
            ok = bool(s.eject())
        except Exception as exc:  # noqa: BLE001 - an eject that fails is not fatal
            print(f"eject: {exc}", file=sys.stderr)
            ok = False
        print("ejected" if ok else "eject failed")
        try:
            s.load()
            s.stage()
        except session.media_error() as exc:
            print(f"scanner: {exc}", file=sys.stderr)
            print(f"hint: {MEDIA_ERROR_HINT}", file=sys.stderr)
            print("media_loaded False")
            return 2
        loaded = bool(s.media_loaded())
        print(f"media_loaded {loaded}")
        return 0 if loaded else 2
    finally:
        _close(s)


def cmd_calibrate(args):
    """Re-measure the shading correction, as the Nikon Scan Calibrate button does.

    Needs an empty unit (no film, no holder): nkscan raises MediaError if
    something is loaded. Takes up to about two minutes.
    """
    s = _open(args)
    try:
        print("calibrating (up to ~2 min, unit must be empty) ...", flush=True)
        try:
            s.calibrate()
        except session.nkscan.MediaError as exc:
            print(f"calibrate needs an empty unit: {exc}", file=sys.stderr)
            return 2
        print("calibrated")
    finally:
        _close(s)
    return 0


# ------------------------------------------------------------------ auto

def cmd_auto(args):
    """The whole strip in one go, no hand on the controls in between:

        preview  -> discover the frames, write the plan and thumbnail
        measure  -> low-dpi pass, real margins, offsets written to the plan
        scan     -> full scan of the plan with those offsets
        eject    -> hand the strip back

    Each step is the same command the buttons run; if a step fails the run
    stops there and the strip is left where it is (never ejected after a
    failed scan).
    """
    err = _check_args(args)
    if err:
        print(err, file=sys.stderr)
        return 2
    plan_path = Path(args.plan)
    out_dir = plan_path.parent

    print("== preview", flush=True)
    rc = cmd_preview(argparse.Namespace(
        out=str(out_dir), film=args.film, format=args.format,
        bright=None, thumbnail=True, blank_std=8.0,
        measure=False, measure_dpi=None, device=args.device))
    if rc != 0:
        return rc

    print("== measure", flush=True)
    rc = cmd_measure(argparse.Namespace(
        plan=str(plan_path), dpi=args.measure_dpi, fast=False,
        frames=None, film=args.film, format=args.format,
        bright=None, blank_std=8.0, max_shift=args.max_shift,
        device=args.device))
    if rc != 0:
        return rc

    print("== scan", flush=True)
    rc = cmd_scan(argparse.Namespace(
        plan=str(plan_path), out=None, basename="frame", roll=args.roll,
        strip=args.strip, root=args.root, dpi=args.dpi, samples=args.samples,
        out_dpi=args.out_dpi, compress=args.compress,
        frames=getattr(args, "frames", None), offset=None,
        film=args.film, format=args.format, ir=getattr(args, "ir", None),
        clean=getattr(args, "clean", False), dust=getattr(args, "dust", True),
        target=args.target, lock_ae=True, scan_blank=False, resume=True,
        exposure=args.exposure, clip_guard=args.clip_guard, passes=args.passes,
        hdr=args.hdr, superfine=args.superfine, wb_lock=args.wb_lock,
        ice_leakage=args.ice_leakage, ice_frac=getattr(args, "ice_frac", None),
        film_stock=args.film_stock, force=False,
        gem=getattr(args, "gem", 0.0), roc=getattr(args, "roc", 0),
        focus=getattr(args, "focus", "auto"), meter_crop=getattr(args, "meter_crop", 0.0),
        overwrite=getattr(args, "overwrite", False),
        allow_smear=getattr(args, "allow_smear", False),
        live=getattr(args, "live", False), device=args.device))
    if rc != 0:
        return rc
    if args.roll:
        rollhist.record(args.roll)

    if getattr(args, "no_eject", False):
        print("== eject skipped (--no-eject)")
        return 0
    print("== eject", flush=True)
    return cmd_eject(argparse.Namespace(device=args.device))


# ------------------------------------------------------------------ check

def cmd_check(args):
    m = measure.measure_tiff(args.tiff, window_mm=args.window_mm, bright=args.bright)
    print(f"file           {m['file']}  {m['width']}x{m['height']}")
    print(f"lead margin    {m['lead_mm']:.2f} mm")
    print(f"trail margin   {m['trail_mm']:.2f} mm")
    if m.get("measured") and not m["blank"]:
        print(f"suggested off  {measure.suggest_offset(m['lead_mm'], m['trail_mm']):+.2f} mm")
    else:
        print("suggested off  none (margin not measured)")
    if m["blank"]:
        print("blank          yes")
    if m["note"]:
        print(m["note"])
    return 0


# ------------------------------------------------------------------ ice

def cmd_ice(args):
    import tifffile
    from . import ice

    rgb = tifffile.imread(args.rgb)
    ir = tifffile.imread(args.ir)
    if rgb.ndim != 3 or rgb.shape[:2] != ir.shape[:2]:
        print(f"shape mismatch rgb {rgb.shape} ir {ir.shape}", file=sys.stderr)
        return 2
    cleaned, mask, info = ice.clean(rgb, ir, leakage=args.leakage, frac=args.frac,
                                    grow=args.grow)
    out = Path(args.out) if args.out else Path(
        str(args.rgb).rsplit(".", 1)[0] + "_ICE.tif")
    outputs.save_tiff16(out, cleaned, dpi=args.dpi)
    cal = info.get("calibrated") or {}
    print(f"masked {info['masked_pixels']} px ({info['masked_fraction'] * 100:.3f}%), "
          f"clear level {info['clear_level']}, unfilled {info.get('unfilled_pixels', 0)}, "
          f"crosstalk {info['leakage']}"
          + (f" (calibrated: Rref {cal.get('rref')}, irRefRaw {cal.get('irref')})" if cal else ""))
    print(f"wrote {out}")
    return 0


# ------------------------------------------------------------------ gem

def cmd_gem(args):
    import tifffile
    from . import gem

    rgb = tifffile.imread(args.rgb)
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        print(f"expected an RGB TIFF, got {rgb.shape}", file=sys.stderr)
        return 2
    out_arr, info = gem.reduce_rgb(rgb[:, :, :3], args.level,
                                  domain=args.domain)
    out = Path(args.out) if args.out else Path(
        str(args.rgb).rsplit(".", 1)[0] + "_GEM.tif")
    if out_arr.dtype == np.uint8:
        out_arr = out_arr.astype(np.uint16) * 257      # same white point, 16-bit
    outputs.save_tiff16(out, out_arr.astype(np.uint16), dpi=args.dpi)
    ch = info["channels"]
    print(f"GEM {info['level']:.1f}: k {info['k']}, floor {info['floor']:.2f}, "
          f"{info['tile']}x{info['tile']} blocks hop {info['hop']}")
    for name in ("R", "G", "B"):
        if name in ch:
            c = ch[name]
            print(f"  {name}: grain sigma {c['sigma_density']:.4f} density "
                  f"({c['sigma_min']:.4f}..{c['sigma_max']:.4f})")
    print(f"wrote {out}")
    return 0


# ------------------------------------------------------------------ roc

def cmd_roc(args):
    import tifffile
    from . import roc

    rgb = tifffile.imread(args.rgb)
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        print(f"expected an RGB TIFF, got {rgb.shape}", file=sys.stderr)
        return 2
    level = roc.validate(args.level)
    if level == 0:
        print("ROC 0: no change")
        return 0
    out_arr = roc.apply(rgb[:, :, :3], level, negative=not args.positive)
    out = Path(args.out) if args.out else Path(
        str(args.rgb).rsplit(".", 1)[0] + "_ROC.tif")
    if out_arr.dtype == np.uint8:
        out_arr = out_arr.astype(np.uint16) * 257      # same white point, 16-bit
    outputs.save_tiff16(out, out_arr.astype(np.uint16), dpi=args.dpi)
    print(f"ROC {level} applied (DRAGNKL1.dll chain port)")
    print(f"wrote {out}")
    return 0


# ------------------------------------------------------------------ process

def cmd_process(args):
    """Apply dust / GEM / ROC to saved TIFFs, no scanner involved."""
    from . import offline

    if not args.gem and not args.roc and not args.dust:
        print("nothing to do: pass --dust, --gem LEVEL and/or --roc LEVEL",
              file=sys.stderr)
        return 2
    rc = 0
    for name in args.tiffs:
        path = Path(name)
        try:
            info = offline.process_file(
                path, out=(Path(args.out) if args.out and len(args.tiffs) == 1 else None),
                out_dir=(Path(args.out_dir) if args.out_dir else None),
                ir=(Path(args.ir) if args.ir else None),
                dust=args.dust, ice_frac=args.ice_frac, leakage=args.leakage,
                gem_level=args.gem, roc_level=args.roc,
                negative=(False if args.positive else None),
                overwrite=args.overwrite, log=print)
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the rest
            print(f"{path.name}: {exc}", file=sys.stderr)
            rc = 2
            continue
        done = []
        if info["dust"]:
            d = info["dust"]
            done.append(f"dust {d['masked_fraction'] * 100:.3f}%")
        if info["gem"]:
            done.append(f"GEM {info['gem']['level']:g}")
        if info["roc"]:
            done.append(f"ROC {info['roc']['level']}")
        print(f"{path.name}: " + (", ".join(done) if done else "no change")
              + f"  ({'negative' if info['negative'] else 'positive'}, "
              f"{info['dpi']:g} dpi)")
        print(f"wrote {info['out']}")
    return rc


# ------------------------------------------------------------------ roll

def cmd_roll(args):
    root = Path(args.root)
    if args.whichto == "list":
        for d in sorted(root.glob("*/")):
            f = d / f"{d.name}.json"
            if f.exists():
                m = json.loads(f.read_text())
                print(f"{m['roll']}  frames {m['last_frame']}  strips {len(m['strips'])}  "
                      f"film {m['film']}  updated {m['updated']}")
        return 0

    if args.whichto == "adopt":
        if not (args.roll and args.strip and args.basename and args.count):
            print("adopt needs --roll, --strip, --basename and --count", file=sys.stderr)
            return 2
        try:
            manifest = rolls.load_manifest(root, args.roll)
        except FileNotFoundError:
            manifest = rolls.new_manifest(args.roll)
        renames = rolls.adopt_strip(manifest, root, args.basename, args.strip, args.count)
        for old, new in renames:
            print(f"  {old} -> {new}")
        for e in manifest["frames"]:
            p = rolls.roll_dir(root, args.roll) / e["file"]
            if p.exists():
                m = measure.measure_tiff(p)
                e["margins"] = {k: m[k] for k in ("lead_mm", "trail_mm", "note", "std", "blank")}
                e["blank"] = m["blank"]
        rolls.save_manifest(root, manifest)
        print(f"adopted {len(renames)} files into {rolls.roll_dir(root, args.roll)}")
        return 0

    manifest = rolls.load_manifest(root, args.roll)
    if args.whichto == "show":
        print(json.dumps(manifest, indent=2))
        return 0
    if args.whichto == "remeasure":
        for e in manifest["frames"]:
            p = rolls.roll_dir(root, args.roll) / e["file"]
            if not p.exists():
                continue
            m = measure.measure_tiff(p)
            e["margins"] = {k: m[k] for k in ("lead_mm", "trail_mm", "note", "std", "blank")}
            e["blank"] = m["blank"]
        rolls.save_manifest(root, manifest)
        print(f"remeasured {len(manifest['frames'])} frames")
        return 0
    return 1


def cmd_progress(args):
    """What a running preview / measure / scan is doing, read from the file the CLI writes."""
    p = progress.read()
    if getattr(args, "json", False):
        print(json.dumps(p) if p else "null")
        return 0
    print(progress.describe(p))
    if p:
        age = time.time() - float(p.get("t", 0))
        if age > 120 and p.get("phase") not in ("done", "error"):
            print(f"(no update for {int(age)} s - the run may have ended abruptly)")
    return 0


def cmd_gui(args):
    from . import gui
    return gui.main(["perf4000-gui"] + ([args.plan] if getattr(args, "plan", None) else []))


def cmd_debug(args):
    """Read the GUI's debug trace, or send the running window a command."""
    from . import debuglog
    what = args.what
    if what == "path":
        print(debuglog.log_path())
        print(debuglog.cmd_dir())
        return 0
    if what == "clear":
        p = debuglog.log_path()
        try:
            p.unlink()
        except OSError:
            pass
        print(f"cleared {p}")
        return 0
    if what == "tail":
        since = time.time() - args.hours * 3600 if args.hours else None
        recs = debuglog.tail(args.lines, since=since)
        for r in recs:
            print(json.dumps(r, ensure_ascii=False))
        return 0
    if what == "send":
        try:
            cmd = json.loads(args.command)
        except ValueError as exc:
            print(f"debug send: the command is not JSON: {exc}", file=sys.stderr)
            return 2
        if not isinstance(cmd, dict):
            print("debug send: the command must be a JSON object", file=sys.stderr)
            return 2
        path = debuglog.send(cmd)
        print(f"queued {path.name}: {json.dumps(cmd)}")
        return 0
    return 2


# ------------------------------------------------------------------ parser

def build_parser():
    ap = argparse.ArgumentParser(prog="perf4000", description=__doc__.split("\n")[0])
    ap.add_argument("--device", default=None, help="scanner location, default first found")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="list scanner and capabilities")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("progress", help="what a running preview / measure / scan is doing")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_progress)

    p = sub.add_parser("preview", help="discover frames, save thumbnail and plan")
    p.add_argument("--out", default="preview")
    p.add_argument("--film", default="negative")
    p.add_argument("--format", default="135")
    p.add_argument("--bright", type=float, default=None)
    p.add_argument("--thumbnail", action="store_true")
    p.add_argument("--blank-std", type=float, default=8.0)
    p.add_argument("--measure", action=argparse.BooleanOptionalAction, default=False,
                   help="also measure real margins with a low-dpi pass (default off: "
                        "preview and measure are separate steps; use perf4000 measure, "
                        "or --measure for the one-shot preview+measure)")
    p.add_argument("--measure-dpi", type=int, default=MEASURE_DPI,
                   help=f"resolution of the measuring pass (default {MEASURE_DPI})")
    p.add_argument("--live", action="store_true", default=False,
                   help="write the strip being previewed to the live canvas as it fills "
                        "(the window shows it in the strip pane)")
    p.set_defaults(func=cmd_preview)

    p = sub.add_parser("align", help="compute per-frame offsets from the plan margins")
    p.add_argument("--plan", required=True)
    p.add_argument("--apply", action="store_true", help="write offsets into the plan")
    p.add_argument("--max-shift", type=float, default=None, help="clamp offset magnitude (mm)")
    p.set_defaults(func=cmd_align)

    p = sub.add_parser("measure", help="low-dpi pass: real margins and suggest_mm into the plan")
    p.add_argument("--plan", required=True,
                   help="plan.json to measure into; if it does not exist the "
                        "strip is discovered and the plan written first")
    p.add_argument("--dpi", type=int, default=MEASURE_DPI,
                   help=f"scan resolution for the measuring pass (default {MEASURE_DPI}; "
                        "the unit scans 90 to 4000)")
    p.add_argument("--fast", action="store_true",
                   help=f"super quick pass at {MEASURE_FAST_DPI} dpi (overrides --dpi)")
    p.add_argument("--frames", default=None,
                   help="which frames to measure: 1, 1,4, 1-3, '1, 3-4, 6', or all "
                        "(default: every frame; a number not on the strip is an error)")
    p.add_argument("--film", default=None)
    p.add_argument("--format", default=None)
    p.add_argument("--bright", type=float, default=None)
    p.add_argument("--blank-std", type=float, default=8.0)
    p.add_argument("--max-shift", type=float, default=None, help="clamp offset magnitude (mm)")
    p.add_argument("--live", action="store_true", default=False,
                   help="write each frame being measured to the live canvas as it fills "
                        "(the window shows it in the strip pane)")
    p.set_defaults(func=cmd_measure)

    p = sub.add_parser("scan", help="scan frames from a plan")
    p.add_argument("--plan", required=True)
    p.add_argument("--out", default="scan", help="output directory (or default ~/Pictures with --roll)")
    p.add_argument("--basename", default="frame")
    p.add_argument("--roll", default=None, help="roll id (roll01): names files and keeps a manifest")
    p.add_argument("--strip", type=int, default=None,
                   help="strip number within the roll (0 or absent: the next strip; an existing strip with files on disk appends after it)")
    p.add_argument("--root", default=str(DEFAULT_ROOT), help="where rolls live (default ~/Pictures)")
    p.add_argument("--dpi", type=int, default=4000)
    p.add_argument("--samples", type=int, default=1,
                   help="readings per line averaged by the scanner (default 1; lab measurement: "
                        "2 and 4 samples gave no measurable noise gain - film grain dominates)")
    p.add_argument("--out-dpi", type=int, default=4000,
                   help="dpi of the written TIFF: 4000 as captured, or lower (3000 is the "
                        "usual one): the unit has no 3000 dpi step, so it is captured at "
                        "--dpi and Lanczos-downsampled on save")
    p.add_argument("--compress", choices=tuple(outputs.COMPRESSIONS), default=None,
                   help="lossless TIFF compression (jxl = default: JPEG XL lossless inside the TIFF, "
                        "tag 52546, ~14%% smaller than lzma, read by tifffile/imagecodecs only; refused "
                        "with the nlp target, which falls back to lzma; lzma = the previous default; "
                        "deflate = zlib+predictor, what negpy writes; zstd is slightly "
                        "smaller and faster; none = raw)")
    p.add_argument("--frames", default=None,
                   help="which frames to scan: 1, 1,4, 1-3, '1, 3-4, 6', or all "
                        "(default: every frame; a number not on the strip is an error)")
    p.add_argument("--offset", default=None)
    p.add_argument("--film", default=None)
    p.add_argument("--format", default=None)
    p.add_argument("--ir", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--clean", action=argparse.BooleanOptionalAction, default=False,
                   help="nkscan ICE: its own IR dust removal, following the openICE project, not the scanner hardware (default off; it "
                        "rewrites the whole frame and measured ~40%% loss of fine detail)")
    p.add_argument("--deband", action=argparse.BooleanOptionalAction, default=True,
                   help="remove the bands the CCD rows leave in a multi-line scan (nkscan "
                        "0.23.0 default on); does not change a single-line scan")
    p.add_argument("--dust", action=argparse.BooleanOptionalAction, default=True,
                   help="our own dust removal from the IR plane (default on): inpaints only the "
                        "dust pixels. Skipped for mono film and when --clean (nkscan ICE) is on")
    p.add_argument("--gem", type=float, default=0.0, metavar="LEVEL",
                   help="our own Digital-GEM grain reduction, slider 0..4 (0 = off, the default; "
                        "1 = lightest .. 4 = strongest), applied to each frame after dust "
                        "removal on the way to the TIFF")
    p.add_argument("--roc", type=int, default=0, metavar="LEVEL",
                   help="Digital-ROC colour restoration, slider 0..10 (0 = off, "
                        "the default), applied to each frame after GEM: the DRAGNKL1.dll "
                        "chain ported (perf4000/roc.py)")
    p.add_argument("--target", choices=outputs.TARGETS, default="negpy",
                   help="output layout: negpy (RGB TIFF + _IR.tif), nlp (RGB TIFF only), "
                        "dng (one 4-sample LinearRaw DNG with the IR plane inside)")
    p.add_argument("--lock-ae", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--exposure", type=float, default=1.0,
                   help="exposure multiplier on the metered value (1.0 = the meter's own; "
                        "0.5 is one stop down)")
    p.add_argument("--clip-guard", action=argparse.BooleanOptionalAction, default=True,
                   help="per frame: if the measure pass saw the frame clip at sensor white, "
                        "expose it lower for the scan (default on)")
    p.add_argument("--passes", type=int, default=1,
                   help="scan each frame this many times and average (multi-pass); lab measurement: "
                        "4 passes gave no measurable noise gain - film grain dominates, may be useless")
    p.add_argument("--hdr", type=float, default=0.0, metavar="STOPS",
                   help="exposure bracket: also scan this many stops darker and brighter, "
                        "align and fuse (0 = off; 1.0 = +-1 EV)")
    p.add_argument("--superfine", action=argparse.BooleanOptionalAction, default=False,
                   help="single-line CCD mode on a multi-line unit (default off); lab measurement: "
                        "no measurable noise gain - may be useless")
    p.add_argument("--wb-lock", action=argparse.BooleanOptionalAction, default=None,
                   dest="wb_lock",
                   help="hold the three colour channels on one shared exposure (lock); "
                        "default: per film type - off for negatives, on for slides")
    p.add_argument("--ice-frac", type=float, default=None, dest="ice_frac",
                   help="dust threshold as a fraction of the clear-film IR level "
                        "(default 0.40; lower = fewer pixels, higher = more dust, "
                        "0.50+ starts taking grain)")
    p.add_argument("--ice-leakage", type=float, default=None,
                   help="dye->IR crosstalk for nlp cleaning; default is calibrated per frame")
    p.add_argument("--film-stock", default=None, help="film stock name, written to the sidecar/XMP")
    p.add_argument("--focus", default="hold", metavar="MODE",
                   help="how to focus each frame: hold (default: leave the lens where the measure "
                        "pass put it - measured: the film plane is flat, autofocus landed at 223-228 "
                        "across the strip), auto (autofocus every frame) or a lens position number")
    p.add_argument("--meter-crop", type=float, default=0.0, metavar="FRAC",
                   help="meter a smaller centred area: fraction cut off the width and "
                        "height of the native metered area (0 = full native area)")
    p.add_argument("--force", action="store_true",
                   help="scan even when the strip does not match the plan's fingerprint")
    p.add_argument("--scan-blank", action="store_true", help="scan frames flagged blank")
    p.add_argument("--overwrite", action="store_true",
                   help="replace an existing output file of the same name (default: refuse)")
    p.add_argument("--allow-smear", action="store_true",
                   help="keep a frame flagged as stopped-transport smear (default: refuse)")
    p.add_argument("--eject-after", action="store_true",
                   help="eject the strip as soon as the last frame is captured, without "
                        "waiting for the writer to finish saving it")
    p.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--live", action="store_true", default=False,
                   help="write the frame being scanned to a live canvas as it fills "
                        "(the window shows it in the strip pane; off for a terminal scan, "
                        "which has nobody to show it to)")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("eject", help="eject the loaded strip")
    p.set_defaults(func=cmd_eject)

    p = sub.add_parser("calibrate",
                       help="re-measure the shading correction (empty unit, ~2 min)")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("recover", help="eject the film and take it back in (clear a scanner media error)")
    p.add_argument("--device", default=None)
    p.set_defaults(func=cmd_recover)

    p = sub.add_parser("auto", help="preview, measure, scan and eject in one go")
    p.add_argument("--frames", default=None,
                   help="which frames to scan: 1, 1,4, 1-3, '1, 3-4, 6', or all "
                        "(default: every frame; a number not on the strip is an error)")
    p.add_argument("--plan", required=True,
                   help="plan.json to write and read (its folder gets the "
                        "thumbnail and the scan plan)")
    p.add_argument("--roll", default=None, help="roll id (roll01): names files and keeps a manifest")
    p.add_argument("--strip", type=int, default=None,
                   help="strip number within the roll (0 or absent: the next strip; an existing strip with files on disk appends after it)")
    p.add_argument("--root", default=str(DEFAULT_ROOT), help="where rolls live (default ~/Pictures)")
    p.add_argument("--film", default="negative")
    p.add_argument("--format", default="135")
    p.add_argument("--measure-dpi", type=int, default=MEASURE_DPI,
                   help=f"resolution of the measuring pass (default {MEASURE_DPI})")
    p.add_argument("--max-shift", type=float, default=None, help="clamp offset magnitude (mm)")
    p.add_argument("--dpi", type=int, default=4000)
    p.add_argument("--samples", type=int, default=1,
                   help="readings per line averaged by the scanner (default 1; measured: no gain "
                        "from 2 or 4 samples)")
    p.add_argument("--out-dpi", type=int, default=4000)
    p.add_argument("--compress", choices=tuple(outputs.COMPRESSIONS), default=None,
                   help="lossless TIFF compression (default jxl; lzma for the nlp target)")
    p.add_argument("--target", choices=outputs.TARGETS, default="negpy")
    p.add_argument("--exposure", type=float, default=1.0)
    p.add_argument("--clip-guard", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--passes", type=int, default=1,
                   help="multi-pass averaging (default 1; measured: no noise gain, may be useless)")
    p.add_argument("--hdr", type=float, default=0.0, metavar="STOPS")
    p.add_argument("--superfine", action=argparse.BooleanOptionalAction, default=False,
                   help="single-row sensor read (default off; measured: no noise gain, may be useless)")
    p.add_argument("--clean", action=argparse.BooleanOptionalAction, default=False,
                   help="nkscan ICE: its own IR dust removal following openICE, not scanner hardware (default off; costs ~40%% fine detail)")
    p.add_argument("--ir", action=argparse.BooleanOptionalAction, default=None,
                   help="take the infrared pass and save <stem>_IR.tif (default: on for the targets that need it)")
    p.add_argument("--deband", action=argparse.BooleanOptionalAction, default=True,
                   help="remove the bands the CCD rows leave in a multi-line scan (nkscan "
                        "0.23.0 default on); does not change a single-line scan")
    p.add_argument("--dust", action=argparse.BooleanOptionalAction, default=True,
                   help="our own dust removal from the IR plane (default on)")
    p.add_argument("--gem", type=float, default=0.0, metavar="LEVEL",
                   help="our own Digital-GEM grain reduction, slider 0..4 (0 = off)")
    p.add_argument("--roc", type=int, default=0, metavar="LEVEL",
                   help="Digital-ROC colour restoration, slider 0..10 (0 = off)")
    p.add_argument("--wb-lock", action=argparse.BooleanOptionalAction, default=None, dest="wb_lock")
    p.add_argument("--ice-leakage", type=float, default=None)
    p.add_argument("--ice-frac", type=float, default=None, dest="ice_frac")
    p.add_argument("--film-stock", default=None)
    p.add_argument("--overwrite", action="store_true",
                   help="replace existing output files of the same name (default: refuse)")
    p.add_argument("--allow-smear", action="store_true",
                   help="keep a frame flagged as stopped-transport smear (default: refuse)")
    p.add_argument("--focus", default="hold", metavar="MODE",
                   help="how to focus each frame: hold (default: keep the focus the measure pass "
                        "set), auto (autofocus each frame) or a lens position")
    p.add_argument("--meter-crop", type=float, default=0.0, metavar="FRAC",
                   help="meter a smaller centred area: fraction cut off the width and "
                        "height of the native metered area (0 = full native area)")
    p.add_argument("--no-eject", action="store_true", help="leave the strip in the scanner at the end")
    p.add_argument("--live", action="store_true", default=False,
                   help="write the frame being scanned to a live canvas as it fills "
                        "(the window shows it in the strip pane)")
    p.set_defaults(func=cmd_auto)

    p = sub.add_parser("check", help="measure margins on an existing TIFF")
    p.add_argument("tiff")
    p.add_argument("--bright", type=float, default=None)
    p.add_argument("--window-mm", type=float, default=measure.WINDOW_MM)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("ice", help="dust removal from the IR plane")
    p.add_argument("--rgb", required=True)
    p.add_argument("--ir", required=True)
    p.add_argument("--out", default=None)
    p.add_argument("--frac", type=float, default=DUST_FRAC)
    p.add_argument("--leakage", type=float, default=None,
                   help="dye->IR crosstalk; default is calibrated from the frame")
    p.add_argument("--grow", type=int, default=1)
    p.add_argument("--dpi", type=int, default=4000)
    p.set_defaults(func=cmd_ice)

    p = sub.add_parser("gem", help="Digital-GEM-style grain reduction on a saved frame")
    p.add_argument("--rgb", required=True)
    p.add_argument("--level", type=float, default=2.0,
                   help="GEM slider 0..4 (0 = no change, 4 = strongest)")
    p.add_argument("--out", default=None)
    p.add_argument("--dpi", type=int, default=4000)
    p.add_argument("--domain", choices=("density", "vst"), default="vst",
                   help="working space for the blocks: the port's density "
                        "curve, or the DLL's variance-stabilising LUT")
    p.set_defaults(func=cmd_gem)

    p = sub.add_parser("roc", help="Digital-ROC colour restoration on a saved frame")
    p.add_argument("--rgb", required=True)
    p.add_argument("--positive", action="store_true",
                   help="the file is a positive; a negative scan is the default")
    p.add_argument("--level", type=int, default=5,
                   help="ROC slider 0..10 (0 = no change, 5 = Nikon's default)")
    p.add_argument("--out", default=None)
    p.add_argument("--dpi", type=int, default=4000)
    p.set_defaults(func=cmd_roc)

    p = sub.add_parser("process",
                        help="apply dust / GEM / ROC to saved TIFFs (no scanner)")
    p.add_argument("tiffs", nargs="+", metavar="TIFF")
    p.add_argument("--dust", action="store_true", default=True,
                   help="dust removal from the <stem>_IR.tif beside the frame "
                        "(default on; skipped when there is no IR plane)")
    p.add_argument("--no-dust", dest="dust", action="store_false",
                   help="leave the dust alone")
    p.add_argument("--ice-frac", type=float, default=None,
                   help="dust threshold fraction (default 0.40)")
    p.add_argument("--leakage", type=float, default=None,
                   help="IR dye crosstalk; default is calibrated from the frame")
    p.add_argument("--gem", type=float, default=0.0,
                   help="Digital GEM level 0..4 (0 = off)")
    p.add_argument("--roc", type=int, default=0,
                   help="Digital ROC slider 0..10 (0 = off)")
    p.add_argument("--positive", action="store_true",
                   help="treat the file as a positive (default: from its "
                        "sidecar, negative when it does not say)")
    p.add_argument("--ir", default=None,
                   help="IR plane for dust removal (default: <stem>_IR.tif)")
    p.add_argument("--out", default=None,
                   help="output path (one file) - default <stem>_proc.tif")
    p.add_argument("--out-dir", default=None,
                   help="write the results into this folder instead of beside the source")
    p.add_argument("--overwrite", action="store_true",
                   help="replace an existing output file")
    p.set_defaults(func=cmd_process)

    p = sub.add_parser("roll", help="roll manifests")
    p.add_argument("whichto", choices=("list", "show", "remeasure", "adopt"))
    p.add_argument("roll", nargs="?", default=None)
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    p.add_argument("--strip", type=int, default=None)
    p.add_argument("--basename", default=None, help="existing files <basename>_<i>.tif to adopt")
    p.add_argument("--count", type=int, default=None)
    p.set_defaults(func=cmd_roll)

    p = sub.add_parser("gui", help="GTK desktop application")
    p.add_argument("plan", nargs="?", default=None, help="a plan.json to open at start")
    p.set_defaults(func=cmd_gui)

    p = sub.add_parser("debug", help="the GUI debug trace: tail it, or send the window a command")
    p.add_argument("what", choices=("tail", "send", "clear", "path"))
    p.add_argument("command", nargs="?", default=None,
                   help='JSON for send, e.g. \'{"cmd":"click","name":"btn_preview"}\'')
    p.add_argument("--lines", type=int, default=40)
    p.add_argument("--hours", type=float, default=None,
                   help="only records from the last N hours (default: the whole 48 h file)")
    p.set_defaults(func=cmd_debug)

    return ap


def report_media_error(exc, file=None):
    """One plain sentence and one hint line - never a traceback."""
    file = file or sys.stderr
    print(f"scanner: {exc}", file=file)
    print(f"hint: {MEDIA_ERROR_HINT}", file=file)


def main(argv=None):
    args = build_parser().parse_args(argv)
    # The stop-at-a-safe-point handler is for the commands that drive the
    # stage. The GUI (and the short read-only commands) keep the default
    # SIGTERM/SIGINT so closing the window exits at once.
    if args.func in (cmd_preview, cmd_measure, cmd_scan, cmd_auto):
        safety.install()
        safety.clear_stop()
        safety.clear_cancel()
    try:
        return args.func(args) or 0
    except session.media_error() as exc:
        # A nonstandard film (SA-21/SA-30) or a mis-seated strip: one sentence
        # and a hint, not a traceback, and the progress record is finished so
        # the window is not left wedged on the last phase.
        progress.fail(error=str(exc))
        report_media_error(exc)
        return 2
    except session.cancelled_exception() as exc:
        # Stop now during preview / measure / auto: a normal user cancel, not
        # an error.  Nothing is aborted; the driver drained the pass itself.
        progress.fail(error="stopped by Stop now")
        print(f"stopped by Stop now ({exc})", file=sys.stderr)
        return 0
    except FileNotFoundError as exc:
        progress.fail(error=str(exc))
        name = exc.filename or (exc.args[0] if exc.args else "")
        print(f"perf4000: no such file: {name}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        progress.fail(error=str(exc))
        print(f"perf4000: not valid JSON: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        progress.fail(error=str(exc))
        # e.g. PIL.UnidentifiedImageError on a file that is not a TIFF
        print(f"perf4000: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        progress.fail(error="interrupted")
        print("interrupted", file=sys.stderr)
        return 130
    except BaseException as exc:
        # anything else: the traceback goes up to run_cli / the terminal, but
        # the record must not be left mid-phase - the GUI runs the CLI in this
        # very process, so its pid stays alive and the window would stay busy
        # for ever.
        progress.fail(error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        # a command that returns early without finishing the record (no
        # exception at all) is still a finished command
        if getattr(args.func, "__name__", "") in ("cmd_preview", "cmd_measure", "cmd_scan", "cmd_auto"):
            progress.fail()


if __name__ == "__main__":
    sys.exit(main())
