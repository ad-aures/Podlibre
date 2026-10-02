"""Tests for :mod:`podlibre.ui.theme` — thirteen colours into a stylesheet.

Importing this module pulls in no Qt: a theme is a file and a string, and both
are checked without a display.
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

    def test_thirteen_colours_is_a_theme(self):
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
