"""Регрессия: окно BelPhoto явно использует системное оформление.

Требование: кнопки закрыть/свернуть/развернуть должны быть системными —
маленькими, как во всех остальных окнах, а не «кастомными» кругами.

Ожидаемое поведение (внешне видимое):
- окно декорируется системой (`set_decorated(True)` явно), а не берёт
  оформление неизвестно откуда;
- в окне нет собственных «псевдо-кнопок окна» (кругов, нарисованных нами);
- в CSS нет правил, влияющих на системные кнопки оформления
  (titlebutton / decoration / windowcontrols).

Проверка статична (GTK и WM в среде проверки недоступны).
"""

import ast
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "belphoto"
APP = SRC / "app.py"
THEME = SRC / "theme.py"


def _css_text() -> str:
    """CSS-константа темы без комментариев (theme импортирует gi)."""
    src = THEME.read_text(encoding="utf-8")
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_CSS" for t in node.targets
        ):
            css = ast.literal_eval(node.value)
            return re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    raise AssertionError("theme._CSS не найден")


class TestWindowUsesSystemDecorations(unittest.TestCase):
    def setUp(self):
        self.app = APP.read_text(encoding="utf-8")
        self.css = _css_text()

    def test_window_requests_system_decorations(self):
        self.assertIn("set_decorated(True)", self.app,
                      "окно должно явно запрашивать системное оформление")

    def test_no_hand_drawn_window_buttons(self):
        # никаких наших кругов/кнопок закрытия: это делает система.
        # set_show_close_button относится к Gtk.InfoBar (панель ошибок), а не
        # к кнопкам окна, поэтому в запретах его нет.
        for pattern in (r"headerbar button", r"self\.close_button",
                        r"minimize_button", r"maximize_button", r"\.circle"):
            self.assertIsNone(re.search(pattern, self.app),
                              f"найдены собственные кнопки окна: {pattern}")

    def test_css_does_not_touch_system_window_controls(self):
        for sel in ("titlebutton", "decoration", "windowcontrols", ".appwindow"):
            # допускается только исключение из ghost-базы
            leftovers = [
                s for s in re.findall(r"([^{}]+)\{", self.css)
                if sel in re.sub(r":not\([^)]*\)", "", s)
            ]
            self.assertEqual(leftovers, [], f"CSS оформляет системные кнопки: {sel}")

    def test_header_is_plain_widget(self):
        self.assertNotIn("Gtk.HeaderBar(", self.app)
        self.assertNotIn("set_titlebar(", self.app)


if __name__ == "__main__":
    unittest.main()
