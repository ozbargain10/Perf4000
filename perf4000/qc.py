"""Per-frame quality checks: stopped-transport smear and focus detail.

Both checks follow the design and thresholds of rohanpandula/coolscanpy
(receipts/quality.py, read for the algorithm; this is an independent
implementation under this repo's licence).

A transport that stalls part way down a frame keeps feeding the CCD the last
line it read, so the tail of the image becomes a run of near-identical rows.
The margins and the `complete` flag do not see that: the frame looks finished.
`assess_smear` looks for exactly that suffix and says clean / smear /
indeterminate; only "smear" is a refusal.

`focus_detail` is an exposure-normalised gradient score. It is informational
only - a soft frame is a perception, not a proof - and never gates a scan.
"""
from __future__ import annotations

import math

import numpy as np

# Thresholds (16-bit sample units where a level is involved).
MAX_ROW_RMS = 150.0              # adjacent rows this similar ...
MIN_ROW_CORRELATION = 0.9999    # ... and this correlated count as "repeated"
MIN_TEXTURE_SPAN = 2048.0        # the repeated row must have real detail in it
REFERENCE_RATIO = 4.0            # the rows above the suffix must change abruptly
MAX_SAMPLED_COLUMNS = 512        # per-row sample cap, keeps the check cheap
MIN_MATCH_MM = 0.016             # shortest repeated tail worth calling a smear


def assess_smear(rgb, dpi: int) -> dict:
    """Classify a contiguous, near-identical RGB suffix of a frame.

    Returns a dict: verdict ("clean" | "smear" | "indeterminate"), reason,
    start_row, suffix_rows, minimum_matches and the measured rms/correlation
    figures. Only the central 90% of each inspected row is used, sampled to
    about 512 columns, so the cost is a few hundred row reads, never a copy of
    the frame.
    """
    minimum_matches = int(math.ceil(dpi * MIN_MATCH_MM)) if isinstance(dpi, int) and dpi > 0 else 0

    def verdict(name, reason, **extra):
        out = {"verdict": name, "reason": reason, "minimum_matches": minimum_matches,
               "start_row": None, "suffix_rows": 0, "tail_median_rms": None,
               "tail_min_corr": None, "pre_tail_median_rms": None, "texture_span": None}
        out.update(extra)
        return out

    if minimum_matches == 0:
        return verdict("indeterminate", "dpi must be a positive integer")
    if not isinstance(rgb, np.ndarray) or rgb.dtype != np.uint16:
        return verdict("indeterminate", "RGB must be a uint16 numpy array")
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        return verdict("indeterminate", "RGB must have shape (rows, columns, 3)")
    height, width, _ = rgb.shape
    if height < 2 or width < 2:
        return verdict("indeterminate", "RGB is too small to measure row transitions")

    left = math.floor(width * 0.05)
    right = math.ceil(width * 0.95)
    stride = max(1, math.ceil((right - left) / MAX_SAMPLED_COLUMNS))

    def row(index):
        return rgb[index, left:right:stride, :].astype(np.float64).reshape(-1)

    def transition(end_row):
        before = row(end_row - 1)
        after = row(end_row)
        difference = after - before
        rms = float(np.sqrt(np.mean(difference * difference)))
        bc = before - float(np.mean(before))
        ac = after - float(np.mean(after))
        denominator = float(np.sqrt(np.dot(bc, bc) * np.dot(ac, ac)))
        if denominator == 0.0 or not math.isfinite(denominator) or not math.isfinite(rms):
            return None
        correlation = float(np.dot(bc, ac) / denominator)
        if not math.isfinite(correlation):
            return None
        return rms, correlation

    anchor = rgb[height - 1, left:right:stride, :]
    spans = np.percentile(anchor, 95, axis=0) - np.percentile(anchor, 5, axis=0)
    texture_span = float(np.max(spans))

    tail_rms: list[float] = []
    tail_corr: list[float] = []
    end_row = height - 1
    while end_row >= 1:
        metrics = transition(end_row)
        if metrics is None:
            return verdict("indeterminate", "a row transition could not be measured",
                           start_row=height - len(tail_rms) if tail_rms else None,
                           suffix_rows=len(tail_rms),
                           tail_median_rms=float(np.median(tail_rms)) if tail_rms else None,
                           tail_min_corr=min(tail_corr) if tail_corr else None,
                           texture_span=texture_span)
        rms, correlation = metrics
        if not (rms < MAX_ROW_RMS and correlation > MIN_ROW_CORRELATION):
            break
        tail_rms.append(rms)
        tail_corr.append(correlation)
        end_row -= 1

    matches = len(tail_rms)
    if matches == 0:
        return verdict("clean", "the final row transition does not match a repeated-row suffix",
                       texture_span=texture_span)

    start_row = height - matches
    tail_median = float(np.median(tail_rms))
    tail_min = min(tail_corr)
    base = dict(start_row=start_row, suffix_rows=matches, tail_median_rms=tail_median,
                tail_min_corr=tail_min, texture_span=texture_span)
    if matches < minimum_matches:
        return verdict("indeterminate", "the end of the frame has a partial repeated-row signature", **base)
    if texture_span < MIN_TEXTURE_SPAN:
        return verdict("indeterminate",
                       "the repeated row lacks enough texture to distinguish smear", **base)
    if start_row < minimum_matches + 1:
        return verdict("indeterminate", "the repeated suffix has no complete preceding reference band",
                       **base)

    reference: list[float] = []
    for end in range(start_row - 1, start_row - minimum_matches - 1, -1):
        metrics = transition(end)
        if metrics is None:
            return verdict("indeterminate", "a preceding row transition could not be measured", **base)
        reference.append(metrics[0])
    pre_tail_median = float(np.median(reference))
    base["pre_tail_median_rms"] = pre_tail_median
    if pre_tail_median < REFERENCE_RATIO * tail_median:
        return verdict("indeterminate",
                       "the repeated suffix is not separated by an abrupt row-change boundary", **base)
    return verdict("smear", "a textured repeated-row suffix follows an abrupt transport boundary", **base)


def focus_detail(rgb) -> dict:
    """Exposure-normalised gradient score over a 4x subsampled grey copy.

    Informational: tells you after the roll which frames were softer than the
    rest. A flat frame (no texture span) is "indeterminate", never a pass.
    """
    sampled = rgb[::4, ::4].astype(np.float64, copy=False)
    gray = sampled[:, :, 0] * 0.2126 + sampled[:, :, 1] * 0.7152 + sampled[:, :, 2] * 0.0722
    low, high = np.percentile(gray, (5, 95))
    span = float(high - low)
    base = {"method": "normalized-gradient-v1", "texture_span": span}
    if not math.isfinite(span) or span <= 0.0:
        return {"verdict": "indeterminate", "score": None, **base}
    normalized = np.clip((gray - low) / span, 0.0, 1.0)
    horizontal = np.diff(normalized, axis=1)
    vertical = np.diff(normalized, axis=0)
    score = float(math.sqrt(float(np.mean(horizontal * horizontal))
                            + float(np.mean(vertical * vertical))))
    return {"verdict": "measured", "score": score, **base}
