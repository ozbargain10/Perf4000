"""Margin measurement, blank detection and per-frame feed offset maths.

All distances are millimetres along the film feed.  A frame window on the
LS-4000 + SA-21 is 37.8 mm long and holds 36 mm of picture, so the two
margins (lead + trail) sum to about 1.8 mm when the window is centred.

The margin rule is the one from vuescan_frame_align.py, with one change: the
bright-band threshold is taken from each frame's own column profile, because
a dark negative's rebate can sit below a fixed 200/255 level (roll 3's
rebate was around 200 and the old fixed rule read every margin as 0.00).
"""
from __future__ import annotations

import bisect

import numpy as np

FRAME_LENGTH_MM = 36.0
WINDOW_MM = 37.8
BRIGHT_DEFAULT = 200.0
MIN_BAND_COLS = 8
# a low-dpi measure pass has fewer columns per millimetre, so the minimum band
# width is stated in mm and capped at MIN_BAND_COLS for a full-resolution frame
MIN_BAND_MM = 0.3
BLANK_STD = 8.0


# ------------------------------------------------------------------ profiles

def grey_of(planes: dict) -> np.ndarray:
    """Collapse the thumbnail's colour planes to a float luminance in 0..255."""
    if "green" in planes:
        keys = ["green"]
    elif len(planes) >= 3:
        keys = list(planes)[:3]
    else:
        keys = [list(planes)[0]]
    acc = None
    for k in keys:
        p = planes[k].astype(np.float32)
        # the LS-4000 delivers 14 bits; the thumbnail planes are not expanded
        # to 16, so a /65535 scale leaves a bright rebate at 63 of 255 and the
        # bright-band rule never fires.  Scale by the range the data uses.
        full = 16383.0 if float(p.max()) <= 16383.0 else 65535.0
        a = p / full * 255.0
        acc = a if acc is None else acc + a
    return acc / len(keys)


def slice_bounds(discovery, rect):
    """Map a frame rectangle (top,left,bottom,right) onto thumbnail indices.

    Returns (col_first, col_last, row_first, row_last), end indices exclusive,
    or None if the discovery carries no column addresses.
    """
    cols = discovery.column_addresses
    rows = discovery.row_addresses
    if not cols or not rows:
        return None
    top, left, bottom, right = rect
    first = bisect.bisect_left(cols, top)
    last = bisect.bisect_left(cols, bottom)
    down = [-x for x in rows]
    upper = bisect.bisect_right(down, -right)
    lower = bisect.bisect_right(down, -left)
    if last <= first or lower <= upper:
        return None
    return first, last, upper, lower


def auto_bright(profile) -> float:
    """A frame's own bright level, capped at the legacy 200/255 threshold."""
    return min(BRIGHT_DEFAULT, 0.9 * float(np.percentile(profile, 99.5)))


# ------------------------------------------------------------------ margins

def measure_profile(colmean, value_per_col, bright=None, min_cols=None):
    """Leading and trailing margin in mm for one frame's 1-D profile.

    A bright band is film base or leader; the picture starts where the
    brightness drops and ends where a sustained bright band begins again.
    Returns (lead_mm, trail_mm, note, lead_index, band_start_index).
    """
    n = len(colmean)
    if bright is None:
        bright = auto_bright(colmean)
    if min_cols is None:
        min_cols = max(2, min(MIN_BAND_COLS, int(round(MIN_BAND_MM / max(value_per_col, 1e-6)))))
    is_bright = [bool(v >= bright) for v in colmean]

    lead = 0
    while lead < n and is_bright[lead]:
        lead += 1

    band_start = None
    run = 0
    for i in range(n - 1, lead - 1, -1):
        if is_bright[i]:
            run += 1
            if run >= min_cols:
                j = i
                while j > lead and is_bright[j - 1]:
                    j -= 1
                band_start = j
                break
        else:
            run = 0

    lead_mm = lead * value_per_col
    if band_start is None:
        trail_mm = 0.0
        note = "no trailing bright band inside the frame slice - margin unknown"
    else:
        trail_mm = (n - band_start) * value_per_col
        note = ""
    return lead_mm, trail_mm, note, lead, band_start


def margin_reason(measured, blank, band_found=True, sum_ok=True):
    """Machine-readable reason a margin is not usable, or None when it is.

    'blank'             - flat clear film, nothing to measure
    'band_not_found'    - no trailing bright band inside the frame slice
    'sum_out_of_range'  - lead + trail does not fit a 36 mm 135 picture
    """
    if blank:
        return "blank"
    if not band_found:
        return "band_not_found"
    if not sum_ok:
        return "sum_out_of_range"
    if not measured:
        return "band_not_found"
    return None


def frame_margins(discovery, rect, bright=None, blank_std=BLANK_STD):
    """Measure margins (mm) and blank-ness of one frame from the thumbnail."""
    if discovery.thumbnail is None:
        return None
    bounds = slice_bounds(discovery, rect)
    if bounds is None:
        return None
    first, last, upper, lower = bounds
    grey = grey_of(discovery.thumbnail)
    strip = grey[upper:lower, first:last]
    colmean = strip.mean(axis=0)
    # the dark rebate rows at the top and bottom are not part of the picture
    # and would swamp the blank test (a blank frame's whole-slice std is ~44
    # but its interior is ~5), so measure blank-ness over the interior only
    rows = strip.shape[0]
    cols = strip.shape[1]
    inner = strip[int(0.1 * rows):int(0.9 * rows),
                  int(0.05 * cols):int(0.95 * cols)]
    std = float(inner.std())

    top, _left, bottom, _right = rect
    span_addr = bottom - top
    cols = discovery.column_addresses
    col_addr_span = cols[last - 1] - cols[first]
    value_per_col = (col_addr_span * (FRAME_LENGTH_MM / span_addr)) / len(colmean)

    lead_mm, trail_mm, note, _lead_cols, band_col = measure_profile(
        colmean, value_per_col, bright
    )
    is_blank = bool(std < blank_std and float(inner.mean()) > 60.0)
    sum_ok = band_col is not None and plausible_margins(lead_mm, trail_mm)
    return {
        "lead_mm": round(float(lead_mm), 2),
        "trail_mm": round(float(trail_mm), 2),
        "measured": bool(band_col is not None and sum_ok and not is_blank),
        "margin_reason": margin_reason(band_col is not None, is_blank, band_col is not None, sum_ok),
        "note": note,
        "columns": int(len(colmean)),
        "mm_per_column": round(float(value_per_col), 4),
        "std": round(std, 2),
        "blank": is_blank,
    }


def plausible_margins(lead_mm, trail_mm, window_mm=WINDOW_MM) -> bool:
    """Can these two margins belong to a 135 frame?

    A 135 picture is 36 mm in a 37.8 mm window, so lead + trail is about
    1.8 mm.  On an overexposed negative the picture is nearly as bright as
    the rebate and the bright-band rule runs into the picture, reading a
    lead of several millimetres - physically impossible, and not a basis for
    an offset.  Allow generous slop (1.5x) but refuse the impossible.
    """
    total = float(lead_mm) + float(trail_mm)
    return 0.2 <= total <= (window_mm - FRAME_LENGTH_MM) * 1.5


def measure_array(arr, window_mm=WINDOW_MM, bright=None, blank_std=BLANK_STD):
    """Measure margins on a frame array (rows, cols[, 3]) in memory.

    Used by the low-dpi measure pass, where the frame never needs to reach
    disk.  The feed runs along the longer axis.
    """
    a = np.asarray(arr)
    if a.ndim == 3:
        a = a.astype(np.float32).mean(axis=2)
    else:
        a = a.astype(np.float32)
    # the brightness rule and the blank test are calibrated on 0..255, the
    # same scale a saved TIFF's "L" view gives; a raw 16-bit scan is put on
    # that scale by its own white level or every column reads "bright"
    hi = float(np.percentile(a[::8, ::8], 99.5)) or 1.0
    if hi > 255.0:
        a = a * (255.0 / hi)
    h, w = a.shape
    profile = a.mean(axis=0) if w >= h else a.mean(axis=1)
    n = len(profile)
    value_per = window_mm / n
    b = auto_bright(profile) if bright is None else bright
    lead, trail, note, _lead_i, band_i = measure_profile(profile, value_per, b)
    # the dark rebate rows at the top and bottom are not part of the picture
    # and would swamp the blank test, so measure it over the interior only
    sub = a[int(0.1 * h):int(0.9 * h)][::8, ::8]
    std = float(sub.std())
    mean = float(sub.mean())
    # a blank frame is clear film: the whole window reads bright and the
    # column profile is flat.  At low dpi the interior std is noisy, so the
    # profile's own spread is the better test.
    pstd = float(profile.std())
    blank = bool((std < blank_std or pstd < blank_std) and mean > 60.0)
    # a blank frame has nothing to measure: what the band rule finds there is
    # the end of the strip, so measured is false and margin_reason is 'blank'
    measured = band_i is not None and not blank
    sum_ok = measured
    if measured and not blank:
        # a 135 picture is 36 mm in a 37.8 mm window, so the two margins must
        # add up to about 1.8 mm.  A frame whose picture is as bright as the
        # rebate (an overexposed negative) has no detectable step, and the
        # rule then runs into the picture: refuse that reading rather than
        # suggest an offset from it.
        total = float(lead) + float(trail)
        sum_ok = plausible_margins(lead, trail, window_mm)
        if not sum_ok:
            measured = False
            note = (f"margin sum {total:.2f} mm does not fit a {FRAME_LENGTH_MM:.0f} mm "
                    f"picture in a {window_mm:.1f} mm window (rebate and picture "
                    "not separable) - margin unknown")
    return {
        "width": w,
        "height": h,
        "axis": "columns" if w >= h else "rows",
        "mm_per_px": round(float(value_per), 5),
        "bright": round(float(b), 2),
        "lead_mm": round(float(lead), 2),
        "trail_mm": round(float(trail), 2),
        "measured": measured,
        "margin_reason": margin_reason(band_i is not None, blank, band_i is not None, sum_ok),
        "note": note,
        "std": round(std, 2),
        "profile_std": round(pstd, 2),
        "blank": blank,
    }


def measure_like_file(arr, window_mm=WINDOW_MM, bright=None, blank_std=BLANK_STD,
                      as_dng=False):
    """Margins for a frame that is about to be written, from the array.

    measure_tiff reads a saved file back: a TIFF through Pillow's 8-bit grey
    view, a DNG through tifffile (16-bit, scaled by its own peak).  The array
    is put through the same view here, so the margins embedded in the XMP are
    the same numbers the sidecar records after the write.
    """
    a = np.asarray(arr)
    if as_dng:
        g = a.astype(np.float32).mean(axis=2) if a.ndim == 3 else a.astype(np.float32)
        hi = float(g.max()) if g.size else 0.0
        if hi > 255.0:
            g = g * (255.0 / hi)
    elif a.ndim == 3:
        s = np.rint(a.astype(np.float32) * (255.0 / 65535.0)).astype(np.float32)
        g = s[..., 0] * 0.299 + s[..., 1] * 0.587 + s[..., 2] * 0.114
    elif a.dtype != np.uint8 and a.size and a.max() > 255:
        g = np.rint(a.astype(np.float32) * (255.0 / 65535.0)).astype(np.float32)
    else:
        g = a.astype(np.float32)
    return measure_array(g, window_mm=window_mm, bright=bright, blank_std=blank_std)


def measure_tiff(path, window_mm=WINDOW_MM, bright=None, blank_std=BLANK_STD):
    """Measure margins on an existing landscape TIFF (a saved frame).

    VueScan writes a bogus dpi tag, so the scale comes from the scan window
    length rather than the resolution tag.
    """
    try:
        from PIL import Image

        img = Image.open(path)
        w, h = img.size
        arr = np.asarray(img.convert("L"), dtype=np.float32)
    except Exception:  # noqa: BLE001 - a DNG is not a PIL image: read it with tifffile
        import tifffile

        a = tifffile.imread(path)
        if a.ndim == 3:
            a = a[..., :3].astype(np.float32).mean(axis=2)
        arr = a.astype(np.float32)
        if arr.max() > 255.0:
            arr = arr * (255.0 / float(arr.max()))
        h, w = arr.shape[:2]
    out = measure_array(arr, window_mm=window_mm, bright=bright, blank_std=blank_std)
    out["file"] = str(path)
    return out


# ------------------------------------------------------------------ offsets

def address_scale(rect) -> float:
    """Feed addresses per millimetre, from the frame's own length."""
    top, _left, bottom, _right = rect
    return max(bottom - top, 1) / FRAME_LENGTH_MM


def shifted(rect, offset_mm):
    """Move a frame rectangle along the feed by offset_mm, as a list."""
    delta = int(round(offset_mm * address_scale(rect)))
    top, left, bottom, right = rect
    return [top + delta, left, bottom + delta, right]


def suggest_offset(lead_mm, trail_mm) -> float:
    """Offset that centres the picture in the window.

    The window's low-address edge leads the picture by lead_mm and its
    high-address edge trails by trail_mm.  Moving the window forward by d
    reduces the lead by d and grows the trail by d, so d = (lead - trail)/2
    makes them equal.
    """
    return round((float(lead_mm) - float(trail_mm)) / 2.0, 2)
