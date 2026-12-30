"""One background writer for the scan loop.

save_outputs() is slow once the codec is heavy (jxl ~10 s a frame against a
4 minute capture), so the CLI hands the finished frame to this writer and
starts the next capture at once.  One thread, one job at a time, strictly in
submission order: the manifest, the sidecar and scan_report.json are written
by the worker, so the order the scanner produced the frames is the order on
disk.

The queue holds one job.  Submitting a frame while the previous one is still
encoding blocks the caller until the worker picks it up, which is the
backpressure that keeps memory to two frames (one being encoded, one being
captured) rather than the whole strip.

A failure inside a job is remembered and re-raised by close() (and by the
next submit()), so a bad encode stops the run instead of quietly losing a
frame.  The worker never exits on an error: it drains the rest of the queue so
the caller can never block on a dead thread.
"""
import queue
import threading


class OutputWriter:
    def __init__(self, depth=1):
        self._q = queue.Queue(maxsize=depth)
        self._error = None
        # daemon: if the capture loop dies mid-strip the process must not hang
        # waiting for a job that will never be finished; the normal path joins
        # in close() and an error inside a job is re-raised there.
        self._thread = threading.Thread(target=self._run, name="perf4000-writer",
                                        daemon=True)
        self._thread.start()

    def _run(self):
        while True:
            job = self._q.get()
            try:
                if job is None:
                    return
                if self._error is None:
                    job()
            except BaseException as exc:  # noqa: BLE001 - re-raised in close()
                if self._error is None:
                    self._error = exc
            finally:
                self._q.task_done()

    def submit(self, job):
        """Queue a callable.  Blocks while the writer is still busy."""
        if self._error is not None:
            raise self._error
        self._q.put(job)

    @property
    def error(self):
        return self._error

    def close(self):
        """Wait for every queued job, then raise the first failure if any."""
        self._q.put(None)
        self._thread.join()
        if self._error is not None:
            exc = self._error
            self._error = None
            raise exc

    def abort(self):
        """Stop after the job in hand, discarding the rest, without raising."""
        for _ in range(self._q.qsize()):
            try:
                self._q.get_nowait()
                self._q.task_done()
            except queue.Empty:
                break
        self._q.put(None)
        self._thread.join()
