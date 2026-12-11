"""Регрессия: кнопки окна — полностью системные, без нашего оформления.

Требование пользователя: «везде в системе маленькие системные кнопки,
тут большие, нужно чтобы системные были, а не кастомные какие-то».

Ожидаемое поведение (внешне видимое):
- в CSS нет НИ ОДНОГО правила, нацеленного на titlebutton — ни форма,
  ни цвет, ни padding, ни hover: всё рисует системная тема;
- ghost-база не матчит titlebutton (иначе перебьёт системную геометрию);
- шапка не форсирует высоту, из-за которой кнопки выглядят крупнее системных.
"""

import re
import unittest
from pathlib import Path

THEME = Path(__file__).resolve().parent.parent / "src" / "belphoto" / "theme.py"


class TestTitleButtonsSystemOnly(unittest.TestCase):
    def setUp(self):
        src = THEME.read_text(encoding="utf-8")
        # рассматриваем только CSS-строки, не комментарии
        self.css = re.sub(r"/\*.*?\*/", "", src, flags=re.S)

    def test_no_css_rule_targets_titlebutton(self):
        # правило НЕ должно нацеливаться на titlebutton напрямую; исключение
        # через :not(.titlebutton) — законно и проверяется отдельным тестом
        for block_sel in re.findall(r"([^{}]+)\{", self.css):
            sel = block_sel.strip()
            if not sel:
                continue
            positive = re.sub(r":not\([^)]*\)", "", sel)
            self.assertNotIn("titlebutton", positive,
                             f"правило оформляет кнопки окна: {sel}")

    def test_titlebutton_only_excluded_from_ghost(self):
        occurrences = re.findall(r":not\(\.titlebutton\)", self.css)
        self.assertTrue(occurrences, "ghost-база обязана исключать titlebutton")
        # любые другие упоминания titlebutton в селекторах — это наше оформление
        others = re.findall(r"(?<!not\()\.titlebutton", self.css)
        self.assertEqual(others, [], "наши правила не должны стилизовать кнопки окна")

    def test_headerbar_does_not_force_height(self):
        block = self.css.split("headerbar {", 1)[1].split("}", 1)[0]
        for prop in ("min-height", "padding"):
            m = re.search(rf"{prop}\s*:\s*([^;]+);", block)
            if m:
                value = m.group(1).strip()
                self.assertIn(value, ("0", "0px"), f"headerbar {prop}: {value} растягивает шапку и кнопки")

    def test_no_forced_button_size_anywhere(self):
        self.assertNotIn("min-width: 28px", self.css)
        self.assertNotIn("min-height: 28px", self.css)

    def test_ghost_base_still_scoped(self):
        for selector in ("button:not(.titlebutton) {",
                         "button:not(.titlebutton):hover",
                         "button:not(.titlebutton):checked"):
            self.assertIn(selector, self.css)


if __name__ == "__main__":
    unittest.main()
