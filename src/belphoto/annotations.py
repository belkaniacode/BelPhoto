"""Модель аннотаций: стрелка, текст, эмодзи в координатах изображения.

Слой хранит список элементов и ограниченную историю изменений.
Отрисовка — Cairo; для текста/эмодзи используется PangoCairo (ленивый импорт).
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Callable, Union

from .logging_conf import get_logger

log = get_logger(__name__)

# Кэш Pango-layout для текстовых пометок и эмодзи (ключ: текст+размер).
_LAYOUT_CACHE: dict[tuple, object] = {}


def parse_color(color: str) -> tuple[float, float, float]:
    """'#RRGGBB' -> (r, g, b) в диапазоне 0..1. Некорректный цвет -> красный."""
    try:
        s = color.lstrip("#")
        if len(s) != 6:
            raise ValueError(f"ожидается 6 hex-цифр, получено {color!r}")
        return (
            int(s[0:2], 16) / 255,
            int(s[2:4], 16) / 255,
            int(s[4:6], 16) / 255,
        )
    except (ValueError, AttributeError):
        log.warning("[parse_color] некорректный цвет %r, используется красный", color)
        return (1.0, 0.0, 0.0)


def arrow_head_points(
    x1: float, y1: float, x2: float, y2: float, width: float
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """Треугольник наконечника стрелки: (вершина, левый, правый)."""
    angle = math.atan2(y2 - y1, x2 - x1)
    head_len = max(4.0 * width, 8.0)
    spread = math.radians(25)
    left = (
        x2 - head_len * math.cos(angle - spread),
        y2 - head_len * math.sin(angle - spread),
    )
    right = (
        x2 - head_len * math.cos(angle + spread),
        y2 - head_len * math.sin(angle + spread),
    )
    return (x2, y2), left, right


@dataclass
class Arrow:
    """Стрелка от (x1, y1) к (x2, y2) в координатах изображения."""

    x1: float
    y1: float
    x2: float
    y2: float
    color: str = "#FF3B30"
    width: float = 6.0


@dataclass
class TextItem:
    """Текстовая пометка с левым верхним углом в (x, y)."""

    x: float
    y: float
    text: str
    size: float = 32.0
    color: str = "#FF3B30"


@dataclass
class EmojiItem:
    """Эмодзи с левым верхним углом в (x, y)."""

    x: float
    y: float
    char: str
    size: float = 48.0


@dataclass
class RectItem:
    """Прямоугольник (x, y — левый верхний угол)."""

    x: float
    y: float
    w: float
    h: float
    color: str = "#FF3B30"
    width: float = 6.0


@dataclass
class EllipseItem:
    """Эллипс в bbox (x, y, w, h)."""

    x: float
    y: float
    w: float
    h: float
    color: str = "#FF3B30"
    width: float = 6.0


@dataclass
class PolygonItem:
    """Closed shape stored in a bounding box for moving and resizing."""

    x: float
    y: float
    w: float
    h: float
    kind: str = "triangle"
    color: str = "#FF3B30"
    width: float = 6.0


def polygon_points(item: PolygonItem) -> list[tuple[float, float]]:
    if item.kind == "triangle":
        points = [(0.5, 0), (1, 1), (0, 1)]
    elif item.kind == "diamond":
        points = [(0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5)]
    elif item.kind == "hexagon":
        points = [(0.25, 0), (0.75, 0), (1, 0.5), (0.75, 1), (0.25, 1), (0, 0.5)]
    elif item.kind == "star":
        points = []
        for i in range(10):
            angle = -math.pi / 2 + i * math.pi / 5
            radius = 0.5 if i % 2 == 0 else 0.22
            points.append((0.5 + radius * math.cos(angle), 0.5 + radius * math.sin(angle)))
    else:
        raise ValueError(f"Unknown polygon: {item.kind}")
    return [(item.x + x * item.w, item.y + y * item.h) for x, y in points]


@dataclass
class PenItem:
    """Произвольный штрих (список точек в координатах изображения)."""

    points: list = field(default_factory=list)
    color: str = "#FF3B30"
    width: float = 6.0


@dataclass
class BlurItem:
    """Маска-пикселизация области (x, y, w, h)."""

    x: float
    y: float
    w: float
    h: float
    block: int = 10


@dataclass
class HighlightItem(PenItem):
    """Translucent freehand marker."""

    width: float = 24.0
    opacity: float = 0.35


@dataclass
class StepItem:
    """Numbered circle with a top-left position, like text and emoji."""

    x: float
    y: float
    number: int = 1
    size: float = 40.0
    color: str = "#FF3B30"


@dataclass
class RedactionItem:
    """Opaque redaction; unlike pixelation, it reveals no source pixels."""

    x: float
    y: float
    w: float
    h: float
    color: str = "#000000"


Annotation = Union[
    Arrow, TextItem, EmojiItem, RectItem, EllipseItem, PolygonItem, PenItem,
    BlurItem, HighlightItem, StepItem, RedactionItem,
]


def item_bbox(item) -> tuple[float, float, float, float]:
    """Ограничивающий прямоугольник аннотации (x, y, w, h)."""
    if isinstance(item, Arrow):
        x = min(item.x1, item.x2)
        y = min(item.y1, item.y2)
        return (x, y, abs(item.x2 - item.x1), abs(item.y2 - item.y1))
    if isinstance(item, TextItem):
        return (item.x, item.y, max(len(item.text), 1) * item.size * 0.6, item.size * 1.2)
    if isinstance(item, (EmojiItem, StepItem)):
        return (item.x, item.y, item.size, item.size)
    if isinstance(item, PenItem):
        if not item.points:
            return (0.0, 0.0, 0.0, 0.0)
        xs = [p[0] for p in item.points]
        ys = [p[1] for p in item.points]
        return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    return (item.x, item.y, item.w, item.h)


def move_item(item, dx: float, dy: float) -> None:
    """Сдвинуть аннотацию на (dx, dy) в координатах изображения."""
    if isinstance(item, Arrow):
        item.x1 += dx; item.y1 += dy; item.x2 += dx; item.y2 += dy
    elif isinstance(item, PenItem):
        item.points = [(x + dx, y + dy) for x, y in item.points]
    else:
        item.x += dx; item.y += dy


def scale_item(item, sx: float, sy: float, ox: float, oy: float) -> None:
    """Масштабировать аннотацию относительно точки (ox, oy)."""
    if isinstance(item, Arrow):
        item.x1 = ox + (item.x1 - ox) * sx
        item.y1 = oy + (item.y1 - oy) * sy
        item.x2 = ox + (item.x2 - ox) * sx
        item.y2 = oy + (item.y2 - oy) * sy
    elif isinstance(item, (TextItem, EmojiItem, StepItem)):
        item.x = ox + (item.x - ox) * sx
        item.y = oy + (item.y - oy) * sy
        item.size = max(4.0, item.size * sx)
    elif isinstance(item, PenItem):
        item.points = [(ox + (x - ox) * sx, oy + (y - oy) * sy) for x, y in item.points]
    else:
        item.x = ox + (item.x - ox) * sx
        item.y = oy + (item.y - oy) * sy
        item.w *= sx
        item.h *= sy


def _seg_dist(px, py, x1, y1, x2, y2) -> float:
    dx, dy = x2 - x1, y2 - y1
    ln = dx * dx + dy * dy
    t = 0.0 if ln == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / ln))
    cx, cy = x1 + t * dx, y1 + t * dy
    return math.hypot(px - cx, py - cy)


def hit_test(item, x: float, y: float, tol: float = 8.0) -> bool:
    """Попадание точки в аннотацию (с допуском tol в координатах изображения)."""
    if isinstance(item, Arrow):
        return _seg_dist(x, y, item.x1, item.y1, item.x2, item.y2) <= tol + item.width / 2
    if isinstance(item, PolygonItem):
        points = polygon_points(item)
        return any(
            _seg_dist(x, y, *points[i], *points[(i + 1) % len(points)])
            <= tol + item.width / 2
            for i in range(len(points))
        )
    if isinstance(item, PenItem):
        pts = item.points
        if len(pts) == 1:
            return math.hypot(x - pts[0][0], y - pts[0][1]) <= tol + item.width / 2
        return any(
            _seg_dist(x, y, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
            <= tol + item.width / 2
            for i in range(len(pts) - 1)
        )
    bx, by, bw, bh = item_bbox(item)
    if isinstance(item, (RectItem, EllipseItem)):
        # контур: попадание в рамку вокруг границы
        inside = bx - tol <= x <= bx + bw + tol and by - tol <= y <= by + bh + tol
        inner = bx + tol < x < bx + bw - tol and by + tol < y < by + bh - tol
        return inside and not inner
    return bx - tol <= x <= bx + bw + tol and by - tol <= y <= by + bh + tol


@dataclass
class LayerSnapshot:
    """Copied item values and an immutable external image reference.

    Original objects are retained separately so restoring history preserves
    identity, including equal-valued annotations and deleted selections.
    """

    items: list[Annotation]
    external: object = None
    _originals: tuple = field(default_factory=tuple, repr=False, compare=False)

    def matches(self, other: LayerSnapshot) -> bool:
        return self.items == other.items and self.external is other.external


@dataclass
class AnnotationLayer:
    """Transactional undo/redo, including image transforms.

    Mutate existing items between snapshot() and commit(before). add/remove
    checkpoint automatically. External images must be replaced, not mutated.
    Install hooks before clear()/mark_saved() to establish a clean image.
    """

    items: list[Annotation] = field(default_factory=list)
    capture_external: Callable[[], object] | None = field(default=None, repr=False)
    restore_external: Callable[[object], None] | None = field(default=None, repr=False)
    _undo: list[LayerSnapshot] = field(default_factory=list, init=False, repr=False)
    _redo: list[LayerSnapshot] = field(default_factory=list, init=False, repr=False)
    _saved: LayerSnapshot = field(init=False, repr=False)

    HISTORY_LIMIT = 80

    def __post_init__(self) -> None:
        self.mark_saved()

    def snapshot(self) -> LayerSnapshot:
        return LayerSnapshot(
            copy.deepcopy(self.items),
            self.capture_external() if self.capture_external is not None else None,
            tuple(self.items),
        )

    def restore(self, state: LayerSnapshot) -> None:
        """Restore values in place without recording another history entry."""
        originals = state._originals or tuple(copy.deepcopy(state.items))
        for item, saved in zip(originals, state.items):
            item.__dict__.clear()
            item.__dict__.update(copy.deepcopy(saved.__dict__))
        self.items[:] = originals
        if self.restore_external is not None:
            current = self.capture_external() if self.capture_external is not None else None
            if self.capture_external is None or current is not state.external:
                self.restore_external(state.external)

    def commit(self, before: LayerSnapshot) -> bool:
        if before.matches(self.snapshot()):
            return False
        self._undo.append(before)
        del self._undo[:-self.HISTORY_LIMIT]
        self._redo.clear()
        return True

    def add(self, item: Annotation) -> None:
        before = self.snapshot()
        self.items.append(item)
        self.commit(before)

    def undo(self) -> Annotation | bool | None:
        if not self._undo:
            return None
        before = self._undo.pop()
        current = self.snapshot()
        removed = None
        if (len(current.items) == len(before.items) + 1
                and current.items[:-1] == before.items
                and current.external is before.external
                and all(a is b for a, b in zip(self.items, before._originals))):
            removed = self.items[-1]
        self._redo.append(current)
        self.restore(before)
        return removed if removed is not None else True

    def redo(self) -> bool:
        if not self._redo:
            return False
        after = self._redo.pop()
        self._undo.append(self.snapshot())
        del self._undo[:-self.HISTORY_LIMIT]
        self.restore(after)
        return True

    def remove(self, item) -> bool:
        """Delete by identity, not dataclass equality."""
        for index, existing in enumerate(self.items):
            if existing is item:
                before = self.snapshot()
                del self.items[index]
                self.commit(before)
                return True
        return False

    def mark_saved(self) -> None:
        self._saved = self.snapshot()

    @property
    def is_dirty(self) -> bool:
        return not self._saved.matches(self.snapshot())

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def clear(self) -> None:
        """Reset for another image, discarding history and the saved baseline."""
        self.items.clear()
        self._undo.clear()
        self._redo.clear()
        self.mark_saved()

    def __len__(self) -> int:
        return len(self.items)

    def draw(self, cr, pixbuf=None) -> None:
        """Отрисовать все аннотации в текущей трансформации cairo."""
        for item in self.items:
            self.draw_item(cr, item, pixbuf)

    @staticmethod
    def draw_item(cr, item: Annotation, pixbuf=None) -> None:
        if isinstance(item, Arrow):
            AnnotationLayer._draw_arrow(cr, item)
        elif isinstance(item, (TextItem, EmojiItem)):
            text = item.text if isinstance(item, TextItem) else item.char
            color = item.color if isinstance(item, TextItem) else "#FFFFFF"
            AnnotationLayer._draw_text(cr, item.x, item.y, text, item.size, color)
        elif isinstance(item, StepItem):
            radius = item.size / 2
            cr.set_source_rgb(*parse_color(item.color))
            cr.arc(item.x + radius, item.y + radius, radius, 0, 2 * math.pi)
            cr.fill()
            text = str(item.number)
            size = item.size * min(0.55, 1.25 / max(1, len(text)))
            AnnotationLayer._draw_text(
                cr, item.x + radius, item.y + radius, text, size, "#FFFFFF", centered=True
            )
        elif isinstance(item, RedactionItem):
            cr.set_source_rgb(*parse_color(item.color))
            cr.rectangle(item.x, item.y, item.w, item.h)
            cr.fill()
        elif isinstance(item, RectItem):
            r, g, b = parse_color(item.color)
            cr.set_source_rgb(r, g, b)
            cr.set_line_width(item.width)
            cr.rectangle(item.x, item.y, item.w, item.h)
            cr.stroke()
        elif isinstance(item, EllipseItem):
            r, g, b = parse_color(item.color)
            cr.set_source_rgb(r, g, b)
            cr.set_line_width(item.width)
            cr.save()
            try:
                cr.translate(item.x + item.w / 2, item.y + item.h / 2)
                cr.scale(max(item.w / 2, 0.1), max(item.h / 2, 0.1))
                cr.arc(0, 0, 1, 0, 2 * math.pi)
            finally:
                cr.restore()
            cr.stroke()
        elif isinstance(item, PolygonItem):
            points = polygon_points(item)
            cr.set_source_rgb(*parse_color(item.color))
            cr.set_line_width(item.width)
            cr.set_line_join(1)
            cr.move_to(*points[0])
            for point in points[1:]:
                cr.line_to(*point)
            cr.close_path()
            cr.stroke()
        elif isinstance(item, PenItem):
            if len(item.points) < 2:
                return
            r, g, b = parse_color(item.color)
            if isinstance(item, HighlightItem):
                cr.set_source_rgba(r, g, b, item.opacity)
            else:
                cr.set_source_rgb(r, g, b)
            cr.set_line_width(item.width)
            cr.set_line_cap(1)
            cr.set_line_join(1)
            cr.move_to(*item.points[0])
            for pt in item.points[1:]:
                cr.line_to(*pt)
            cr.stroke()
        elif isinstance(item, BlurItem):
            AnnotationLayer._draw_pixelate(cr, pixbuf, item)
        else:  # pragma: no cover — защита от неизвестных типов
            log.warning("[draw_item] неизвестный тип аннотации: %r", item)

    @staticmethod
    def _draw_pixelate(cr, pixbuf, item: BlurItem) -> None:
        """Маска: пикселизация области исходного изображения (цензура)."""
        if pixbuf is None or item.w < 2 or item.h < 2:
            return
        import gi

        gi.require_version("Gdk", "3.0")
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import Gdk, GdkPixbuf

        pw, ph = pixbuf.get_width(), pixbuf.get_height()
        x = max(0, min(int(item.x), pw - 1))
        y = max(0, min(int(item.y), ph - 1))
        w = max(1, min(int(item.w), pw - x))
        h = max(1, min(int(item.h), ph - y))
        sub = pixbuf.new_subpixbuf(x, y, w, h)
        sw, sh = max(1, w // item.block), max(1, h // item.block)
        small = sub.scale_simple(sw, sh, GdkPixbuf.InterpType.NEAREST)
        cr.save()
        try:
            cr.rectangle(item.x, item.y, item.w, item.h)
            cr.clip()
            cr.translate(item.x, item.y)
            cr.scale(item.w / sw, item.h / sh)
            Gdk.cairo_set_source_pixbuf(cr, small, 0, 0)
            cr.get_source().set_filter(3)  # CAIRO_FILTER_NEAREST
            cr.paint()
        finally:
            cr.restore()

    @staticmethod
    def _draw_arrow(cr, arrow: Arrow) -> None:
        r, g, b = parse_color(arrow.color)
        cr.set_source_rgb(r, g, b)
        cr.set_line_width(arrow.width)
        cr.set_line_cap(1)  # CAIRO_LINE_CAP_ROUND
        tip, left, right = arrow_head_points(
            arrow.x1, arrow.y1, arrow.x2, arrow.y2, arrow.width
        )
        # Линия до основания наконечника, чтобы не торчала за остриём.
        angle = math.atan2(arrow.y2 - arrow.y1, arrow.x2 - arrow.x1)
        head_len = max(4.0 * arrow.width, 8.0)
        base_x = arrow.x2 - head_len * 0.6 * math.cos(angle)
        base_y = arrow.y2 - head_len * 0.6 * math.sin(angle)
        cr.move_to(arrow.x1, arrow.y1)
        cr.line_to(base_x, base_y)
        cr.stroke()
        cr.move_to(*tip)
        cr.line_to(*left)
        cr.line_to(*right)
        cr.close_path()
        cr.fill()

    @staticmethod
    def _draw_text(cr, x: float, y: float, text: str, size: float, color: str,
                   centered: bool = False) -> None:
        import gi

        gi.require_version("Pango", "1.0")
        gi.require_version("PangoCairo", "1.0")
        from gi.repository import Pango, PangoCairo

        r, g, b = parse_color(color)
        cr.set_source_rgb(r, g, b)
        # Кэш Pango-layout: пересоздание layout на каждый кадр дорого при
        # множестве текстовых пометок; update_layout перепривязывает к cr.
        key = (text, size)
        layout = _LAYOUT_CACHE.get(key)
        if layout is None:
            layout = PangoCairo.create_layout(cr)
            desc = Pango.FontDescription.from_string("Sans Bold")
            desc.set_absolute_size(size * Pango.SCALE)
            layout.set_font_description(desc)
            layout.set_text(text, -1)
            if len(_LAYOUT_CACHE) >= 64:
                _LAYOUT_CACHE.clear()
            _LAYOUT_CACHE[key] = layout
        else:
            PangoCairo.update_layout(cr, layout)
        if centered:
            width, height = layout.get_pixel_size()
            x -= width / 2
            y -= height / 2
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
