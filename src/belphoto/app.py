"""Окно BelPhoto: открытие файла, навигация по папке, горячие клавиши."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from .annotations import AnnotationLayer  # noqa: E402
from .editor import EditorController  # noqa: E402
from .export import build_copy_path, flatten_pixbuf, save_annotated  # noqa: E402
from .folder import neighbors  # noqa: E402
from .loader import ImageLoadError, load_image  # noqa: E402
from .logging_conf import get_logger  # noqa: E402
from .prefetch import PixbufCache
from .async_loader import AsyncImageLoader  # noqa: E402
from .theme import apply_theme  # noqa: E402
from .viewer import ImageViewer  # noqa: E402

log = get_logger(__name__)


class BelPhotoApplication(Gtk.Application):
    """GTK-приложение BelPhoto (единственный экземпляр, окна на файл).

    Файлы приходят через GApplication (HANDLES_OPEN): при повторном запуске
    с файлом работающий primary-экземпляр получает do_open и открывает окно
    для кликного файла; запуск без файла — do_activate с пустым окном.
    """

    def __init__(self) -> None:
        super().__init__(
            application_id="org.belphoto.Viewer",
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self._window = None
        log.debug("[BelPhotoApplication.__init__] приложение создано")

    def _ensure_window(self) -> "BelPhotoWindow":
        """Одно окно на экземпляр: новые клики не плодят дубликаты окон."""
        if self._window is None:
            self._window = BelPhotoWindow(self)
            self._window.show_all()
        return self._window

    def do_activate(self) -> None:  # noqa: N802 (GTK override)
        log.debug("[do_activate] START (без файла)")
        self._ensure_window().present()

    def do_open(self, files, n_files, hint) -> None:  # noqa: N802
        log.info("[do_open] файлов=%d", n_files)
        window = self._ensure_window()
        for f in files[:n_files]:
            window.open_path(f.get_path())
        window.present()


class BelPhotoWindow(Gtk.ApplicationWindow):
    """Главное окно просмотрщика."""

    def __init__(self, app: Gtk.Application, path: str | None = None) -> None:
        super().__init__(application=app)
        # Единственность окна в процессе гарантирует _ensure_window (возврат
        # существующего); межпроцессная — single_instance.claim (flock+каналы).
        apply_theme()
        self.set_default_size(1000, 700)
        self.set_title("BelPhoto")
        # The entrypoint selects X11/SSD on Plasma before importing GTK;
        # decorated=True alone still gives GTK3 client decorations on Wayland.
        self.set_decorated(True)
        self._current: Path | None = None
        self._index = -1
        self._total = 0
        self._status_timeout = None
        self._loading = False
        self._closed = False
        self._is_fullscreen = False
        self._paste_generation = 0
        self._file_dialog = None
        self._confirming = False
        self._clipboard_unsaved = False

        # --- шапка ---------------------------------------------------------
        # Keep application controls inside the content area, separate from
        # the window-manager frame and its native title buttons.
        self.headerbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.headerbar.get_style_context().add_class("bp-header")
        log.debug("[FIX] шапка собрана как обычный виджет окна (без Gtk.HeaderBar)")

        self.prev_button = Gtk.Button()
        self.prev_button.set_image(
            Gtk.Image.new_from_icon_name("go-previous-symbolic", Gtk.IconSize.BUTTON)
        )
        self.prev_button.set_tooltip_text("Предыдущая картинка (←)")
        self.prev_button.get_style_context().add_class("bp-nav")
        self.prev_button.set_valign(Gtk.Align.CENTER)
        self.prev_button.connect("clicked", lambda *_: self.navigate(-1))
        self.next_button = Gtk.Button()
        self.next_button.set_image(
            Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.BUTTON)
        )
        self.next_button.set_tooltip_text("Следующая картинка (→)")
        self.next_button.get_style_context().add_class("bp-nav")
        self.next_button.set_valign(Gtk.Align.CENTER)
        self.next_button.connect("clicked", lambda *_: self.navigate(1))
        hb = self.headerbar
        hb.pack_start(self.prev_button, False, False, 0)
        hb.pack_start(self.next_button, False, False, 0)

        self.counter_label = Gtk.Label(label="")
        self.counter_label.get_style_context().add_class("bp-counter")
        self.counter_label.set_valign(Gtk.Align.CENTER)
        hb.pack_start(self.counter_label, False, False, 0)
        hb.pack_start(Gtk.Box(), True, True, 0)

        self.edit_button = Gtk.ToggleButton(label="Редактировать")
        self.edit_button.set_tooltip_text("Режим пометок (E)")
        self.edit_button.get_style_context().add_class("bp-edit-toggle")
        self.edit_button.set_valign(Gtk.Align.CENTER)
        self.edit_button.connect("toggled", self._on_edit_toggled)
        hb.pack_end(self.edit_button, False, False, 0)

        self.save_button = Gtk.Button()
        save_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        save_box.pack_start(Gtk.Label(label="Сохранить копию"), False, False, 0)
        keycap = Gtk.Label(label="Ctrl+S")
        keycap.get_style_context().add_class("bp-keycap")
        save_box.pack_start(keycap, False, False, 0)
        self.save_button.add(save_box)
        self.save_button.set_tooltip_text("Сохранить как новую копию (Ctrl+S)")
        self.save_button.get_style_context().add_class("bp-save")
        self.save_button.set_valign(Gtk.Align.CENTER)
        self.save_button.connect("clicked", self._on_save_clicked)
        self.save_button.set_no_show_all(True)  # показывается только в режиме редактирования
        hb.pack_end(self.save_button, False, False, 0)

        # --- центральная часть ---------------------------------------------
        self.info_bar = Gtk.InfoBar()
        self.info_bar.set_message_type(Gtk.MessageType.ERROR)
        self.info_bar.set_show_close_button(True)
        self.info_bar.get_style_context().add_class("bp-error")
        self.info_label = Gtk.Label(label="")
        self.info_label.set_line_wrap(True)
        self.info_bar.get_content_area().add(self.info_label)
        self.info_bar.connect("response", lambda *_: self._hide_forced(self.info_bar))
        self.info_bar.set_no_show_all(True)

        # Two tool rows on the left, persistent color/size controls on the right.
        self.tools_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.tools_row.get_style_context().add_class("bp-toolbar")
        self.tools_row.get_style_context().add_class("bp-toolbar-row")
        self.tools_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.tools_column.pack_start(self.action_row, False, False, 0)
        self.tools_row.pack_start(self.tools_column, False, False, 0)
        self.toolbar_slot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.toolbar_slot.set_valign(Gtk.Align.CENTER)
        self.editor_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.toolbar_slot.add(self.editor_content)
        self.edit_actions_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.edit_actions_bar.set_no_show_all(True)
        self.toolbar_slot.set_no_show_all(True)

        self.viewer = ImageViewer()
        # Overlay вокруг canvas: плавающие панели редактора живут внутри окна,
        # отдельных top-level окон (popover) не создаётся вовсе.
        self.view_overlay = Gtk.Overlay()
        self.view_overlay.add(self.viewer)
        self._layer = AnnotationLayer()
        self._editor = EditorController(self.viewer, self._layer, overlay=self.view_overlay)
        self._toolbar_mounted = False  # панель строится лениво при первом входе в режим
        self._pixcache = PixbufCache(load_image)
        self._async_loader = AsyncImageLoader(load_image, GLib.idle_add)
        self._layer.capture_external = lambda: self.viewer.pixbuf
        self._layer.restore_external = self.viewer.set_image
        self._syncing_edit = False

        self.actions_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.action_row.pack_start(self.actions_bar, False, False, 0)
        self.action_row.pack_start(self.edit_actions_bar, False, False, 0)
        self.tools_row.pack_end(self.toolbar_slot, False, False, 0)
        self.action_buttons = {}
        for name, icon, tooltip, callback in (
            ("open", "document-open-symbolic", "Открыть (Ctrl+O)", self.open_dialog),
            ("copy", "edit-copy-symbolic", "Копировать результат (Ctrl+C)", self.copy_image),
            ("paste", "edit-paste-symbolic", "Вставить изображение (Ctrl+V)", self.paste_image),
            ("rotate-left", "object-rotate-left-symbolic", "Повернуть влево", lambda: self.transform_image("left")),
            ("rotate-right", "object-rotate-right-symbolic", "Повернуть вправо", lambda: self.transform_image("right")),
            ("flip", "object-flip-horizontal-symbolic", "Отразить горизонтально", lambda: self.transform_image("flip")),
            ("crop", "edit-cut-symbolic", "Обрезать: выделите область, Esc — отмена", self.start_crop),
            ("undo", "edit-undo-symbolic", "Отменить (Ctrl+Z)", self.undo),
            ("redo", "edit-redo-symbolic", "Повторить (Ctrl+Shift+Z)", self.redo),
            ("save-as", "document-save-as-symbolic", "Сохранить как (Ctrl+Shift+S)", self.save_as),
            ("actual-size", "zoom-original-symbolic", "Масштаб 100% (1)", self.viewer.zoom_to_100),
            ("fit", "zoom-fit-best-symbolic", "Вписать (0)", self.viewer.fit_to_window),
            ("fullscreen", "view-fullscreen-symbolic", "Полный экран (F11)", self.toggle_fullscreen),
        ):
            button = Gtk.Button()
            button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
            button.get_style_context().add_class("bp-tool")
            button.set_tooltip_text(tooltip)
            button.connect("clicked", lambda _button, action=callback: action())
            if name in ("copy", "flip", "crop", "undo", "redo", "save-as"):
                self.edit_actions_bar.pack_start(button, False, False, 0)
            else:
                self.actions_bar.pack_start(button, False, False, 0)
            self.action_buttons[name] = button

        self.status_label = Gtk.Label(label="", xalign=0.0)
        self.status_label.get_style_context().add_class("bp-status")
        self.status_label.set_margin_start(8)
        self.status_label.set_margin_end(8)
        self.status_label.set_margin_bottom(4)
        self.status_label.set_no_show_all(True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(self.headerbar, False, False, 0)
        box.pack_start(self.tools_row, False, False, 0)
        box.pack_start(self.info_bar, False, False, 0)
        box.pack_start(self.view_overlay, True, True, 0)
        box.pack_start(self.status_label, False, False, 0)
        self.add(box)

        self.connect("key-press-event", self._on_key_press)
        self.connect("delete-event", self._on_delete)
        self.connect("destroy", self._on_destroy)
        self.connect("window-state-event", self._on_window_state)
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_add_uri_targets()
        self.connect("drag-data-received", self._on_drop)
        self._update_actions()
        self._update_nav_buttons()
        log.debug("[BelPhotoWindow.__init__] окно создано path=%r", path)
        if path:
            self.open_path(path)

    # ------------------------------------------------- видимость панелей
    # GTK3: флаг no_show_all блокирует show_all() даже при прямом вызове на
    # виджете, поэтому для явного показа снимаем флаг, а при скрытии возвращаем.

    @staticmethod
    def _show_forced(widget) -> None:
        widget.set_no_show_all(False)
        widget.show_all()

    @staticmethod
    def _hide_forced(widget) -> None:
        widget.hide()
        widget.set_no_show_all(True)

    # ------------------------------------------------------------- открытие

    def open_path(self, path: str | Path) -> bool:
        """Open asynchronously; never apply stale decoder results."""
        path = Path(path).expanduser().resolve()
        if self._closed:
            return False
        if path == self._current and self.viewer.has_image() and not self._loading:
            return True
        if not self._confirm_discard_annotations():
            return False
        self._paste_generation += 1
        self._async_loader.cancel()
        self._exit_edit_mode()
        self.viewer.set_image(None)
        self._layer.clear()
        self._current = path
        self._clipboard_unsaved = False
        self._loading = True
        self._index, self._total, _, _ = neighbors(path)
        self.set_title(path.name)
        self._hide_forced(self.info_bar)
        self.set_status("Загрузка…", 30)
        self._update_nav_buttons()
        self._update_counter()
        self._update_actions()
        pixbuf = self._pixcache.take(path)
        if pixbuf is not None:
            self._image_loaded(path, pixbuf, None)
        else:
            self._async_loader.request(path, self._image_loaded)
        return True

    def _image_loaded(self, path, pixbuf, error):
        if self._closed or path != self._current:
            return False
        self._loading = False
        self._clear_status()
        if error is not None:
            self.show_error(f"Не удалось открыть «{Path(path).name}»: {error}")
        else:
            self.viewer.set_image(pixbuf)
            self._layer.clear()
            self._layer.mark_saved()
            _, _, previous, following = neighbors(path)
            for neighbor in (previous, following):
                if neighbor is not None:
                    self._pixcache.request(neighbor)
        self._update_actions()
        return False

    def _update_counter(self):
        self.counter_label.set_text(
            f"{self._index + 1} / {self._total}" if self._index >= 0 else "— / —"
        )

    def _update_actions(self):
        ready = self.viewer.has_image() and not self._loading
        self.edit_button.set_sensitive(ready)
        self.toolbar_slot.set_sensitive(ready)
        self.save_button.set_sensitive(ready)
        for name, button in self.action_buttons.items():
            button.set_sensitive(name in ("open", "paste", "fullscreen") or ready)

    def show_error(self, message: str) -> None:
        self.info_label.set_text(message)
        self._show_forced(self.info_bar)

    def set_status(self, message: str, timeout_sec: int = 6) -> None:
        """Статус-сообщение внизу окна с автоочисткой."""
        self.status_label.set_text(message)
        self.status_label.show()
        if self._status_timeout is not None:
            GLib.source_remove(self._status_timeout)
        self._status_timeout = GLib.timeout_add_seconds(
            timeout_sec, self._clear_status
        )

    def _clear_status(self) -> bool:
        if self._status_timeout is not None:
            GLib.source_remove(self._status_timeout)
        self.status_label.set_text("")
        self.status_label.hide()
        self._status_timeout = None
        return False

    # ------------------------------------------------------------ навигация

    def navigate(self, delta: int) -> None:
        """Перейти к предыдущей (-1) / следующей (+1) картинке папки."""
        if self._current is None:
            return
        _, _, prev_path, next_path = neighbors(self._current)
        target = prev_path if delta < 0 else next_path
        if target is None:
            log.debug("[navigate] граница списка delta=%d", delta)
            return
        log.info("[navigate] переход к %s", target.name)
        self.open_path(target)

    def _update_nav_buttons(self) -> None:
        if self._current is None:
            self.prev_button.set_sensitive(False)
            self.next_button.set_sensitive(False)
            return
        _, _, prev_path, next_path = neighbors(self._current)
        self.prev_button.set_sensitive(prev_path is not None)
        self.next_button.set_sensitive(next_path is not None)
        log.debug(
            "[_update_nav_buttons] prev=%s next=%s",
            prev_path is not None, next_path is not None,
        )

    # -------------------------------------------------------------- клавиши

    def _focus_is_entry(self) -> bool:
        focus = self.get_focus()
        return isinstance(focus, Gtk.Editable)

    def _on_key_press(self, _widget, event) -> bool:
        name = Gdk.keyval_name(event.keyval)
        state = event.state & Gtk.accelerator_get_default_mod_mask()
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        if name == "Escape":
            if self._editor.float_open() is not None:
                self._editor.close_float()
            elif self.viewer.cropping:
                self._cancel_crop()
            elif self._is_fullscreen:
                self.unfullscreen()
            elif self.edit_button.get_active():
                self._exit_edit_mode()
            else:
                return False
            return True
        if self._focus_is_entry():
            return False
        if self._editor.float_open() == "text":
            return False
        if self._editor.float_open() is not None:
            return False
        if name == "F11":
            self.toggle_fullscreen()
            return True
        if ctrl:
            if name in ("o", "O", "щ", "Щ"):
                self.open_dialog()
            elif name in ("c", "C", "с", "С"):
                self.copy_image()
            elif name in ("v", "V", "м", "М"):
                self.paste_image()
            elif name in ("s", "S", "ы", "Ы"):
                self.save_as() if shift else self.save_copy()
            elif name in ("z", "Z", "я", "Я"):
                self.redo() if shift else self.undo()
            elif name in ("y", "Y", "н", "Н"):
                self.redo()
            else:
                return False
            return True
        if self.viewer.cropping:
            return False
        if name in ("Left", "KP_Left"):
            self.navigate(-1)
        elif name in ("Right", "KP_Right"):
            self.navigate(1)
        elif name in ("plus", "equal", "KP_Add"):
            self.viewer.zoom_by(1.25)
        elif name in ("minus", "KP_Subtract"):
            self.viewer.zoom_by(1 / 1.25)
        elif name in ("0", "KP_0"):
            self.viewer.fit_to_window()
        elif name in ("1", "KP_1"):
            self.viewer.zoom_to_100()
        elif name in ("e", "E", "у", "У"):
            self.edit_button.set_active(not self.edit_button.get_active())
        elif name in ("Delete", "KP_Delete") and self.edit_button.get_active():
            self._editor.delete_selected()
        else:
            return False
        return True

    # ------------------------------------------------- editing and files

    def _confirm_discard_annotations(self) -> bool:
        if self._confirming:
            return False
        if not self._layer.is_dirty and not self._clipboard_unsaved:
            return True
        self._confirming = True
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE, text="Сохранить изменения?",
        )
        dialog.format_secondary_text("Оригинал не изменится. Несохранённые правки будут потеряны.")
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Не сохранять", Gtk.ResponseType.NO)
        dialog.add_button("Сохранить копию", Gtk.ResponseType.YES)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        try:
            response = dialog.run()
            dialog.hide()
            if response == Gtk.ResponseType.YES:
                return self.save_copy()
            return response == Gtk.ResponseType.NO
        finally:
            dialog.destroy()
            self._confirming = False

    def _on_delete(self, *_):
        return not self._confirm_discard_annotations()

    def _on_destroy(self, *_):
        self._closed = True
        self._paste_generation += 1
        self._async_loader.close()
        self._pixcache.close()
        if self._status_timeout is not None:
            GLib.source_remove(self._status_timeout)
            self._status_timeout = None
        if self._file_dialog is not None:
            self._file_dialog.destroy()
        dialog = getattr(self._editor, "_color_dialog", None)
        if dialog is not None:
            dialog.destroy()
        app = self.get_application()
        if app is not None and getattr(app, "_window", None) is self:
            app._window = None

    def _on_window_state(self, _widget, event):
        self._is_fullscreen = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
        return False

    def toggle_fullscreen(self):
        if self._is_fullscreen:
            self.unfullscreen()
        else:
            self.fullscreen()

    def _on_drop(self, _widget, context, _x, _y, selection, _info, timestamp):
        accepted = False
        for uri in selection.get_uris() or []:
            path = Gio.File.new_for_uri(uri).get_path()
            if path is not None:
                accepted = self.open_path(path)
                break
        Gtk.drag_finish(context, accepted, False, timestamp)

    def open_dialog(self):
        if self._file_dialog is not None:
            self._file_dialog.present()
            return
        dialog = Gtk.FileChooserDialog(title="Открыть изображение", transient_for=self,
                                       action=Gtk.FileChooserAction.OPEN, modal=True)
        dialog.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Открыть", Gtk.ResponseType.OK)
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Изображения")
        file_filter.add_pixbuf_formats()
        dialog.add_filter(file_filter)
        if self._current is not None:
            dialog.set_current_folder(str(self._current.parent))
        self._file_dialog = dialog
        def response(chooser, result):
            path = chooser.get_filename() if result == Gtk.ResponseType.OK else None
            self._file_dialog = None
            chooser.destroy()
            if path:
                self.open_path(path)
        dialog.connect("response", response)
        dialog.show()

    def copy_image(self):
        if not self.viewer.has_image() or self._loading:
            return False
        try:
            image = flatten_pixbuf(self.viewer.pixbuf, self._layer)
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clipboard.set_image(image)
            clipboard.store()
            self.set_status("Изображение с пометками скопировано")
            return True
        except Exception as exc:
            self.show_error(f"Не удалось скопировать: {exc}")
            return False

    def paste_image(self):
        self._paste_generation += 1
        generation = self._paste_generation
        def received(_clipboard, pixbuf, _data):
            if self._closed or generation != self._paste_generation:
                return
            if pixbuf is None:
                self.set_status("В буфере обмена нет изображения")
                return
            if not self._confirm_discard_annotations():
                return
            if self._closed or generation != self._paste_generation:
                return
            self._async_loader.cancel()
            self._exit_edit_mode()
            self._current = None
            self._clipboard_unsaved = True
            self._loading = False
            self.viewer.set_image(pixbuf.copy())
            self._layer.clear()
            self.set_title("Из буфера обмена — BelPhoto")
            self._index, self._total = -1, 0
            self._update_counter()
            self._update_nav_buttons()
            self._hide_forced(self.info_bar)
            self._update_actions()
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_image(received, None)

    def _apply_pixels(self, transform):
        self._set_annotation_controls(True)
        if not self.viewer.has_image() or self._loading:
            return False
        self._editor.disable()
        before = self._layer.snapshot()
        try:
            rendered = flatten_pixbuf(self.viewer.pixbuf, self._layer)
            result = transform(rendered)
            if result is None:
                raise ValueError("Изображение не изменено")
        except Exception as exc:
            self.show_error(f"Не удалось изменить изображение: {exc}")
            if self.edit_button.get_active():
                self._editor.enable()
            return False
        self.viewer.set_image(result)
        self._layer.items.clear()
        self._layer.commit(before)
        if self.edit_button.get_active():
            self._editor.enable()
        self.set_status("Изменение применено. Ctrl+Z — отменить")
        return True

    def transform_image(self, operation):
        rotations = {"left": GdkPixbuf.PixbufRotation.COUNTERCLOCKWISE,
                     "right": GdkPixbuf.PixbufRotation.CLOCKWISE}
        if operation in rotations:
            return self._apply_pixels(lambda image: image.rotate_simple(rotations[operation]))
        if operation == "flip":
            return self._apply_pixels(lambda image: image.flip(True))
        return False

    def _set_annotation_controls(self, sensitive):
        if self._toolbar_mounted:
            self._editor.ensure_toolbar().set_sensitive(sensitive)
            self._editor.tools_box.set_sensitive(sensitive)

    def _cancel_crop(self):
        self._set_annotation_controls(True)
        if self.viewer.cropping:
            self.viewer.cancel_crop()
            if self.edit_button.get_active():
                self._editor.enable()

    def undo(self):
        self._cancel_crop()
        return self._editor.undo()

    def redo(self):
        self._cancel_crop()
        return self._editor.redo()

    def start_crop(self):
        if not self.viewer.has_image() or self._loading:
            return
        self._editor.disable()
        self._set_annotation_controls(False)
        self.viewer.begin_crop(self._finish_crop)
        self.set_status("Выделите область мышью. Esc — отменить обрезку")

    def _finish_crop(self, x, y, w, h):
        self._set_annotation_controls(True)
        if w >= 2 and h >= 2:
            self._apply_pixels(lambda image: image.new_subpixbuf(x, y, w, h).copy())
        elif self.edit_button.get_active():
            self._editor.enable()

    def _exit_edit_mode(self) -> None:
        if self.edit_button.get_active():
            self.edit_button.set_active(False)

    def _on_edit_toggled(self, button) -> None:
        if self._syncing_edit:
            return
        self.viewer.cancel_crop()
        self.toolbar_slot.set_sensitive(True)
        self._set_annotation_controls(True)
        active = button.get_active()
        log.info("[edit] переключён режим редактирования: %s", active)
        if active:
            if not self._editor.enable():
                self._syncing_edit = True
                button.set_active(False)
                self._syncing_edit = False
                self.set_status("Сначала откройте изображение")
                return
            if not self._toolbar_mounted:
                self.editor_content.pack_start(self._editor.ensure_toolbar(), False, False, 0)
                self.tools_column.pack_start(self._editor.tools_box, False, False, 0)
                self._editor.tools_box.set_no_show_all(True)
                self._toolbar_mounted = True
            self._show_forced(self.edit_actions_bar)
            self._show_forced(self._editor.tools_box)
            self._show_forced(self.toolbar_slot)
            self._show_forced(self.save_button)
            self.set_status("Режим редактирования: Esc — выйти, Ctrl+S — сохранить копию")
        else:
            self._editor.disable()
            self._hide_forced(self.edit_actions_bar)
            if self._toolbar_mounted:
                self._hide_forced(self._editor.tools_box)
            self._hide_forced(self.toolbar_slot)
            self._hide_forced(self.save_button)

    def _on_save_clicked(self, _button) -> None:
        self.save_copy()

    def _save_to(self, dest):
        if not self.viewer.has_image() or self._loading:
            self.set_status("Нет изображения для сохранения")
            return False
        try:
            save_annotated(self.viewer.pixbuf, self._layer, dest)
        except Exception as exc:
            self.show_error(f"Не удалось сохранить копию: {exc}")
            return False
        self._layer.mark_saved()
        self._clipboard_unsaved = False
        self._hide_forced(self.info_bar)
        self.set_status(f"Копия сохранена: {Path(dest).name}")
        if self._current is not None:
            self._index, self._total, _, _ = neighbors(self._current)
            self._update_counter()
            self._update_nav_buttons()
        return True

    def save_copy(self) -> bool:
        """Keep the source untouched; clipboard images use Save As."""
        if not self.viewer.has_image() or self._loading:
            self.set_status("Нет изображения для сохранения")
            return False
        if self._current is None:
            return self.save_as()
        return self._save_to(build_copy_path(self._current))

    def save_as(self) -> bool:
        if not self.viewer.has_image() or self._loading:
            return False
        if self._file_dialog is not None:
            self._file_dialog.present()
            return False
        dialog = Gtk.FileChooserDialog(title="Сохранить новую копию", transient_for=self,
                                       action=Gtk.FileChooserAction.SAVE, modal=True)
        dialog.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Сохранить", Gtk.ResponseType.OK)
        dialog.set_do_overwrite_confirmation(True)
        if self._current is not None:
            dialog.set_current_folder(str(self._current.parent))
            dialog.set_current_name(build_copy_path(self._current).name)
        else:
            dialog.set_current_name("Изображение.png")
        file_filter = Gtk.FileFilter()
        file_filter.set_name("PNG / JPEG")
        for pattern in ("*.png", "*.jpg", "*.jpeg"):
            file_filter.add_pattern(pattern)
        dialog.add_filter(file_filter)
        self._file_dialog = dialog
        generation = self._paste_generation
        image = self.viewer.pixbuf
        try:
            response = dialog.run()
            filename = dialog.get_filename() if response == Gtk.ResponseType.OK else None
        finally:
            self._file_dialog = None
            dialog.destroy()
        if (not filename or self._closed or generation != self._paste_generation
                or image is not self.viewer.pixbuf):
            return False
        dest = Path(filename)
        if not dest.suffix:
            dest = dest.with_suffix(".png")
        if dest.suffix.lower() not in (".png", ".jpg", ".jpeg"):
            self.show_error("Выберите расширение .png, .jpg или .jpeg")
            return False
        if dest.exists():
            self.show_error("Файл уже существует. Выберите новое имя — оригиналы не перезаписываются.")
            return False
        return self._save_to(dest)
