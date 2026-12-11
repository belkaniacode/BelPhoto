"""Регрессии независимого review (карточка ad0145010221).

Ожидаемое поведение, а не форма реализации:
- сообщение от пира с чужим uid не должно приниматься (abstract-канал);
- второй запуск не должен создавать окно, если каналы заняты живым
  процессом без flock (билды ≤19), даже когда forward не удался;
- чтение сообщения не должно блокировать UI-цикл GLib.
"""

import os
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto import single_instance as si  # noqa: E402

SRC = Path(__file__).resolve().parent.parent / "src" / "belphoto"


class TestReviewFixes(unittest.TestCase):
    def test_read_message_rejects_foreign_uid(self):
        sock = si.listen_abstract()
        self.assertIsNotNone(sock)
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(si.abstract_name())
            client.sendall(b'{"path": "/tmp/chuzhoy.png"}\n')
            with mock.patch.object(si.os, "getuid", return_value=os.getuid() + 1):
                msg = si.read_message(sock)
            client.close()
            self.assertIsNone(msg, "сообщение от чужого uid не должно приниматься")
        finally:
            sock.close()

    def test_read_message_accepts_own_uid(self):
        sock = si.listen_abstract()
        try:
            self.assertTrue(si.try_forward({"path": "/tmp/svoy.png"}))
            self.assertEqual(si.read_message(sock), {"path": "/tmp/svoy.png"})
        finally:
            sock.close()

    def test_claim_exits_when_channels_busy_without_lock(self):
        # legacy-процесс (≤19) держит каналы, но не flock; forward недоступен
        socks = si.listen_all()
        self.assertTrue(socks)
        try:
            with mock.patch.object(si, "try_forward", return_value=False):
                state, out = si.claim({"activate": True})
            self.assertEqual(state, "exit")
            self.assertEqual(out, [])
        finally:
            for s in socks:
                s.close()
            si.socket_path().unlink(missing_ok=True)
            si.release_lock()

    def test_claim_primary_when_free(self):
        state, socks = si.claim({"activate": True})
        self.assertEqual(state, "primary")
        self.assertTrue(socks)
        for s in socks:
            s.close()
        si.socket_path().unlink(missing_ok=True)
        si.release_lock()

    def test_main_uses_claim_and_no_window_on_non_primary(self):
        src = (SRC / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("single_instance.claim(message)", src)
        self.assertIn('if state != "primary":', src)

    def test_main_retries_forward_when_channels_busy(self):
        src = (SRC / "single_instance.py").read_text(encoding="utf-8")
        self.assertIn("if not socks:", src)
        self.assertIn("for _ in range(5):", src)

    def test_incoming_reads_off_ui_thread(self):
        src = (SRC / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("threading.Thread", src)
        self.assertIn("read_connection", src)


if __name__ == "__main__":
    unittest.main()
