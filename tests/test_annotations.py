"""Тесты belphoto.annotations (pytest-совместимы; запускаются и unittest).

Запуск: python -m pytest tests/test_annotations.py -v
    или python -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto.annotations import (  # noqa: E402
    AnnotationLayer,
    Arrow,
    BlurItem,
    EllipseItem,
    EmojiItem,
    PenItem,
    RectItem,
    TextItem,
    arrow_head_points,
    hit_test,
    item_bbox,
    move_item,
    parse_color,
    scale_item,
)

HAS_GI = importlib.util.find_spec("gi") is not None


class FakeCairo:
    """Записывает вызовы cairo-контекста для проверки порядка отрисовки."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __getattr__(self, name: str):
        def recorder(*args):
            self.calls.append((name, args))

        return recorder


class LayerTests(unittest.TestCase):
    def test_add_and_len(self) -> None:
        layer = AnnotationLayer()
        self.assertEqual(len(layer), 0)
        a = Arrow(0, 0, 10, 10)
        t = TextItem(5, 5, "привет")
        layer.add(a)
        layer.add(t)
        self.assertEqual(len(layer), 2)
        self.assertEqual(layer.items, [a, t])

    def test_undo_lifo(self) -> None:
        layer = AnnotationLayer()
        a = Arrow(0, 0, 1, 1)
        t = TextItem(0, 0, "x")
        layer.add(a)
        layer.add(t)
        self.assertIs(layer.undo(), t)
        self.assertIs(layer.undo(), a)
        self.assertIsNone(layer.undo())
        self.assertEqual(len(layer), 0)

    def test_clear(self) -> None:
        layer = AnnotationLayer()
        layer.add(Arrow(0, 0, 1, 1))
        layer.add(EmojiItem(0, 0, "👍"))
        layer.clear()
        self.assertEqual(len(layer), 0)

    def test_draw_order_arrows(self) -> None:
        layer = AnnotationLayer()
        layer.add(Arrow(0, 0, 10, 0, color="#FF0000", width=2))
        layer.add(Arrow(100, 100, 200, 100, color="#00FF00", width=2))
        cr = FakeCairo()
        layer.draw(cr)
        moves = [args for name, args in cr.calls if name == "move_to"]
        # Первая стрелка рисуется раньше второй: первый move_to — (0, 0).
        self.assertEqual(moves[0], (0, 0))
        self.assertIn((100, 100), moves)
        first_stroke = next(i for i, (n, _) in enumerate(cr.calls) if n == "stroke")
        first_move_second = next(
            i for i, (n, a) in enumerate(cr.calls) if n == "move_to" and a == (100, 100)
        )
        self.assertLess(first_stroke, first_move_second)
        colors = [args for name, args in cr.calls if name == "set_source_rgb"]
        self.assertEqual(colors[0], (1.0, 0.0, 0.0))
        self.assertEqual(colors[1], (0.0, 1.0, 0.0))


class ColorTests(unittest.TestCase):
    def test_valid(self) -> None:
        self.assertEqual(parse_color("#FF0000"), (1.0, 0.0, 0.0))
        self.assertEqual(parse_color("#00ff00"), (0.0, 1.0, 0.0))
        r, g, b = parse_color("#0000FF")
        self.assertAlmostEqual(b, 1.0)

    def test_invalid_fallback_red(self) -> None:
        self.assertEqual(parse_color("xyz"), (1.0, 0.0, 0.0))
        self.assertEqual(parse_color("#12345"), (1.0, 0.0, 0.0))


class ArrowGeometryTests(unittest.TestCase):
    def test_horizontal_arrow_head(self) -> None:
        tip, left, right = arrow_head_points(0, 0, 100, 0, width=2)
        self.assertEqual(tip, (100, 0))
        # Основание наконечника левее вершины, симметрично относительно оси X.
        # Экранные координаты: Y растёт вниз, поэтому «angle - spread» даёт y > 0.
        self.assertLess(left[0], 100)
        self.assertLess(right[0], 100)
        self.assertAlmostEqual(left[1], -right[1])
        self.assertGreater(left[1], 0)
        self.assertLess(right[1], 0)

    def test_degenerate_zero_length(self) -> None:
        tip, left, right = arrow_head_points(5, 5, 5, 5, width=2)
        self.assertEqual(tip, (5, 5))
        self.assertTrue(all(math.isfinite(v) for p in (left, right) for v in p))


class TransformTests(unittest.TestCase):
    def test_bbox_shapes(self) -> None:
        self.assertEqual(item_bbox(RectItem(10, 20, 30, 40)), (10, 20, 30, 40))
        self.assertEqual(item_bbox(BlurItem(1, 2, 3, 4)), (1, 2, 3, 4))
        self.assertEqual(item_bbox(EllipseItem(5, 5, 10, 10)), (5, 5, 10, 10))
        self.assertEqual(item_bbox(Arrow(20, 10, 10, 30)), (10, 10, 10, 20))
        self.assertEqual(item_bbox(PenItem(points=[(0, 0), (5, 7)])), (0, 0, 5, 7))

    def test_move_all_types(self) -> None:
        items = [
            Arrow(0, 0, 10, 10),
            TextItem(1, 2, "x"),
            EmojiItem(1, 2, "👍"),
            RectItem(1, 2, 3, 4),
            EllipseItem(1, 2, 3, 4),
            BlurItem(1, 2, 3, 4),
            PenItem(points=[(1, 2), (3, 4)]),
        ]
        for it in items:
            move_item(it, 10, -5)
        self.assertEqual((items[0].x1, items[0].y1, items[0].x2, items[0].y2), (10, -5, 20, 5))
        self.assertEqual((items[1].x, items[1].y), (11, -3))
        self.assertEqual((items[3].x, items[3].y), (11, -3))
        self.assertEqual(items[6].points, [(11, -3), (13, -1)])

    def test_scale_rect_about_origin(self) -> None:
        r = RectItem(10, 10, 20, 20)
        scale_item(r, 2.0, 0.5, 10, 10)
        self.assertEqual((r.x, r.y, r.w, r.h), (10, 10, 40, 10))

    def test_scale_emoji_size(self) -> None:
        e = EmojiItem(0, 0, "👍", size=40)
        scale_item(e, 2.0, 2.0, 0, 0)
        self.assertEqual(e.size, 80)

    def test_hit_arrow_and_rect(self) -> None:
        a = Arrow(0, 0, 100, 0, width=4)
        self.assertTrue(hit_test(a, 50, 3, tol=4))
        self.assertFalse(hit_test(a, 50, 30, tol=4))
        r = RectItem(0, 0, 100, 100, width=4)
        self.assertTrue(hit_test(r, 0, 50, tol=4))   # контур
        self.assertFalse(hit_test(r, 50, 50, tol=4))  # внутри пусто
        b = BlurItem(0, 0, 100, 100)
        self.assertTrue(hit_test(b, 50, 50, tol=4))  # маска сплошная

    def test_remove(self) -> None:
        layer = AnnotationLayer()
        a = Arrow(0, 0, 1, 1)
        layer.add(a)
        self.assertTrue(layer.remove(a))
        self.assertFalse(layer.remove(a))
        self.assertEqual(len(layer), 0)


@unittest.skipUnless(HAS_GI, "gi (PangoCairo) недоступен в этой среде")
class TextDrawTests(unittest.TestCase):
    def test_text_and_emoji_draw(self) -> None:
        import cairo

        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100)
        cr = cairo.Context(surface)
        layer = AnnotationLayer()
        layer.add(TextItem(10, 10, "тест", size=20, color="#FFFFFF"))
        layer.add(EmojiItem(50, 50, "👍", size=24))
        layer.draw(cr)  # не должно бросать исключений


if __name__ == "__main__":
    unittest.main()
