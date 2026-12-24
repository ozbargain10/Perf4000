#!/usr/bin/env python3
"""Compare an nkscan frame against a VueScan reference frame.

Both are 16-bit RGB TIFFs of the same LS-4000 window, so the comparison is done
in physical units (mm), not pixels: nkscan and VueScan round the dpi tag
differently (nkscan reported 307 dpi at 300 dpi, VueScan writes a bogus 767 dpi
printed-size tag).  The scan resolution is passed explicitly.

Usage:
    compare.py NKS can.tiff VUESCAN.ref.tif --nk-dpi 3000 --vs-dpi 3000
"""
from __future__ import annotations

import argparse
import sys

import numpy as np
import tifffile
from PIL import Image


def load(path: str) -> np.ndarray:
    a = tifffile.imread(path)
    if a.ndim == 2:
        a = np.stack([a] * 3, axis=-1)
    if a.shape[-1] == 4:
        a = a[..., :3]
    return a.astype(np.float32)


def geometry(a: np.ndarray, dpi: float) -> tuple[float, float]:
    h, w = a.shape[:2]
    return w * 25.4 / dpi, h * 25.4 / dpi


def to_mm_scale(a: np.ndarray, dpi: float, target_dpi: float) -> np.ndarray:
    """Resample so that 1 px == 1/target_dpi inch."""
    h, w = a.shape[:2]
    nh = max(1, round(h * target_dpi / dpi))
    nw = max(1, round(w * target_dpi / dpi))
    if (nh, nw) == (h, w):
        return a
    out = np.empty((nh, nw, 3), dtype=np.float32)
    for c in range(3):
        out[..., c] = np.asarray(
            Image.fromarray(a[..., c]).resize((nw, nh), Image.BILINEAR),
            dtype=np.float32,
        )
    return out


def row_profile(a: np.ndarray) -> np.ndarray:
    """Row means of the luminance, the same shape/vuescan_frame_align.py uses."""
    lum = a.mean(axis=2)
    return lum.mean(axis=1)


def margins_mm(profile: np.ndarray, dpi: float, window_mm: float) -> tuple[float, float]:
    """Lead and trail clear margins, in mm, on the same rule as filmcli check."""
    n = len(profile)
    lo, hi = float(profile.min()), float(profile.max())
    span = hi - lo
    if span <= 0:
        return (0.0, 0.0)
    # A row is "film" when it is darker than the midpoint between the clear
    # rebate and the densest row; the rebate is the bright end of the range.
    thr = lo + 0.5 * span
    film = np.where(profile < thr)[0]
    if film.size == 0:
        return (0.0, 0.0)
    lead = film[0] / n * window_mm
    trail = (n - 1 - film[-1]) / n * window_mm
    return (float(lead), float(trail))


def stats(a: np.ndarray) -> dict:
    lum = a.mean(axis=2)
    return {
        "min": float(lum.min()),
        "max": float(lum.max()),
        "mean": float(lum.mean()),
        "p50": float(np.percentile(lum, 50)),
        "p99": float(np.percentile(lum, 99)),
        "clipped_hi": int((lum >= 65535).sum()),
        "clipped_lo": int((lum <= 0).sum()),
        "pixels": int(lum.size),
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("nkscan")
    p.add_argument("vuescan")
    p.add_argument("--nk-dpi", type=float, default=3000.0)
    p.add_argument("--vs-dpi", type=float, default=3000.0)
    p.add_argument("--window-mm", type=float, default=37.8)
    args = p.parse_args()

    nk = load(args.nkscan)
    vs = load(args.vuescan)

    print("== geometry ==")
    for name, a, dpi in (("nkscan", nk, args.nk_dpi), ("vuescan", vs, args.vs_dpi)):
        w, h = geometry(a, dpi)
        print(f"{name:8s} {a.shape[1]}x{a.shape[0]} px  {w:.2f} x {h:.2f} mm (at {dpi:.0f} dpi)")

    print("== margins (lead/trail mm) ==")
    for name, a, dpi in (("nkscan", nk, args.nk_dpi), ("vuescan", vs, args.vs_dpi)):
        prof = row_profile(a)
        lead, trail = margins_mm(prof, dpi, args.window_mm)
        print(f"{name:8s} lead {lead:.2f}  trail {trail:.2f}")

    print("== pixel stats (luminance, 16-bit) ==")
    for name, a in (("nkscan", nk), ("vuescan", vs)):
        s = stats(a)
        print(
            f"{name:8s} min {s['min']:.0f}  p50 {s['p50']:.0f}  p99 {s['p99']:.0f}  "
            f"max {s['max']:.0f}  mean {s['mean']:.0f}  clipped hi {s['clipped_hi']}  "
            f"lo {s['clipped_lo']}"
        )

    # Resample to a common grid and diff, only if the physical sizes agree.
    nk_mm = geometry(nk, args.nk_dpi)
    vs_mm = geometry(vs, args.vs_dpi)
    if abs(nk_mm[0] - vs_mm[0]) > 1.5 or abs(nk_mm[1] - vs_mm[1]) > 1.5:
        print("== diff skipped: window sizes differ by more than 1.5 mm ==")
        return 0

    target = 600.0
    a = to_mm_scale(nk, args.nk_dpi, target)
    b = to_mm_scale(vs, args.vs_dpi, target)
    h = min(a.shape[0], b.shape[0])
    w = min(a.shape[1], b.shape[1])
    a, b = a[:h, :w], b[:h, :w]
    d = np.abs(a - b)
    print("== diff on a common 600 dpi grid ==")
    print(f"shape {w}x{h}  mean abs diff {d.mean():.0f}  "
          f"p95 {np.percentile(d, 95):.0f}  max {d.max():.0f}")
    print(f"pixels differing by >5% of full scale: {(d.mean(axis=2) > 3277).mean() * 100:.2f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
