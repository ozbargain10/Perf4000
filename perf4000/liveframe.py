"""The frame being scanned, filling in as the scanner reads it.

The nkscan fork's ``Session.scan_frame(live=...)`` hands a callback the feed
columns as the decoder unscrambles them.  The CLI's callback is a `Sink` here:
each new band of columns is averaged down to a display-sized RGB8 canvas,
written into a file under /dev/shm, and a header says how much of it is real.
The GTK window maps that file on its own timer and paints the canvas in the
strip pane, so the picture fills from left to right while the frame is scanned.

What it shows is the RAW scan: the sensor's own numbers before deband, dust
removal, GEM, ROC or the negative conversion.  A negative therefore looks
orange and reversed - which is what the scanner sees.  ``Show as positive`` in
the pane inverts it for a rough look at the end result; it is a display toggle
only, and nothing it does reaches a saved file.

The file is a fixed 64-byte header followed by the canvas:

    magic "P4LIVE01" | seq u64 | time f64 | rows u32 | cols u32 |
    canvas width u32 | canvas height u32 | columns filled u32 | state u32

`time` is the unix time of the last feed, so a reader can ignore a canvas that
no scan is feeding any more (mmap writes do not move the file's mtime).
"""
from __future__ import annotations

import mmap
import struct
import sys
import time
from pathlib import Path

import numpy as np

from . import env as _env

DEFAULT_PATH = _env.runtime_path("LIVE", "/dev/shm/perf4000-live.bin")
if not DEFAULT_PATH.parent.is_dir():
    # /dev/shm is tmpfs on any normal Linux; /tmp is the fallback for the rest
    DEFAULT_PATH = _env.runtime_path("LIVE", "/tmp/perf4000-live.bin")

MAGIC = b"P4LIVE01"
HEADER_SIZE = 64
_FMT = "<8sQdIIIIII"
_HEADER_LEN = struct.calcsize(_FMT)
STATE_SCANNING = 1

# The canvas is averaged down to at most this: a 4000 dpi frame is 5917 x 3946,
# so this is about a sixth in each direction - more than a 1000 px pane shows.
MAX_WIDTH = 900
MAX_HEIGHT = 700


def _per_pixel(length: int, limit: int) -> int:
    """Raw samples that make up one canvas pixel: at least 1, and whole."""
    return max(1, -(-length // limit))


def _to_u8(values: np.ndarray) -> np.ndarray:
    """Linear 16-bit sensor values as display bytes (rough sRGB gamma)."""
    v = np.clip(values / 65535.0, 0.0, 1.0)
    return np.rint((v ** (1.0 / 2.2)) * 255.0).astype(np.uint8)


def _down_columns(rgb, disp_h, ky):
    """Average `rgb` (rows, width, 3) down the sensor rows, `ky` at a time.

    The row count is rarely a multiple of `ky` (3946 rows at 6 to a canvas row
    leaves 4 over), so the last canvas row averages only the rows that exist
    instead of being dropped or padded into the mean.
    """
    rows, width, _ = rgb.shape
    full = disp_h * ky
    if rows == full:
        return (rgb.astype(np.float32)
                .reshape(disp_h, ky, width, 3).mean(axis=1))
    ext = np.zeros((full, width, 3), np.float32)
    ext[:rows] = rgb
    sums = ext.reshape(disp_h, ky, width, 3).sum(axis=1)
    counts = np.full(disp_h, ky, np.float32)
    counts[-1] = rows - (disp_h - 1) * ky
    return sums / counts[:, None, None]


def _planes_to_rgb(bands, rows, width):
    """The band's planes as one (rows, width, 3) uint16 array.

    A scan of a negative carries red, green and blue.  A greyscale scan
    (NeutralGray) carries one plane, repeated across the three channels.
    """
    rgb = [bands.get(k) for k in ("red", "green", "blue")]
    if all(a is not None for a in rgb):
        return np.stack(rgb, axis=-1).astype(np.uint16)
    plane = next(iter(bands.values()))
    return np.repeat(plane[:, :, None], 3, axis=2).astype(np.uint16)


class Sink:
    """The CLI end: the `live` callback ``scan_frame`` is given."""

    def __init__(self, path=None, max_width=MAX_WIDTH, max_height=MAX_HEIGHT):
        self.path = Path(path) if path else DEFAULT_PATH
        self.max_width = max_width
        self.max_height = max_height
        self._file = None
        self._mm = None
        self._view = None
        self._seq = 0
        self._shape = None          # (rows, cols) of the pass being written
        self._kx = self._ky = 1
        self._disp_w = self._disp_h = 0
        self._acc = None
        self._count = None
        self._filled = 0
        self.error = None          # first thing that went wrong, if anything did

    # -- the callback --------------------------------------------------
    def __call__(self, columns, cols, bands):
        """nkscan `live(columns, cols, bands)`: feed it, never raise at it."""
        try:
            self.feed(columns, cols, bands)
        except Exception as exc:  # noqa: BLE001 - a broken preview must not fail a scan
            # recorded once so a silent preview can be explained afterwards,
            # and the pass goes on: the scan is the job, the picture is not
            if self.error is None:
                self.error = f"{type(exc).__name__}: {exc}"
                print(f"live preview: {self.error}", file=sys.stderr)

    # -- feeding ---------------------------------------------------------
    def feed(self, columns, cols, bands):
        if not bands:
            return
        sample = next(iter(bands.values()))
        rows, width = sample.shape
        if (rows, cols) != self._shape:
            self._begin(rows, cols)
        first = columns - width
        if first < 0 or columns > cols:
            return
        if first == 0 and self._filled:
            # the decoder is back at column 0: another pass over the frame
            self._reset_pass()

        rgb = _planes_to_rgb(bands, rows, width)
        block = _down_columns(rgb, self._disp_h, self._ky)

        kx = self._kx
        for d in range(first // kx, (columns - 1) // kx + 1):
            lo = max(first, d * kx) - first
            hi = min(columns, (d + 1) * kx) - first
            if hi <= lo:
                continue
            self._acc[:, d] += block[:, lo:hi].sum(axis=1)
            self._count[d] += hi - lo
            need = min(kx, cols - d * kx)
            if self._count[d] >= need:
                self._view[:, d] = _to_u8(self._acc[:, d] / self._count[d])
                self._filled = max(self._filled, d + 1)
        self._publish()

    def _begin(self, rows, cols):
        """Size the canvas for a pass of (rows, cols) and open the file.

        One factor for both axes: columns and rows are averaged down by the
        SAME integer k, so the canvas keeps the frame's proportions.  Using
        ceil(cols/w) for the columns and ceil(rows/h) for the rows gave two
        different factors (7 and 6 at 4000 dpi) and a live picture squashed
        about 14 % against the frame it was previewing.
        """
        self._shape = (rows, cols)
        k = max(_per_pixel(cols, self.max_width), _per_pixel(rows, self.max_height))
        self._kx = self._ky = k
        self._disp_w = -(-cols // self._kx)
        self._disp_h = -(-rows // self._ky)
        self._open()
        self._reset_pass()

    def _open(self):
        self.close()
        size = HEADER_SIZE + self._disp_w * self._disp_h * 3
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "w+b")
        try:
            f.truncate(size)
            mm = mmap.mmap(f.fileno(), size)
        except OSError:
            f.close()
            raise
        self._file, self._mm = f, mm
        self._view = np.frombuffer(
            mm, np.uint8, count=self._disp_w * self._disp_h * 3,
            offset=HEADER_SIZE).reshape(self._disp_h, self._disp_w, 3)

    def _reset_pass(self):
        self._acc = np.zeros((self._disp_h, self._disp_w, 3), np.float32)
        self._count = np.zeros(self._disp_w, np.int32)
        self._filled = 0
        self._publish()

    def _publish(self):
        self._seq += 1
        struct.pack_into(_FMT, self._mm, 0, MAGIC, self._seq, time.time(),
                         self._shape[0], self._shape[1],
                         self._disp_w, self._disp_h, self._filled, STATE_SCANNING)

    def close(self):
        self._view = None
        if self._mm is not None:
            try:
                self._mm.close()
            except (BufferError, ValueError):
                pass
            self._mm = None
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None


class Reader:
    """The GUI end: whatever canvas the CLI has filled, as a copy."""

    def __init__(self, path=None):
        self.path = Path(path) if path else DEFAULT_PATH

    def read(self, max_age=15.0):
        """(canvas, columns filled) or None.

        The canvas is the whole display area as a copy, zeros where the scan
        has not reached yet, so a pane can show it at a fixed geometry while it
        fills.  A canvas nobody has fed for `max_age` seconds is stale: the
        pass that wrote it is over, whatever the file still holds.

        The window only polls this while the progress record says a scan,
        preview or measure is running, so the age limit is a guard against a
        dead writer, not a flicker timer: the writer feeds a band every few
        seconds at 1000 dpi, and a 2 s limit blanked the pane back to its
        "measuring ..." text between bands.
        """
        try:
            f = open(self.path, "rb")
        except OSError:
            return None
        mm = None
        try:
            head = f.read(HEADER_SIZE)
            if len(head) < _HEADER_LEN:
                return None
            magic, _seq, t, rows, cols, dw, dh, filled, state = struct.unpack(
                _FMT, head[:_HEADER_LEN])
            if magic != MAGIC or state != STATE_SCANNING or not dw or not dh:
                return None
            if time.time() - t > max_age:
                return None
            size = HEADER_SIZE + dw * dh * 3
            if f.seek(0, 2) < size:
                return None
            f.seek(0)
            mm = mmap.mmap(f.fileno(), size, access=mmap.ACCESS_READ)
            arr = np.frombuffer(mm, np.uint8, count=dw * dh * 3,
                                offset=HEADER_SIZE).reshape(dh, dw, 3)
            return np.array(arr), int(filled)
        except (OSError, ValueError, struct.error):
            return None
        finally:
            if mm is not None:
                try:
                    mm.close()
                except (BufferError, ValueError):
                    pass
            f.close()


def callback(args=None, path=None):
    """A `live` callback for `scan_frame`, or None when the run did not ask.

    Live preview is opt-in: ``--live`` on the command line (the window passes
    it), so a plain terminal scan pays nothing for a canvas nobody reads.
    """
    if args is not None and not getattr(args, "live", False):
        return None
    sink = Sink(path=path)
    _SINKS.append(sink)
    return sink


# keep the sink (and so its mmap) alive for as long as the process runs: the
# callback itself is held by Rust only for the duration of one scan_frame call
_SINKS = []
