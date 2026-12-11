"""Select native Plasma frames before GTK initializes its display."""

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from belphoto.__main__ import configure_window_backend


class WindowBackendTests(unittest.TestCase):
    def test_plasma_wayland_uses_xwayland_and_server_decorations(self):
        env = {"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0",
               "DISPLAY": ":1"}
        configure_window_backend(env)
        self.assertEqual(env["GDK_BACKEND"], "x11")
        self.assertEqual(env["GTK_CSD"], "0")

    def test_composite_desktop_name(self):
        env = {"XDG_CURRENT_DESKTOP": "plasma:KDE", "WAYLAND_DISPLAY": "wayland-0",
               "DISPLAY": ":1"}
        configure_window_backend(env)
        self.assertEqual(env["GDK_BACKEND"], "x11")

    def test_explicit_user_backend_and_csd_are_preserved(self):
        env = {"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0",
               "DISPLAY": ":1", "GDK_BACKEND": "wayland", "GTK_CSD": "1"}
        before = env.copy()
        configure_window_backend(env)
        self.assertEqual(env, before)

    def test_no_xwayland_does_not_force_unavailable_backend(self):
        env = {"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0"}
        configure_window_backend(env)
        self.assertNotIn("GDK_BACKEND", env)

    def test_x11_only_session_disables_client_decorations(self):
        env = {"XDG_CURRENT_DESKTOP": "KDE", "DISPLAY": ":0"}
        configure_window_backend(env)
        self.assertNotIn("GDK_BACKEND", env)
        self.assertEqual(env["GTK_CSD"], "0")

    def test_other_desktops_unchanged(self):
        for desktop in ("GNOME", "XFCE", ""):
            env = {"XDG_CURRENT_DESKTOP": desktop, "WAYLAND_DISPLAY": "wayland-0",
                   "DISPLAY": ":1"}
            before = env.copy()
            configure_window_backend(env)
            self.assertEqual(env, before)

    def test_configuration_precedes_gtk_import(self):
        path = Path(__file__).resolve().parents[1] / "src/belphoto/__main__.py"
        tree = ast.parse(path.read_text())
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == "main")
        configure = next(n.lineno for n in ast.walk(main) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Name)
                         and n.func.id == "configure_window_backend")
        gtk_import = next(n.lineno for n in ast.walk(main)
                          if isinstance(n, ast.ImportFrom) and n.module == "app")
        self.assertLess(configure, gtk_import)


if __name__ == "__main__":
    unittest.main()
