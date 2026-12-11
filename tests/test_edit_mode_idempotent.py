"""Регрессия: переключение режима редактирования идемпотентно.

Жалоба: «при редактировании ломается вся программа, дублируется шапка,
ничего не работает». Даже если корень в GTK/WM, наш код обязан:
- не создавать виджетов при переключении режима (только показ/скрытие);
- при повторных входах/выходах не добавлять детей в окно;
- не вызывать show_all() на окне целиком (это перерисовывает titlebar);
- оставлять canvas интерактивным (overlay-панель не перекрывает его вне ввода).
"""

import sys
import types
import unittest
from pathlib import Path

SIGH = (
    "gi", "gi.repository", "gi.repository.Gtk", "gi.repository.Gdk",
    "gi.repository.GLib", "gi.repository.Gio",
)
APP = Path(__file__).resolve().parents[1] / "src" / "belphoto"


class TestEditModeIdempotent(unittest.TestCase):
    def setUp(self):
        self._saved = {k: sys.modules.pop(k, None) for k in SIGH}
        self._bel = [m for m in list(sys.modules) if m.startswith("belphoto")]
        self._bel_saved = {m: sys.modules.pop(m) for m in self._bel}
        self._install()

    def tearDown(self):
        for k in SIGH:
            sys.modules.pop(k, None)
        if self._saved:
            sys.modules.update({k: v for k, v in self._saved.items() if v})

    @staticmethod
    def _install():
        gi = types.ModuleType("gi")
        gi.require_version = lambda *a: None
        repo = types.ModuleType("gi.repository")
        gtk = types.ModuleType("gi.repository.Gtk")
        for name in ("Box", "Button", "ToggleButton", "Label", "Image", "Overlay",
                     "DrawingArea", "InfoBar", "HeaderBar", "Grid", "Entry",
                     "ScrolledWindow", "Separator", "Scale", "RadioButton",
                     "ApplicationWindow", "Application"):
            setattr(gtk, name, types.SimpleNamespace)
        gtk.Orientation = types.SimpleNamespace(HORIZONTAL=0, VERTICAL=1)
        gtk.Align = types.SimpleNamespace(START=0, CENTER=1, END=2)
        gtk.IconSize = types.SimpleNamespace(BUTTON=0)
        gtk.PolicyType = types.SimpleNamespace(NEVER=0, AUTOMATIC=1)
        gtk.MessageType = types.SimpleNamespace(ERROR=0, QUESTION=1)
        gtk.ButtonsType = types.SimpleNamespace(YES_NO=0)
        gtk.ResponseType = types.SimpleNamespace(YES=0, NO=1)
        gtk.STYLE_PROVIDER_PRIORITY_APPLICATION = 600
        gtk.CssProvider = lambda: types.SimpleNamespace(load_from_data=lambda *a: None)
        gtk.StyleContext = types.SimpleNamespace(add_provider_for_screen=lambda *a: None)
        gdk = types.ModuleType("gi.repository.Gdk")
        gdk.Screen = types.SimpleNamespace(get_default=lambda: None)
        gdk.ModifierType = types.SimpleNamespace(CONTROL_MASK=4)
        gdk.EventType = types.SimpleNamespace(DOUBLE_BUTTON_PRESS=5)
        gdk.keyval_name = lambda kv: ""
        glib = types.ModuleType("gi.repository.GLib")
        glib.idle_add = lambda fn, *a: 1
        glib.timeout_add_seconds = lambda *a: 1
        glib.source_remove = lambda *a: None
        gio = types.ModuleType("gi.repository.Gio")
        gio.ApplicationFlags = types.SimpleNamespace(HANDLES_OPEN=8)
        repo.Gtk, repo.Gdk, repo.GLib, repo.Gio = gtk, gdk, glib, gio
        gi.repository = repo
        sys.modules.update(gi=gi, **{"gi.repository": repo,
                                     "gi.repository.Gtk": gtk,
                                     "gi.repository.Gdk": gdk,
                                     "gi.repository.GLib": glib,
                                     "gi.repository.Gio": gio})

    def test_edit_toggle_body_has_no_constructors(self):
        src = (APP / "app.py").read_text(encoding="utf-8")
        body = src.split("def _on_edit_toggled", 1)[1].split("def _on_save_clicked", 1)[0]
        for ctor in ("Gtk.HeaderBar(", "Gtk.Box(", "Gtk.Overlay(", "BelPhotoWindow("):
            self.assertNotIn(ctor, body)

    def test_edit_toggle_does_not_call_window_show_all(self):
        src = (APP / "app.py").read_text(encoding="utf-8")
        body = src.split("def _on_edit_toggled", 1)[1].split("def _on_save_clicked", 1)[0]
        self.assertNotIn("self.show_all()", body)
        self.assertNotIn("show_all()", body.replace("widget.show_all()", ""))

    def test_toolbar_mounted_once_guarded(self):
        src = (APP / "app.py").read_text(encoding="utf-8")
        self.assertIn("if not self._toolbar_mounted:", src)

    def test_overlay_children_are_pass_through(self):
        src = (APP / "editor.py").read_text(encoding="utf-8")
        self.assertIn("set_overlay_pass_through", src,
                      "overlay-панель должна пропускать клики вне себя")

    def test_single_header_in_window(self):
        """Шапка ровно одна и собирается без Gtk.HeaderBar (CSD-титулбара).

        Gtk.HeaderBar в GTK3 перерисовывается как отдельный CSD-композит и
        при изменении размера окна (показ панели инструментов) мог рисоваться
        поверх старой копии — «вторая шапка». Теперь шапка — обычный виджет.
        """
        src = (APP / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("Gtk.HeaderBar(", src,
                         "шапка должна быть обычным виджетом, а не CSD-титулбаром")
        self.assertNotIn("set_titlebar(", src)
        self.assertEqual(src.count("self.headerbar = Gtk.Box("), 1,
                         "шапка должна создаваться ровно один раз")
        self.assertEqual(src.count("box.pack_start(self.headerbar"), 1,
                         "шапка должна монтироваться в окно ровно один раз")


if __name__ == "__main__":
    unittest.main()
