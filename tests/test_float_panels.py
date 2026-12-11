"""Поведенческий тест плавающих панелей редактора БЕЗ GTK (stub-и gi).

Доказывает: панели монтируются в overlay ровно один раз, переиспользуются,
позиция клампится по границам canvas, Enter/клик/Esc закрывают панель и
добавляют аннотацию в слой. Stub Gtk намеренно НЕ содержит Popover/Window:
любая попытка создать отдельное окно уронила бы тест AttributeError.
"""

import sys
import types
import unittest


class _Style:
    def __init__(self):
        self.classes = []

    def add_class(self, name):
        self.classes.append(name)


class _Widget:
    def __init__(self, **kwargs):
        self.children = []
        self.visible = False
        self.no_show_all = False
        self.handlers = {}
        self.margins = {}
        self.style = _Style()
        self.props = dict(kwargs)
        self.preferred = (200, 100)

    def get_style_context(self):
        return self.style

    def connect(self, signal, cb, *args):
        self.handlers.setdefault(signal, []).append((cb, args))

    def emit(self, signal, *extra):
        return [cb(self, *extra, *args) for cb, args in self.handlers.get(signal, [])]

    def pack_start(self, child, *a):
        self.children.append(child)

    def add(self, child):
        self.children.append(child)

    def remove(self, child):
        self.children.remove(child)

    def get_children(self):
        return list(self.children)

    def show_all(self):
        if not self.no_show_all:
            self.visible = True

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def get_visible(self):
        return self.visible

    def set_no_show_all(self, v):
        self.no_show_all = v

    def set_halign(self, v):
        self.props["halign"] = v

    def set_valign(self, v):
        self.props["valign"] = v

    def set_margin_start(self, v):
        self.margins["start"] = v

    def set_margin_top(self, v):
        self.margins["top"] = v

    def get_preferred_width(self):
        return (self.preferred[0], self.preferred[0])

    def get_preferred_height(self):
        return (self.preferred[1], self.preferred[1])

    def set_size_request(self, *a):
        pass

    def set_tooltip_text(self, t):
        self.props["tooltip"] = t


class _Box(_Widget):
    def __init__(self, orientation=None, spacing=0):
        super().__init__(orientation=orientation, spacing=spacing)


class _Entry(_Widget):
    def __init__(self):
        super().__init__()
        self.text = ""

    def set_placeholder_text(self, t):
        self.props["placeholder"] = t

    def set_width_chars(self, n):
        self.props["width_chars"] = n

    def get_text(self):
        return self.text

    def grab_focus(self):
        self.props["focused"] = True


class _Label(_Widget):
    def __init__(self, label="", xalign=None):
        super().__init__(label=label, xalign=xalign)


class _Grid(_Widget):
    def set_row_spacing(self, n):
        pass

    def set_column_spacing(self, n):
        pass

    def attach(self, child, *a):
        self.children.append(child)


class _Button(_Widget):
    def __init__(self, label=""):
        super().__init__(label=label)


class _Scrolled(_Widget):
    def set_policy(self, *a):
        pass

    def set_max_content_height(self, n):
        self.props["max_h"] = n

    def set_propagate_natural_height(self, v):
        pass


class _Orient:
    HORIZONTAL = 0
    VERTICAL = 1


class _Align:
    START = 0
    CENTER = 1


class _Policy:
    NEVER = 0
    AUTOMATIC = 1


def _install_gi_stub():
    gi = types.ModuleType("gi")
    gi.require_version = lambda *a: None
    repo = types.ModuleType("gi.repository")
    gtk = types.ModuleType("gi.repository.Gtk")
    gtk.Box = _Box
    gtk.Entry = _Entry
    gtk.Label = _Label
    gtk.Grid = _Grid
    gtk.Button = _Button
    gtk.ScrolledWindow = _Scrolled
    gtk.Orientation = _Orient
    gtk.Align = _Align
    gtk.PolicyType = _Policy
    # намеренно НЕТ Gtk.Popover / Gtk.Window / Gtk.Dialog
    gdk = types.ModuleType("gi.repository.Gdk")
    gdk.keyval_name = lambda kv: {65307: "Escape"}.get(kv, "other")
    glib = types.ModuleType("gi.repository.GLib")
    glib.idle_add = lambda fn, *a: (fn(*a), 1)[1]
    repo.Gtk = gtk
    repo.Gdk = gdk
    repo.GLib = glib
    gi.repository = repo
    sys.modules["gi"] = gi
    sys.modules["gi.repository"] = repo
    sys.modules["gi.repository.Gtk"] = gtk
    sys.modules["gi.repository.Gdk"] = gdk
    sys.modules["gi.repository.GLib"] = glib


class _ViewerStub:
    def __init__(self):
        self.scale = 1.0
        self.pixbuf = None
        self.overlay_cb = None
        self.draws = 0

    def set_overlay(self, cb):
        self.overlay_cb = cb

    def queue_draw(self):
        self.draws += 1

    def has_image(self):
        return True

    def set_edit_mode(self, *a):
        pass


class _OverlayStub:
    def __init__(self, w=800, h=600):
        self.overlays = []
        self.pass_through = {}
        self.w = w
        self.h = h

    def add_overlay(self, widget):
        self.overlays.append(widget)

    def set_overlay_pass_through(self, widget, value):
        # контракт Gtk.Overlay: True — виджет не перехватывает события
        self.pass_through[widget] = value

    def get_allocated_width(self):
        return self.w

    def get_allocated_height(self):
        return self.h


class TestFloatPanels(unittest.TestCase):
    def setUp(self):
        self._saved = {k: sys.modules.get(k) for k in
                       ("gi", "gi.repository", "gi.repository.Gtk",
                        "gi.repository.Gdk", "gi.repository.GLib",
                        "belphoto.editor")}
        _install_gi_stub()
        sys.modules.pop("belphoto.editor", None)
        from belphoto.editor import EditorController  # noqa: PLC0415
        from belphoto.annotations import AnnotationLayer  # noqa: PLC0415
        self.overlay = _OverlayStub()
        self.viewer = _ViewerStub()
        self.layer = AnnotationLayer()
        self.ed = EditorController(self.viewer, self.layer, overlay=self.overlay)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def _event(self, x, y):
        return types.SimpleNamespace(x=x, y=y)

    def test_text_panel_mounted_once_and_clamped(self):
        self.ed.tool = "text"
        self.ed.on_press(10, 10, self._event(790, 590))
        self.assertEqual(len(self.overlay.overlays), 1)
        panel = self.overlay.overlays[0]
        self.assertTrue(panel.visible)
        # кламп: панель 200x100 не выходит за canvas 800x600
        self.assertLessEqual(panel.margins["start"], 800 - 200 - 8)
        self.assertLessEqual(panel.margins["top"], 600 - 100 - 8)
        self.assertGreaterEqual(panel.margins["start"], 8)
        entry = panel.children[0].children[0]
        self.assertTrue(entry.props.get("focused"))
        self.assertEqual(self.ed.float_open(), "text")

    def test_enter_commits_text_and_closes(self):
        self.ed.tool = "text"
        self.ed.on_press(50, 60, self._event(100, 100))
        panel = self.overlay.overlays[0]
        entry = panel.children[0].children[0]
        entry.text = "  пометка  "
        entry.emit("activate")
        self.assertEqual(len(self.layer), 1)
        self.assertEqual(self.layer.items[0].text, "пометка")
        self.assertFalse(panel.visible)
        self.assertIsNone(self.ed.float_open())

    def test_add_button_commits_without_enter(self):
        self.ed.tool = "text"
        self.ed.on_press(5, 6, self._event(40, 40))
        panel = self.overlay.overlays[0]
        row = panel.children[0]
        entry, add_btn = row.children[0], row.children[1]
        entry.text = "через кнопку"
        add_btn.emit("clicked")
        self.assertEqual(len(self.layer), 1)
        self.assertEqual(self.layer.items[0].text, "через кнопку")
        self.assertFalse(panel.visible)

    def test_hidden_panel_passes_through_and_visible_does_not(self):
        """Скрытая панель не ловит клики по canvas; видимая — принимает."""
        self.ed.tool = "text"
        self.ed.on_press(1, 1, self._event(10, 10))
        panel = self.overlay.overlays[0]
        self.assertFalse(self.overlay.pass_through.get(panel),
                         "видимая панель должна принимать клики по своим кнопкам")
        self.ed._close_float()
        self.assertTrue(self.overlay.pass_through.get(panel),
                        "скрытая панель должна пропускать клики к canvas")

    def test_enable_enters_with_panel_passing_through(self):
        self.ed.tool = "text"
        self.ed.on_press(1, 1, self._event(10, 10))
        self.assertTrue(self.ed.enable())
        panel = self.overlay.overlays[0]
        self.assertFalse(panel.visible)
        self.assertTrue(self.overlay.pass_through.get(panel))

    def test_emoji_panel_reuses_same_widget(self):
        self.ed.tool = "text"
        self.ed.on_press(1, 1, self._event(10, 10))
        self.ed.tool = "emoji"
        self.ed.on_press(2, 2, self._event(20, 20))
        self.assertEqual(len(self.overlay.overlays), 1, "панель должна переиспользоваться")
        panel = self.overlay.overlays[0]
        self.assertTrue(panel.visible)
        scroll = panel.children[0]
        grid = scroll.children[0]
        self.assertEqual(len(grid.children), 24)
        grid.children[0].emit("clicked")
        self.assertEqual(len(self.layer), 1)
        self.assertFalse(panel.visible)

    def test_escape_closes_panel(self):
        self.ed.tool = "emoji"
        self.ed.on_press(1, 1, self._event(10, 10))
        panel = self.overlay.overlays[0]
        handled = panel.emit("key-press-event", types.SimpleNamespace(keyval=65307))
        self.assertIn(True, handled)
        self.assertFalse(panel.visible)

    def test_disable_closes_panel(self):
        self.ed.tool = "text"
        self.ed.on_press(1, 1, self._event(10, 10))
        self.ed.disable()
        self.assertFalse(self.overlay.overlays[0].visible)

    def test_mask_flow_creates_no_widgets_or_windows(self):
        # регрессия жалобы: клик по маске + клик по картинке не должен
        # создавать ни панелей, ни отдельных окон — только аннотацию в слое
        self.ed.tool = "mask"
        self.ed.on_press(10, 10, self._event(100, 100))
        self.ed.on_motion(60, 40, self._event(160, 140))
        self.ed.on_release(60, 40, self._event(160, 140))
        self.assertEqual(len(self.layer), 1)
        self.assertEqual(len(self.overlay.overlays), 0)
        self.assertIsNone(self.ed.float_open())

    def test_tool_switch_closes_panel(self):
        self.ed.tool = "text"
        self.ed.on_press(1, 1, self._event(10, 10))
        btn = types.SimpleNamespace(get_active=lambda: True)
        self.ed._on_tool_toggled(btn, "select")
        self.assertFalse(self.overlay.overlays[0].visible)


if __name__ == "__main__":
    unittest.main()
