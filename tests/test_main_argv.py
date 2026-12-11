"""Регрессионный тест исправления повторного запуска с файлом.

build_gapplication_argv должен передавать файл в GApplication абсолютным
путём (HANDLES_OPEN -> do_open, в т.ч. в уже работающий экземпляр), а не
оставлять его в локальном initial_path.

Запуск: python -m pytest tests/test_main_argv.py -v
    или python -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto.__main__ import build_gapplication_argv  # noqa: E402


class BuildGApplicationArgvTests(unittest.TestCase):
    def test_no_image_activates_without_files(self) -> None:
        self.assertEqual(build_gapplication_argv(None), [])
        self.assertEqual(build_gapplication_argv(""), [])

    def test_file_passed_as_absolute_path(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "photo.jpg"
            img.write_bytes(b"x")
            argv = build_gapplication_argv(str(img))
            self.assertEqual(argv, ["belphoto", str(img)])
            # Файл действительно передаётся в run(), а не теряется.
            self.assertEqual(len(argv), 2)
            self.assertTrue(Path(argv[1]).is_absolute())

    def test_relative_path_resolved(self) -> None:
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            try:
                os.chdir(d)
                Path("rel.png").write_bytes(b"x")
                argv = build_gapplication_argv("rel.png")
                self.assertEqual(argv[1], str(Path(d) / "rel.png"))
            finally:
                os.chdir(old_cwd)

    def test_dash_prefixed_name_not_an_option(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "-weird.jpg"
            img.write_bytes(b"x")
            argv = build_gapplication_argv(str(img))
            # Абсолютный путь начинается с '/', не может быть разобран как опция.
            self.assertTrue(argv[1].startswith(os.sep))
            self.assertEqual(argv[1], str(img))

    def test_tilde_expanded(self) -> None:
        argv = build_gapplication_argv("~/photo.png")
        self.assertTrue(Path(argv[1]).is_absolute())
        self.assertNotIn("~", argv[1])
        self.assertEqual(argv[1], str(Path.home() / "photo.png"))


if __name__ == "__main__":
    unittest.main()
