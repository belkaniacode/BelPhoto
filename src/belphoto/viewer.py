"""Виджет просмотра изображения: zoom колесом, панорамирование, overlay-хук.

Трансформация: widget = image * scale + offset.
Аннотации рисуются overlay-колбэком прямо в координатах изображения.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from .logging_conf import get_logger  # noqa: E402

log = get_logger(__name__)

_ZOOM_MIN = 0.05
_ZOOM_MAX = 20.0
_ZOOM_STEP = 1.25
_BG_COLOR = (0.078, 0.078, 0.086)  # #141416 — нейтральный canvas «Studio Neutral»


class ImageViewer(Gtk.DrawingArea):
    """Область просмотра с масштабированием и панорамированием."""

    def __init__(self) -> None:
        super().__init__()
        self._pixbuf = None
        self._scale = 1.0
        self._off_x = 0.0
        self._off_y = 0.0
        self._fit = True
        self._drag: tuple[float, float, float, float] | None = None
        self._overlay_cb = None
        self._crop_callback = None
        self._crop_start = None
        self._crop_end = None
        self.edit_mode = False
        self.editor_handlers = None
        self.set_can_focus(True)
        self.add_events(
            Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
            | Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.connect("draw", self._on_draw)
        self.connect("scroll-event", self._on_scroll)
        self.connect("button-press-event", self._on_button_press)
        self.connect("button-release-event", self._on_button_release)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("size-allocate", self._on_size_allocate)
        log.debug("[ImageViewer.__init__] виджет создан")

    def _on_size_allocate(self, _widget, _allocation) -> None:
        if self._fit and self._pixbuf is not None:
            self.fit_to_window()

    # ------------------------------------------------------------------ API

    def set_image(self, pixbuf) -> None:
        """Показать новое изображение, вписав его в окно."""
        self.cancel_crop()
        self._drag = None
        self._pixbuf = pixbuf
        self.fit_to_window()
        self.queue_draw()
        if pixbuf is not None:
            log.info(
                "[set_image] изображение %dx%d",
                pixbuf.get_width(),
                pixbuf.get_height(),
            )
        else:
            log.info("[set_image] изображение сброшено")

    @property
    def pixbuf(self):
        return self._pixbuf

    @property
    def scale(self) -> float:
        """Текущий масштаб (для экранных допусков в редакторе)."""
        return self._scale

    def has_image(self) -> bool:
        return self._pixbuf is not None

    def fit_to_window(self) -> None:
        """Вписать изображение в текущий размер виджета."""
        self._fit = True
        if self._pixbuf is None:
            return
        aw = max(self.get_allocated_width(), 1)
        ah = max(self.get_allocated_height(), 1)
        iw = self._pixbuf.get_width()
        ih = self._pixbuf.get_height()
        self._scale = min(aw / iw, ah / ih, 1.0)
        self._off_x = (aw - iw * self._scale) / 2
        self._off_y = (ah - ih * self._scale) / 2
        self.queue_draw()
        log.debug("[fit_to_window] scale=%.3f", self._scale)

    def zoom_to_100(self) -> None:
        """Масштаб 100% с центрированием."""
        if self._pixbuf is None:
            return
        self._fit = False
        self._scale = 1.0
        aw = self.get_allocated_width()
        ah = self.get_allocated_height()
        self._off_x = (aw - self._pixbuf.get_width()) / 2
        self._off_y = (ah - self._pixbuf.get_height()) / 2
        self.queue_draw()
        log.debug("[zoom_to_100] scale=1.0")

    def zoom_by(self, factor: float, anchor_x: float | None = None,
                anchor_y: float | None = None) -> None:
        """Масштабировать к точке виджета (по умолчанию — центр)."""
        if self._pixbuf is None:
            return
        if anchor_x is None:
            anchor_x = self.get_allocated_width() / 2
            anchor_y = self.get_allocated_height() / 2
        ix, iy = self.widget_to_image(anchor_x, anchor_y)
        new_scale = max(_ZOOM_MIN, min(_ZOOM_MAX, self._scale * factor))
        self._scale = new_scale
        self._off_x = anchor_x - ix * new_scale
        self._off_y = anchor_y - iy * new_scale
        self._fit = False
        self.queue_draw()
        log.debug(
            "[zoom_by] factor=%.3f scale=%.3f offset=(%.1f, %.1f)",
            factor, new_scale, self._off_x, self._off_y,
        )

    def toggle_fit_100(self) -> None:
        """Двойной клик: переключение «вписать / 100%»."""
        if self._fit:
            self.zoom_to_100()
        else:
            self.fit_to_window()

    def widget_to_image(self, x: float, y: float) -> tuple[float, float]:
        """Координаты виджета -> координаты изображения."""
        return (x - self._off_x) / self._scale, (y - self._off_y) / self._scale

    def image_to_widget(self, x: float, y: float) -> tuple[float, float]:
        """Координаты изображения -> координаты виджета."""
        return x * self._scale + self._off_x, y * self._scale + self._off_y

    def set_overlay(self, callback) -> None:
        """Хук отрисовки аннотаций: callback(cr) в координатах изображения."""
        self._overlay_cb = callback
        log.debug("[set_overlay] callback=%s", callback is not None)

    def set_edit_mode(self, enabled: bool, handlers=None) -> None:
        """Режим редактирования: события мыши уходят обработчикам редактора."""
        self.edit_mode = enabled
        self.editor_handlers = handlers
        self._drag = None
        log.info("[set_edit_mode] enabled=%s", enabled)

    @property
    def cropping(self):
        return self._crop_callback is not None

    def begin_crop(self, callback):
        if self.has_image():
            self.cancel_crop()
            self._crop_callback = callback
            self.grab_focus()
            self._set_cursor("crosshair")

    def cancel_crop(self):
        self._crop_callback = None
        self._crop_start = self._crop_end = None
        self._set_cursor(None)
        self.queue_draw()

    def _crop_point(self, x, y):
        ix, iy = self.widget_to_image(x, y)
        return (max(0, min(ix, self._pixbuf.get_width())),
                max(0, min(iy, self._pixbuf.get_height())))

    def _draw_crop(self, cr):
        if self._crop_start is None or self._crop_end is None:
            return
        x1, y1 = self._crop_start
        x2, y2 = self._crop_end
        x, y, w, h = min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)
        cr.save()
        try:
            import cairo
            cr.rectangle(0, 0, self._pixbuf.get_width(), self._pixbuf.get_height())
            cr.rectangle(x, y, w, h)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.set_source_rgba(0, 0, 0, 0.55)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.5 / self._scale)
            cr.rectangle(x, y, w, h)
            cr.stroke()
        finally:
            cr.restore()

    # -------------------------------------------------------------- события

    def _on_draw(self, _widget, cr) -> bool:
        cr.save()
        try:
            cr.set_source_rgb(*_BG_COLOR)
            cr.paint()
            if self._pixbuf is not None:
                cr.translate(self._off_x, self._off_y)
                cr.scale(self._scale, self._scale)
                Gdk.cairo_set_source_pixbuf(cr, self._pixbuf, 0, 0)
                cr.paint()
                if self._overlay_cb is not None:
                    self._overlay_cb(cr)
                self._draw_crop(cr)
        except Exception:
            log.exception("[draw] failed to render image annotations")
        finally:
            # GTK shares this context with subsequent widget draw handlers.
            cr.restore()
        return False

    def _on_scroll(self, _widget, event) -> bool:
        if self._pixbuf is None:
            return False
        factor = None
        if event.direction == Gdk.ScrollDirection.UP:
            factor = _ZOOM_STEP
        elif event.direction == Gdk.ScrollDirection.DOWN:
            factor = 1 / _ZOOM_STEP
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            ok, dx, dy = event.get_scroll_deltas()
            if ok and dy != 0:
                factor = _ZOOM_STEP ** (-dy)
        if factor is None:
            return False
        self.zoom_by(factor, event.x, event.y)
        return True

    def _on_button_press(self, _widget, event) -> bool:
        if self._pixbuf is None:
            return False
        self.grab_focus()
        if self.cropping:
            if event.button == 1:
                self._crop_start = self._crop_end = self._crop_point(event.x, event.y)
                self.queue_draw()
            return True
        if event.button not in (1, 2):
            return False
        # Зажатое колесо (средняя кнопка) — панорамирование в любом режиме.
        if event.button == 2:
            self._drag = (event.x, event.y, self._off_x, self._off_y)
            self._set_cursor("grabbing")
            log.debug("[pan] средняя кнопка зажата (%.1f, %.1f)", event.x, event.y)
            return True
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            if not self.edit_mode:
                self.toggle_fit_100()
                return True
            if self.editor_handlers is not None:
                ix, iy = self.widget_to_image(event.x, event.y)
                self.editor_handlers.edit_text_at(ix, iy, event)
                return True
        if self.edit_mode and self.editor_handlers is not None:
            ix, iy = self.widget_to_image(event.x, event.y)
            self.editor_handlers.on_press(ix, iy, event)
            return True
        if event.button == 1:
            self._drag = (event.x, event.y, self._off_x, self._off_y)
            return True
        return False

    def _on_motion(self, _widget, event) -> bool:
        if self.cropping:
            if self._crop_start is not None:
                self._crop_end = self._crop_point(event.x, event.y)
                self.queue_draw()
            return True
        if self._drag is not None:
            sx, sy, ox, oy = self._drag
            self._off_x = ox + (event.x - sx)
            self._off_y = oy + (event.y - sy)
            self._fit = False
            self.queue_draw()
            return True
        if self.edit_mode and self.editor_handlers is not None:
            ix, iy = self.widget_to_image(event.x, event.y)
            self.editor_handlers.on_motion(ix, iy, event)
            return True
        return False

    def _on_button_release(self, _widget, event) -> bool:
        if self.cropping:
            if event.button == 1 and self._crop_start is not None:
                x1, y1 = self._crop_start
                x2, y2 = self._crop_point(event.x, event.y)
                x, y = int(min(x1, x2)), int(min(y1, y2))
                w, h = int(abs(x2 - x1)), int(abs(y2 - y1))
                callback = self._crop_callback
                self.cancel_crop()
                callback(x, y, w, h)
            return True
        if event.button not in (1, 2):
            return False
        if event.button == 2 and self._drag is not None:
            self._drag = None
            self._set_cursor(None)
            log.debug(
                "[pan] средняя кнопка отпущена offset=(%.1f, %.1f)",
                self._off_x, self._off_y,
            )
            return True
        if self.edit_mode and self.editor_handlers is not None:
            ix, iy = self.widget_to_image(event.x, event.y)
            self.editor_handlers.on_release(ix, iy, event)
            return True
        if self._drag is not None and event.button == 1:
            self._drag = None
            log.debug(
                "[pan] offset=(%.1f, %.1f) scale=%.3f",
                self._off_x, self._off_y, self._scale,
            )
            return True
        return False

    def _set_cursor(self, name: str | None) -> None:
        """Курсор-обратная связь при панорамировании (grabbing / сброс)."""
        window = self.get_window()
        if window is None:
            return
        if name is None:
            window.set_cursor(None)
            return
        try:
            cursor = Gdk.Cursor.new_from_name(self.get_display(), name)
            window.set_cursor(cursor)
        except Exception as exc:  # noqa: BLE001 — курсор не критичен
            log.debug("[_set_cursor] курсор %s недоступен: %s", name, exc)
