"""Регрессия каскада CSS: классовые стили кнопок должны побеждать ghost-базу.

Ожидаемое поведение (внешне видимое): свотчи — круглые (999px), кнопка
сохранения — с фиолетовым градиентом, навигация — без padding, кнопки окна —
круглые. Проверка симулирует каскад GTK (приоритет провайдера одинаков,
решает специфичность, затем порядок) на реальных селекторах theme._CSS.
"""

import ast
import re
import unittest
from pathlib import Path

# theme.py импортирует gi на уровне модуля; CSS-константу читаем через AST,
# чтобы каскад проверялся без GTK.
_THEME_SRC = (
    Path(__file__).resolve().parents[1] / "src" / "belphoto" / "theme.py"
).read_text(encoding="utf-8")
_CSS = next(
    ast.literal_eval(node.value)
    for node in ast.parse(_THEME_SRC).body
    if isinstance(node, ast.Assign)
    and any(isinstance(t, ast.Name) and t.id == "_CSS" for t in node.targets)
)


def specificity(sel: str) -> tuple:
    # :not() добавляет специфичность аргумента, но сам псевдо-класс не считается;
    # классы внутри :not() учитываем ровно один раз
    base = re.sub(r":not\([^)]*\)", "", sel)
    ids = len(re.findall(r"#[\w-]+", base))
    classes = len(re.findall(r"\.[\w-]+", base))
    pseudos = len(re.findall(r":([\w-]+)", base))
    for inner in re.findall(r":not\(([^)]*)\)", sel):
        classes += len(re.findall(r"\.[\w-]+", inner))
        pseudos += len(re.findall(r":([\w-]+)", inner))
    elems = len(re.findall(r"(?:^|[\s>+~])([a-zA-Z][\w-]*)", base))
    return (ids, classes + pseudos, elems)


def compound_matches(comp: str, node: dict) -> bool:
    base = re.sub(r":not\([^)]*\)", "", comp)
    m = re.match(r"^([a-zA-Z][\w-]*)?", base)
    if m and m.group(1) and node.get("node") != m.group(1):
        return False
    for cls in re.findall(r"\.([\w-]+)", base):
        if cls not in node.get("classes", ()):
            return False
    for pseudo in re.findall(r":([\w-]+)", base):
        if pseudo not in node.get("pseudo", ()):
            return False
    for inner in re.findall(r":not\(\.([\w-]+)\)", comp):
        if inner in node.get("classes", ()):
            return False
    return True


def selector_matches(sel: str, node: dict, ancestors: list) -> bool:
    parts = re.split(r"\s*>\s*|\s+", sel.strip())
    if not compound_matches(parts[-1], node):
        return False
    chain = list(ancestors)
    for comp in reversed(parts[:-1]):
        while chain and not compound_matches(comp, chain[-1]):
            chain.pop()
        if not chain:
            return False
        chain.pop()
    return True


def cascade(prop: str, node: dict, ancestors: list):
    winner = None
    best = None
    css = re.sub(r"/\*.*?\*/", "", _CSS, flags=re.S)
    for sel_list, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        decls = dict(
            (k.strip(), v.strip())
            for k, v in (d.split(":", 1) for d in body.split(";") if ":" in d)
        )
        if prop not in decls:
            continue
        for sel in sel_list.split(","):
            sel = sel.strip()
            if not sel or not selector_matches(sel, node, ancestors):
                continue
            key = specificity(sel)
            if best is None or key >= best:
                best = key
                winner = decls[prop]
    return winner


HB = [{"node": "headerbar", "classes": ()}]


class TestThemeCascade(unittest.TestCase):
    def test_swatch_stays_round(self):
        node = {"node": "button", "classes": ("bp-swatch",), "pseudo": ()}
        self.assertEqual(cascade("border-radius", node, HB), "999px")

    def test_swatch_checked_ring(self):
        node = {"node": "button", "classes": ("bp-swatch",), "pseudo": ("checked",)}
        self.assertEqual(cascade("border", node, HB), "2px solid #ffffff")

    def test_save_keeps_gradient(self):
        node = {"node": "button", "classes": ("bp-save",), "pseudo": ()}
        self.assertIn("linear-gradient", cascade("background-image", node, HB) or "")

    def test_save_padding(self):
        node = {"node": "button", "classes": ("bp-save",), "pseudo": ()}
        self.assertEqual(cascade("padding", node, HB), "5px 14px")

    def test_nav_no_padding_and_round(self):
        node = {"node": "button", "classes": ("bp-nav",), "pseudo": ()}
        self.assertEqual(cascade("padding", node, HB), "0")
        self.assertEqual(cascade("border-radius", node, HB), "999px")

    def test_tool_no_padding(self):
        node = {"node": "button", "classes": ("bp-tool",), "pseudo": ()}
        self.assertEqual(cascade("padding", node, HB), "0")

    def test_edit_toggle_checked_tint(self):
        node = {"node": "button", "classes": ("bp-edit-toggle",), "pseudo": ("checked",)}
        self.assertEqual(cascade("background-color", node, HB), "rgba(139, 92, 246, 0.18)")

    def test_titlebutton_has_no_our_styles(self):
        # требование b67edb6435eb: кнопки окна полностью системные, тема их
        # не оформляет — победителя в нашем каскаде быть не должно
        node = {"node": "button", "classes": ("titlebutton",), "pseudo": ()}
        for prop in ("border-radius", "padding", "min-width", "min-height",
                     "background-color", "background-image", "color"):
            self.assertIsNone(cascade(prop, node, HB),
                              f"наша тема задаёт {prop} для titlebutton")


if __name__ == "__main__":
    unittest.main()
