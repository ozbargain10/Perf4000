"""Operations shared by the CLI and the GTK application.

The GTK app and the web-less clients go through these functions; the CLI is
itself one of them.
"""
from __future__ import annotations

import io
import json
import sys
import threading
import traceback
from pathlib import Path

from . import cli, logfile, outputs, progress, session

# Output capture is THREAD-LOCAL: several threads (the GTK app's status probe,
# its background jobs) call run_cli at the same time, and contextlib's
# redirect_stdout swaps the process-global sys.stdout - whichever thread
# assigned last stole the other thread's output.
_CAPTURE = threading.local()
_ROUTER_INSTALLED = False


class _ThreadRoutedStream:
    """sys.stdout/stderr stand-in: writes go to the calling thread's capture
    buffer if it has one, else to the real stream."""

    def __init__(self, real):
        self._real = real

    def write(self, text):
        buf = getattr(_CAPTURE, "buffer", None)
        return (buf if buf is not None else self._real).write(text)

    def flush(self):
        buf = getattr(_CAPTURE, "buffer", None)
        (buf if buf is not None else self._real).flush()

    def isatty(self):
        return self._real.isatty() if hasattr(self._real, "isatty") else False

    def __getattr__(self, name):
        return getattr(self._real, name)


def _install_router():
    global _ROUTER_INSTALLED
    if _ROUTER_INSTALLED:
        return
    if sys.stdout is not None and not isinstance(sys.stdout, _ThreadRoutedStream):
        sys.stdout = _ThreadRoutedStream(sys.stdout)
    if sys.stderr is not None and not isinstance(sys.stderr, _ThreadRoutedStream):
        sys.stderr = _ThreadRoutedStream(sys.stderr)
    _ROUTER_INSTALLED = True


def run_cli(argv, device=None):
    """Run a CLI command, capturing its output. Returns (rc, text)."""
    _install_router()
    argv = list(argv)
    if device:
        argv = ["--device", device] + argv
    buf = io.StringIO()
    rc = 0
    previous = getattr(_CAPTURE, "buffer", None)
    _CAPTURE.buffer = buf
    try:
        try:
            rc = cli.main(argv) or 0
        except SystemExit as exc:  # argparse errors and explicit exits
            rc = int(exc.code or 0) if str(exc.code or "").lstrip("-").isdigit() else 1
            if exc.code:
                print(exc)
        except session.media_error() as exc:
            # a nonstandard film is one plain sentence and a hint, not a
            # traceback; the record is finished so the window is not wedged
            progress.fail(error=str(exc))
            cli.report_media_error(exc, file=sys.stdout)
            rc = 2
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            progress.fail(error="command failed")
            rc = 1
    finally:
        _CAPTURE.buffer = previous
    text = buf.getvalue()
    if rc != 0:
        # keep the failure readable after the window is closed: the log pane
        # is memory only, the file survives
        logfile.write(f"$ perf4000 {' '.join(argv)}  -> rc {rc}\n{text}")
    return rc, text


def status(device=None):
    return run_cli(["status"], device)


def preview(out, film="negative", fmt="135", thumbnail=True, blank_std=8.0,
            device=None, measure=False, measure_dpi=None, live=False):
    argv = ["preview", "--out", str(out), "--film", film, "--format", fmt,
            "--blank-std", str(blank_std)]
    if not measure:
        argv.append("--no-measure")
    elif measure_dpi:
        argv += ["--measure-dpi", str(measure_dpi)]
    if thumbnail:
        argv.append("--thumbnail")
    if live:
        argv.append("--live")
    return run_cli(argv, device)


def align(plan, apply=True, device=None):
    argv = ["align", "--plan", str(plan)]
    if apply:
        argv.append("--apply")
    return run_cli(argv, device)


def measure(plan, dpi=None, frames=None, device=None, fast=False, live=False):
    """Low-dpi measuring pass: real margins, suggest_mm written into the plan."""
    argv = ["measure", "--plan", str(plan)]
    if fast:
        argv.append("--fast")
    elif dpi:
        argv += ["--dpi", str(dpi)]
    if frames:
        argv += ["--frames", frames if isinstance(frames, str)
                 else ",".join(str(x) for x in frames)]
    if live:
        argv.append("--live")
    return run_cli(argv, device)


def scan(plan, out=None, roll=None, strip=None, root=None, target="negpy",
         dpi=4000, samples=1, frames=None, offsets=None, scan_blank=False,
         resume=True, device=None, out_dpi=4000, compress=None,
         exposure=1.0, clip_guard=True, passes=1, hdr=0.0, superfine=False,
         wb_lock=None, ice_leakage=None, ice_frac=None, film_stock=None, force=False,
         overwrite=False, allow_smear=False, clean=False, dust=True, ir=None, gem=0.0,
         roc=0, eject_after=False, live=False):
    """Run a scan. `frames` may be the CLI string ("1,3"), a list of indices,
    or a list of {frame, offset_mm} objects as a client sends over HTTP."""
    compress = compress or outputs.default_compress(target)
    argv = ["scan", "--plan", str(plan), "--target", target,
            "--dpi", str(dpi), "--samples", str(samples),
            "--out-dpi", str(out_dpi), "--compress", str(compress),
            "--exposure", str(exposure), "--passes", str(passes),
            "--hdr", str(hdr)]
    argv.append("--clip-guard" if clip_guard else "--no-clip-guard")
    if clean:
        argv.append("--clean")
    if not dust:
        argv.append("--no-dust")
    if ir is not None:
        # only when the caller asked: left out, the CLI decides (the target in
        # negpy/nlp/dng, or clean or dust)
        argv.append("--ir" if ir else "--no-ir")
    if gem:
        argv += ["--gem", str(gem)]
    if roc:
        argv += ["--roc", str(roc)]
    if superfine:
        argv.append("--superfine")
    if wb_lock is not None:
        argv.append("--wb-lock" if wb_lock else "--no-wb-lock")
    if ice_leakage is not None:
        argv += ["--ice-leakage", str(ice_leakage)]
    if ice_frac is not None:
        argv += ["--ice-frac", str(ice_frac)]
    if film_stock:
        argv += ["--film-stock", str(film_stock)]
    if force:
        argv.append("--force")
    if overwrite:
        argv.append("--overwrite")
    if allow_smear:
        argv.append("--allow-smear")
    if eject_after:
        argv.append("--eject-after")
    ids = []
    spec = None
    off = {int(k): float(v) for k, v in (offsets or {}).items()}
    if isinstance(frames, str):
        # the CLI parses "1", "1,4", "1-2,4" itself
        if frames.strip():
            spec = frames.strip()
    elif frames:
        for item in frames:
            if isinstance(item, dict):
                f = item.get("frame", item.get("index"))
                if f is None:
                    continue
                ids.append(int(f))
                if item.get("offset_mm") is not None:
                    off[int(f)] = float(item["offset_mm"])
            else:
                ids.append(int(item))
    if spec:
        argv += ["--frames", spec]
    elif ids:
        argv += ["--frames", ",".join(str(i) for i in ids)]
    if off:
        argv += ["--offset", ",".join(f"{k}={v}" for k, v in sorted(off.items()))]
    if roll:
        argv += ["--roll", roll]
        if root:
            argv += ["--root", str(root)]
        if strip is not None:
            argv += ["--strip", str(strip)]
    else:
        argv += ["--out", str(out or "scan")]
    if scan_blank:
        argv.append("--scan-blank")
    if not resume:
        argv.append("--no-resume")
    if live:
        argv.append("--live")
    return run_cli(argv, device)


def auto(plan, roll=None, strip=None, root=None, film="negative", fmt="135",
         target="negpy", dpi=4000, samples=1, out_dpi=4000, compress=None,
         measure_dpi=250, max_shift=None, device=None, eject=True, frames=None,
         exposure=1.0, clip_guard=True, passes=1, hdr=0.0, superfine=False,
         wb_lock=None, ice_frac=None, film_stock=None, overwrite=False, allow_smear=False,
         clean=False, dust=True, ir=None, gem=0.0, roc=0, live=False):
    """The whole strip: preview, measure, scan, eject - no input in between."""
    compress = compress or outputs.default_compress(target)
    argv = ["auto", "--plan", str(plan), "--film", film, "--format", fmt,
            "--target", target, "--dpi", str(dpi), "--samples", str(samples),
            "--out-dpi", str(out_dpi), "--compress", str(compress),
            "--measure-dpi", str(measure_dpi),
            "--exposure", str(exposure), "--passes", str(passes), "--hdr", str(hdr)]
    argv.append("--clip-guard" if clip_guard else "--no-clip-guard")
    if superfine:
        argv.append("--superfine")
    if clean:
        argv.append("--clean")
    if not dust:
        argv.append("--no-dust")
    if ir is not None:
        argv.append("--ir" if ir else "--no-ir")
    if gem:
        argv += ["--gem", str(gem)]
    if roc:
        argv += ["--roc", str(roc)]
    if ice_frac is not None:
        argv += ["--ice-frac", str(ice_frac)]
    if wb_lock is not None:
        argv.append("--wb-lock" if wb_lock else "--no-wb-lock")
    if film_stock:
        argv += ["--film-stock", str(film_stock)]
    if live:
        argv.append("--live")
    if roll:
        argv += ["--roll", roll]
        if root:
            argv += ["--root", str(root)]
        if strip is not None:
            argv += ["--strip", str(strip)]
    if max_shift is not None:
        argv += ["--max-shift", str(max_shift)]
    if isinstance(frames, str):
        if frames.strip():
            argv += ["--frames", frames.strip()]
    elif frames:
        argv += ["--frames", ",".join(str(int(x)) for x in frames)]
    if not eject:
        argv.append("--no-eject")
    if overwrite:
        argv.append("--overwrite")
    if allow_smear:
        argv.append("--allow-smear")
    return run_cli(argv, device)


def check(tiff, device=None):
    return run_cli(["check", str(tiff)], device)


def eject(device=None):
    argv = ["eject"]
    return run_cli(argv, device)


def recover(device=None):
    """Clear a scanner media error: eject the film and take it back in."""
    return run_cli(["recover"], device)


def ice(rgb, ir, out=None, frac=None, leakage=None, device=None):
    argv = ["ice", "--rgb", str(rgb), "--ir", str(ir)]
    if out:
        argv += ["--out", str(out)]
    if frac is not None:
        argv += ["--frac", str(frac)]
    if leakage is not None:
        argv += ["--leakage", str(leakage)]
    return run_cli(argv, device)


def gem(rgb, level=2.0, out=None, dpi=4000, device=None):
    argv = ["gem", "--rgb", str(rgb), "--level", str(level)]
    if out:
        argv += ["--out", str(out)]
    argv += ["--dpi", str(dpi)]
    return run_cli(argv, device)


def roc(rgb, level=5, out=None, dpi=4000, device=None):
    argv = ["roc", "--rgb", str(rgb), "--level", str(level)]
    if out:
        argv += ["--out", str(out)]
    argv += ["--dpi", str(dpi)]
    return run_cli(argv, device)


def read_plan(plan_path):
    return json.loads(Path(plan_path).read_text())
