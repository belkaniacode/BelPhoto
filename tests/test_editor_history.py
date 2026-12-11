"""History invariants and real GTK editor regressions in isolated processes."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto.annotations import (  # noqa: E402
    AnnotationLayer, Arrow, PenItem, TextItem, move_item, scale_item,
)


class LayerHistoryTests(unittest.TestCase):
    def test_add_undo_redo_preserves_original_identity(self):
        layer = AnnotationLayer()
        first, second = Arrow(0, 0, 10, 10), TextItem(5, 6, "hello")
        layer.add(first)
        layer.add(second)
        self.assertIs(layer.undo(), second)
        self.assertIs(layer.items[0], first)
        self.assertIs(layer.undo(), first)
        self.assertIsNone(layer.undo())
        self.assertTrue(layer.redo())
        self.assertIs(layer.items[0], first)
        self.assertTrue(layer.redo())
        self.assertIs(layer.items[1], second)
        self.assertFalse(layer.redo())

    def test_snapshot_deep_copies_and_repeated_restores(self):
        pen = PenItem(points=[(1, 2), (3, 4)])
        layer = AnnotationLayer([pen])
        before = layer.snapshot()
        pen.points.append((5, 6))
        self.assertEqual(before.items[0].points, [(1, 2), (3, 4)])
        layer.restore(before)
        self.assertIs(layer.items[0], pen)
        pen.points.append((7, 8))
        layer.restore(before)
        self.assertEqual(pen.points, [(1, 2), (3, 4)])
        self.assertFalse(layer.can_undo)

    def test_move_resize_style_text_undo_redo(self):
        text = TextItem(5, 6, "old")
        layer = AnnotationLayer([text])
        states = [layer.snapshot()]
        for change in (
            lambda: move_item(text, 20, -3),
            lambda: scale_item(text, 2, 2, text.x, text.y),
            lambda: setattr(text, "color", "#007AFF"),
            lambda: setattr(text, "text", "new"),
        ):
            before = layer.snapshot()
            change()
            self.assertTrue(layer.commit(before))
            states.append(layer.snapshot())
        for state in reversed(states[:-1]):
            self.assertTrue(layer.undo())
            self.assertTrue(layer.snapshot().matches(state))
            self.assertIs(layer.items[0], text)
        for state in states[1:]:
            self.assertTrue(layer.redo())
            self.assertTrue(layer.snapshot().matches(state))

    def test_deletion_uses_identity_with_equal_items(self):
        first, second = TextItem(1, 2, "same"), TextItem(1, 2, "same")
        layer = AnnotationLayer([first, second])
        self.assertFalse(layer.remove(TextItem(1, 2, "same")))
        self.assertTrue(layer.remove(second))
        self.assertIs(layer.items[0], first)
        self.assertTrue(layer.undo())
        self.assertIs(layer.items[0], first)
        self.assertIs(layer.items[1], second)
        self.assertTrue(layer.redo())
        self.assertEqual(len(layer), 1)
        self.assertIs(layer.items[0], first)

    def test_noop_preserves_redo_real_edit_clears_it(self):
        layer = AnnotationLayer()
        layer.add(Arrow(0, 0, 10, 10))
        layer.undo()
        self.assertFalse(layer.commit(layer.snapshot()))
        self.assertTrue(layer.can_redo)
        layer.add(TextItem(1, 2, "branch"))
        self.assertFalse(layer.can_redo)
        self.assertFalse(layer.redo())

    def test_dirty_tracks_saved_content_in_both_directions(self):
        layer = AnnotationLayer()
        self.assertFalse(layer.is_dirty)
        item = TextItem(1, 2, "saved")
        layer.add(item)
        self.assertTrue(layer.is_dirty)
        layer.mark_saved()
        self.assertFalse(layer.is_dirty)
        layer.undo()
        self.assertTrue(layer.is_dirty)
        layer.redo()
        self.assertFalse(layer.is_dirty)
        before = layer.snapshot()
        item.text = "changed"
        layer.commit(before)
        self.assertTrue(layer.is_dirty)
        layer.undo()
        self.assertFalse(layer.is_dirty)
        layer.redo()
        self.assertTrue(layer.is_dirty)

    def test_external_image_transform_and_annotation_restore(self):
        class Image:
            def __deepcopy__(self, _memo):
                raise AssertionError("Images must be retained by reference")

        original, transformed = Image(), Image()
        current = [original]
        restored = []

        def restore(image):
            current[0] = image
            restored.append(image)

        layer = AnnotationLayer(capture_external=lambda: current[0],
                                restore_external=restore)
        item = Arrow(0, 0, 10, 10)
        layer.add(item)
        layer.mark_saved()
        before = layer.snapshot()
        self.assertIs(before.external, original)
        current[0] = transformed
        layer.items.clear()
        self.assertTrue(layer.commit(before))
        self.assertTrue(layer.is_dirty)
        self.assertTrue(layer.undo())
        self.assertIs(current[0], original)
        self.assertIs(layer.items[0], item)
        self.assertFalse(layer.is_dirty)
        self.assertTrue(layer.redo())
        self.assertIs(current[0], transformed)
        self.assertEqual(layer.items, [])
        self.assertTrue(layer.is_dirty)
        layer.mark_saved()
        layer.undo()
        self.assertTrue(layer.is_dirty)
        layer.redo()
        self.assertFalse(layer.is_dirty)
        self.assertEqual(restored, [original, transformed, original, transformed])

    def test_external_only_change_is_dirty_even_for_equal_images(self):
        current = [[1]]
        layer = AnnotationLayer(capture_external=lambda: current[0],
                                restore_external=lambda image: current.__setitem__(0, image))
        before = layer.snapshot()
        current[0] = [1]
        self.assertTrue(layer.commit(before))
        self.assertTrue(layer.is_dirty)
        self.assertTrue(layer.undo())
        self.assertFalse(layer.is_dirty)
        self.assertTrue(layer.redo())
        self.assertTrue(layer.is_dirty)

    def test_annotation_undo_does_not_reload_same_image(self):
        image = object()
        layer = AnnotationLayer(capture_external=lambda: image,
                                restore_external=lambda _: self.fail("Unchanged image reloaded"))
        layer.add(Arrow(0, 0, 10, 10))
        layer.undo()
        layer.redo()

    def test_clear_resets_history_and_current_image_clean(self):
        current = [object()]
        layer = AnnotationLayer()
        layer.capture_external = lambda: current[0]
        layer.add(Arrow(0, 0, 10, 10))
        layer.undo()
        current[0] = object()
        layer.clear()
        self.assertFalse(layer.is_dirty)
        self.assertFalse(layer.can_undo)
        self.assertFalse(layer.can_redo)
        self.assertIsNone(layer.undo())
        self.assertFalse(layer.redo())

    def test_history_is_bounded(self):
        layer = AnnotationLayer()
        for n in range(100):
            layer.add(Arrow(n, 0, n + 1, 1))
        self.assertEqual(len(layer._undo), 80)
        for _ in range(80):
            self.assertTrue(layer.undo())
        self.assertEqual(len(layer), 20)
        self.assertIsNone(layer.undo())
        self.assertEqual(len(layer._redo), 80)


GTK_SETUP = """
import cairo
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, Gdk
from types import SimpleNamespace
from belphoto.annotations import *
from belphoto.editor import EditorController, SHAPE_KINDS
if not Gtk.init_check()[0]:
    raise SystemExit(77)
class Viewer(Gtk.DrawingArea):
    scale = 1.0
    pixbuf = None
    def set_overlay(self, callback):
        self.overlay_callback = callback
    def has_image(self):
        return True
    def set_edit_mode(self, *args):
        pass
viewer = Viewer()
overlay = Gtk.Overlay()
overlay.add(viewer)
layer = AnnotationLayer()
editor = EditorController(viewer, layer, overlay)
event = SimpleNamespace(x=20, y=20, button=1)
"""


class GtkEditorHistoryTests(unittest.TestCase):
    def run_gtk(self, code):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        result = subprocess.run([sys.executable, "-c", GTK_SETUP + code], env=env,
                                capture_output=True, text=True, timeout=30)
        if result.returncode == 77:
            self.skipTest("GTK display unavailable")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_old_text_entry_cannot_commit_into_reopened_panel(self):
        self.run_gtk("""
editor._open_text_panel(10, 10, 20, 20)
old_entry = editor._float.get_children()[0].get_children()[0]
old_entry.set_text('stale')
editor.close_float()
editor._open_text_panel(30, 30, 40, 40)
new_entry = editor._float.get_children()[0].get_children()[0]
new_entry.set_text('current')
old_entry.emit('activate')
assert not layer.items
assert editor.float_open() == 'text'
new_entry.emit('activate')
assert len(layer.items) == 1
assert layer.items[0].text == 'current'
assert (layer.items[0].x, layer.items[0].y) == (30, 30)
""")

    def test_move_resize_commit_once_and_redo(self):
        self.run_gtk("""
item = RectItem(10, 10, 40, 30)
layer.add(item)
layer.mark_saved()
editor.on_press(10, 20, event)
for i in range(1, 10):
    editor.on_motion(10 + i, 20 + i, event)
editor.on_release(30, 40, event)
assert (item.x, item.y) == (30, 30)
assert len(layer._undo) == 2
assert editor.undo()
assert (item.x, item.y) == (10, 10)
assert not layer.is_dirty
assert editor.selected is None
assert editor.redo()
assert (item.x, item.y) == (30, 30)
editor.selected = item
editor.on_press(70, 60, event)
editor.on_release(110, 90, event)
assert (item.w, item.h) == (80, 60)
editor.undo()
assert (item.w, item.h) == (40, 30)
editor.redo()
assert (item.w, item.h) == (80, 60)
""")

    def test_cancel_drag_pending_tool_switch_and_disable(self):
        self.run_gtk("""
item = RectItem(10, 10, 40, 30)
layer.add(item)
layer.mark_saved()
editor.on_press(10, 20, event)
editor.on_motion(30, 40, event)
assert editor.undo()
assert (item.x, item.y) == (10, 10)
assert len(layer._undo) == 1
assert not layer.is_dirty
editor.on_press(10, 20, event)
editor.on_motion(30, 40, event)
editor.disable()
assert (item.x, item.y) == (10, 10)
assert not layer.is_dirty
editor.on_press(10, 20, event)
editor.on_motion(30, 40, event)
editor._on_tool_toggled(SimpleNamespace(get_active=lambda: True), 'arrow')
assert (item.x, item.y) == (10, 10)
editor.on_press(0, 0, event)
editor.on_motion(50, 50, event)
editor._on_tool_toggled(SimpleNamespace(get_active=lambda: True), 'select')
editor.on_release(50, 50, event)
assert layer.items == [item]
assert editor._pending is None
assert editor._drag_mode is None
""")

    def test_selected_style_controls_and_delete(self):
        self.run_gtk("""
editor.ensure_toolbar()
item = TextItem(10, 10, 'hello', size=48, color='#FF9500')
layer.add(item)
editor.on_press(10, 10, event)
editor.on_release(10, 10, event)
assert editor.size == 12
assert editor.color == '#FF9500'
assert len(layer._undo) == 1
editor._color_buttons[4].set_active(True)
assert item.color == '#007AFF'
editor.undo()
assert item.color == '#FF9500'
editor.redo()
assert item.color == '#007AFF'
editor.selected = item
editor.size_scale.set_value(20)
assert item.size == 80
editor.undo()
assert item.size == 48
editor.redo()
assert item.size == 80
editor.selected = item
assert editor.delete_selected()
assert not layer.items
editor.undo()
assert layer.items[0] is item
editor.redo()
assert not layer.items
""")

    def test_existing_text_edit_commit_cancel_and_noop(self):
        self.run_gtk("""
item = TextItem(10, 10, 'old', size=32)
layer.add(item)
layer.mark_saved()
assert editor.edit_text_at(15, 15, event)
entry = editor._float.get_children()[0].get_children()[0]
assert entry.get_text() == 'old'
entry.set_text('new')
entry.emit('activate')
assert item.text == 'new'
assert layer.items == [item]
assert len(layer._undo) == 2
assert editor.float_open() is None
editor.undo()
assert item.text == 'old'
assert not layer.is_dirty
editor.redo()
assert item.text == 'new'
assert editor.edit_text_at(15, 15, event)
entry = editor._float.get_children()[0].get_children()[0]
entry.set_text('cancelled')
editor.close_float()
entry.emit('activate')
assert item.text == 'new'
assert len(layer._undo) == 2
assert editor.edit_text_at(15, 15, event)
entry = editor._float.get_children()[0].get_children()[0]
entry.emit('activate')
assert len(layer._undo) == 2
assert not editor.edit_text_at(500, 500, event)
""")

    def test_new_tools_draw_transform_and_history(self):
        self.run_gtk("""
editor.ensure_toolbar()
assert len(SHAPE_KINDS) == 8
for tool in ('highlight', 'redact'):
    editor.tool = tool
    editor.on_press(60, 50, event)
    editor.on_release(10, 10, event)
assert isinstance(layer.items[0], HighlightItem)
assert isinstance(layer.items[1], RedactionItem)
assert item_bbox(layer.items[1]) == (10, 10, 50, 40)
assert layer.items[1].color == '#000000'
editor.tool = 'step'
editor.on_press(20, 20, event)
editor.on_press(60, 20, event)
assert [item.number for item in layer.items if isinstance(item, StepItem)] == [1, 2]
surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 160, 120)
cr = cairo.Context(surface)
layer.draw(cr)
step = layer.items[-1]
move_item(step, 3, 4)
scale_item(step, 2, 2, step.x, step.y)
assert item_bbox(step) == (63, 24, 64, 64)
editor.undo()
assert len(layer.items) == 3
editor.redo()
assert len(layer.items) == 4
editor.tool = 'arrow'
editor.on_press(0, 0, SimpleNamespace(button=3))
editor.on_release(60, 60, SimpleNamespace(button=3))
assert len(layer.items) == 4
""")

    def test_undo_redo_closes_float_and_restores_external_when_disabled(self):
        self.run_gtk("""
image_a, image_b = object(), object()
current = [image_a]
layer.capture_external = lambda: current[0]
layer.restore_external = lambda image: current.__setitem__(0, image)
layer.clear()
before = layer.snapshot()
current[0] = image_b
layer.commit(before)
editor.disable()
assert editor.undo()
assert current[0] is image_a
assert not layer.is_dirty
assert editor.redo()
assert current[0] is image_b
editor._open_text_panel(10, 10, 20, 20)
entry = editor._float.get_children()[0].get_children()[0]
entry.set_text('discard me')
assert editor.undo()
assert editor.float_open() is None
entry.emit('activate')
assert not layer.items
assert current[0] is image_b
assert editor.undo()
assert current[0] is image_a
""")


if __name__ == "__main__":
    unittest.main()
