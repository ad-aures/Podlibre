"""Tests for :mod:`podlibre.ui.views` — a plugin's screen, built from a file.

These need a QApplication but no display; the suite runs headless.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt                                  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit   # noqa: E402

from podlibre import i18n                                        # noqa: E402
from podlibre.ui import views                                    # noqa: E402

VIEW = """
[[widgets]]
kind = "heading"
text = "@screen.title"

[[widgets]]
kind = "url"
id = "url"
label = "@screen.feed"

[[widgets]]
kind = "choice"
id = "quality"
options = ["best", "smallest"]

[[widgets]]
kind = "switch"
id = "with_audio"
label = "Download audio"
value = true

[[widgets]]
kind = "list"
id = "episodes"
selectable = true
value_key = "guid"
detail_keys = ["pub_date"]

[[widgets]]
kind = "button"
label = "Go"
command = "demo.go"
variant = "primary"

[[widgets]]
kind = "progress"
id = "bar"
"""


class ViewTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def screen(self, text: str = VIEW, translate=None) -> views.PluginScreen:
        return views.PluginScreen("Demo", views.parse(text),
                                  translate=translate or (lambda k: f"<{k}>"))


class TestParsing(unittest.TestCase):
    def test_a_widget_podlibre_does_not_build_is_refused(self):
        with self.assertRaises(views.ViewError) as caught:
            views.parse('[[widgets]]\nkind = "spectrogram"')
        self.assertIn("spectrogram", str(caught.exception))
        self.assertIn("heading", str(caught.exception))

    def test_a_widget_with_no_kind_is_named(self):
        with self.assertRaises(views.ViewError) as caught:
            views.parse('[[widgets]]\nid = "x"')
        self.assertIn("#1", str(caught.exception))

    def test_broken_toml_says_so(self):
        with self.assertRaises(views.ViewError):
            views.parse("[[widgets]\nkind =")


class TestBuilding(ViewTestCase):
    def test_every_kind_builds(self):
        self.screen()          # raises if any widget kind is unhandled

    def test_strings_come_from_the_plugins_catalogue(self):
        screen = self.screen(translate=lambda k: {"screen.title": "Bring it in"}
                             .get(k, k))
        headings = [w.text() for w in screen.findChildren(QLabel)]
        self.assertIn("Bring it in", headings)

    def test_a_view_with_its_own_heading_does_not_get_two(self):
        screen = self.screen()
        titles = [w for w in screen.findChildren(QLabel)
                  if w.objectName() == "ScreenTitle"]
        self.assertEqual(len(titles), 1)

    def test_pressing_a_button_asks_for_its_command(self):
        screen = self.screen()
        seen = []
        screen.command_requested.connect(lambda c, v: seen.append((c, v)))
        for button in screen.findChildren(type(screen.findChild(QLineEdit))):
            pass
        from PySide6.QtWidgets import QPushButton
        screen.findChild(QPushButton).click()
        self.assertEqual(seen[0][0], "demo.go")

    def test_it_collects_what_the_user_typed(self):
        screen = self.screen()
        screen._fields["url"].setText("  https://x.example/feed.xml  ")
        values = screen.values()
        self.assertEqual(values["url"], "https://x.example/feed.xml")
        self.assertEqual(values["quality"], "best")
        self.assertIs(values["with_audio"], True)


class TestAnswers(ViewTestCase):
    def test_a_result_fills_the_list_of_the_same_name(self):
        screen = self.screen()
        screen.apply({"episodes": [{"title": "Pilot", "guid": "a"},
                                   {"title": "Second", "guid": "b"}]})
        listing = screen._lists["episodes"]
        self.assertEqual(listing.count(), 2)
        self.assertIn("Pilot", listing.item(0).text())

    def test_a_row_is_read_the_way_the_view_said_to(self):
        """The builder has no idea what a plugin's rows look like."""
        screen = self.screen()
        screen.apply({"episodes": [{"title": "Pilot", "guid": "a",
                                    "pub_date": "12 Sep 2026"}]})
        self.assertIn("12 Sep 2026", screen._lists["episodes"].item(0).text())

    def test_a_view_that_says_nothing_gets_sensible_defaults(self):
        plain = views.PluginScreen(
            "Demo", views.parse('[[widgets]]\nkind = "list"\nid = "rows"'),
            translate=lambda k: k)
        plain.apply({"rows": [{"title": "Named", "id": 7}]})
        item = plain._lists["rows"].item(0)
        self.assertEqual(item.text(), "Named")
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), 7)

    def test_a_selection_comes_back_by_id(self):
        screen = self.screen()
        screen.apply({"episodes": [{"title": "Pilot", "guid": "a"}]})
        screen._lists["episodes"].item(0).setSelected(True)
        self.assertEqual(screen.values()["episodes_selected"], ["a"])

    def test_a_result_naming_nothing_is_harmless(self):
        screen = self.screen()
        screen.apply({"something_else": 3})
        screen.apply("not a dict")

    def test_progress_shows_and_counts(self):
        screen = self.screen()
        screen.set_progress("bar", 9, 13, "Downloading")
        self.assertTrue(screen._bars["bar"].isVisibleTo(screen))
        self.assertEqual(screen._bars["bar"].value(), 9)


class TestCatalogues(unittest.TestCase):
    def test_it_reads_a_po_file(self):
        catalogue = i18n.load(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "plugins", "rss_import", "locales"))
        self.assertEqual(catalogue.get("import.feed_label"), "Feed address")

    def test_a_missing_key_shows_as_itself(self):
        self.assertEqual(i18n.Catalogue().get("no.such.key"), "no.such.key")

    def test_a_continued_string_is_joined(self):
        parsed = i18n.parse_po('msgid "a"\nmsgstr ""\n"one "\n"two"\n')
        self.assertEqual(parsed["a"], "one two")

    def test_substitution_works_and_failure_does_not_raise(self):
        catalogue = i18n.Catalogue({"hi": "Hello {name}"})
        self.assertEqual(catalogue.get("hi", name="Camille"), "Hello Camille")
        self.assertEqual(catalogue.get("hi"), "Hello {name}")

    def test_a_translation_falls_back_to_english(self):
        english = i18n.Catalogue({"a": "Apple", "b": "Pear"})
        french = i18n.Catalogue({"a": "Pomme"}, fallback=english)
        self.assertEqual(french.get("a"), "Pomme")
        self.assertEqual(french.get("b"), "Pear")


if __name__ == "__main__":
    unittest.main()


class TestListRowsHaveRoom(unittest.TestCase):
    """A plugin's list should look like the rest of the application.

    Rows at the font's own height read as a wall of text next to the command
    palette, which gives each row 28 pixels.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def screen(self):
        return views.PluginScreen("Demo", views.parse(
            '[[widgets]]\nkind = "list"\nid = "rows"\n'
            'text_key = "title"\nvalue_key = "id"'),
            translate=lambda key: key)

    def test_each_row_is_given_a_height(self):
        screen = self.screen()
        screen.apply({"rows": [{"title": "One", "id": 1},
                               {"title": "Two", "id": 2}]})
        listing = screen._lists["rows"]
        for n in range(listing.count()):
            self.assertEqual(listing.item(n).sizeHint().height(),
                             views.PluginScreen.ROW_HEIGHT)

    def test_a_plain_string_row_gets_one_too(self):
        screen = self.screen()
        screen.apply({"rows": ["just a string"]})
        listing = screen._lists["rows"]
        self.assertEqual(listing.item(0).sizeHint().height(),
                         views.PluginScreen.ROW_HEIGHT)

    def test_it_matches_what_the_palette_uses(self):
        from podlibre.ui.window import CommandPalette
        self.assertEqual(views.PluginScreen.ROW_HEIGHT,
                         CommandPalette.ENTRY_HEIGHT)
