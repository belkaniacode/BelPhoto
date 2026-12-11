"""Bounded background prefetch with a consuming, byte-limited LRU cache.

No UI objects are accessed here. Running decoders cannot be interrupted, but
close() discards their results and releases all cached/pending resources.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

from .async_loader import _LatestWorkers
from .logging_conf import get_logger

log = get_logger(__name__)


def _pixbuf_bytes(pixbuf) -> int:
    """Measure real pixbuf storage; unknown test doubles count only as entries."""
    try:
        size = int(pixbuf.get_byte_length())
        if size >= 0:
            return size
    except (AttributeError, TypeError, ValueError, OverflowError, RuntimeError):
        pass
    try:
        return max(0, int(pixbuf.get_rowstride()) * int(pixbuf.get_height()))
    except (AttributeError, TypeError, ValueError, OverflowError, RuntimeError):
        return 0


class PixbufCache:
    """LRU cache with at most two concurrent decoders by default.

    request() returns a joinable request handle (or None for duplicates/closed).
    join() also completes if a queued request is superseded or closed. Only the
    latest queued request is retained while all workers are busy. take() consumes
    a cached image. Both max_entries and max_bytes bound retained results; a
    single image larger than max_bytes is never cached. Objects without pixbuf
    size methods are still bounded by max_entries.
    """

    def __init__(
        self, loader, max_entries: int = 2, *,
        max_bytes: int = 128 * 1024 * 1024, max_workers: int = 2,
    ) -> None:
        if not isinstance(max_entries, int) or max_entries < 0:
            raise ValueError("max_entries must be a nonnegative integer")
        if not isinstance(max_bytes, int) or max_bytes < 0:
            raise ValueError("max_bytes must be a nonnegative integer")
        self._loader = loader
        self._max = max_entries
        self._max_bytes = max_bytes
        self._bytes = 0
        self._cache: OrderedDict[Path, object] = OrderedDict()
        self._sizes: dict[Path, int] = {}
        self._orders: dict[Path, int] = {}
        self._sequence = 0
        self._pending = {}
        self._lock = threading.Lock()
        self._closed = False
        self._pool = _LatestWorkers(max_workers)

    def take(self, path: Path | str):
        """Consume a cached pixbuf, or return None if it is not ready."""
        path = Path(path)
        with self._lock:
            pixbuf = self._cache.pop(path, None)
            self._bytes -= self._sizes.pop(path, 0)
            self._orders.pop(path, None)
        return pixbuf

    def request(self, path: Path | str):
        """Start/queue prefetch; return a joinable handle or None."""
        path = Path(path)
        with self._lock:
            if self._closed:
                return None
            self._pending = {
                p: job for p, job in self._pending.items() if job.is_alive()
            }
            if path in self._cache or path in self._pending:
                return None
            self._sequence += 1
            sequence = self._sequence
            job = self._pool.submit(lambda: self._work(path, sequence))
            self._pending[path] = job
            return job

    def _work(self, path: Path, sequence: int) -> None:
        try:
            pixbuf = self._loader(path)
            size = _pixbuf_bytes(pixbuf)
        except Exception as exc:
            log.warning("[prefetch] failed to load %s: %s", path, exc)
            with self._lock:
                self._pending.pop(path, None)
            return
        with self._lock:
            self._pending.pop(path, None)
            if self._closed or self._max == 0 or size > self._max_bytes:
                return
            self._cache[path] = pixbuf
            self._sizes[path] = size
            self._orders[path] = sequence
            self._bytes += size
            # Request recency, not decoder completion order, determines eviction.
            self._cache = OrderedDict(
                sorted(self._cache.items(), key=lambda item: self._orders[item[0]])
            )
            while len(self._cache) > self._max or self._bytes > self._max_bytes:
                old, _ = self._cache.popitem(last=False)
                self._bytes -= self._sizes.pop(old)
                self._orders.pop(old)

    def close(self) -> None:
        """Discard queued/cached images without waiting for active decoders."""
        with self._lock:
            self._closed = True
            self._pool.close()
            self._pending.clear()
            self._cache.clear()
            self._sizes.clear()
            self._orders.clear()
            self._bytes = 0
