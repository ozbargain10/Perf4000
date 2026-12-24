#!/usr/bin/env python3
"""Measure a VueScan scan/preview and report where the 35mm frame sits in the scan window.

How it is used
--------------
1. In VueScan (LS-4000 + SA-21 strip adapter), Crop | Crop size = Maximum,
   batch list = 1-6. Press Preview, then press Save. That writes the preview as
   ~/Pictures/scanNNNN.tif at the preview dpi (500 by default).
2. Run:  python3 vuescan_frame_align.py <file.tif> [--offset N]
3. It prints the top margin, the bottom margin (where the white leader band
   starts) and, with --offset, the Input | Frame offset that would centre the
   frame. Set it, Preview again to confirm, then Scan.

Method
------
The scan window is 37.8 mm tall (4469 px at 3000 dpi, 25 mm wide). The film
leader / rebate between frames reads as a bright band (row mean >= 200).
Find the first bright band above the bottom edge; its top edge is the end of
the frame. The frame length is taken as 36 mm, so:

    top_margin    = first content row            (0 if the frame is cut at the top)
    bottom_margin = window - band top edge       (0 if no band is found)

Suggested offset: the window has to move so that both margins are (37.8-36)/2
= 0.9 mm.  +Frame offset moves the scan window further into the film, so the
content moves up and the top margin shrinks; the correction is subtracted.
"""
import argparse
import sys

from PIL import Image

SCAN_AREA_HEIGHT_MM = 37.8
FRAME_HEIGHT_MM = 36.0
BRIGHT = 200           # row mean for film base / leader
MIN_BAND_ROWS = 8      # ignore thin bright streaks from picture content


def row_means(img):
    gray = img.convert("L")
    w, h = gray.size
    return list(gray.resize((1, h), Image.BOX).getdata())


def measure(path, offset=None):
    img = Image.open(path)
    w, h = img.size
    rows = row_means(img)
    mm = SCAN_AREA_HEIGHT_MM / h
    bright = [r >= BRIGHT for r in rows]

    # top margin: rows of leader before the picture starts
    top = 0
    while top < h and bright[top]:
        top += 1

    # bottom: find the top edge of the first sustained bright band, scanning up
    band_top = None
    run = 0
    y = h - 1
    while y >= top:
        if bright[y]:
            run += 1
            if run >= MIN_BAND_ROWS:
                # climb to the top edge of this band, then stop
                while y > top and bright[y - 1]:
                    y -= 1
                band_top = y
                break
        else:
            run = 0
        y -= 1

    top_mm = top * mm
    if band_top is None:
        bottom_mm = 0.0
        note = "no leader band - frame flush with or cut by the bottom edge"
    else:
        bottom_mm = SCAN_AREA_HEIGHT_MM - band_top * mm
        note = ""

    print(f"image          {w}x{h}  window {SCAN_AREA_HEIGHT_MM} mm")
    print(f"top margin     {top_mm:.2f} mm")
    print(f"bottom margin  {bottom_mm:.2f} mm")
    if note:
        print(note)

    # frame extent in the window: starts where the top leader ends, ends where
    # the bottom leader band begins. Use the measured length when both edges
    # are visible, else fall back to the nominal 36 mm frame.
    if band_top is not None and top_mm > 0.05:
        frame_len = (band_top * mm) - top_mm
    else:
        frame_len = FRAME_HEIGHT_MM
    want = (SCAN_AREA_HEIGHT_MM - frame_len) / 2.0
    if band_top is not None:
        frame_end = band_top * mm
        frame_start = frame_end - frame_len   # may be negative = clipped
    else:
        frame_start = top_mm if top_mm > 0 else 0.0

    shift_down = want - frame_start        # mm the content must move down
    suggested = (offset - shift_down) if offset is not None else None
    print(f"frame length   {frame_len:.2f} mm")
    print(f"frame start    {frame_start:.2f} mm ({want:.2f} wanted)")
    if offset is not None:
        print(f"current offset {offset}")
        print(f"to centre      {suggested:.2f}  (move content {'down' if shift_down > 0 else 'up'} {abs(shift_down):.2f} mm)")

    if top_mm >= 0.05 and bottom_mm >= 0.05:
        print("VERDICT  inside the window")
        return 0
    print("VERDICT  touching or clipped at an edge - adjust the offset")
    return 2


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("preview", nargs="?", default="/home/dylan/Pictures/scan0001.tif")
    ap.add_argument("--offset", type=float, default=None)
    a = ap.parse_args()
    try:
        sys.exit(measure(a.preview, a.offset))
    except FileNotFoundError:
        sys.exit(f"no file at {a.preview}")


if __name__ == "__main__":
    main()
