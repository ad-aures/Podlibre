"""Tests for :mod:`podlibre.ui.theme` — fourteen colours into a stylesheet.

Importing this module pulls in no Qt: a theme is a file and a string, and both
are checked without a display.
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import paths
from podlibre.ui import theme as T                       # noqa: E402

SHIPPED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "themes")

MINIMAL = "[theme]\nname = \"Test\"\n[colours]\n" + "\n".join(
    f'{token} = "#010101"' for token in T.TOKENS)


class TestShippedThemes(unittest.TestCase):
    def setUp(self):
        self.themes = T.discover(SHIPPED)

    def test_both_ship(self):
        self.assertEqual(set(self.themes), {"light", "dark"})
        self.assertFalse(self.themes["light"].dark)
        self.assertTrue(self.themes["dark"].dark)

    def test_each_names_every_colour(self):
        for theme in self.themes.values():
            self.assertEqual(set(theme.colours), set(T.TOKENS), theme.id)

    def test_a_stylesheet_comes_out_whole(self):
        for theme in self.themes.values():
            qss = T.stylesheet(theme)
            self.assertNotIn("{c[", qss, "an unformatted placeholder survived")
            self.assertIn(theme["accent"], qss)

    def test_the_two_are_genuinely_different(self):
        """A dark theme is not the light one inverted; it is written."""
        light, dark = self.themes["light"], self.themes["dark"]
        self.assertNotEqual(light["accent"], dark["accent"])
        self.assertNotEqual(light["text"], dark["text"])


class TestWritingOne(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-theme-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_fourteen_colours_is_a_theme(self):
        theme = T.load(self.write("mine.toml", MINIMAL))
        self.assertEqual(theme.id, "mine")
        self.assertEqual(theme.name, "Test")

    def test_a_missing_colour_is_named(self):
        broken = MINIMAL.replace('accent = "#010101"\n', "")
        with self.assertRaises(T.ThemeError) as caught:
            T.parse(broken, "broken")
        self.assertIn("accent", str(caught.exception))

    def test_a_colour_podlibre_does_not_use_is_refused(self):
        with self.assertRaises(T.ThemeError) as caught:
            T.parse(MINIMAL + '\nsparkle = "#ff00ff"', "extra")
        self.assertIn("sparkle", str(caught.exception))

    def test_american_spelling_works_too(self):
        theme = T.parse(MINIMAL.replace("[colours]", "[colors]"), "us")
        self.assertEqual(len(theme.colours), len(T.TOKENS))

    def test_one_broken_file_does_not_stop_the_others(self):
        self.write("good.toml", MINIMAL)
        self.write("bad.toml", "[theme]\nname = \"Bad\"\n[colours]\nwindow = \"#fff\"")
        found = T.discover(self.tmp)
        self.assertEqual(set(found), {"good"})
        self.assertTrue(T.discover.problems)

    def test_a_users_theme_wins_over_a_shipped_one(self):
        self.write("dark.toml", MINIMAL)
        found = T.discover(SHIPPED, self.tmp)
        self.assertEqual(found["dark"].name, "Test")


if __name__ == "__main__":
    unittest.main()


class TestTheCheckBoxFollowsTheTheme(unittest.TestCase):
    """It paints itself, so it reads colours rather than a stylesheet.

    Qt's default checkbox is a flat square with a hairline tick, which looks
    like neither this application nor the desktop it sits on. Adwaita's fills
    with the accent colour and carries a thick white tick -- and a tick cannot
    come from a stylesheet without an image file, so it is drawn.
    """

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_it_knows_which_theme_is_applied(self):
        from podlibre.ui import theme as theming
        for name, palette in theming.discover(paths.THEMES).items():
            theming.use(palette)
            self.assertEqual(theming.in_force().id, palette.id, name)

    def test_there_is_a_theme_even_before_one_is_applied(self):
        """A widget must never paint with no colours at all."""
        from podlibre.ui import theme as theming
        theming._in_force = None
        self.assertTrue(theming.in_force().colours)

    def test_it_paints_without_raising_in_either_state(self):
        from podlibre.ui import theme as theming
        from podlibre.ui.screens import CheckBox

        for palette in theming.discover(paths.THEMES).values():
            theming.use(palette)
            for checked in (True, False):
                box = CheckBox("Your files")
                box.setChecked(checked)
                box.resize(box.sizeHint())
                box.grab()          # paints; raises if the painting is wrong

    def test_it_leaves_room_for_the_box_and_the_words(self):
        from podlibre.ui.screens import CheckBox
        box = CheckBox("The network")
        hint = box.sizeHint()
        self.assertGreater(hint.width(), CheckBox.BOX + CheckBox.GAP)
        self.assertGreaterEqual(hint.height(), CheckBox.BOX)

    def test_every_colour_it_paints_with_is_a_real_token(self):
        from podlibre.ui.theme import TOKENS
        for token in ("accent", "accent_text", "line", "surface", "text",
                      "text_faint"):
            self.assertIn(token, TOKENS, token)


class TestTheLogo(unittest.TestCase):
    """Drawn from the vector at whatever size it is wanted, like the icon."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_it_is_drawn_at_the_height_it_is_asked_for(self):
        from podlibre.ui import icons

        pixmap = icons.logo(120)
        self.assertEqual(pixmap.height(), 120)
        self.assertLess(pixmap.width(), pixmap.height(),
                        "the logo is taller than it is wide")

    def test_a_bigger_one_is_rendered_rather_than_scaled(self):
        """A mark resampled from one raster is mud at every other size."""
        from podlibre.ui import icons

        self.assertEqual(icons.logo(240).height(), 240)

    def test_a_build_that_forgot_to_bundle_it_draws_nothing(self):
        """Rather than a broken-image box on the welcome page."""
        from unittest import mock

        from podlibre import paths
        from podlibre.ui import icons

        with mock.patch.object(paths, "LOGO", "/nowhere/squid.svg"):
            self.assertTrue(icons.logo(120).isNull())
