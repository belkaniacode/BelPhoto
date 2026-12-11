"""Тесты belphoto.prefetch (pytest-совместимы; запускаются и unittest).

Запуск: python -m pytest tests/test_prefetch.py -v
    или python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto.prefetch import PixbufCache  # noqa: E402


class PixbufCacheTests(unittest.TestCase):
    def test_take_miss_returns_none(self) -> None:
        cache = PixbufCache(lambda p: object())
        self.assertIsNone(cache.take("/tmp/x.png"))

    def test_request_then_take_hit(self) -> None:
        sentinel = object()
        cache = PixbufCache(lambda p: sentinel)
        t = cache.request("/tmp/a.png")
        self.assertIsNotNone(t)
        t.join(timeout=5)
        self.assertFalse(t.is_alive())
        self.assertIs(cache.take("/tmp/a.png"), sentinel)
        # повторный take — уже пусто (потреблено)
        self.assertIsNone(cache.take("/tmp/a.png"))

    def test_duplicate_request_ignored(self) -> None:
        gate = threading.Event()

        def slow_loader(p):
            gate.wait(timeout=5)
            return object()

        cache = PixbufCache(slow_loader)
        t1 = cache.request("/tmp/a.png")
        t2 = cache.request("/tmp/a.png")
        self.assertIsNone(t2)
        gate.set()
        t1.join(timeout=5)
        self.assertIsNotNone(cache.take("/tmp/a.png"))

    def test_lru_eviction(self) -> None:
        cache = PixbufCache(lambda p: object(), max_entries=2)
        threads = [cache.request(f"/tmp/{i}.png") for i in range(3)]
        for t in threads:
            t.join(timeout=5)
        # самая старая запись вытеснена
        self.assertIsNone(cache.take("/tmp/0.png"))
        self.assertIsNotNone(cache.take("/tmp/1.png"))
        self.assertIsNotNone(cache.take("/tmp/2.png"))

    def test_loader_error_tolerated(self) -> None:
        def bad_loader(p):
            raise RuntimeError("битый файл")

        cache = PixbufCache(bad_loader)
        t = cache.request("/tmp/bad.png")
        t.join(timeout=5)
        self.assertIsNone(cache.take("/tmp/bad.png"))
        # после ошибки путь можно запросить снова
        t2 = cache.request("/tmp/bad.png")
        self.assertIsNotNone(t2)
        t2.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
