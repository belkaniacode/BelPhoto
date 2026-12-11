"""Регрессия «окно в окне»: редактор не создаёт отдельных top-level окон.

Gtk.Popover в GTK3/X11 — отдельный GdkWindow, который на некоторых WM
получает декорации и выглядит как второе окно. Поэтому ввод текста и
эмодзи обязаны быть дочерними виджетами Gtk.Overlay внутри главного окна,
а экземпляр окна приложения — ровно один (_ensure_window).
"""

import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "belphoto"


class TestNoExtraWindows(unittest.TestCase):
    def test_editor_has_no_popover_or_toplevel(self):
        src = (SRC / "editor.py").read_text(encoding="utf-8")
        # комментарии могут упоминать popover в пояснениях — проверяем код
        code = "\n".join(
            ln for ln in src.splitlines() if not ln.lstrip().startswith("#")
        )
        self.assertNotIn("Gtk.Popover", code)
        self.assertNotIn("Gtk.Window(", code)
        self.assertNotIn("Gtk.Dialog", code)
        self.assertNotIn(".popup()", code)
        self.assertNotIn("set_pointing_to", code)

    def test_editor_float_panel_lives_in_overlay(self):
        src = (SRC / "editor.py").read_text(encoding="utf-8")
        self.assertIn("add_overlay(panel)", src)
        self.assertIn("overlay=None", src)
        self.assertIn("bp-float-panel", src)

    def test_app_wraps_viewer_in_overlay(self):
        src = (SRC / "app.py").read_text(encoding="utf-8")
        self.assertIn("self.view_overlay = Gtk.Overlay()", src)
        self.assertIn("self.view_overlay.add(self.viewer)", src)
        self.assertIn("box.pack_start(self.view_overlay, True, True, 0)", src)
        self.assertIn("overlay=self.view_overlay", src)

    def test_single_window_instantiation(self):
        src = (SRC / "app.py").read_text(encoding="utf-8")
        creations = re.findall(r"=\s*BelPhotoWindow\(", src)
        self.assertEqual(len(creations), 1, "окно должно создаваться только в _ensure_window")

    def test_theme_styles_float_panel_not_popover(self):
        src = (SRC / "theme.py").read_text(encoding="utf-8")
        self.assertIn(".bp-float-panel", src)
        self.assertNotIn("popover, popover.background", src)


if __name__ == "__main__":
    unittest.main()
