"""Tests for :mod:`podlibre.notice` — what the project says about this build.

No network here. `fetch` is the one function that touches one, and what it
does with every way a fetch can fail is the only thing worth asking it, so
it is asked with a URL that cannot answer.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings                        # noqa: E402

from podlibre import notice                                 # noqa: E402


class NoticeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-notice-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.settings = QSettings(os.path.join(self.tmp, "settings.ini"),
                                  QSettings.Format.IniFormat)


class TestWhichLanguageItIsReadIn(NoticeTestCase):
    def test_the_one_asked_for(self):
        said = {"en": "Testing only.", "fr": "Pour les tests."}
        self.assertEqual(notice.pick(said, "fr"), "Pour les tests.")

    def test_english_when_the_file_has_nothing_in_that_one(self):
        """A notice in a language you do not read still tells you there is
        one."""
        self.assertEqual(notice.pick({"en": "Testing only."}, "de"),
                         "Testing only.")

    def test_and_nothing_when_it_has_nothing_at_all(self):
        self.assertEqual(notice.pick({}, "en"), "")
        self.assertEqual(notice.pick({"en": "   "}, "en"), "")
        self.assertEqual(notice.pick(None, "en"), "")
        self.assertEqual(notice.pick(["not a dict"], "en"), "")


class TestWhatShipsWithIt(NoticeTestCase):
    def test_the_bundled_file_is_there_and_says_something_in_english(self):
        """A first run with no network still says what the project wants
        said."""
        self.assertTrue(notice.pick(notice.bundled(), "en"))

    def test_it_is_the_same_file_the_repository_serves(self):
        """The URL names a path in this repository, so the copy that ships
        and the copy that is fetched are one file with one history."""
        self.assertTrue(notice.URL.endswith(
            "/" + os.path.basename(notice.paths.NOTICE)))


class TestWhatWasFetchedLastTime(NoticeTestCase):
    def test_it_is_kept_and_read_back(self):
        notice.remember(self.settings, {"en": "Newer."})
        self.assertEqual(notice.cached(self.settings), {"en": "Newer."})

    def test_nothing_kept_is_nothing_read(self):
        self.assertEqual(notice.cached(self.settings), {})

    def test_and_nonsense_in_the_settings_file_is_nothing_too(self):
        """It is a text file somebody can edit. Refusing to start over a
        sentence on a home page would be absurd."""
        self.settings.setValue(notice.SETTING, "{not json at all")
        self.assertEqual(notice.cached(self.settings), {})

    def test_the_kept_one_outranks_the_one_that_shipped(self):
        """The whole point: a build installed in March should stop saying
        what was true in March."""
        notice.remember(self.settings, {"en": "Newer."})
        said = notice.Notice(self.settings, "en")
        self.assertEqual(said.now(), "Newer.")

    def test_and_the_shipped_one_is_what_there_is_without_it(self):
        said = notice.Notice(self.settings, "en")
        self.assertEqual(said.now(), notice.pick(notice.bundled(), "en"))


class TestAFetchThatFails(NoticeTestCase):
    """Every way this can fail means the same thing: carry on with what we
    had. None of them reaches the user."""

    def test_a_url_that_answers_nothing_is_not_an_error(self):
        self.assertEqual(
            notice.fetch("http://127.0.0.1:1/notice.json", timeout=1), {})

    def test_and_neither_is_one_that_is_not_a_url_at_all(self):
        self.assertEqual(notice.fetch("not a url", timeout=1), {})

    def test_a_file_holding_the_wrong_shape_is_nothing(self):
        where = os.path.join(self.tmp, "notice.json")
        with open(where, "w", encoding="utf-8") as handle:
            json.dump(["not a mapping"], handle)
        self.assertEqual(notice.fetch(f"file://{where}", timeout=1), {})

    def test_but_a_file_holding_the_right_one_is_read(self):
        where = os.path.join(self.tmp, "notice.json")
        with open(where, "w", encoding="utf-8") as handle:
            json.dump({"en": "Testing only."}, handle)
        self.assertEqual(notice.fetch(f"file://{where}", timeout=1),
                         {"en": "Testing only."})


if __name__ == "__main__":
    unittest.main()


class TestItFollowsTheLanguage(NoticeTestCase):
    def test_reading_it_again_in_another_language(self):
        """Somebody can switch language halfway through a session, and the
        file carries a copy per language."""
        notice.remember(self.settings,
                        {"en": "Testing only.", "fr": "Pour les tests."})
        said = notice.Notice(self.settings, "en")
        self.assertEqual(said.now(), "Testing only.")
        said.language = "fr"
        self.assertEqual(said.now(), "Pour les tests.")
