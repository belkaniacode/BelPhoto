"""Режим редактирования: выбор/стрелка/фигуры/кисть/маска/текст/эмодзи.

Панель инструментов + контроллер событий мыши. Аннотации создаются
в координатах изображения; предпросмотр рисуется поверх через overlay-хук.
Выделенный объект можно перемещать и масштабировать за угловой маркер.
"""

from __future__ import annotations

import copy
import math

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .annotations import (  # noqa: E402
    AnnotationLayer,
    Arrow,
    BlurItem,
    EllipseItem,
    EmojiItem,
    HighlightItem,
    PenItem,
    PolygonItem,
    RectItem,
    RedactionItem,
    StepItem,
    TextItem,
    hit_test,
    item_bbox,
    move_item,
    scale_item,
)
from .logging_conf import get_logger  # noqa: E402

log = get_logger(__name__)

PALETTE = ["#FF3B30", "#FF9500", "#FFCC00", "#34C759", "#007AFF", "#FFFFFF"]

EMOJIS = [
    "👍", "❤️", "😂", "😮", "😢", "😡",
    "✅", "❌", "⭐", "🔥", "🎉", "💡",
    "⚠️", "❓", "❗", "👀", "🙏", "💯",
    "➡️", "⬅️", "⬆️", "⬇️", "✍️", "📌",
]

_TOOL_LABELS = {
    "select": "Выбор",
    "arrow": "Стрелка",
    "shapes": "Фигуры",
    "pen": "Кисть",
    "mask": "Маска",
    "text": "Текст",
    "emoji": "Эмодзи",
    "highlight": "Маркер",
    "step": "Номер шага",
    "redact": "Закрыть область",
}

# Icon-only панель как в популярных редакторах: имена symbolic-иконок.
_TOOL_ICONS = {
    "select": "belphoto-select-symbolic",
    "arrow": "belphoto-arrow-symbolic",
    "shapes": "belphoto-shapes-symbolic",
    "pen": "belphoto-pen-symbolic",
    "mask": "belphoto-mask-symbolic",
    "text": "belphoto-text-symbolic",
    "emoji": "belphoto-emoji-symbolic",
    "highlight": "draw-highlight-symbolic",
    "step": "view-list-ordered-symbolic",
    "redact": "changes-prevent-symbolic",
}


SHAPE_KINDS = ("rect", "square", "circle", "ellipse", "triangle", "diamond", "star", "hexagon")


def make_shape(kind, x, y, w, h, color, width):
    if kind in ("rect", "square"):
        return RectItem(x, y, w, h, color=color, width=width)
    if kind in ("ellipse", "circle"):
        return EllipseItem(x, y, w, h, color=color, width=width)
    return PolygonItem(x, y, w, h, kind=kind, color=color, width=width)


def shape_icon(kind):
    icon = Gtk.DrawingArea()
    # Decorative icons must share the button's GdkWindow, not intercept clicks.
    icon.set_has_window(False)
    icon.set_size_request(24, 24)

    def draw(widget, cr):
        color = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        cr.save()
        try:
            # Reuse annotation geometry so the icon matches the drawn shape.
            width, height = (20, 13) if kind in ("rect", "ellipse") else (18, 18)
            item = make_shape(kind, (24 - width) / 2, (24 - height) / 2,
                              width, height, "#FFFFFF", 1.7)
            cr.push_group()
            AnnotationLayer.draw_item(cr, item)
            mask = cr.pop_group()
            cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
            cr.mask(mask)
        finally:
            cr.restore()
        return False

    icon.connect("draw", draw)
    return icon


class EditorController:
    """Обрабатывает события мыши в режиме редактирования и строит панель."""

    def __init__(self, viewer, layer: AnnotationLayer, overlay=None) -> None:
        self.viewer = viewer
        self.layer = layer
        # Gtk.Overlay вокруг viewer: сюда монтируются плавающие панели ввода.
        # Никаких Gtk.Popover/Gtk.Window — отдельных GdkWindow не существует,
        # поэтому «окно в окне» невозможно ни на одном WM.
        self._overlay = overlay
        self.tool = "select"
        self.color = PALETTE[0]
        self.size = 8.0  # толщина стрелки; текст = size*4, эмодзи = size*8
        self.shape_kind = "rect"
        self.selected = None
        self._drag_mode: str | None = None  # new / move / resize
        self._start = (0.0, 0.0)
        self._orig = None
        self._drag_before = None
        self._orig_bbox = (0.0, 0.0, 0.0, 0.0)
        self._pending = None
        self._float: Gtk.Box | None = None  # плавающая панель внутри overlay
        self._float_kind: str | None = None
        self._text_target = None
        self._text_entry = None
        self._syncing_style = False
        self._color_dialog = None
        self._toolbar: Gtk.Box | None = None  # ленивая сборка: ускоряет открытие окна
        viewer.set_overlay(self._draw_overlay)
        log.debug("[EditorController.__init__] tool=%s color=%s", self.tool, self.color)

    def ensure_toolbar(self) -> Gtk.Box:
        """Построить панель инструментов при первом обращении (лениво)."""
        if self._toolbar is None:
            self._toolbar = self._build_toolbar()
            log.info("[editor.ensure_toolbar] панель инструментов построена")
        return self._toolbar

    # ------------------------------------------------------------- панель

    def _build_toolbar(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        # Kept separate so the window can place tools below image actions.
        self.tools_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.tools_box.get_style_context().add_class("bp-tools")
        group: Gtk.RadioButton | None = None
        self._tool_buttons: dict[str, Gtk.RadioButton] = {}
        for tool in _TOOL_LABELS:
            btn = Gtk.RadioButton.new_from_widget(group)
            btn.set_mode(False)  # вид toggle-кнопки
            icon_name = _TOOL_ICONS[tool]
            if not Gtk.IconTheme.get_default().has_icon(icon_name):
                icon_name = {
                    "highlight": "draw-freehand-symbolic",
                    "step": "list-add-symbolic",
                    "redact": "edit-clear-symbolic",
                }.get(tool, "applications-graphics-symbolic")
            btn.set_image(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON))
            if tool != "shapes":
                btn.set_tooltip_text(_TOOL_LABELS[tool])
            btn.get_style_context().add_class("bp-tool")
            if group is None:
                group = btn
                btn.set_active(True)
            btn.connect("toggled", self._on_tool_toggled, tool)
            if tool == "shapes":
                btn.set_has_tooltip(False)
                btn.set_image(shape_icon(self.shape_kind))
                btn.connect("clicked", self._on_shapes_clicked)
            self.tools_box.pack_start(btn, False, False, 0)
            self._tool_buttons[tool] = btn

        sep1 = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        sep1.get_style_context().add_class("bp-sep")
        box.pack_start(sep1, False, False, 4)

        self._color_buttons: list[Gtk.ToggleButton] = []
        color_group: Gtk.RadioButton | None = None
        for color in PALETTE:
            btn = Gtk.RadioButton.new_from_widget(color_group)
            btn.set_mode(False)
            btn.set_tooltip_text(color)
            btn.get_style_context().add_class("bp-swatch")
            # Точный круг: фиксированный размер + центрирование, иначе кнопка
            # растягивается на высоту панели и становится овалом.
            btn.set_size_request(20, 20)
            btn.set_valign(Gtk.Align.CENTER)
            btn.set_halign(Gtk.Align.CENTER)
            if color_group is None:
                color_group = btn
                btn.set_active(True)
            css = Gtk.CssProvider()
            # Специфичность выше theme button:hover — свотч всегда своего цвета.
            css.load_from_data(
                f"button.bp-swatch, button.bp-swatch:hover, button.bp-swatch:active "
                f"{{ background-color: {color}; background-image: none; }}".encode()
            )
            btn.get_style_context().add_provider(
                css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
            )
            btn.connect("toggled", self._on_color_toggled, color)
            box.pack_start(btn, False, False, 0)
            self._color_buttons.append(btn)

        self.custom_color_button = Gtk.RadioButton.new_from_widget(color_group)
        self.custom_color_button.set_mode(False)
        self.custom_color_button.set_image(
            Gtk.Image.new_from_icon_name("color-select-symbolic", Gtk.IconSize.BUTTON)
        )
        self.custom_color_button.set_tooltip_text("Выбрать цвет")
        self.custom_color_button.get_style_context().add_class("bp-tool")
        self.custom_color_button.set_valign(Gtk.Align.CENTER)
        self.custom_color_button.connect("clicked", self._on_custom_color_clicked)
        box.pack_start(self.custom_color_button, False, False, 0)
        self._color_dialog = None

        sep2 = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        sep2.get_style_context().add_class("bp-sep")
        box.pack_start(sep2, False, False, 4)

        self.size_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 2, 64, 1
        )
        self.size_scale.get_style_context().add_class("bp-scale")
        self.size_scale.set_draw_value(False)  # без «плавающего» числа над треком
        self.size_scale.set_value(self.size)
        self.size_scale.set_size_request(80, -1)
        self.size_scale.set_tooltip_text("Толщина стрелки / размер текста и эмодзи")
        self.size_scale.connect("value-changed", self._on_size_changed)
        box.pack_start(self.size_scale, False, False, 0)

        return box

    def _on_tool_toggled(self, button, tool: str) -> None:
        if button.get_active():
            self.cancel_interaction()
            self.tool = tool
            self.selected = None
            self.viewer.queue_draw()
            log.info("[editor] выбран инструмент: %s", tool)

    def _on_shapes_clicked(self, button) -> None:
        """Open an explicit shape chooser beneath the toolbar button."""
        if self.tool != "shapes":
            return
        if self.float_open() == "shapes":
            self._close_float()
            return
        panel = self._ensure_float()
        self._close_float()
        for child in panel.get_children():
            panel.remove(child)
        grid = Gtk.Grid()
        grid.set_row_spacing(4)
        grid.set_column_spacing(4)
        self._shape_options = {}
        for index, kind in enumerate(SHAPE_KINDS):
            option = Gtk.ToggleButton()
            option.set_image(shape_icon(kind))
            option.set_size_request(42, 42)
            option.set_active(self.shape_kind == kind)
            option.connect("clicked", self._on_shape_chosen, kind)
            grid.attach(option, index % 4, index // 4, 1, 1)
            self._shape_options[kind] = option
        panel.pack_start(grid, False, False, 0)
        self._float_kind = "shapes"
        position = button.translate_coordinates(self._overlay, 0, 0) if self._overlay is not None else None
        self._show_float(panel, position[0] - 10 if position else 0, 0)
        self._shape_options[self.shape_kind].grab_focus()

    def _on_shape_chosen(self, _button, kind: str) -> None:
        self.shape_kind = kind
        self._tool_buttons["shapes"].set_image(shape_icon(kind))
        self._tool_buttons["shapes"].show_all()
        self._close_float()
        self.viewer.grab_focus()
        log.debug("[editor] фигура: %s", kind)

    def _on_color_toggled(self, button, color: str) -> None:
        if button.get_active() and not self._syncing_style:
            self._set_color(color)

    def _on_custom_color_clicked(self, button) -> None:
        if self._syncing_style or not button.get_active():
            return
        if self._color_dialog is not None:
            self._color_dialog.present()
            return
        self._close_float()
        dialog = Gtk.ColorChooserDialog(
            title="Выбрать цвет", transient_for=self.viewer.get_toplevel(), modal=True
        )
        dialog.set_use_alpha(False)
        rgba = Gdk.RGBA()
        rgba.parse(self.color)
        dialog.set_rgba(rgba)
        self._color_dialog = dialog
        dialog.connect("response", self._on_custom_color_response)
        dialog.connect("destroy", self._on_color_dialog_destroyed)
        dialog.show()

    def _on_custom_color_response(self, dialog, response) -> None:
        if response == Gtk.ResponseType.OK:
            rgba = dialog.get_rgba()
            color = "#{:02X}{:02X}{:02X}".format(
                *(max(0, min(255, round(channel * 255)))
                  for channel in (rgba.red, rgba.green, rgba.blue))
            )
            self._set_color(color)
            self.custom_color_button.set_tooltip_text(self.color)
        # Cancel restores the selection indicator as well as the actual color.
        if self.color in PALETTE:
            self._color_buttons[PALETTE.index(self.color)].set_active(True)
        else:
            self.custom_color_button.set_active(True)
        dialog.destroy()
        self.viewer.grab_focus()

    def _on_color_dialog_destroyed(self, dialog) -> None:
        if self._color_dialog is dialog:
            self._color_dialog = None

    def _set_color(self, color: str) -> None:
        self.color = color
        if self._drag_mode is not None:
            self.cancel_interaction()
        if self._selected_exists() and hasattr(self.selected, "color"):
            before = self.layer.snapshot()
            self.selected.color = color
            self.layer.commit(before)
        self.viewer.queue_draw()

    def _on_size_changed(self, scale) -> None:
        if self._syncing_style:
            return
        self.size = scale.get_value()
        if self._drag_mode is not None:
            self.cancel_interaction()
        if self._selected_exists():
            before = self.layer.snapshot()
            item = self.selected
            if hasattr(item, "width"):
                item.width = self.size * (3 if isinstance(item, HighlightItem) else 1)
            elif isinstance(item, (TextItem, EmojiItem, StepItem)):
                item.size = self.size * (8 if isinstance(item, EmojiItem) else 4)
            elif isinstance(item, BlurItem):
                item.block = max(2, round(self.size))
            self.layer.commit(before)
        self.viewer.queue_draw()

    def _selected_exists(self) -> bool:
        return any(item is self.selected for item in self.layer.items)

    def _sync_style(self) -> None:
        if not self._selected_exists():
            return
        item = self.selected
        self._syncing_style = True
        try:
            if hasattr(item, "color"):
                self.color = item.color
                if self._toolbar is not None:
                    if self.color in PALETTE:
                        self._color_buttons[PALETTE.index(self.color)].set_active(True)
                    else:
                        self.custom_color_button.set_active(True)
                        self.custom_color_button.set_tooltip_text(self.color)
            if hasattr(item, "width"):
                self.size = item.width / (3 if isinstance(item, HighlightItem) else 1)
            elif isinstance(item, (TextItem, EmojiItem, StepItem)):
                self.size = item.size / (8 if isinstance(item, EmojiItem) else 4)
            elif isinstance(item, BlurItem):
                self.size = item.block
            if self._toolbar is not None:
                self.size_scale.set_value(self.size)
        finally:
            self._syncing_style = False

    # --------------------------------------------------------- режим/события

    def enable(self) -> bool:
        """Войти в режим редактирования. False, если изображения нет."""
        if not self.viewer.has_image():
            log.warning("[editor.enable] нет загруженного изображения")
            return False
        self.viewer.set_edit_mode(True, self)
        # [FIX] панель скрыта при входе в режим — не должна ловить клики
        self._close_float()
        self.viewer.queue_draw()
        log.info("[editor.enable] режим редактирования включён")
        return True

    def disable(self) -> None:
        self.cancel_interaction()
        self.selected = None
        self.viewer.set_edit_mode(False, None)
        self.viewer.queue_draw()
        log.info("[editor.disable] режим редактирования выключен")

    def cancel_interaction(self) -> bool:
        """Discard previews and restore an uncommitted in-place drag."""
        active = self._drag_mode is not None or self.float_open() is not None
        if self._drag_mode in ("move", "resize"):
            self._restore_orig()
        self._pending = None
        self._drag_mode = None
        self._orig = None
        self._drag_before = None
        self._close_float()
        if self._color_dialog is not None:
            self._color_dialog.destroy()
        self.viewer.queue_draw()
        return active

    def undo(self) -> bool:
        transient = self.cancel_interaction()
        self.selected = None
        changed = transient or bool(self.layer.undo())
        self.viewer.queue_draw()
        return changed

    def redo(self) -> bool:
        self.cancel_interaction()
        self.selected = None
        changed = self.layer.redo()
        self.viewer.queue_draw()
        return changed

    def on_press(self, ix: float, iy: float, event) -> None:
        if getattr(event, "button", 1) != 1:
            return
        self.cancel_interaction()
        scale = max(self.viewer.scale, 0.001)
        tol = 8.0 / scale
        if self.tool == "select":
            self._press_select(ix, iy, tol)
            return
        if self.tool == "arrow":
            self._pending = Arrow(ix, iy, ix, iy, color=self.color, width=self.size)
        elif self.tool == "shapes":
            self._pending = make_shape(self.shape_kind, ix, iy, 0.0, 0.0, self.color, self.size)
        elif self.tool == "pen":
            self._pending = PenItem(points=[(ix, iy)], color=self.color, width=self.size)
        elif self.tool == "highlight":
            self._pending = HighlightItem(points=[(ix, iy)], color=self.color,
                                          width=self.size * 3)
        elif self.tool == "redact":
            self._pending = RedactionItem(ix, iy, 0.0, 0.0)
        elif self.tool == "step":
            number = max((item.number for item in self.layer.items
                          if isinstance(item, StepItem)), default=0) + 1
            item = StepItem(ix, iy, number, size=self.size * 4, color=self.color)
            self.layer.add(item)
            self.selected = item
            self.viewer.queue_draw()
        elif self.tool == "mask":
            self._pending = BlurItem(ix, iy, 0.0, 0.0)
        elif self.tool == "text":
            self._open_text_panel(ix, iy, event.x, event.y)
        elif self.tool == "emoji":
            self._open_emoji_panel(ix, iy, event.x, event.y)
        if self._pending is not None:
            self._drag_mode = "new"
            self._start = (ix, iy)
            log.debug("[editor.on_press] %s начат (%.1f, %.1f)", self.tool, ix, iy)

    def _press_select(self, ix: float, iy: float, tol: float) -> None:
        # Угловой маркер выделенного объекта — масштабирование.
        if self._selected_exists():
            bx, by, bw, bh = item_bbox(self.selected)
            hx, hy = bx + bw, by + bh
            if math.hypot(ix - hx, iy - hy) <= tol * 1.5:
                self._drag_mode = "resize"
                self._drag_before = self.layer.snapshot()
                self._orig = copy.deepcopy(self.selected)
                self._orig_bbox = (bx, by, bw, bh)
                self._start = (ix, iy)
                return
        # Иначе — поиск объекта под курсором (сверху вниз) и перемещение.
        for item in reversed(self.layer.items):
            if hit_test(item, ix, iy, tol):
                self.selected = item
                self._sync_style()
                self._drag_mode = "move"
                self._drag_before = self.layer.snapshot()
                self._orig = copy.deepcopy(item)
                self._start = (ix, iy)
                self.viewer.queue_draw()
                log.debug("[editor.select] выбран %s", type(item).__name__)
                return
        self.selected = None
        self._drag_mode = None
        self.viewer.queue_draw()

    def on_motion(self, ix: float, iy: float, _event) -> None:
        if self._drag_mode == "move" and self.selected is not None:
            self._restore_orig()
            move_item(self.selected, ix - self._start[0], iy - self._start[1])
            self.viewer.queue_draw()
            return
        if self._drag_mode == "resize" and self.selected is not None:
            bx, by, bw, bh = self._orig_bbox
            sx = (ix - bx) / bw if bw > 1 else 1.0
            sy = (iy - by) / bh if bh > 1 else 1.0
            sx = max(0.05, sx)
            sy = max(0.05, sy)
            self._restore_orig()
            scale_item(self.selected, sx, sy, bx, by)
            self.viewer.queue_draw()
            return
        p = self._pending
        if p is None:
            return
        if isinstance(p, Arrow):
            p.x2, p.y2 = ix, iy
        elif isinstance(p, PenItem):
            lx, ly = p.points[-1]
            if math.hypot(ix - lx, iy - ly) > 1.0:
                p.points.append((ix, iy))
        else:
            p.w = ix - self._start[0]
            p.h = iy - self._start[1]
            if self.tool == "shapes" and self.shape_kind in ("square", "circle"):
                side = max(abs(p.w), abs(p.h))
                p.w = math.copysign(side, p.w)
                p.h = math.copysign(side, p.h)
        self.viewer.queue_draw()

    def _restore_orig(self) -> None:
        """Вернуть выбранный объект к состоянию начала drag (без накопления)."""
        if self._orig is not None and self.selected is not None:
            self.selected.__dict__.update(copy.deepcopy(self._orig).__dict__)

    def on_release(self, ix: float, iy: float, _event) -> None:
        if getattr(_event, "button", 1) != 1:
            return
        if self._drag_mode in ("move", "resize"):
            self.on_motion(ix, iy, _event)
            if self._drag_before is not None:
                self.layer.commit(self._drag_before)
            self._drag_before = None
            self._drag_mode = None
            self._orig = None
            log.debug("[editor.on_release] объект преобразован")
            self.viewer.queue_draw()
            return
        if self._pending is not None:
            self.on_motion(ix, iy, _event)
        p = self._pending
        self._pending = None
        self._drag_mode = None
        if p is None:
            return
        if isinstance(p, Arrow):
            p.x2, p.y2 = ix, iy
            ok = math.hypot(p.x2 - p.x1, p.y2 - p.y1) >= 2.0
        elif isinstance(p, PenItem):
            ok = len(p.points) >= 2
        else:
            if p.w < 0:
                p.x += p.w
                p.w = -p.w
            if p.h < 0:
                p.y += p.h
                p.h = -p.h
            ok = p.w >= 3.0 and p.h >= 3.0
        if ok:
            self.layer.add(p)
            self.selected = p
            log.debug("[editor.on_release] добавлен %s", type(p).__name__)
        else:
            log.debug("[editor.on_release] слишком мало — отброшено")
        self.viewer.queue_draw()

    def delete_selected(self) -> bool:
        """Удалить выделенный объект (клавиша Delete)."""
        if self.selected is None:
            return False
        self.cancel_interaction()
        ok = self.layer.remove(self.selected)
        self.selected = None
        self.viewer.queue_draw()
        return ok

    # ------------------------------------------- плавающие панели (без окон)
    # Gtk.Popover в GTK3/X11 — отдельный top-level GdkWindow: на некоторых WM
    # он получает собственные декорации и выглядит как «окно в окне».
    # Поэтому ввод текста и сетка эмодзи — обычные дочерние виджеты Gtk.Overlay
    # внутри главного окна: никаких дополнительных окон и grab-ов не создаётся.

    def _ensure_float(self) -> Gtk.Box:
        if self._float is None:
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            panel.get_style_context().add_class("bp-float-panel")
            panel.set_halign(Gtk.Align.START)
            panel.set_valign(Gtk.Align.START)
            panel.set_no_show_all(True)
            panel.connect("key-press-event", self._on_float_key)
            if self._overlay is not None:
                self._overlay.add_overlay(panel)
                # [FIX] скрытая панель не должна перехватывать клики по canvas:
                # pass-through включаем для скрытого состояния и выключаем
                # при показе, чтобы кнопки/поле ввода панели работали.
                self._overlay.set_overlay_pass_through(panel, True)
                log.debug("[FIX] overlay: плавающая панель смонтирована pass-through")
            self._float = panel
        return self._float

    def _on_float_key(self, _panel, event) -> bool:
        if Gdk.keyval_name(event.keyval) == "Escape":
            self._close_float()
            return True
        return False

    def _close_float(self) -> None:
        if self._float is not None:
            self._float.hide()
            # [FIX] скрытая панель пропускает клики к canvas
            if self._overlay is not None:
                self._overlay.set_overlay_pass_through(self._float, True)
        self._float_kind = None
        self._text_target = None
        self._text_entry = None

    def float_open(self) -> str | None:
        """Вид открытой плавающей панели ('text'/'emoji'/'shapes') или None."""
        if self._float is not None and self._float.get_visible():
            return self._float_kind
        return None

    def close_float(self) -> None:
        """Публичное закрытие плавающей панели (Esc из окна)."""
        self._close_float()

    def _show_float(self, panel: Gtk.Box, wx: float, wy: float) -> None:
        """Показать панель у точки клика, не выходя за границы canvas."""
        panel.set_no_show_all(False)
        panel.show_all()
        panel.set_no_show_all(True)  # защита от show_all() главного окна
        # [FIX] видимая панель принимает клики по своим кнопкам
        if self._overlay is not None:
            self._overlay.set_overlay_pass_through(panel, False)
        aw = self._overlay.get_allocated_width() if self._overlay is not None else 0
        ah = self._overlay.get_allocated_height() if self._overlay is not None else 0
        pw = panel.get_preferred_width()[1]
        ph = panel.get_preferred_height()[1]
        x = int(wx) + 10
        y = int(wy) + 10
        if aw > 0:
            x = min(max(8, x), max(8, aw - pw - 8))
        if ah > 0:
            y = min(max(8, y), max(8, ah - ph - 8))
        panel.set_margin_start(x)
        panel.set_margin_top(y)
        log.debug("[editor] панель открыта у (%d, %d)", x, y)

    def edit_text_at(self, ix: float, iy: float, event) -> bool:
        """Open an existing topmost text annotation for a viewer double-click."""
        if getattr(event, "button", 1) != 1:
            return False
        self.cancel_interaction()
        tol = 8.0 / max(self.viewer.scale, 0.001)
        for item in reversed(self.layer.items):
            if hit_test(item, ix, iy, tol):
                if not isinstance(item, TextItem):
                    return False
                self.selected = item
                self._sync_style()
                self._open_text_panel(item.x, item.y, event.x, event.y, target=item)
                self.viewer.queue_draw()
                return True
        return False

    def _open_text_panel(self, ix: float, iy: float, wx: float, wy: float,
                         target: TextItem | None = None) -> None:
        panel = self._ensure_float()
        self._close_float()
        for child in panel.get_children():
            panel.remove(child)
        entry = Gtk.Entry()
        entry.set_placeholder_text("Текст пометки…")
        entry.set_width_chars(24)
        self._text_target = target
        self._text_entry = entry
        if target is not None:
            entry.set_text(target.text)
            entry.select_region(0, -1)
        hint = Gtk.Label(label="Enter — сохранить, Esc — закрыть", xalign=0.0)
        hint.get_style_context().add_class("bp-dim")

        def commit(*_args) -> None:
            if (self.float_open() != "text" or self._text_target is not target
                    or self._text_entry is not entry):
                return
            text = entry.get_text().strip()
            if text:
                if target is None:
                    item = TextItem(ix, iy, text, size=self.size * 4, color=self.color)
                    self.layer.add(item)
                    self.selected = item
                elif any(item is target for item in self.layer.items):
                    before = self.layer.snapshot()
                    target.text = text
                    self.layer.commit(before)
                    self.selected = target
                self.viewer.queue_draw()
            self._close_float()

        entry.connect("activate", commit)
        # Альтернатива Enter: кнопка мышью, если фокус ввода потерян.
        add_btn = Gtk.Button(label="Сохранить" if target is not None else "Добавить")
        add_btn.connect("clicked", commit)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.pack_start(entry, True, True, 0)
        row.pack_start(add_btn, False, False, 0)
        panel.pack_start(row, False, False, 0)
        panel.pack_start(hint, False, False, 0)
        self._float_kind = "text"
        self._show_float(panel, wx, wy)
        # Фокус в idle: клик по canvas может перехватить фокус после обработчика.
        GLib.idle_add(entry.grab_focus)
        log.debug("[editor] панель текста открыта (%.1f, %.1f)", ix, iy)

    def _open_emoji_panel(self, ix: float, iy: float, wx: float, wy: float) -> None:
        panel = self._ensure_float()
        self._close_float()
        for child in panel.get_children():
            panel.remove(child)
        grid = Gtk.Grid()
        grid.get_style_context().add_class("bp-emoji-grid")
        grid.set_row_spacing(2)
        grid.set_column_spacing(2)
        for i, emoji in enumerate(EMOJIS):
            btn = Gtk.Button(label=emoji)
            btn.connect("clicked", self._on_emoji_chosen, ix, iy, emoji)
            grid.attach(btn, i % 6, i // 6, 1, 1)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_height(240)
        scroll.set_propagate_natural_height(True)
        scroll.add(grid)
        panel.pack_start(scroll, False, False, 0)
        self._float_kind = "emoji"
        self._show_float(panel, wx, wy)
        log.debug("[editor] панель эмодзи открыта (%.1f, %.1f)", ix, iy)

    def _on_emoji_chosen(self, _btn, ix: float, iy: float, emoji: str) -> None:
        item = EmojiItem(ix, iy, emoji, size=self.size * 8)
        self.layer.add(item)
        self.selected = item
        log.debug("[editor] эмодзи добавлен: %s (%.1f, %.1f)", emoji, ix, iy)
        self.viewer.queue_draw()
        self._close_float()

    # ------------------------------------------------------------- отрисовка

    def _draw_overlay(self, cr) -> None:
        pixbuf = self.viewer.pixbuf
        self.layer.draw(cr, pixbuf)
        if self._pending is not None:
            AnnotationLayer.draw_item(cr, self._pending, pixbuf)
        if self.selected is not None and self.tool == "select":
            self._draw_selection(cr, self.selected)

    def _draw_selection(self, cr, item) -> None:
        """Пунктирная рамка выделения + угловой маркер масштаба."""
        bx, by, bw, bh = item_bbox(item)
        scale = self.viewer.scale
        pad = 4.0 / scale
        cr.save()
        cr.set_source_rgb(0.55, 0.36, 0.96)
        cr.set_line_width(1.5 / scale)
        cr.set_dash([6.0 / scale, 4.0 / scale], 0)
        cr.rectangle(bx - pad, by - pad, bw + 2 * pad, bh + 2 * pad)
        cr.stroke()
        cr.set_dash([], 0)
        hs = 8.0 / scale
        cr.rectangle(bx + bw - hs / 2, by + bh - hs / 2, hs, hs)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(0.55, 0.36, 0.96)
        cr.set_line_width(1.5 / scale)
        cr.stroke()
        cr.restore()
