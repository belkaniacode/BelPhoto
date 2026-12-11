"""Bounded background decoding, independent of GTK and any event loop."""

from __future__ import annotations

import threading
from pathlib import Path

from .logging_conf import get_logger

log = get_logger(__name__)


class _LoadRequest:
    """A joinable request; coalesced requests finish without being decoded."""

    def __init__(self, work):
        self._work = work
        self._done = threading.Event()

    def join(self, timeout=None):
        self._done.wait(timeout)

    def is_alive(self):
        return not self._done.is_set()

    def _finish(self):
        self._work = None
        self._done.set()


class _LatestWorkers:
    """At most max_workers running jobs and one replaceable pending job."""

    def __init__(self, max_workers):
        if not isinstance(max_workers, int) or max_workers < 1:
            raise ValueError("max_workers must be a positive integer")
        self._max_workers = max_workers
        self._lock = threading.Lock()
        self._workers = set()
        self._pending = None
        self._closed = False

    def submit(self, work):
        with self._lock:
            if self._closed:
                return None
            job = _LoadRequest(work)
            if len(self._workers) < self._max_workers:
                worker = threading.Thread(
                    target=self._run, args=(job,), daemon=True,
                    name="belphoto-image-loader",
                )
                self._workers.add(worker)
                try:
                    worker.start()
                except Exception:
                    self._workers.remove(worker)
                    job._finish()
                    raise
            else:
                if self._pending is not None:
                    self._pending._finish()
                self._pending = job
            return job

    def _run(self, job):
        while True:
            try:
                job._work()
            except Exception:
                log.exception("[image-loader] background job failed")
            finally:
                job._finish()
            with self._lock:
                if self._closed or self._pending is None:
                    self._workers.remove(threading.current_thread())
                    return
                job = self._pending
                self._pending = None

    def cancel_pending(self):
        with self._lock:
            if self._pending is not None:
                self._pending._finish()
                self._pending = None

    def close(self):
        with self._lock:
            self._closed = True
            if self._pending is not None:
                self._pending._finish()
                self._pending = None


class AsyncImageLoader:
    """Deliver only the newest request via ``dispatch(callable)``.

    ``loader(Path)`` runs on at most ``max_workers`` daemon threads (default 2).
    When all workers are busy, only the newest pending request is retained.
    The callback receives ``(path, pixbuf, error)`` on the dispatcher's thread;
    errors are exception objects, with pixbuf set to None.

    cancel() and close() invalidate even already-dispatched callbacks. They do
    not wait for, or interrupt, decoders already running. A closed loader rejects
    new requests with RuntimeError. No GTK objects are accessed by this module.
    """

    def __init__(self, loader, dispatch, *, max_workers=2):
        self._loader = loader
        self._dispatch = dispatch
        self._pool = _LatestWorkers(max_workers)
        self._lock = threading.RLock()
        self._generation = 0
        self._closed = False
        self._ready = None

    def request(self, path: Path | str, callback) -> int:
        path = Path(path)
        with self._lock:
            if self._closed:
                raise RuntimeError("image loader is closed")
            self._generation += 1
            generation = self._generation
            self._ready = None
            self._pool.submit(lambda: self._load(path, callback, generation))
            return generation

    def _load(self, path, callback, generation):
        pixbuf, error = None, None
        try:
            pixbuf = self._loader(path)
        except Exception as exc:
            error = exc
        with self._lock:
            if self._closed or generation != self._generation:
                return
            self._ready = (path, pixbuf, error, callback)
        try:
            # The queued closure holds no pixbuf: invalidation releases _ready.
            self._dispatch(lambda: self._deliver(generation))
        except Exception:
            with self._lock:
                if generation == self._generation:
                    self._ready = None
            log.exception("[image-loader] dispatch failed")

    def _deliver(self, generation):
        # Serialize invalidation with callback entry, including from other threads.
        with self._lock:
            if (self._closed or generation != self._generation
                    or self._ready is None):
                return False
            path, pixbuf, error, callback = self._ready
            self._ready = None
            callback(path, pixbuf, error)
        return False  # GLib.idle_add must not repeat this callback.

    def cancel(self) -> None:
        with self._lock:
            self._generation += 1
            self._ready = None
            self._pool.cancel_pending()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._generation += 1
            self._ready = None
            self._pool.close()
