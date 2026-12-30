"""Scanner session: one initiator, and recovery from a FireWire link drop.

The LS-4000 gives one initiator at a time: while VueScan (or anything else)
holds it, discovery sees nothing.  The unit also occasionally resets its own
FireWire link; the kernel logs "ORB reply timed out, rcode 0x11" and "failed
to login to LUN 0000", retries six times and then answers DID_BUS_BUSY until
firewire_ohci is reloaded.

Recovery is the sequence that has worked on this host: unload the controller,
reload it, wait ~25 s for the scanner to re-enumerate.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import subprocess
import sys
import time

try:  # pragma: no cover - exercised only when the extension is present
    import nkscan  # type: ignore
except ImportError:  # pragma: no cover
    nkscan = None

try:
    from . import fake as _fake
except Exception:  # noqa: BLE001
    _fake = None

from . import env as _env
if _env.get("FAKE"):  # a simulated scanner, no hardware needed
    nkscan = _fake


def using_fake() -> bool:
    return bool(getattr(nkscan, "IS_FAKE", False))


class MediaError(RuntimeError):
    """Fallback for a driver that does not expose its own MediaError."""


def media_error():
    """The exception classes that mean 'the scanner refused the medium'.

    The real bindings raise nkscan.MediaError and the simulator raises its
    own; both are accepted whichever one is in use, so a CLI run under
    NKFILM_FAKE handles them the same way as the hardware does.
    """
    classes = [MediaError]
    for mod in (nkscan, _fake):
        if mod is None:
            continue
        exc = getattr(mod, "MediaError", None)
        if isinstance(exc, type) and issubclass(exc, BaseException) and exc not in classes:
            classes.append(exc)
    return tuple(classes)


def cancelled_exception():
    """The exception nkscan raises when the progress callback returns False.

    Session::scan_pass_with documents it: a cancelled pass fails with
    Error::Cancelled and the unread remainder is drained by Chunks' Drop, so
    it is the safe mid-frame stop.  Falls back to a local class if the driver
    does not expose one.
    """
    exc = getattr(nkscan, "ScanCancelled", None)
    if exc is not None:
        return exc
    return RuntimeError

# substrings of error messages that mean "the FireWire link went away"
LINK_LOSS_MARKERS = (
    "orb reply timed out",
    "failed to login",
    "did_bus_busy",
    "bus busy",
    "rcode 0x11",
    "no scanner",
    "timed out",
    "timedout",
)


class ScannerBusy(RuntimeError):
    """Another process already holds the single initiator slot."""


class ScannerUnavailable(RuntimeError):
    """No scanner enumerated, or the link is down."""


def vuescan_running() -> bool:
    r = subprocess.run(["pgrep", "-x", "vuescan"], capture_output=True)
    return r.returncode == 0


def looks_like_link_loss(exc) -> bool:
    """True if an exception message reads like a dropped FireWire link."""
    text = str(exc).lower()
    return any(m in text for m in LINK_LOSS_MARKERS)


def reload_firewire(wait_s: float = 25.0):
    """The recovery sequence: unload, reload, wait for re-enumeration."""
    subprocess.run(["sudo", "-n", "modprobe", "-r", "firewire_ohci"], check=False)
    time.sleep(2)
    subprocess.run(["sudo", "-n", "modprobe", "firewire_ohci"], check=False)
    time.sleep(wait_s)


def call_with_recovery(fn, *args, recover: bool = True, reloader=None, **kwargs):
    """Run fn; on a FireWire link-loss failure, reload the controller once and retry."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - classify, then re-raise if not ours
        if not recover or not looks_like_link_loss(exc):
            raise
        print(
            f"FireWire link looks down ({exc}); reloading firewire_ohci and retrying once",
            file=sys.stderr,
        )
        (reloader or reload_firewire)()
        return fn(*args, **kwargs)


def list_devices(recover: bool = True):
    if nkscan is None:
        raise ScannerUnavailable("nkscan is not importable - use the perf4000 venv")
    devices = call_with_recovery(nkscan.list_devices, recover=recover)
    return devices


LOCK_FILE = _env.get("LOCK_FILE", "/tmp/perf4000-scanner.lock")


def _take_lock(wait: float = 0.0):
    """An exclusive lock across processes: the unit allows one initiator.

    Held for as long as the returned fd is open (the kernel drops it when the
    process exits). A second Perf4000 process - a GUI click, a status probe -
    gets ScannerBusy instead of opening the unit under a running scan.

    wait > 0 retries for that many seconds first: a status probe holds the
    lock for a second or so, so a job arriving at that moment waits rather
    than failing. A real scan is minutes, so the wait still ends in ScannerBusy.
    """
    fd = os.open(LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o666)
    deadline = time.monotonic() + max(0.0, wait)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise ScannerBusy(
                    "another Perf4000 process is using the scanner; wait for it to finish"
                ) from None
            time.sleep(0.1)
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    return fd


def is_busy() -> bool:
    """True if another process currently holds the scanner lock."""
    if using_fake():
        return False
    try:
        fd = _take_lock()
    except ScannerBusy:
        return True
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    return False


@contextlib.contextmanager
def hold_lock(wait: float = 0.0):
    """Hold the scanner lock for a whole operation (status probe, scan, ...).

    is_busy() takes and releases the lock, so a caller that checks it and then
    opens the device has a window where another process slips in between.
    cmd_status held exactly that window, and a probe landing in it opened the
    unit mid-pass: the scanner ended the stream early ("end of stream reached",
    a pass of 3960 of 5959 blocks).  Holding the lock from the first check to
    the last SCSI command closes the window.  A status probe therefore either
    gets the lock and finishes in about a second, or is refused and prints
    busy - it never opens the unit while somebody else owns it.
    """
    if using_fake():
        yield None
        return
    fd = _take_lock(wait=wait)
    try:
        yield fd
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


class LockedSession:
    """Passes everything through to the nkscan session, and owns the lock fd."""

    def __init__(self, inner, fd):
        self._inner = inner
        self._fd = fd

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def close(self):
        try:
            self._inner.close()
        finally:
            if self._fd is not None:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                finally:
                    os.close(self._fd)
                    self._fd = None


def open_session(location=None, guard: bool = True, recover: bool = True,
                 lock_held: bool = False):
    """Open the first scanner (or the one at location).

    Refuses to open while VueScan holds the device: one initiator only.
    Also takes an exclusive cross-process lock, so a second Perf4000 process
    cannot open the unit while this one has it.  ``lock_held=True`` means the
    caller already holds it (see hold_lock) and owns the release: flock is per
    open file description, so a second _take_lock would refuse itself.
    """
    if guard and vuescan_running():
        raise ScannerBusy("VueScan is running and holds the only initiator slot; close it first")
    if using_fake():
        # a simulated scanner has no initiator slot to hold: no lock
        return _open_locked(location, recover, None)
    if lock_held:
        return _open_locked(location, recover, None)
    lock = _take_lock(wait=5.0)
    try:
        return _open_locked(location, recover, lock)
    except BaseException:
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)
        raise


def _open_locked(location, recover, lock):
    devices = list_devices(recover=recover)
    if not devices:
        raise ScannerUnavailable("no scanner found (FireWire link down? another program holding it?)")
    if location is None:
        dev = devices[0]
    else:
        dev = next((d for d in devices if d.location == location), None)
        if dev is None:
            raise ScannerUnavailable(
                f"no scanner at {location}; have: {[d.location for d in devices]}"
            )
    inner = call_with_recovery(nkscan.Session.open, dev, recover=recover)
    return LockedSession(inner, lock) if lock is not None else inner


def reload_and_reopen(location=None, guard: bool = True):
    """Recovery path a batch loop can call: reload the controller, reopen."""
    time.sleep(0)
    reload_firewire()
    return open_session(location, guard=guard, recover=False)
