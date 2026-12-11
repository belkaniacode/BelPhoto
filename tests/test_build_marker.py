"""Build metadata remains internal; filenames only appear in the system title."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestBuildMarker(unittest.TestCase):
    def test_buildinfo_module(self):
        from belphoto._buildinfo import BUILD  # noqa: PLC0415
        self.assertIsInstance(BUILD, str)
        self.assertTrue(BUILD)

    def test_pkgbuild_substitutes_pkgrel(self):
        src = (ROOT / "PKGBUILD").read_text(encoding="utf-8")
        self.assertIn('sed -i "s/^BUILD = .*/BUILD = \\"${pkgrel}\\"/"', src)
        self.assertIn("src/belphoto/_buildinfo.py", src)
        self.assertRegex(src, r"pkgrel=\d+")

    def test_no_duplicate_title_or_build_in_content(self):
        src = (ROOT / "src" / "belphoto" / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("header_title", src)
        self.assertNotIn("header_subtitle", src)
        self.assertNotIn("build {BUILD}", src)
        self.assertIn("self.set_title(path.name)", src)

    def test_app_key_guard_while_text_panel_open(self):
        src = (ROOT / "src" / "belphoto" / "app.py").read_text(encoding="utf-8")
        self.assertIn('self._editor.float_open() == "text"', src)
        self.assertIn("self._editor.close_float()", src)


if __name__ == "__main__":
    unittest.main()
