"""Real GTK integration scenarios, isolated from other tests' GI stubs."""

import os
from pathlib import Path
import subprocess
import sys
import unittest

PREAMBLE = '''
import gi, tempfile, time, hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from belphoto.__main__ import configure_window_backend
configure_window_backend()
gi.require_version('Gtk','3.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib
from belphoto.app import BelPhotoWindow
from belphoto.annotations import Arrow, TextItem
app = Gtk.Application(application_id=None)
assert app.register(None)
window = BelPhotoWindow(app)
window.show_all()
folder = tempfile.TemporaryDirectory()
root = Path(folder.name)
def image(path, w=120, h=80, rgba=0x508090ff):
    p = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, w, h)
    p.fill(rgba)
    p.savev(str(path), 'png', [], [])
    return p
first = root / 'photo1.png'
second = root / 'photo2.png'
image(first)
image(second, rgba=0xaa6644ff)
def pump(until=lambda: True):
    deadline = time.monotonic() + 5
    while True:
        while Gtk.events_pending(): Gtk.main_iteration()
        if until(): return
        if time.monotonic() > deadline: raise AssertionError('GTK scenario timed out')
        time.sleep(.005)
def key(name, ctrl=False, shift=False):
    state = (Gdk.ModifierType.CONTROL_MASK if ctrl else 0) | (Gdk.ModifierType.SHIFT_MASK if shift else 0)
    return window._on_key_press(window, SimpleNamespace(keyval=Gdk.keyval_from_name(name), state=state))
assert window.open_path(first)
pump(lambda: not window._loading)
assert window.viewer.has_image()
'''


class WorkflowTests(unittest.TestCase):
    def run_flow(self, code):
        env = os.environ.copy()
        env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
        result = subprocess.run([sys.executable, '-c', PREAMBLE + code + '\nwindow.destroy()\nfolder.cleanup()\n'],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertNotIn('CRITICAL', result.stderr)

    def test_edit_actions_only_visible_in_editor_rotations_always_visible(self):
        self.run_flow('''
editing = ('copy','flip','crop','undo','redo','save-as')
viewing = ('open','paste','rotate-left','rotate-right','actual-size','fit','fullscreen')
for _ in range(3):
    pump()
    for name in editing:
        assert not window.action_buttons[name].get_mapped(),name
        assert window.action_buttons[name].get_parent() is window.edit_actions_bar
    for name in viewing:
        assert window.action_buttons[name].get_mapped(),name
        assert window.action_buttons[name].get_parent() is window.actions_bar
    window.edit_button.clicked()
    pump()
    for name in editing:
        assert window.action_buttons[name].get_mapped(),name
    window.action_buttons['crop'].clicked()
    assert window.viewer.cropping
    assert window.action_buttons['undo'].is_sensitive()
    assert not window._editor.ensure_toolbar().is_sensitive()
    window.action_buttons['undo'].clicked()
    assert not window.viewer.cropping
    assert window.viewer.edit_mode
    assert window._editor.ensure_toolbar().is_sensitive()
    window.edit_button.clicked()
assert len(window.editor_content.get_children()) == 1
assert window.actions_bar.get_parent() is window.action_row
assert window.edit_actions_bar.get_parent() is window.action_row
assert window.tools_column.get_parent() is window.tools_row
assert window.toolbar_slot.get_parent() is window.tools_row
assert window._editor.tools_box.get_parent() is window.tools_column
window.show_all()
pump()
assert not window.toolbar_slot.get_mapped()
assert not window.edit_actions_bar.get_mapped()
assert not window._editor.tools_box.get_mapped()
window.edit_button.clicked()
pump()
# Match the reported 875px window and verify every control, not just mapping.
for width in (1400, 875, 1000):
    window.resize(width, 700)
    pump(lambda: abs(window.get_size().width - width) < 10)
    row = window.tools_row
    buttons = list(window.action_buttons.values()) + list(window._editor._tool_buttons.values())
    controls = window._editor._color_buttons + [window._editor.custom_color_button, window._editor.size_scale]
    for control in buttons + controls:
        x,y = control.translate_coordinates(row, 0, 0)
        assert control.get_mapped()
        assert 0 <= x and x + control.get_allocated_width() <= row.get_allocated_width(), (width,x)
        assert 0 <= y and y + control.get_allocated_height() <= row.get_allocated_height()
    action_y = {b.translate_coordinates(row, 0, b.get_allocated_height()//2)[1] for b in window.action_buttons.values()}
    tool_y = {b.translate_coordinates(row, 0, b.get_allocated_height()//2)[1] for b in window._editor._tool_buttons.values()}
    assert len(action_y) == len(tool_y) == 1
    assert min(tool_y) > max(action_y)
    centers = [b.translate_coordinates(row, 0, b.get_allocated_height()//2)[1] for b in controls]
    assert max(centers) - min(centers) <= 2
    assert window.tools_row.get_allocated_height() <= 84
    assert window.viewer.get_allocated_height() > 450
assert not any(isinstance(w, Gtk.ScrolledWindow) for w in window.tools_row.get_children())
window.action_buttons['crop'].clicked()
assert not window._editor.tools_box.is_sensitive()
assert not window._editor.custom_color_button.is_sensitive()
assert window.action_buttons['undo'].is_sensitive()
window.action_buttons['undo'].clicked()
assert window._editor.tools_box.is_sensitive()
assert window._editor.custom_color_button.is_sensitive()
# There must be only one undo and one redo button, not copies in the editor.
def descendants(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from descendants(child)
for name in ('undo', 'redo'):
    tooltip = window.action_buttons[name].get_tooltip_text()
    matches = [w for w in descendants(window.tools_row) if w.get_tooltip_text() == tooltip]
    assert matches == [window.action_buttons[name]], matches
''')

    def test_rotate_crop_undo_redo_and_unchanged_original(self):
        self.run_flow('''
original = first.read_bytes()
window._layer.add(Arrow(10,10,60,40))
assert window.transform_image('right')
assert window.viewer.pixbuf.get_width() == 80
assert len(window._layer) == 0
assert key('z', ctrl=True)
assert window.viewer.pixbuf.get_width() == 120
assert len(window._layer) == 1
assert key('z', ctrl=True, shift=True)
assert window.viewer.pixbuf.get_width() == 80
window.start_crop()
assert window.viewer.cropping
viewer = window.viewer
x1,y1 = viewer.image_to_widget(5, 6)
x2,y2 = viewer.image_to_widget(45, 56)
viewer._on_button_press(viewer, SimpleNamespace(button=1,x=x1,y=y1))
viewer._on_motion(viewer, SimpleNamespace(x=x2,y=y2))
viewer._on_button_release(viewer, SimpleNamespace(button=1,x=x2,y=y2))
assert not viewer.cropping
assert viewer.pixbuf.get_width() == 40
assert viewer.pixbuf.get_height() == 50
window._editor.undo()
assert viewer.pixbuf.get_width() == 80
window._editor.redo()
assert viewer.pixbuf.get_width() == 40
assert first.read_bytes() == original
assert window.save_copy()
assert not window._layer.is_dirty
saved = root / 'photo1_edited.png'
assert saved.is_file()
window._editor.undo()
assert window._layer.is_dirty
window._editor.redo()
assert not window._layer.is_dirty
assert window.open_path(second)
pump(lambda: not window._loading)
assert window._current == second
''')

    def test_dirty_close_navigation_and_save_failure(self):
        self.run_flow('''
window._layer.add(TextItem(5,5,'dirty'))
with patch.object(Gtk.MessageDialog, 'run', return_value=Gtk.ResponseType.CANCEL):
    assert window._on_delete() is True
    assert not window.open_path(second)
    assert window._current == first
with patch.object(Gtk.MessageDialog, 'run', return_value=Gtk.ResponseType.YES):
    with patch('belphoto.app.save_annotated', side_effect=OSError('disk full')):
        assert window._on_delete() is True
assert window._layer.is_dirty
with patch.object(Gtk.MessageDialog, 'run', return_value=Gtk.ResponseType.NO):
    assert window.open_path(second)
pump(lambda: not window._loading)
assert not window._layer.is_dirty
assert len(window._layer) == 0
''')

    def test_clipboard_roundtrip_cancel_and_save_as(self):
        self.run_flow('''
window._layer.add(Arrow(10,10,60,40))
assert window.copy_image()
with patch.object(Gtk.MessageDialog,'run',return_value=Gtk.ResponseType.NO):
    window.paste_image()
    pump(lambda: window._current is None)
assert window.viewer.has_image()
assert window._clipboard_unsaved
with patch.object(Gtk.MessageDialog,'run',return_value=Gtk.ResponseType.CANCEL):
    assert window._on_delete()
with patch.object(Gtk.FileChooserDialog,'run',return_value=Gtk.ResponseType.CANCEL):
    assert not window.save_copy()
assert window._clipboard_unsaved
saved = root / 'clipboard.png'
with patch.object(Gtk.FileChooserDialog,'run',return_value=Gtk.ResponseType.OK):
    with patch.object(Gtk.FileChooserDialog,'get_filename',return_value=str(saved)):
        assert window.save_copy()
assert saved.is_file()
assert not window._clipboard_unsaved
assert not window._on_delete()
''')

    def test_file_dialog_reuse_cancel_shortcuts_and_input_filters(self):
        self.run_flow('''
window.action_buttons['open'].clicked()
dialog = window._file_dialog
assert isinstance(dialog,Gtk.FileChooserDialog)
window.action_buttons['open'].clicked()
assert window._file_dialog is dialog
dialog.response(Gtk.ResponseType.CANCEL)
assert window._file_dialog is None
key('e')
assert window.edit_button.get_active()
editor = window._editor
editor._tool_buttons['shapes'].clicked()
assert editor.float_open() == 'shapes'
key('Escape')
assert editor.float_open() is None
assert window.edit_button.get_active()
window.start_crop()
assert window.viewer.cropping
key('Escape')
assert not window.viewer.cropping
assert window.viewer.edit_mode
editor._tool_buttons['arrow'].clicked()
window.viewer._on_button_press(window.viewer,SimpleNamespace(button=3,x=20,y=20))
assert editor._pending is None
window.viewer._on_button_release(window.viewer,SimpleNamespace(button=3,x=20,y=20))
assert len(window._layer) == 0
key('Escape')
assert not window.edit_button.get_active()
''')

    def test_stale_load_error_and_destroy(self):
        self.run_flow('''
assert window.open_path(second)
assert window.open_path(first)
pump(lambda: not window._loading)
assert window._current == first
bad = root / 'broken.png'
bad.write_bytes(b'broken')
assert window.open_path(bad)
pump(lambda: not window._loading)
assert window.info_bar.get_visible()
assert not window.viewer.has_image()
assert window.open_path(first)
pump(lambda: not window._loading)
assert window.viewer.has_image()
assert not window.info_bar.get_visible()
window.open_path(second)
window.destroy()
pump()
assert window._closed
''')

    def test_crop_history_and_tiny_selection_keep_editor_working(self):
        self.run_flow('''
window.edit_button.set_active(True)
window.transform_image('right')
window.start_crop()
key('z',ctrl=True)
assert not window.viewer.cropping
assert window.viewer.edit_mode
assert window.viewer.pixbuf.get_width()==120
window.start_crop()
v=window.viewer
x,y=v.image_to_widget(10,10)
v._on_button_press(v,SimpleNamespace(button=1,x=x,y=y))
v._on_button_release(v,SimpleNamespace(button=1,x=x,y=y))
assert not v.cropping
assert v.edit_mode
''')

    def test_save_as_rejects_document_changed_during_dialog(self):
        self.run_flow('''
dest=root/'wrong-document.png'
def changed(_dialog):
    assert _dialog.get_modal()
    window.open_path(second)
    pump(lambda:not window._loading)
    return Gtk.ResponseType.OK
with patch.object(Gtk.FileChooserDialog,'run',changed):
    with patch.object(Gtk.FileChooserDialog,'get_filename',return_value=str(dest)):
        assert not window.save_as()
assert not dest.exists()
''')

    def test_paste_rechecks_generation_after_nested_confirmation(self):
        self.run_flow('''
window._layer.add(TextItem(5,5,'dirty'))
old=window.viewer.pixbuf
replacement=image(root/'replacement.png',77,55)
def received(request_callback,data):
    request_callback(None,replacement,data)
def nested_confirmation():
    window._paste_generation+=1
    return True
with patch.object(Gtk.Clipboard,'request_image',side_effect=received):
    with patch.object(window,'_confirm_discard_annotations',side_effect=nested_confirmation):
        window.paste_image()
assert window.viewer.pixbuf is old
assert window._current==first
''')

    def test_open_chooser_selection_and_file_drop(self):
        self.run_flow('''
window.open_dialog()
dialog=window._file_dialog
dialog.set_filename(str(second))
pump(lambda:dialog.get_filename()==str(second))
dialog.response(Gtk.ResponseType.OK)
pump(lambda:not window._loading)
assert window._current==second
selection=SimpleNamespace(get_uris=lambda:[first.as_uri()])
with patch.object(Gtk,'drag_finish') as completed:
    window._on_drop(window,object(),0,0,selection,0,0)
    assert completed.call_args.args[1] is True
pump(lambda:not window._loading)
assert window._current==first
selection=SimpleNamespace(get_uris=lambda:['https://example.invalid/image.png'])
with patch.object(Gtk,'drag_finish') as completed:
    window._on_drop(window,object(),0,0,selection,0,0)
    assert completed.call_args.args[1] is False
''')

    def test_save_as_rejects_existing_file_and_unsupported_extension(self):
        self.run_flow('''
original=first.read_bytes()
for dest in (first,root/'unsupported.bmp'):
    with patch.object(Gtk.FileChooserDialog,'run',return_value=Gtk.ResponseType.OK):
        with patch.object(Gtk.FileChooserDialog,'get_filename',return_value=str(dest)):
            assert not window.save_as()
assert first.read_bytes()==original
assert not (root/'unsupported.bmp').exists()
from belphoto.export import save_annotated
transparent=image(root/'alpha.png',4,4,0x00000000)
white=root/'white.jpg'
save_annotated(transparent,window._layer,white)
loaded=GdkPixbuf.Pixbuf.new_from_file(str(white))
assert all(c>=250 for c in loaded.get_pixels()[:3])
''')

    def test_save_collision_does_not_replace_raced_file(self):
        self.run_flow('''
import os
from belphoto.export import save_annotated
original_link = os.link
dest = root / 'race.png'
def collision(src, target):
    Path(target).write_bytes(b'other writer')
    return original_link(src,target)
with patch('belphoto.export.os.link',side_effect=collision):
    try: save_annotated(window.viewer.pixbuf,window._layer,dest)
    except FileExistsError: pass
    else: raise AssertionError('raced existing destination overwritten')
assert dest.read_bytes() == b'other writer'
assert not list(root.glob('.belphoto-*'))
''')


if __name__ == '__main__':
    unittest.main()
