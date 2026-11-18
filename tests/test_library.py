"""Tests for :mod:`podlibre.library` — which shows this person has.

The two behaviours worth pinning are the ones a user would be upset to lose:
removing a show from the library must not touch a file, and a show on a drive
that is not plugged in must not disappear from the list.
"""
import json
import os
import shutil
import sys
import tempfile
import unicodedata
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre.library import Library                     # noqa: E402
from podlibre.show import Show                           # noqa: E402


class LibraryTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-lib-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "state", "library.json")
        self.library = Library(self.path)

    def make(self, name: str = "Ondes Courtes") -> str:
        folder = os.path.join(self.tmp, name)
        self.library.create(folder, name)
        return folder


class TestKeepingTheList(LibraryTestCase):
    def test_it_starts_empty_and_without_a_file(self):
        self.assertEqual(len(self.library), 0)
        self.assertFalse(os.path.exists(self.path))

    def test_creating_a_show_adds_it(self):
        folder = self.make()
        self.assertEqual([e.name for e in self.library], ["Ondes Courtes"])
        self.assertIsNotNone(Show.find_file(folder))

    def test_it_survives_a_restart(self):
        self.make()
        self.assertEqual([e.name for e in Library(self.path)], ["Ondes Courtes"])

    def test_adding_the_same_folder_twice_is_not_an_error(self):
        folder = self.make()
        self.library.add(folder)
        self.assertEqual(len(self.library), 1)

    def test_a_folder_with_no_show_is_refused(self):
        empty = os.path.join(self.tmp, "nothing")
        os.makedirs(empty)
        with self.assertRaises(ValueError):
            self.library.add(empty)

    def test_a_damaged_file_does_not_lose_the_application(self):
        self.make()
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        self.assertEqual(len(Library(self.path)), 0)

    def test_and_what_was_in_it_is_set_aside_rather_than_written_over(self):
        """The next show added writes the file again. A library that will
        not parse may be one edit away from parsing."""
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        Library(self.path).save()
        with open(self.path + ".damaged", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "{not json")

    def test_a_file_that_cannot_be_read_is_not_an_empty_library(self):
        """Only a file that is not there means nothing was kept: reading a
        failure as "empty" is one save away from making it true."""
        os.makedirs(self.path)          # a folder where the file should be
        with self.assertRaises(OSError):
            Library(self.path)

    def test_a_file_of_some_other_shape_is_an_empty_library(self):
        os.makedirs(os.path.dirname(self.path))
        for said in ('[]', '{"shows": null}', '{"shows": [{"path": "/a"}]}'):
            with self.subTest(said=said):
                with open(self.path, "w", encoding="utf-8") as handle:
                    handle.write(said)
                self.assertEqual(
                    [e.path for e in Library(self.path).all()],
                    ["/a"] if "/a" in said else [])

    def test_the_file_is_written_whole_or_not_at_all(self):
        self.make()
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(len(json.load(handle)["shows"]), 1)
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.path))
                          if n.endswith(".tmp")], [])


class TestForgettingTheWholeList(LibraryTestCase):
    """What the Settings page's reset calls."""

    def test_every_show_goes(self):
        self.make("Ondes Courtes")
        self.make("Grandes Ondes")
        self.library.clear()
        self.assertEqual(self.library.all(), [])
        self.assertEqual(Library(self.path).all(), [])

    def test_but_not_one_file_of_theirs(self):
        """Forgetting is not deleting here either: the list is a list of
        where podcasts are, and the recordings are the work."""
        folder = self.make()
        self.library.clear()
        self.assertIsNotNone(Show.find_file(folder))

    def test_and_a_show_can_be_added_back(self):
        folder = self.make()
        self.library.clear()
        self.assertEqual(self.library.add(folder).path,
                         os.path.abspath(folder))


class TestWhatMustNotHappen(LibraryTestCase):
    def test_removing_a_show_deletes_nothing(self):
        folder = self.make()
        episode_audio = os.path.join(folder, "episodes", "keep-me.wav")
        os.makedirs(os.path.dirname(episode_audio), exist_ok=True)
        open(episode_audio, "wb").close()

        self.library.remove(folder)

        self.assertEqual(len(self.library), 0)
        self.assertTrue(os.path.isfile(episode_audio))
        self.assertIsNotNone(Show.find_file(folder))

    def test_an_unavailable_show_stays_in_the_list(self):
        """An unplugged drive is not a reason to lose a podcast."""
        folder = self.make()
        shutil.move(folder, os.path.join(self.tmp, "elsewhere"))

        entries = Library(self.path).all()
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0].available)
        self.assertEqual(Library(self.path).available(), [])

    def test_it_comes_back_when_the_folder_does(self):
        folder = self.make()
        moved = os.path.join(self.tmp, "elsewhere")
        shutil.move(folder, moved)
        self.assertFalse(self.library.all()[0].available)
        shutil.move(moved, folder)
        self.assertTrue(Library(self.path).all()[0].available)


class TestAnotherSpellingOfThePath(LibraryTestCase):
    """An accented name has two Unicode spellings, composed and decomposed.

    macOS file systems treat them as one folder; Python sees two strings, and
    matching on the string listed the same show twice. Where the file system
    keeps them apart they are two folders, and these tests do not apply.
    """

    def setUp(self):
        super().setUp()
        self.composed = unicodedata.normalize(
            "NFC", self.make("Émission à l'écoute"))
        self.decomposed = unicodedata.normalize("NFD", self.composed)
        if not os.path.isdir(self.decomposed):
            self.skipTest("this file system keeps the two spellings apart")

    def test_adding_it_again_does_not_list_it_twice(self):
        self.library.add(self.decomposed)
        self.assertEqual(len(self.library), 1)

    def test_it_is_found(self):
        self.assertIsNotNone(self.library.find(self.decomposed))

    def test_it_is_removed(self):
        self.library.remove(self.decomposed)
        self.assertEqual(len(self.library), 0)

    def test_it_is_renamed(self):
        self.library.rename(self.decomposed, "Ondes")
        self.assertEqual([e.name for e in self.library], ["Ondes"])


class TestWhereTheListIsKept(unittest.TestCase):
    """The binary check runs the real application. On macOS Qt asks the system
    for the per-user directory and ignores HOME, so every check wrote its test
    show into the library of whoever ran it."""

    def test_the_environment_can_put_it_elsewhere(self):
        from podlibre.__main__ import state_dir

        tmp = tempfile.mkdtemp(prefix="podlibre-state-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        folder = os.path.join(tmp, "state")
        with mock.patch.dict(os.environ, {"PODLIBRE_STATE_DIR": folder}):
            self.assertEqual(state_dir(), folder)
        self.assertTrue(os.path.isdir(folder))

    def default(self) -> str:
        """Where it goes when nothing has been overridden."""
        from podlibre.__main__ import state_dir

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        application = QApplication.instance() or QApplication([])
        application.setOrganizationName("Ad Aures")
        application.setApplicationName("Podlibre")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PODLIBRE_STATE_DIR", None)
            return state_dir()

    def test_without_the_override_it_asks_the_platform(self):
        """The override exists for the binary check, not for normal use.

        Checking a built binary sets PODLIBRE_STATE_DIR so it does not write
        into the library of whoever runs it -- which means the check no longer
        exercises the real answer at all, and this is what covers it instead.
        """
        from PySide6.QtCore import QStandardPaths

        expected = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppDataLocation)
        self.assertEqual(self.default(), expected)

    def test_it_is_nowhere_near_the_executable(self):
        """The mistake that silently destroys a user's work.

        A one-file build unpacks beside itself into a directory that is deleted
        on exit, so a library kept there is gone the moment the application
        closes.
        """
        beside = os.path.dirname(os.path.abspath(sys.executable))
        state = os.path.abspath(self.default())
        self.assertFalse(state.startswith(beside + os.sep),
                         f"{state} sits beside the executable")

    def test_it_is_named_after_the_application(self):
        """So a person can find it, and recognise it when they do."""
        self.assertIn("odlibre", self.default())


class TestNaming(LibraryTestCase):
    def test_a_show_added_without_a_name_takes_its_own(self):
        """Its own name, which is the one the user typed.

        Not the file beside it: that is named from a slug -- lowercased,
        punctuation gone -- so reading the name off the filename put
        `the-real-title` in the sidebar for a show called *The Real Title*.
        """
        folder = os.path.join(self.tmp, "Some Folder")
        show = Show.create(folder, "The Real Title")
        show.close()
        entry = self.library.add(folder)
        self.assertEqual(entry.name, "The Real Title")

    def test_a_folder_with_no_show_in_it_falls_back_to_the_folder(self):
        folder = os.path.join(self.tmp, "Some Folder")
        show = Show.create(folder, "")
        show.close()
        self.assertEqual(self.library.add(folder).name, "Some Folder")

    def test_an_entry_stored_under_an_older_name_corrects_itself(self):
        """So a library written before this stops showing slugs."""
        folder = os.path.join(self.tmp, "Some Folder")
        show = Show.create(folder, "The Real Title")
        show.close()
        self.library.add(folder, name="the-real-title")
        self.assertEqual(self.library.all()[0].name, "the-real-title")

        self.library.add(folder)                 # opened again
        self.assertEqual(self.library.all()[0].name, "The Real Title")
        self.assertEqual(len(self.library.all()), 1, "it was added twice")

    def test_a_name_the_user_chose_is_not_overwritten(self):
        folder = self.make()
        self.library.rename(folder, "Something else")
        self.library.add(folder)
        self.assertEqual(self.library.all()[0].name, "Something else")

    def test_it_can_be_renamed_in_the_library_only(self):
        folder = self.make()
        self.library.rename(folder, "Something else")
        self.assertEqual(self.library.all()[0].name, "Something else")
        show = Show.open(folder)
        self.addCleanup(show.close)
        self.assertEqual(show.title, "Ondes Courtes")


if __name__ == "__main__":
    unittest.main()
