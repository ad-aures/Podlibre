"""Tests for :mod:`podlibre.ui.recents` — what the home page keeps.

No window here: the order the page draws things in is a list of names and a
settings file, and both can be checked without one.
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings                        # noqa: E402

from podlibre.ui.recents import REMEMBERED, Recents, key    # noqa: E402


class Thing:
    """Something the home page might draw: it has a name and nothing else."""

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return f"Thing({self.name!r})"


class RecentsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-recents-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.file = os.path.join(self.tmp, "settings.ini")

    def recents(self) -> Recents:
        """A fresh reader of the same file, which is how a restart looks."""
        return Recents(QSettings(self.file, QSettings.Format.IniFormat))

    def chosen(self, recents, names, limit=3) -> list:
        return [thing.name for thing in
                recents.choose([Thing(name) for name in names],
                               lambda thing: thing.name, limit)]


class TestTheOrderThingsAreShownIn(RecentsTestCase):
    def test_nothing_remembered_is_the_order_it_was_given(self):
        """A fresh install shows the library as the library has it."""
        self.assertEqual(self.chosen(self.recents(), ["a", "b", "c"]),
                         ["a", "b", "c"])

    def test_what_was_opened_last_comes_first(self):
        recents = self.recents()
        recents.opened("b")
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]),
                         ["b", "a", "c"])

    def test_and_opening_another_moves_that_one_up(self):
        recents = self.recents()
        recents.opened("b")
        recents.opened("c")
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]),
                         ["c", "b", "a"])

    def test_opening_the_same_thing_twice_does_not_list_it_twice(self):
        recents = self.recents()
        recents.opened("b")
        recents.opened("b")
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]),
                         ["b", "a", "c"])

    def test_only_as_many_as_there_is_room_for(self):
        self.assertEqual(self.chosen(self.recents(), ["a", "b", "c"], limit=2),
                         ["a", "b"])


class TestPinning(RecentsTestCase):
    """A pin is what keeps a thing on the page when everything else is
    newer than it."""

    def test_a_pinned_thing_comes_first(self):
        recents = self.recents()
        recents.pin("c")
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]),
                         ["c", "a", "b"])

    def test_and_is_not_pushed_off_the_end_by_the_others(self):
        recents = self.recents()
        recents.pin("d")
        for name in ("a", "b", "c"):
            recents.opened(name)
        self.assertIn("d", self.chosen(recents, ["a", "b", "c", "d"], limit=3))

    def test_unpinning_puts_it_back_in_the_order(self):
        recents = self.recents()
        recents.pin("c")
        recents.pin("c", pinned=False)
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]),
                         ["a", "b", "c"])

    def test_it_says_what_is_pinned(self):
        recents = self.recents()
        recents.pin("/shows/a")
        recents.pin("/shows/b", 3)
        self.assertTrue(recents.is_pinned("/shows/a"))
        self.assertTrue(recents.is_pinned("/shows/b", 3))
        self.assertFalse(recents.is_pinned("/shows/b"))
        self.assertFalse(recents.is_pinned("/shows/b", 4))


class TestTakingSomethingOffThePage(RecentsTestCase):
    def test_what_is_forgotten_is_not_shown(self):
        recents = self.recents()
        recents.forget("b")
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]), ["a", "c"])

    def test_opening_it_puts_it_back(self):
        """Asking for a thing is the clearest statement there is that it
        belongs on the page."""
        recents = self.recents()
        recents.forget("b")
        recents.opened("b")
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]),
                         ["b", "a", "c"])

    def test_pinning_it_puts_it_back_too(self):
        recents = self.recents()
        recents.forget("b")
        recents.pin("b")
        self.assertEqual(self.chosen(recents, ["a", "b", "c"])[0], "b")

    def test_and_taking_a_pinned_one_away_unpins_it(self):
        """Keeping a thing and taking it away are the same decision made
        twice, and the second one is the one just made."""
        recents = self.recents()
        recents.pin("b")
        recents.forget("b")
        self.assertFalse(recents.is_pinned("b"))
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]), ["a", "c"])


class TestAnEpisodeIsNotItsPodcast(RecentsTestCase):
    def test_a_name_takes_both(self):
        """Every show has an episode 1, so an episode is named by its show
        and its own id."""
        self.assertEqual(key("/shows/a"), "/shows/a")
        self.assertNotEqual(key("/shows/a", 1), key("/shows/b", 1))
        self.assertNotEqual(key("/shows/a", 1), key("/shows/a", 2))

    def test_and_opening_one_says_nothing_about_the_other(self):
        recents = self.recents()
        recents.opened("/shows/a", 2)
        self.assertEqual(
            self.chosen(recents, ["/shows/a", key("/shows/a", 2)]),
            [key("/shows/a", 2), "/shows/a"])


class TestItSurvivesARestart(RecentsTestCase):
    def test_what_was_opened_pinned_and_forgotten_is_all_still_there(self):
        recents = self.recents()
        recents.opened("b")
        recents.pin("c")
        recents.forget("a")
        again = self.recents()
        self.assertEqual(self.chosen(again, ["a", "b", "c"]), ["c", "b"])
        self.assertTrue(again.is_pinned("c"))

    def test_a_settings_file_full_of_nonsense_is_an_empty_home_page(self):
        """It is a text file somebody can edit. Refusing to start over it
        would be worse than starting with nothing remembered."""
        settings = QSettings(self.file, QSettings.Format.IniFormat)
        settings.setValue("home/recents", "{not json at all")
        settings.sync()
        self.assertEqual(self.chosen(self.recents(), ["a", "b"]), ["a", "b"])

    def test_and_so_is_one_holding_the_wrong_shape(self):
        settings = QSettings(self.file, QSettings.Format.IniFormat)
        settings.setValue("home/recents", '{"pinned": "b", "opened": 7}')
        settings.sync()
        self.assertEqual(self.chosen(self.recents(), ["a", "b"]), ["a", "b"])


class TestForgettingThePageAltogether(RecentsTestCase):
    """What a reset of the settings calls."""

    def test_the_order_the_pins_and_the_removals_all_go(self):
        recents = self.recents()
        recents.opened("b")
        recents.pin("c")
        recents.forget("a")
        recents.clear()
        self.assertEqual(self.chosen(recents, ["a", "b", "c"]),
                         ["a", "b", "c"])
        self.assertFalse(recents.is_pinned("c"))
        self.assertIsNone(recents.last())

    def test_the_key_is_gone_from_the_settings_rather_than_emptied(self):
        """A reset should leave nothing behind to read."""
        recents = self.recents()
        recents.opened("b")
        recents.clear()
        settings = QSettings(self.file, QSettings.Format.IniFormat)
        self.assertIsNone(settings.value("home/recents"))

    def test_what_is_held_in_memory_goes_too(self):
        """It writes the whole of itself back on the next opening, so a copy
        left in memory would bring the pins and the removals straight back."""
        recents = self.recents()
        recents.pin("c")
        recents.forget("a")
        recents.clear()
        recents.opened("b")
        self.assertEqual(self.chosen(self.recents(), ["a", "b", "c"]),
                         ["b", "a", "c"])


class TestItDoesNotGrowForever(RecentsTestCase):
    def test_only_so_many_openings_are_remembered(self):
        recents = self.recents()
        for n in range(REMEMBERED + 20):
            recents.opened(f"show-{n}")
        kept = self.recents()
        newest = f"show-{REMEMBERED + 19}"
        self.assertEqual(
            self.chosen(kept, [newest, "show-0"], limit=2)[0], newest)
        # The list as it was written: a setting is a line in a file, not a
        # log of everything that has ever been opened.
        self.assertLessEqual(len(kept._opened), REMEMBERED)


if __name__ == "__main__":
    unittest.main()
