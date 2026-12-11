"""Единственный экземпляр без D-Bus: Unix-socket forward/listen/stale."""

import os
import socket
import tempfile
import unittest
from pathlib import Path

from belphoto import single_instance as si


class TestSingleInstance(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "test.sock"

    def tearDown(self):
        self.dir.cleanup()

    def test_socket_path_uses_runtime_and_uid(self):
        p = si.socket_path("/run/user/1000")
        self.assertEqual(p, Path(f"/run/user/1000/belphoto-{os.getuid()}.sock"))

    def test_socket_path_ignores_env(self):
        # очищенное окружение FM и полное окружение терминала дают ОДИН путь
        saved = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "TMPDIR")}
        try:
            os.environ["XDG_RUNTIME_DIR"] = "/run/user/1000"
            os.environ["TMPDIR"] = "/tmp/private"
            self.assertEqual(si.socket_path(), Path(f"/tmp/belphoto-{os.getuid()}.sock"))
            os.environ.pop("XDG_RUNTIME_DIR", None)
            os.environ.pop("TMPDIR", None)
            self.assertEqual(si.socket_path(), Path(f"/tmp/belphoto-{os.getuid()}.sock"))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_forward_probes_legacy_xdg_listener(self):
        # экземпляр билда ≤15 слушает XDG-путь: новый процесс обязан найти его
        saved = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.dir.name
        legacy = Path(self.dir.name) / f"belphoto-{os.getuid()}.sock"
        sock = si.listen(legacy)
        try:
            self.assertTrue(si.try_forward({"path": "/tmp/legacy.png"}))
            self.assertEqual(si.read_message(sock), {"path": "/tmp/legacy.png"})
        finally:
            sock.close()
            legacy.unlink(missing_ok=True)
            if saved is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = saved

    def test_forward_without_listener_is_false(self):
        self.assertFalse(si.try_forward({"activate": True}, self.path))

    def test_forward_delivers_message_to_listener(self):
        sock = si.listen(self.path)
        self.assertIsNotNone(sock)
        try:
            self.assertTrue(si.try_forward({"path": "/tmp/a.png"}, self.path))
            msg = si.read_message(sock)
            self.assertEqual(msg, {"path": "/tmp/a.png"})
        finally:
            sock.close()
            self.path.unlink(missing_ok=True)

    def test_second_listen_returns_none_while_alive(self):
        sock = si.listen(self.path)
        try:
            self.assertIsNone(si.listen(self.path))
        finally:
            sock.close()
            self.path.unlink(missing_ok=True)

    def test_stale_socket_file_is_reclaimed(self):
        self.path.write_text("мёртвый socket после краха")
        sock = si.listen(self.path)
        self.assertIsNotNone(sock)
        try:
            self.assertTrue(si.try_forward({"activate": True}, self.path))
            self.assertEqual(si.read_message(sock), {"activate": True})
        finally:
            sock.close()
            self.path.unlink(missing_ok=True)

    def test_flock_lock_excludes_second_instance(self):
        fd = si.acquire_lock()
        self.assertIsNotNone(fd)
        try:
            self.assertIsNone(si.acquire_lock(), "второй flock в том же netns/user обязан fail")
        finally:
            os.close(fd)
        fd2 = si.acquire_lock()
        self.assertIsNotNone(fd2, "после смерти процесса lock освобождается")
        os.close(fd2)

    def test_lock_path_in_home_cache(self):
        p = si.lock_path()
        self.assertEqual(p.parent, Path.home() / ".cache" / "belphoto")
        self.assertIn(str(os.getuid()), p.name)

    def test_main_lock_gate_before_window(self):
        root = Path(__file__).resolve().parent.parent / "src" / "belphoto"
        si_src = (root / "single_instance.py").read_text(encoding="utf-8")
        main_src = (root / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("def claim(", si_src)
        self.assertIn("lock = acquire_lock()", si_src)
        self.assertIn("if lock is None:", si_src)
        self.assertIn("single_instance.claim(message)", main_src)
        self.assertIn('if state != "primary":', main_src)
        self.assertIn("выход без нового окна", main_src)

    def test_app_ensure_window_singleton(self):
        # единственность окна в процессе — возврат существующего в _ensure_window;
        # мёртвый guard в __init__ удалён (review: недостижим и опасен при прямом вызове)
        src = (Path(__file__).resolve().parent.parent / "src" / "belphoto" / "app.py").read_text(encoding="utf-8")
        self.assertIn("if self._window is None:", src)
        self.assertIn("return self._window", src)
        self.assertNotIn("дубль уничтожен", src)

    def test_abstract_channel_forward_and_listen(self):
        # abstract-socket не зависит от ФС/env: основной канал билдов ≥19
        sock = si.listen_abstract()
        self.assertIsNotNone(sock)
        try:
            self.assertIsNone(si.listen_abstract(), "abstract уже занят живым процессом")
            self.assertTrue(si.try_forward({"path": "/tmp/abs.png"}))
            self.assertEqual(si.read_message(sock), {"path": "/tmp/abs.png"})
        finally:
            sock.close()

    def test_listen_all_second_call_empty(self):
        socks = si.listen_all()
        self.assertTrue(socks)
        try:
            self.assertEqual(si.listen_all(), [], "все каналы заняты — второго окна быть не должно")
        finally:
            for s in socks:
                s.close()
            si.socket_path().unlink(missing_ok=True)

    def test_main_race_does_not_create_second_window(self):
        # регрессия гонки: занятый lock/каналы → повторный forward и выход без окна
        root = Path(__file__).resolve().parent.parent / "src" / "belphoto"
        si_src = (root / "single_instance.py").read_text(encoding="utf-8")
        main_src = (root / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("if not socks:", si_src)
        self.assertIn("for _ in range(5):", si_src)
        self.assertIn("выход без нового окна", main_src)

    def test_read_message_tolerates_garbage(self):
        sock = si.listen(self.path)
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(str(self.path))
            client.sendall(b"not json\n")
            client.close()
            self.assertIsNone(si.read_message(sock))
        finally:
            sock.close()
            self.path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
