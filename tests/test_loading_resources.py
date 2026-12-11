"""Headless resource/race tests; run with unittest, no pytest dependency."""

from __future__ import annotations

import gc
import queue
import sys
import tempfile
import threading
import time
import types
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto import folder  # noqa: E402
from belphoto.async_loader import AsyncImageLoader  # noqa: E402
from belphoto.prefetch import PixbufCache  # noqa: E402


class FakeIdle:
    def __init__(self):
        self.queue = queue.Queue()

    def __call__(self, callback):
        self.queue.put(callback)

    def next(self):
        return self.queue.get(timeout=3)

    def drain(self):
        while not self.queue.empty():
            callback = self.queue.get_nowait()
            if callback() is not False:
                raise AssertionError("idle callback must be one-shot")


class BlockingLoader:
    def __init__(self):
        self.gate = threading.Event()
        self.started = queue.Queue()
        self.calls = []
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()

    def __call__(self, path):
        with self.lock:
            self.calls.append(path)
            self.active += 1
            self.peak = max(self.peak, self.active)
        self.started.put(path)
        try:
            if not self.gate.wait(5):
                raise AssertionError("test decoder was not released")
            return path.name
        finally:
            with self.lock:
                self.active -= 1


class SizedPixbuf:
    def __init__(self, size):
        self.size = size

    def get_byte_length(self):
        return self.size


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.services = []
        self.gates = []

    def tearDown(self):
        for service in self.services:
            service.close()
        for gate in self.gates:
            gate.set()
        for service in self.services:
            self.wait_idle(service)

    def track(self, service):
        self.services.append(service)
        return service

    def blocking(self):
        loader = BlockingLoader()
        self.gates.append(loader.gate)
        return loader

    def wait_idle(self, service):
        deadline = time.monotonic() + 3
        while True:
            with service._pool._lock:
                workers = list(service._pool._workers)
            if not workers:
                return
            for worker in workers:
                worker.join(max(0, deadline - time.monotonic()))
                self.assertFalse(worker.is_alive(), "decoder worker did not finish")

    def request_cache(self, cache, path):
        job = cache.request(path)
        self.assertIsNotNone(job)
        job.join(3)
        self.assertFalse(job.is_alive())
        return job

    def test_prefetch_bounds_workers_and_coalesces_pending(self):
        loader = self.blocking()
        cache = self.track(PixbufCache(loader, max_entries=10))
        first = cache.request("first.png")
        second = cache.request("second.png")
        self.assertEqual(
            {loader.started.get(timeout=3), loader.started.get(timeout=3)},
            {Path("first.png"), Path("second.png")},
        )
        queued = [cache.request(f"{i}.png") for i in range(100)]
        for job in queued[:-1]:
            job.join(1)
            self.assertFalse(job.is_alive())
        self.assertTrue(queued[-1].is_alive())
        self.assertEqual(loader.active, 2)
        loader.gate.set()
        for job in [first, second, queued[-1]]:
            job.join(3)
            self.assertFalse(job.is_alive())
        self.wait_idle(cache)
        self.assertEqual(loader.peak, 2)
        self.assertEqual(len(loader.calls), 3)
        self.assertEqual(loader.calls[-1], Path("99.png"))
        self.assertEqual(cache.take("99.png"), "99.png")
        self.assertIsNone(cache.take("98.png"))
        # A coalesced path is not left permanently marked pending.
        self.request_cache(cache, "98.png")
        self.assertEqual(cache.take("98.png"), "98.png")

    def test_prefetch_duplicate_running_queued_and_cached(self):
        loader = self.blocking()
        cache = self.track(PixbufCache(loader, max_workers=1))
        first = cache.request("first.png")
        self.assertEqual(loader.started.get(timeout=3), Path("first.png"))
        self.assertIsNone(cache.request("first.png"))
        pending = cache.request("pending.png")
        self.assertIsNone(cache.request("pending.png"))
        loader.gate.set()
        first.join(3)
        pending.join(3)
        self.assertIsNone(cache.request("pending.png"))
        self.assertEqual(cache.take("pending.png"), "pending.png")
        self.assertIsNone(cache.take("pending.png"))

    def test_prefetch_eviction_uses_request_order_not_completion_order(self):
        gate = threading.Event()
        started = threading.Event()
        self.gates.append(gate)

        def load(path):
            if path.name == "old.png":
                started.set()
                if not gate.wait(5):
                    raise AssertionError("old decoder not released")
            return path.name

        cache = self.track(PixbufCache(load, max_entries=2))
        old = cache.request("old.png")
        self.assertTrue(started.wait(3))
        self.request_cache(cache, "new.png")
        self.request_cache(cache, "newest.png")
        gate.set()
        old.join(3)
        self.assertFalse(old.is_alive())
        self.assertIsNone(cache.take("old.png"))
        self.assertEqual(cache.take("new.png"), "new.png")
        self.assertEqual(cache.take("newest.png"), "newest.png")

    def test_prefetch_byte_eviction_and_consumption_accounting(self):
        cache = self.track(PixbufCache(lambda p: SizedPixbuf(6), max_entries=9, max_bytes=10))
        self.request_cache(cache, "1.png")
        self.request_cache(cache, "2.png")
        self.assertIsNone(cache.take("1.png"))
        self.assertEqual(cache._bytes, 6)
        self.assertEqual(cache.take("2.png").size, 6)
        self.assertEqual(cache._bytes, 0)
        self.request_cache(cache, "3.png")
        self.assertIsNotNone(cache.take("3.png"))

    def test_prefetch_exact_budget_oversize_and_zero_limits(self):
        cache = self.track(PixbufCache(lambda p: SizedPixbuf(int(p.stem)), max_bytes=10))
        self.request_cache(cache, "10.png")
        self.assertEqual(cache._bytes, 10)
        self.request_cache(cache, "11.png")
        self.assertIsNone(cache.take("11.png"))
        self.assertIsNotNone(cache.take("10.png"))
        for kwargs in ({"max_entries": 0}, {"max_bytes": 0}):
            disabled = self.track(PixbufCache(lambda p: SizedPixbuf(1), **kwargs))
            self.request_cache(disabled, "1.png")
            self.assertIsNone(disabled.take("1.png"))

    def test_prefetch_rowstride_fallback_and_unknown_objects(self):
        class Rows:
            def get_byte_length(self):
                raise RuntimeError("unsupported")

            def get_rowstride(self):
                return 16

            def get_height(self):
                return 3

        cache = self.track(PixbufCache(lambda p: Rows(), max_bytes=47))
        self.request_cache(cache, "rows.png")
        self.assertIsNone(cache.take("rows.png"))
        cache = self.track(PixbufCache(lambda p: object(), max_entries=2, max_bytes=0))
        for i in range(3):
            self.request_cache(cache, f"{i}.png")
        self.assertIsNone(cache.take("0.png"))
        self.assertIsNotNone(cache.take("1.png"))
        self.assertIsNotNone(cache.take("2.png"))
        self.assertEqual(cache._bytes, 0)

    def test_prefetch_error_allows_retry(self):
        calls = []

        def load(path):
            calls.append(path)
            if len(calls) == 1:
                raise ValueError("decode failed")
            return object()

        cache = self.track(PixbufCache(load))
        self.request_cache(cache, "bad.png")
        self.assertIsNone(cache.take("bad.png"))
        self.request_cache(cache, "bad.png")
        self.assertIsNotNone(cache.take("bad.png"))

    def test_prefetch_close_discards_active_pending_and_cached(self):
        loader = self.blocking()
        cache = self.track(PixbufCache(loader, max_workers=1))
        first = cache.request("active.png")
        self.assertEqual(loader.started.get(timeout=3), Path("active.png"))
        pending = cache.request("pending.png")
        cache.close()
        cache.close()
        pending.join(1)
        self.assertFalse(pending.is_alive())
        self.assertTrue(first.is_alive())
        self.assertIsNone(cache.request("closed.png"))
        loader.gate.set()
        first.join(3)
        self.wait_idle(cache)
        self.assertIsNone(cache.take("active.png"))
        self.assertEqual(loader.calls, [Path("active.png")])
        self.assertEqual(cache._bytes, 0)
        self.assertEqual(cache._pending, {})
        ready = self.track(PixbufCache(lambda p: SizedPixbuf(100)))
        self.request_cache(ready, "cached.png")
        ready.close()
        self.assertIsNone(ready.take("cached.png"))
        self.assertEqual(ready._bytes, 0)

    def test_async_bounds_workers_and_latest_pending(self):
        load = self.blocking()
        idle = FakeIdle()
        received = []
        service = self.track(AsyncImageLoader(load, idle))
        generations = [service.request("a.png", lambda *args: received.append(args))]
        self.assertEqual(load.started.get(timeout=3), Path("a.png"))
        generations.append(service.request("b.png", lambda *args: received.append(args)))
        self.assertEqual(load.started.get(timeout=3), Path("b.png"))
        for i in range(100):
            generations.append(service.request(f"{i}.png", lambda *args: received.append(args)))
        self.assertEqual(generations, sorted(set(generations)))
        self.assertEqual(load.active, 2)
        load.gate.set()
        self.wait_idle(service)
        idle.drain()
        self.assertEqual(load.peak, 2)
        self.assertEqual(load.calls, [Path("a.png"), Path("b.png"), Path("99.png")])
        self.assertEqual(received, [(Path("99.png"), "99.png", None)])

    def test_async_dispatch_queued_after_cancel_still_cannot_deliver(self):
        entered = threading.Event()
        gate = threading.Event()
        self.gates.append(gate)
        idle = FakeIdle()
        results = []

        def dispatch(callback):
            entered.set()
            if not gate.wait(5):
                raise AssertionError("dispatcher not released")
            idle(callback)

        service = self.track(AsyncImageLoader(lambda p: object(), dispatch))
        service.request("old.png", lambda *args: results.append(args))
        self.assertTrue(entered.wait(3))
        service.cancel()
        gate.set()
        self.wait_idle(service)
        self.assertFalse(idle.next()())
        self.assertEqual(results, [])

    def test_async_concurrent_requesters_have_one_latest_result(self):
        load = self.blocking()
        idle = FakeIdle()
        results = []
        requests = []
        lock = threading.Lock()
        service = self.track(AsyncImageLoader(load, idle))
        barrier = threading.Barrier(9)

        def producer(index):
            barrier.wait(timeout=3)
            for i in range(30):
                path = Path(f"{index}-{i}.png")
                generation = service.request(path, lambda *args: results.append(args))
                with lock:
                    requests.append((generation, path))

        threads = [threading.Thread(target=producer, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        barrier.wait(timeout=3)
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(requests), 240)
        self.assertEqual(len({generation for generation, _ in requests}), 240)
        self.assertEqual(load.active, 2)
        load.gate.set()
        self.wait_idle(service)
        idle.drain()
        latest = max(requests)[1]
        self.assertEqual(results, [(latest, latest.name, None)])
        self.assertEqual(load.peak, 2)
        self.assertEqual(len(load.calls), 3)

    def test_async_out_of_order_results_never_replace_latest(self):
        gate = threading.Event()
        started = threading.Event()
        self.gates.append(gate)

        def load(path):
            if path.name == "old.png":
                started.set()
                if not gate.wait(5):
                    raise AssertionError("decoder not released")
            return path.name

        idle = FakeIdle()
        results = []
        service = self.track(AsyncImageLoader(load, idle))
        service.request("old.png", lambda *args: results.append(args))
        self.assertTrue(started.wait(3))
        service.request("new.png", lambda *args: results.append(args))
        self.assertFalse(idle.next()())
        gate.set()
        self.wait_idle(service)
        idle.drain()
        self.assertEqual(results, [(Path("new.png"), "new.png", None)])

    def test_async_idle_queued_before_new_request_is_stale(self):
        idle = FakeIdle()
        results = []
        service = self.track(AsyncImageLoader(lambda p: p.name, idle))
        service.request("old.png", lambda *args: results.append(args))
        stale = idle.next()
        service.request("new.png", lambda *args: results.append(args))
        current = idle.next()
        self.assertFalse(stale())
        self.assertEqual(results, [])
        self.assertFalse(current())
        self.assertFalse(current())
        self.assertEqual(results, [(Path("new.png"), "new.png", None)])

    def test_async_error_delivery_and_recovery(self):
        failure = ValueError("invalid image")

        def load(path):
            if path.name == "bad.png":
                raise failure
            return "loaded"

        idle = FakeIdle()
        results = []
        service = self.track(AsyncImageLoader(load, idle))
        service.request("bad.png", lambda *args: results.append(args))
        self.assertFalse(idle.next()())
        self.assertEqual(results, [(Path("bad.png"), None, failure)])
        service.request("good.png", lambda *args: results.append(args))
        self.assertFalse(idle.next()())
        self.assertEqual(results[-1], (Path("good.png"), "loaded", None))

    def test_async_cancel_and_close_invalidate_queued_idle(self):
        for method in ("cancel", "close"):
            with self.subTest(method=method):
                idle = FakeIdle()
                results = []
                service = self.track(AsyncImageLoader(lambda p: object(), idle))
                generation = service.request("old.png", lambda *args: results.append(args))
                stale = idle.next()
                getattr(service, method)()
                self.assertFalse(stale())
                self.assertEqual(results, [])
                if method == "cancel":
                    newer = service.request("new.png", lambda *args: results.append(args))
                    self.assertGreater(newer, generation)
                    self.assertFalse(idle.next()())
                    self.assertEqual(len(results), 1)
                else:
                    with self.assertRaises(RuntimeError):
                        service.request("closed.png", lambda *args: None)
                    service.close()
                    service.cancel()

    def test_async_cancel_or_close_removes_pending_without_waiting(self):
        for method in ("cancel", "close"):
            with self.subTest(method=method):
                load = self.blocking()
                idle = FakeIdle()
                results = []
                service = self.track(AsyncImageLoader(load, idle, max_workers=1))
                service.request("active.png", lambda *args: results.append(args))
                self.assertEqual(load.started.get(timeout=3), Path("active.png"))
                service.request("pending.png", lambda *args: results.append(args))
                getattr(service, method)()
                self.assertEqual(load.active, 1)
                load.gate.set()
                self.wait_idle(service)
                idle.drain()
                self.assertEqual(results, [])
                self.assertEqual(load.calls, [Path("active.png")])

    def test_async_stale_error_is_not_delivered(self):
        idle = FakeIdle()
        results = []

        def load(path):
            raise ValueError("bad")

        service = self.track(AsyncImageLoader(load, idle))
        service.request("bad.png", lambda *args: results.append(args))
        stale = idle.next()
        service.cancel()
        self.assertFalse(stale())
        self.assertEqual(results, [])

    def test_async_dispatch_failure_does_not_strand_worker(self):
        results = []
        attempts = []
        idle = FakeIdle()

        def dispatch(callback):
            attempts.append(callback)
            if len(attempts) == 1:
                raise RuntimeError("dispatcher unavailable")
            return idle(callback)

        service = self.track(AsyncImageLoader(lambda p: "loaded", dispatch, max_workers=1))
        service.request("first.png", lambda *args: results.append(args))
        self.wait_idle(service)
        self.assertIsNone(service._ready)
        service.request("second.png", lambda *args: results.append(args))
        self.assertFalse(idle.next()())
        self.assertEqual(results, [(Path("second.png"), "loaded", None)])

    def test_async_dispatch_runs_callback_on_draining_thread(self):
        idle = FakeIdle()
        decode_threads = []
        callback_threads = []

        def load(path):
            decode_threads.append(threading.get_ident())
            return object()

        service = self.track(AsyncImageLoader(load, idle))
        service.request("image.png", lambda *args: callback_threads.append(threading.get_ident()))
        self.assertFalse(idle.next()())
        self.assertEqual(callback_threads, [threading.get_ident()])
        self.assertNotEqual(decode_threads, callback_threads)

    def test_async_callback_can_request_cancel_and_close_reentrantly(self):
        idle = FakeIdle()
        results = []
        service = self.track(AsyncImageLoader(lambda p: p.name, idle))

        def callback(*args):
            results.append(args)
            service.cancel()
            service.request("second.png", second)

        def second(*args):
            results.append(args)
            service.close()

        service.request("first.png", callback)
        self.assertFalse(idle.next()())
        self.assertFalse(idle.next()())
        self.assertEqual([item[0] for item in results], [Path("first.png"), Path("second.png")])

    def test_async_idle_does_not_retain_invalidated_pixbuf(self):
        idle = FakeIdle()
        refs = []

        def load(path):
            image = SizedPixbuf(100)
            refs.append(weakref.ref(image))
            return image

        service = self.track(AsyncImageLoader(load, idle))
        service.request("image.png", lambda *args: None)
        stale = idle.next()
        self.wait_idle(service)
        self.assertIsNotNone(refs[0]())
        service.cancel()
        gc.collect()
        self.assertIsNone(refs[0]())
        self.assertFalse(stale())

    def test_invalid_resource_limits(self):
        for limit in (0, -1, 1.5):
            with self.assertRaises(ValueError):
                AsyncImageLoader(lambda p: None, lambda f: None, max_workers=limit)
            with self.assertRaises(ValueError):
                PixbufCache(lambda p: None, max_workers=limit)
        for kwargs in ({"max_entries": -1}, {"max_bytes": -1}):
            with self.assertRaises(ValueError):
                PixbufCache(lambda p: None, **kwargs)


class NaturalFolderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        folder._CACHE.clear()
        self.addCleanup(folder._CACHE.clear)

    def touch(self, *names):
        for name in names:
            (self.directory / name).write_bytes(b"image")

    def test_natural_sort_and_neighbors(self):
        self.touch("10.png", "2.png", "1.png")
        self.assertEqual([p.name for p in folder.list_images(self.directory)], ["1.png", "2.png", "10.png"])
        self.assertEqual(
            folder.neighbors(self.directory / "2.png"),
            (1, 3, self.directory / "1.png", self.directory / "10.png"),
        )

    def test_multiple_numeric_runs_case_and_zero_ties(self):
        self.touch("img10part2.png", "img2part10.png", "img2part2.png", "Img2part2.png", "img02part2.png")
        self.assertEqual(
            [p.name for p in folder.list_images(self.directory)],
            ["Img2part2.png", "img02part2.png", "img2part2.png", "img2part10.png", "img10part2.png"],
        )

    def test_numeric_key_handles_very_long_numbers_and_unicode(self):
        keys = [folder._natural_key(Path(name)) for name in ("img" + "9" * 5000 + ".png", "img10.png", "img².png", "img٢.png")]
        self.assertLess(keys[1], keys[0])
        sorted(keys)  # No mixed-type comparison or int digit-limit exceptions.

    def test_detected_formats_only_extend_baseline(self):
        enabled = types.SimpleNamespace(is_disabled=lambda: False, get_extensions=lambda: ["AVIF", "heif"])
        disabled = types.SimpleNamespace(is_disabled=lambda: True, get_extensions=lambda: ["jxl"])
        pixbuf = types.SimpleNamespace(get_formats=lambda: [enabled, disabled])
        gi = types.ModuleType("gi")
        gi.require_version = lambda *args: None
        repository = types.ModuleType("gi.repository")
        repository.GdkPixbuf = types.SimpleNamespace(Pixbuf=pixbuf)
        folder._image_extensions.cache_clear()
        self.addCleanup(folder._image_extensions.cache_clear)
        with patch.dict(sys.modules, {"gi": gi, "gi.repository": repository}):
            extensions = folder._image_extensions()
            self.assertTrue(folder.IMAGE_EXTENSIONS <= extensions)
            self.assertIn(".avif", extensions)
            self.assertIn(".heif", extensions)
            self.assertNotIn(".jxl", extensions)
            self.touch("1.avif", "2.HEIF", "3.jxl", "4.png", "5.raw")
            self.assertEqual([p.name for p in folder.list_images(self.directory)], ["1.avif", "2.HEIF", "4.png"])

    def test_no_gdkpixbuf_uses_baseline_without_speculative_extensions(self):
        folder._image_extensions.cache_clear()
        self.addCleanup(folder._image_extensions.cache_clear)
        with patch.dict(sys.modules, {"gi": None}):
            self.assertEqual(folder._image_extensions(), folder.IMAGE_EXTENSIONS)
            self.touch("1.png", "2.avif", "3.heif", "4.jxl", "5.raw")
            self.assertEqual([p.name for p in folder.list_images(self.directory)], ["1.png"])


if __name__ == "__main__":
    unittest.main()
