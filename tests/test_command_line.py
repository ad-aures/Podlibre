"""Tests for what `podlibre` is told on the command line.

    python -m unittest discover -s tests
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import podlibre.__main__ as launcher                    # noqa: E402
from podlibre.show import Show                          # noqa: E402


class TestTheArguments(unittest.TestCase):
    def test_a_folder_is_the_show_to_open(self):
        self.assertEqual(launcher.parse_arguments(["/a/show"])["show"],
                         "/a/show")

    def test_an_option_left_without_its_value_says_so(self):
        """It was reported as an option that does not exist."""
        for option in ("--plugin-dir", "--theme", "--language"):
            with self.subTest(option), self.assertRaises(SystemExit) as said:
                launcher.parse_arguments([option])
            self.assertIn(f"{option} needs a value", str(said.exception))

    def test_an_option_nobody_wrote_is_refused(self):
        with self.assertRaises(SystemExit) as said:
            launcher.parse_arguments(["--nope"])
        self.assertIn("no such option --nope", str(said.exception))


class TestTheShowAskedFor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_a_show_is_opened(self):
        folder = os.path.join(self.tmp, "Ondes Courtes")
        Show.create(folder, "Ondes Courtes").close()
        show = launcher.show_asked_for(folder)
        self.addCleanup(show.close)
        self.assertEqual(show.title, "Ondes Courtes")

    def test_a_folder_that_is_not_one_is_a_sentence_not_a_traceback(self):
        with self.assertRaises(SystemExit) as said:
            launcher.show_asked_for(self.tmp)
        self.assertIn("no show file", str(said.exception))

    def test_nor_is_a_file_that_is_not_a_database(self):
        with open(os.path.join(self.tmp, "broken.podlibre"), "w") as handle:
            handle.write("not a database")
        with self.assertRaises(SystemExit) as said:
            launcher.show_asked_for(self.tmp)
        self.assertIn(self.tmp, str(said.exception))


if __name__ == "__main__":
    unittest.main()
