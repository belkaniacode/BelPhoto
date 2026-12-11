"""Регрессия: symbolic-иконки должны быть контурными compound-path.

GTK при перекраске symbolic-иконок принудительно заливает ВСЕ элементы
(fill и stroke), поэтому stroke-обводки и fill="none" превращаются в
залитые «кляксы». Контур обязан быть задан залитым path с дырками
(fill-rule="evenodd"), без stroke и без fill="none".
"""

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ACTIONS = Path(__file__).resolve().parent.parent / "data" / "icons" / "hicolor" / "scalable" / "actions"
TOOLS = ["select", "arrow", "shapes", "pen", "mask", "text", "emoji"]
SVG_NS = "{http://www.w3.org/2000/svg}"


class TestSymbolicIcons(unittest.TestCase):
    def test_all_tool_icons_exist(self):
        for tool in TOOLS:
            self.assertTrue((ACTIONS / f"belphoto-{tool}-symbolic.svg").is_file(), tool)

    def test_icons_are_fill_only_compound_paths(self):
        for tool in TOOLS:
            path = ACTIONS / f"belphoto-{tool}-symbolic.svg"
            root = ET.parse(path).getroot()
            self.assertEqual(root.get("viewBox"), "0 0 16 16", tool)
            shapes = list(root.iter())
            drawn = [el for el in shapes if el.tag in (SVG_NS + "path", SVG_NS + "circle", SVG_NS + "rect")]
            self.assertTrue(drawn, tool)
            for el in drawn:
                self.assertIsNone(el.get("stroke"), f"{tool}: stroke запрещён (GTK зальёт обводку)")
                self.assertIsNone(el.get("stroke-width"), tool)
                self.assertIsNone(el.get("stroke-dasharray"), tool)
                self.assertNotEqual(el.get("fill"), "none", f"{tool}: fill=none GTK зальёт")
                self.assertEqual(el.get("fill"), "#bebebe", f"{tool}: базовый цвет symbolic")

    def test_outline_icons_use_evenodd_holes(self):
        # контурные иконки обязаны иметь дырки (evenodd), иначе это силуэт
        for tool in ["select", "arrow", "shapes", "pen", "emoji"]:
            root = ET.parse(ACTIONS / f"belphoto-{tool}-symbolic.svg").getroot()
            rules = [el.get("fill-rule") for el in root.iter(SVG_NS + "path")]
            self.assertIn("evenodd", rules, tool)


if __name__ == "__main__":
    unittest.main()
