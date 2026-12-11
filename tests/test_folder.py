"""Тесты belphoto.folder (pytest-совместимы; запускаются и unittest).

Запуск: python -m pytest tests/test_folder.py -v
    или python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto.folder import list_images, neighbors  # noqa: E402


class ListImagesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def _touch(self, name: str) -> Path:
        p = self.dir / name
        p.write_bytes(b"x")
        return p

    def test_sort_case_insensitive(self) -> None:
        self._touch("b.PNG")
        self._touch("A.jpg")
        self._touch("c.jpeg")
        names = [p.name for p in list_images(self.dir)]
        self.assertEqual(names, ["A.jpg", "b.PNG", "c.jpeg"])

    def test_extension_filter(self) -> None:
        self._touch("img.png")
        self._touch("img.JPG")
        self._touch("img.webp")
        self._touch("img.tiff")
        self._touch("notes.txt")
        self._touch("archive.zip")
        self._touch("noext")
        (self.dir / "sub.png").mkdir()  # каталог с «расширением» — не файл
        names = [p.name for p in list_images(self.dir)]
        self.assertEqual(names, ["img.JPG", "img.png", "img.tiff", "img.webp"])

    def test_empty_folder(self) -> None:
        self.assertEqual(list_images(self.dir), [])

    def test_missing_folder(self) -> None:
        self.assertEqual(list_images(self.dir / "nope"), [])

    def test_cache_hit_returns_same_result(self) -> None:
        self._touch("a.png")
        self._touch("b.png")
        first = list_images(self.dir)
        second = list_images(self.dir)
        self.assertEqual(first, second)

    def test_cache_invalidated_on_new_file(self) -> None:
        self._touch("a.png")
        self.assertEqual([p.name for p in list_images(self.dir)], ["a.png"])
        self._touch("b.png")  # mtime каталога меняется -> кэш обновляется
        self.assertEqual([p.name for p in list_images(self.dir)], ["a.png", "b.png"])

    def test_cache_invalidated_on_remove(self) -> None:
        a = self._touch("a.png")
        self._touch("b.png")
        self.assertEqual(len(list_images(self.dir)), 2)
        a.unlink()
        self.assertEqual([p.name for p in list_images(self.dir)], ["b.png"])


class NeighborsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.a = self.dir / "a.png"
        self.b = self.dir / "b.png"
        self.c = self.dir / "c.png"
        for p in (self.a, self.b, self.c):
            p.write_bytes(b"x")

    def test_middle(self) -> None:
        index, total, prev, nxt = neighbors(self.b)
        self.assertEqual((index, total), (1, 3))
        self.assertEqual(prev, self.a)
        self.assertEqual(nxt, self.c)

    def test_first_no_wrap(self) -> None:
        index, total, prev, nxt = neighbors(self.a)
        self.assertEqual((index, total), (0, 3))
        self.assertIsNone(prev)
        self.assertEqual(nxt, self.b)

    def test_last_no_wrap(self) -> None:
        index, total, prev, nxt = neighbors(self.c)
        self.assertEqual((index, total), (2, 3))
        self.assertEqual(prev, self.b)
        self.assertIsNone(nxt)

    def test_single_image(self) -> None:
        for p in (self.a, self.b):
            p.unlink()
        index, total, prev, nxt = neighbors(self.c)
        self.assertEqual((index, total), (0, 1))
        self.assertIsNone(prev)
        self.assertIsNone(nxt)

    def test_file_not_in_list(self) -> None:
        other = self.dir / "doc.txt"
        other.write_bytes(b"x")
        index, total, prev, nxt = neighbors(other)
        self.assertEqual(index, -1)
        self.assertEqual(total, 3)
        self.assertIsNone(prev)
        self.assertIsNone(nxt)


if __name__ == "__main__":
    unittest.main()
