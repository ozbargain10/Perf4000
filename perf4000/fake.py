"""A simulated LS-4000: the nkscan API with no scanner attached.

Set PERF4000_FAKE=1 (or NKFILM_FAKE=1) (or swap `session.nkscan` for this module, as the tests do)
and preview, measure, scan, auto, eject all run against a synthetic six-frame
strip in memory.  It exists so the CLI, the GUI and the whole test suite can be
exercised without powering the unit on - the same idea as OpenCoolScan's
`ocs --sim`.

What it simulates, because our code branches on it:
  - a strip of six frames with real margins on the thumbnail (lead 1.5 mm,
    trail 0.75 mm), one over-exposed frame whose margins cannot be measured,
    and one blank frame;
  - an exposure response: the picture radiance is clipped at the sensor's
    white unless the exposure is low enough, so the clip guard and HDR
    bracketing have something real to act on;
  - an infrared plane with dust specks and a little red-channel crosstalk,
    so ICE and its calibration can be tested;
  - eject() unloads the film for the rest of the process.
"""
from __future__ import annotations

import json
import math
import os

import numpy as np

IS_FAKE = True

ADDR_PER_MM = 4000.0 / 25.4          # address units are the 4000 dpi pixel
FULL_DPI = 4000
FRAMES_DEFAULT = 6
FEED_MM = 37.8                        # the window on the LS-4000 + SA-21
HEIGHT_MM = 25.0
THUMB_COLS_PER_FRAME = 96
THUMB_ROWS = 96
LEAD_COLS = 4                         # 4 * 0.375 mm = 1.5 mm
TRAIL_COLS = 2                        # 2 * 0.375 mm = 0.75 mm
METER_EXPOSURE = 1000                 # 10 ns units, the fake's metered value

_STATE = {"media": True, "ejected": False}


def reset(media: bool = True):
    """Back to a loaded strip (tests call this between cases)."""
    _STATE["media"] = media
    _STATE["ejected"] = False


def _frames_count() -> int:
    from . import env as _env
    return int(_env.get("FAKE_FRAMES", FRAMES_DEFAULT))


def _feed_units() -> int:
    return int(round(FEED_MM * ADDR_PER_MM))


def _height_units() -> int:
    return int(round(HEIGHT_MM * ADDR_PER_MM))


def _frame_rects():
    step = _feed_units()
    h = _height_units()
    return [(i * step, 0, i * step + step, h) for i in range(_frames_count())]


def _strip_span():
    rects = _frame_rects()
    return rects[0][0], rects[-1][2]


class Device:
    def __init__(self, location="fake:0", name="Nikon LS-4000 ED (simulated)"):
        self.location = location
        self.name = name

    def __repr__(self):
        return f"Device({self.location!r}, {self.name!r})"


def list_devices():
    from . import env as _env
    if _env.get("FAKE_NODEVICE"):
        return []
    return [Device()]


class Capabilities:
    vendor = "Nikon"
    product = "LS-4000 ED (simulated)"
    revision = "1.10"
    model = "LS-4000 ED"
    x_dpi_range = (90, 4000)
    y_dpi_range = (90, 4000)
    optical_dpi = 4000
    max_frames = 6
    thumbnail_dpi = (96, 96)
    focus_range = (0, 2000)
    max_samples = 16
    framing = "perforation"
    thumbnail = True
    film_format = "135"
    film_formats = ["135"]
    multi_line = False
    eject = True
    autofocus = True
    hardware_metering = True
    interleavings = ["line_without_distance"]

    @staticmethod
    def locks_white_balance(film):
        return film in ("negative", "neg")


class Discovery:
    def __init__(self, frames, thumbnail, column_addresses, row_addresses,
                 addresses_per_column, cache):
        self.frames = frames
        self.thumbnail = thumbnail
        self.column_addresses = column_addresses
        self.row_addresses = row_addresses
        self.addresses_per_column = addresses_per_column
        self.contrast = 0.9
        self.thumbnail_complete = True
        self.thumbnail_blocks = 12
        self.base_density = (0.25, 0.45, 0.7)
        self.cache = cache


class ScanResult:
    def __init__(self, colors, ir, dpi, rows, cols, exposures, cleaned=None,
                 complete=True, blocks=8, focused="ok", focus_position=1000):
        self.colors = colors
        self.ir = ir
        self.dpi = dpi
        self.rows = rows
        self.cols = cols
        self.exposures = exposures
        self.cleaned = cleaned
        self.complete = complete
        self.blocks = blocks
        self.focused = focused
        self.focus_position = focus_position


class ScannerError(RuntimeError):
    pass


class DeviceBusy(ScannerError):
    pass


class DeviceNotFound(ScannerError):
    pass


class MediaError(ScannerError):
    pass


class ScanCancelled(ScannerError):
    pass


class TransientError(ScannerError):
    pass


class TransportError(TransientError):
    pass


class UnsupportedError(ScannerError):
    pass


def init_logging(level=None, path=None):
    return None


# ------------------------------------------------------------------ picture
def _is_overexposed(i: int, count: int) -> bool:
    return count >= 5 and i == 4


def _is_blank(i: int, count: int) -> bool:
    return count >= 6 and i == 5


def _thumb_columns(frame_index: int, count: int) -> np.ndarray:
    """Column profile (0..16383) for one frame of the thumbnail."""
    n = THUMB_COLS_PER_FRAME
    if _is_blank(frame_index, count):
        return np.full(n, 14000.0, dtype=np.float32)      # clear film only
    if _is_overexposed(frame_index, count):
        # the picture is as bright as the rebate: no step to measure
        return np.linspace(11000.0, 15000.0, n).astype(np.float32)
    prof = np.full(n, 3000.0, dtype=np.float32)           # the picture: dark
    prof[LEAD_COLS:n - TRAIL_COLS] = np.linspace(1800, 5200, n - LEAD_COLS - TRAIL_COLS)
    prof[:LEAD_COLS] = 14000.0                             # clear film base (lead)
    prof[n - TRAIL_COLS:] = 14000.0                        # clear film base (trail)
    return prof


def _thumbnail():
    count = _frames_count()
    n = THUMB_COLS_PER_FRAME
    rows = THUMB_ROWS
    rng = np.random.default_rng(12345)
    strip = np.zeros((rows, n * count), dtype=np.float32)
    for i in range(count):
        prof = _thumb_columns(i, count)
        shade = np.ones(rows, dtype=np.float32)
        # the sprocket rebate at the top and bottom rows of the film
        shade[:6] = 0.55
        shade[-6:] = 0.55
        tile = np.outer(shade, prof)
        noise = 0.001 if _is_blank(i, count) else 0.03
        tile = tile * (1.0 + noise * rng.standard_normal(tile.shape))
        strip[:, i * n:(i + 1) * n] = tile
    arr = np.clip(strip, 0, 16383).astype(np.uint16)
    return {"red": arr, "green": arr.copy(), "blue": arr.copy()}


def _addresses():
    count = _frames_count()
    ncols = THUMB_COLS_PER_FRAME * count
    lo, hi = _strip_span()
    column_addresses = [int(round(lo + (hi - lo) * i / max(1, ncols - 1))) for i in range(ncols)]
    h = _height_units()
    row_addresses = [int(round(h - h * i / max(1, THUMB_ROWS - 1))) for i in range(THUMB_ROWS)]
    return column_addresses, row_addresses


def _cache_bytes() -> bytes:
    lo, hi = _strip_span()
    return json.dumps({"strip": [lo, hi], "frames": _frame_rects()}).encode()


# ------------------------------------------------------------------ content
# lead and trail as a fraction of the 37.8 mm window (from the thumbnail bands)
_MM_PER_THUMB_COL = FEED_MM / THUMB_COLS_PER_FRAME
LEAD_MM = LEAD_COLS * _MM_PER_THUMB_COL
TRAIL_MM = TRAIL_COLS * _MM_PER_THUMB_COL


def _radiance(rect, dpi):
    """The picture as sensor radiance in 0..~1.5 (1.0 = the meter's target).

    The window is 37.8 mm: a clear-film lead band, the 36 mm picture, a clear
    trail band - the same margins the thumbnail shows, so the low-dpi measure
    pass has the steps it looks for.
    """
    top, left, bottom, right = (int(v) for v in rect)
    idx = top // max(1, _feed_units())
    count = _frames_count()
    scale = dpi / FULL_DPI
    cols = max(1, int(round((bottom - top) * scale)))
    rows = max(1, int(round((right - left) * scale)))
    rng = np.random.default_rng((top // 9973) + 17)
    y = np.linspace(0.0, 1.0, rows, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, cols, dtype=np.float32)[None, :]
    base = 0.35 + 0.25 * np.sin(6.0 * x + 2.0 * y) + 0.1 * np.cos(11.0 * y)
    field = np.empty((rows, cols, 3), dtype=np.float32)
    for c, k in enumerate((1.0, 0.92, 1.05)):
        field[..., c] = np.clip(base * k, 0.02, None)
    # the hot region: ~4% of the frame above the meter target, so the metered
    # exposure clips it (the clip guard / HDR bracket have work to do)
    hot = (x > 0.55) & (x < 0.75) & (y > 0.2) & (y < 0.5)
    field[hot, :] = 1.35
    # clear film base: the lead and trail bands inside the window
    xcol = np.linspace(0.0, 1.0, cols, dtype=np.float32)
    band = np.zeros(cols, dtype=bool)
    band |= xcol < (LEAD_MM / FEED_MM)
    band |= xcol > 1.0 - (TRAIL_MM / FEED_MM)
    field[:, band, :] = 1.0
    if _is_overexposed(idx, count):
        # an over-exposed frame: everything above the meter's target
        field = field * 2.2
    elif _is_blank(idx, count):
        # clear film fills the window: flat, no picture, no margins
        field[:] = 1.0
    field *= (1.0 + 0.02 * rng.standard_normal(field.shape)).astype(np.float32)
    return np.clip(field, 0.0, 4.0)


def _exposed(field, factor):
    """What the CCD reads for a radiance field at `factor` times the target."""
    v = field * (0.8 * factor)
    return np.clip(np.rint(v * 65535.0), 0, 65535).astype(np.uint16)


def _infrared(rows, cols, red, seed):
    rng = np.random.default_rng(seed + 5)
    base = np.full((rows, cols), 42000.0, dtype=np.float32)
    base *= (1.0 + 0.01 * rng.standard_normal((rows, cols))).astype(np.float32)
    # red-channel crosstalk the ICE calibration is meant to remove
    base += 0.17 * red.astype(np.float32)
    # dust specks: small dark spots in the IR plane
    for _ in range(6):
        y = int(rng.integers(2, max(3, rows - 2)))
        x = int(rng.integers(2, max(3, cols - 2)))
        base[y:y + 2, x:x + 2] *= 0.15
    return np.clip(np.rint(base), 0, 65535).astype(np.uint16)


def _feed_live(live, cols, colors):
    """Hand the `live` callback the frame in bands, as the decoder fills it."""
    pieces = 4
    edges = [round(cols * i / pieces) for i in range(pieces + 1)]
    for i in range(pieces):
        a, b = edges[i], edges[i + 1]
        if b <= a:
            continue
        bands = {k: v[:, a:b] for k, v in colors.items()}
        live(b, cols, bands)


# ------------------------------------------------------------------ session
class Session:
    def __init__(self):
        self._caps = Capabilities()
        self._closed = False
        self._media = _STATE["media"]

    @staticmethod
    def open(_device=None):
        return Session()

    @property
    def capabilities(self):
        """A getter on the bindings, like nkscan's."""
        return self._caps

    def media_loaded(self):
        return bool(self._media)

    def stage(self):
        if not self._media:
            raise MediaError("no film loaded")
        return None

    def load(self):
        self._media = True
        return True

    def eject(self):
        self._media = False
        _STATE["media"] = False
        _STATE["ejected"] = True
        return True

    def close(self):
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.close()

    def medium_changes(self):
        return 0

    def nikon_profile(self, film):
        return None

    # ---------------------------------------------------------- discovery
    def discover_frames(self, format=None, film=None, progress=None, live=None):
        if not self._media:
            raise MediaError("no film loaded")
        thumb = _thumbnail()
        if progress:
            for i in range(4):
                if progress("thumbnail", 0, i + 1, 4) is False:
                    raise ScanCancelled("cancelled by progress callback")
        if live is not None:
            _feed_live(live, thumb["red"].shape[1], thumb)
        cols, rows = _addresses()
        return Discovery(_frame_rects(), thumb, cols, rows, None, _cache_bytes())

    def resume_frames(self, cache, format=None, film=None):
        try:
            state = json.loads(bytes(cache).decode())
        except Exception:  # noqa: BLE001
            return None
        lo, hi = _strip_span()
        if state.get("strip") != [lo, hi]:
            return None
        cols, rows = _addresses()
        return Discovery([tuple(r) for r in state["frames"]], _thumbnail(), cols, rows,
                          None, _cache_bytes())

    # ------------------------------------------------------------- scan
    def _progress_steps(self, progress, dpi, passes=1):
        if not progress:
            return
        total = 1000
        for i in range(10):
            if progress("scan", 0, int((i + 1) * total / 10), total) is False:
                raise ScanCancelled("cancelled by progress callback")

    def meter_frame(self, frame, infrared=False, film=None, format=None,
                    base_density=None, lock_white_balance=None, progress=None,
                    meter_area=None):
        if not self._media:
            raise MediaError("no film loaded")
        out = {"red": METER_EXPOSURE, "green": METER_EXPOSURE, "blue": METER_EXPOSURE}
        if infrared:
            out["ir"] = METER_EXPOSURE
        return out

    def focus_frame(self, frame, focus=None):
        return ("ok", 1000)

    def autofocus(self, x, y, color=None):
        return None

    def focus_to(self, position):
        return None

    def focus_position(self):
        return 1000

    def calibrate(self):
        if self._media:
            raise MediaError("film or holder is loaded")
        return None

    def scan_frame(self, frame, dpi=None, samples=1, superfine=False, infrared=False,
                   clean=False, film=None, format=None, base_density=None,
                   lock_white_balance=None, exposures=None, focus=None, progress=None,
                   meter_area=None, deband=True, live=None):
        if not self._media:
            raise MediaError("no film loaded")
        dpi = int(dpi or FULL_DPI)
        self._progress_steps(progress, dpi)
        top = int(frame[0])
        field = _radiance(frame, dpi)
        rows, cols = field.shape[:2]
        exp = dict(exposures) if exposures else None
        if exp:
            # the caller set the exposure: scale by exposure / metered
            factor_rgb = float(exp.get("red", METER_EXPOSURE)) / METER_EXPOSURE
        else:
            factor_rgb = 1.0
            exp = {"red": METER_EXPOSURE, "green": METER_EXPOSURE, "blue": METER_EXPOSURE}
        colors = {}
        for c, name in enumerate(("red", "green", "blue")):
            f = factor_rgb
            if exp and name in exp and exp.get("red") and name != "red":
                # per-channel exposure relative to red
                f = factor_rgb * (float(exp[name]) / float(exp.get("red", METER_EXPOSURE)))
            colors[name] = _exposed(field[..., c], f)
        ir = None
        if infrared or clean:
            ir = _infrared(rows, cols, colors["red"], top // 9973)
            exp.setdefault("ir", int(METER_EXPOSURE * factor_rgb))
        if live is not None:
            _feed_live(live, cols, colors)
        return ScanResult(colors, ir, dpi, rows, cols, exp, cleaned=None, complete=True)
