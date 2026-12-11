"""Тесты belphoto.export (pytest-совместимы; запускаются и unittest).

Запуск: python -m pytest tests/test_export.py -v
    или python -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto.annotations import AnnotationLayer, Arrow  # noqa: E402
from belphoto.export import build_copy_path, save_annotated  # noqa: E402

HAS_GI = importlib.util.find_spec("gi") is not None
HAS_CAIRO = importlib.util.find_spec("cairo") is not None


class BuildCopyPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.src = self.dir / "photo.png"
        self.src.write_bytes(b"original-bytes")

    def test_basic_png(self) -> None:
        self.assertEqual(build_copy_path(self.src), self.dir / "photo_edited.png")

    def test_jpeg_keeps_ext_lowercased(self) -> None:
        src = self.dir / "photo.JPG"
        src.write_bytes(b"x")
        self.assertEqual(build_copy_path(src), self.dir / "photo_edited.jpg")

    def test_other_format_becomes_png(self) -> None:
        src = self.dir / "pic.webp"
        src.write_bytes(b"x")
        self.assertEqual(build_copy_path(src), self.dir / "pic_edited.png")

    def test_collisions(self) -> None:
        (self.dir / "photo_edited.png").write_bytes(b"x")
        self.assertEqual(build_copy_path(self.src), self.dir / "photo_edited_1.png")
        (self.dir / "photo_edited_1.png").write_bytes(b"x")
        self.assertEqual(build_copy_path(self.src), self.dir / "photo_edited_2.png")

    def test_original_untouched(self) -> None:
        before = self.src.read_bytes()
        dest = build_copy_path(self.src)
        self.assertNotEqual(dest, self.src)
        self.assertFalse(dest.exists())
        self.assertEqual(self.src.read_bytes(), before)


class SaveGuardTests(unittest.TestCase):
    def test_refuses_existing_dest(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            existing = Path(d) / "out.png"
            existing.write_bytes(b"x")
            with self.assertRaises(FileExistsError):
                save_annotated(None, AnnotationLayer(), existing)
            self.assertEqual(existing.read_bytes(), b"x")


@unittest.skipUnless(HAS_GI and HAS_CAIRO, "gi/cairo недоступны в этой среде")
class FlattenTests(unittest.TestCase):
    def test_flatten_changes_pixels_and_keeps_original(self) -> None:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf

        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src.png"
            pixbuf = GdkPixbuf.Pixbuf.new(
                GdkPixbuf.Colorspace.RGB, False, 8, 10, 10
            )
            pixbuf.fill(0xFF0000FF)  # красный
            pixbuf.savev(str(src), "png", [], [])
            original_bytes = src.read_bytes()

            layer = AnnotationLayer()
            layer.add(Arrow(1, 5, 9, 5, color="#00FF00", width=2))
            dest = build_copy_path(src)
            save_annotated(pixbuf, layer, dest)

            self.assertTrue(dest.exists())
            self.assertEqual(src.read_bytes(), original_bytes)
            out = GdkPixbuf.Pixbuf.new_from_file(str(dest))
            self.assertEqual((out.get_width(), out.get_height()), (10, 10))
            pixels = out.get_pixels()
            has_alpha = out.get_has_alpha()
            nch = 4 if has_alpha else 3
            changed = False
            for i in range(0, len(pixels), nch):
                r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
                if not (r > 200 and g < 60 and b < 60):
                    changed = True
                    break
            self.assertTrue(changed, "стрелка должна изменить пиксели")


if __name__ == "__main__":
    unittest.main()
