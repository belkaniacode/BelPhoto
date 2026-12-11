"""Exercise real GTK/Cairo in isolated processes, not the suite's GI mocks."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


PREAMBLE = """
import cairo
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gdk, GdkPixbuf, Gtk
from unittest.mock import patch
from belphoto.annotations import AnnotationLayer, BlurItem, EmojiItem, TextItem
from belphoto.viewer import ImageViewer
pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 120, 80)
pixbuf.fill(0x507090ff)
surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 500, 300)
cr = cairo.Context(surface)
cr.translate(7, 11)
cr.rectangle(0, 0, 400, 250)
cr.clip()
matrix, clip = tuple(cr.get_matrix()), cr.clip_extents()
"""


class RenderingTests(unittest.TestCase):
    def run_render(self, code):
        env = os.environ.copy()
        env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
        result = subprocess.run([sys.executable, '-c', PREAMBLE + code],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_text_and_emoji_render_without_missing_attributes(self):
        self.run_render("""
layer = AnnotationLayer()
layer.add(TextItem(5, 5, 'test', size=16))
layer.add(EmojiItem(20, 20, '\U0001f600', size=32))
layer.draw(cr, pixbuf)
assert tuple(cr.get_matrix()) == matrix
assert cr.clip_extents() == clip
""")

    def test_mask_renders_and_restores_context(self):
        self.run_render("""
AnnotationLayer.draw_item(cr, BlurItem(5, 10, 70, 50), pixbuf)
assert tuple(cr.get_matrix()) == matrix
assert cr.clip_extents() == clip
""")

    def test_mask_restores_context_after_drawing_failure(self):
        self.run_render("""
with patch.object(Gdk, 'cairo_set_source_pixbuf', side_effect=RuntimeError('test')):
    try:
        AnnotationLayer.draw_item(cr, BlurItem(5, 10, 70, 50), pixbuf)
    except RuntimeError:
        pass
    else:
        raise AssertionError('injected drawing failure did not run')
assert tuple(cr.get_matrix()) == matrix
assert cr.clip_extents() == clip
""")

    def test_viewer_restores_context_and_logs_overlay_failure(self):
        self.run_render("""
assert Gtk.init_check()[0]
viewer = ImageViewer()
viewer.set_image(pixbuf)
viewer._scale = 2.5
viewer._off_x, viewer._off_y = 33, 21
def fail(ctx):
    ctx.translate(100, 50)
    ctx.rectangle(0, 0, 1, 1)
    ctx.clip()
    raise RuntimeError('test')
viewer.set_overlay(fail)
with patch('belphoto.viewer.log.exception') as logged:
    assert viewer._on_draw(viewer, cr) is False
    logged.assert_called_once()
assert tuple(cr.get_matrix()) == matrix
assert cr.clip_extents() == clip
viewer.set_overlay(None)
viewer._on_draw(viewer, cr)
assert tuple(cr.get_matrix()) == matrix
assert cr.clip_extents() == clip
""")

    def test_real_application_window_and_repeated_editor_cycles(self):
        self.run_render("""
from belphoto.app import BelPhotoWindow
app = Gtk.Application(application_id=None)
assert app.register(None)
window = BelPhotoWindow(app)
window.show_all()
window.viewer.set_image(pixbuf)
while Gtk.events_pending():
    Gtk.main_iteration()
editor = window._editor
header = window.headerbar
for _ in range(3):
    window.edit_button.set_active(True)
    editor._tool_buttons['emoji'].clicked()
    editor._open_emoji_panel(10, 10, 50, 50)
    assert editor.float_open() == 'emoji'
    editor._on_emoji_chosen(None, 10, 10, '\U0001f600')
    editor._tool_buttons['text'].clicked()
    editor._open_text_panel(20, 20, 80, 80)
    entry = editor._float.get_children()[0].get_children()[0]
    entry.set_text('regression')
    entry.emit('activate')
    editor._tool_buttons['select'].clicked()
    window.edit_button.set_active(False)
    assert editor.float_open() is None
    assert window.headerbar is header
assert len(window.toolbar_slot.get_children()) == 1
assert len(window._layer) == 6
assert len([w for w in Gtk.Window.list_toplevels() if isinstance(w, BelPhotoWindow)]) == 1
window.destroy()
""")

    def test_shape_dropdown_selects_without_implicit_cycling(self):
        self.run_render("""
from types import SimpleNamespace
from belphoto.app import BelPhotoWindow
from belphoto.annotations import RectItem, EllipseItem
app = Gtk.Application(application_id=None)
assert app.register(None)
window = BelPhotoWindow(app)
window.show_all()
window.viewer.set_image(pixbuf)
window.edit_button.set_active(True)
while Gtk.events_pending():
    Gtk.main_iteration()
editor = window._editor
button = editor._tool_buttons['shapes']
button.clicked()
assert editor.float_open() == 'shapes'
assert editor.shape_kind == 'rect'
assert editor._float.get_parent() is window.view_overlay
options = editor._shape_options
assert len(options) == 8
for option in options.values():
    assert option.get_label() is None
    assert not option.get_has_tooltip()
    assert isinstance(option.get_image(), Gtk.DrawingArea)
assert not button.get_has_tooltip()
options['ellipse'].clicked()
assert editor.shape_kind == 'ellipse'
assert editor.float_open() is None
editor.on_press(10, 10, SimpleNamespace(x=10, y=10))
editor.on_motion(50, 40, None)
editor.on_release(50, 40, None)
assert isinstance(window._layer.items[-1], EllipseItem)
button.clicked()
assert editor.shape_kind == 'ellipse'
assert editor._shape_options['ellipse'].get_active()
editor._shape_options['rect'].clicked()
editor.on_press(10, 10, SimpleNamespace(x=10, y=10))
editor.on_motion(50, 40, None)
editor.on_release(50, 40, None)
assert isinstance(window._layer.items[-1], RectItem)
from belphoto.annotations import PolygonItem, hit_test, polygon_points, move_item, scale_item
for kind in ('square', 'circle', 'triangle', 'diamond', 'star', 'hexagon'):
    button.clicked()
    editor._shape_options[kind].clicked()
    editor.on_press(60, 50, SimpleNamespace(x=60, y=50))
    editor.on_motion(10, 20, None)
    editor.on_release(10, 20, None)
    item = window._layer.items[-1]
    assert item.w > 0 and item.h > 0
    if kind in ('square', 'circle'):
        assert item.w == item.h
    else:
        assert isinstance(item, PolygonItem) and item.kind == kind
        point = polygon_points(item)[0]
        assert hit_test(item, *point)
        move_item(item, 5, 6)
        scale_item(item, 2, 2, 0, 0)
        assert hit_test(item, *polygon_points(item)[0])
    AnnotationLayer.draw_item(cr, item, pixbuf)
button.clicked()
button.clicked()
assert editor.float_open() is None
button.clicked()
assert window._on_key_press(window, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
assert editor.float_open() is None
assert window.edit_button.get_active()
button.clicked()
editor._tool_buttons['select'].clicked()
assert editor.float_open() is None
assert len(window.toolbar_slot.get_children()) == 1
window.destroy()
""")

    def test_repeated_shape_selection_through_pointer_events(self):
        self.run_render("""
from belphoto.app import BelPhotoWindow
app = Gtk.Application(application_id=None)
assert app.register(None)
window = BelPhotoWindow(app)
window.show_all()
window.viewer.set_image(pixbuf)
window.edit_button.set_active(True)
editor = window._editor

def pointer_click(button):
    window.check_resize()
    while Gtk.events_pending():
        Gtk.main_iteration()
    icon = button.get_image()
    assert not icon.get_has_window(), 'icon must not intercept pointer input'
    assert icon.get_window() == button.get_window()
    event_window = button.get_event_window()
    device = Gdk.Display.get_default().get_default_seat().get_pointer()
    event = Gdk.Event.new(Gdk.EventType.ENTER_NOTIFY)
    event.window = event_window
    event.set_device(device)
    event.x = event.y = 12
    Gtk.main_do_event(event)
    for event_type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
        event = Gdk.Event.new(event_type)
        event.window = event_window
        event.set_device(device)
        event.button = 1
        event.time = Gdk.CURRENT_TIME
        event.x = event.y = 12
        Gtk.main_do_event(event)

for kind in ('star', 'circle', 'triangle', 'rect', 'hexagon', 'star'):
    pointer_click(editor._tool_buttons['shapes'])
    assert editor.float_open() == 'shapes', kind
    pointer_click(editor._shape_options[kind])
    assert editor.shape_kind == kind
    assert editor.float_open() is None
    assert not editor._tool_buttons['shapes'].get_image().get_has_window()
window.destroy()
""")

    def test_compact_swatches_and_standard_custom_color_dialog(self):
        self.run_render("""
from belphoto.app import BelPhotoWindow
app = Gtk.Application(application_id=None)
assert app.register(None)
window = BelPhotoWindow(app)
window.show_all()
window.viewer.set_image(pixbuf)
window.edit_button.set_active(True)
window.check_resize()
while Gtk.events_pending():
    Gtk.main_iteration()
editor = window._editor
for swatch in editor._color_buttons:
    assert swatch.get_allocated_width() <= 24, swatch.get_allocated_width()
    assert swatch.get_allocated_height() <= 24, swatch.get_allocated_height()
editor.custom_color_button.clicked()
dialog = editor._color_dialog
assert isinstance(dialog, Gtk.ColorChooserDialog)
assert dialog.get_transient_for() is window
assert dialog.get_modal()
assert not dialog.get_use_alpha()
editor.custom_color_button.clicked()
assert editor._color_dialog is dialog
rgba = Gdk.RGBA()
rgba.parse('#26A6B8')
dialog.set_rgba(rgba)
dialog.response(Gtk.ResponseType.OK)
assert editor.color == '#26A6B8', editor.color
assert editor._color_dialog is None
assert editor.custom_color_button.get_active()
editor.custom_color_button.clicked()
rgba.parse('#FFFFFF')
editor._color_dialog.set_rgba(rgba)
editor._color_dialog.response(Gtk.ResponseType.CANCEL)
assert editor.color == '#26A6B8'
editor._color_buttons[1].clicked()
assert editor.color == '#FF9500'
assert editor._color_dialog is None
editor.custom_color_button.clicked()
editor._color_dialog.response(Gtk.ResponseType.CANCEL)
assert editor.color == '#FF9500'
assert editor._color_buttons[1].get_active()
assert not editor.custom_color_button.get_active()
editor.custom_color_button.clicked()
rgba.parse('#FFFFFF')
editor._color_dialog.set_rgba(rgba)
editor._color_dialog.response(Gtk.ResponseType.OK)
assert editor.color == '#FFFFFF'
assert editor._color_buttons[-1].get_active()
window.destroy()
""")

    def test_sibling_widgets_still_draw_with_annotations_and_failures(self):
        self.run_render("""
assert Gtk.init_check()[0]
window = Gtk.OffscreenWindow()
window.set_default_size(500, 300)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
header, footer = Gtk.Label(label='header'), Gtk.Label(label='footer')
viewer = ImageViewer()
viewer.set_image(pixbuf)
box.pack_start(header, False, False, 0)
box.pack_start(viewer, True, True, 0)
box.pack_start(footer, False, False, 0)
window.add(box)
window.show_all()
while Gtk.events_pending():
    Gtk.main_iteration()
cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 500, 300))
matrix, clip = tuple(cr.get_matrix()), cr.clip_extents()
seen = []
header.connect('draw', lambda *_: seen.append('header') or False)
footer.connect('draw', lambda *_: seen.append('footer') or False)
layer = AnnotationLayer()
layer.add(EmojiItem(10, 10, '\U0001f600', size=32))
layer.add(BlurItem(40, 20, 50, 40))
viewer.set_overlay(lambda ctx: layer.draw(ctx, pixbuf))
window.draw(cr)
assert seen == ['header', 'footer'], seen
seen.clear()
def fail(ctx):
    ctx.translate(100, 100)
    raise RuntimeError('test')
viewer.set_overlay(fail)
with patch('belphoto.viewer.log.exception') as logged:
    window.draw(cr)
    logged.assert_called_once()
assert seen == ['header', 'footer'], seen
assert tuple(cr.get_matrix()) == matrix
assert cr.clip_extents() == clip
window.destroy()
""")


if __name__ == '__main__':
    unittest.main()
