"""What the user chose, kept between runs.

Small, and worth testing properly because the failure modes are quiet: a file
that will not parse must not stop Podlibre starting, and a plugin nobody has
mentioned must be on rather than off.
"""
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from podlibre.settings import Settings                      # noqa: E402


class TestSwitchingAPluginOff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-plugins-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "settings.json")

    def test_a_plugin_nobody_mentioned_is_on(self):
        """A folder somebody has just put there was put there on purpose."""
        self.assertTrue(Settings(self.path).is_enabled("anything"))

    def test_switching_one_off_is_remembered(self):
        setting = Settings(self.path)
        setting.set_enabled("noisy", False)
        self.assertFalse(Settings(self.path).is_enabled("noisy"))

    def test_and_switching_it_back_on(self):
        setting = Settings(self.path)
        setting.set_enabled("noisy", False)
        setting.set_enabled("noisy", True)
        self.assertTrue(Settings(self.path).is_enabled("noisy"))

    def test_it_knows_the_whole_list(self):
        setting = Settings(self.path)
        setting.set_enabled("b", False)
        setting.set_enabled("a", False)
        self.assertEqual(list(setting), ["a", "b"])

    def test_a_missing_file_is_not_an_error(self):
        self.assertEqual(list(Settings(os.path.join(self.tmp, "nope.json"))), [])

    def test_a_file_that_will_not_parse_does_not_stop_podlibre(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{ this is not json")
        self.assertEqual(list(Settings(self.path)), [])

    def test_nor_does_one_holding_something_else_entirely(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"disabled": "all of them"}')
        self.assertEqual(list(Settings(self.path)), [])


class TestAPluginsOwnSettings(unittest.TestCase):
    """A plugin had nowhere to keep anything at all.

    An API key, a chosen model, a server address: without a place for them,
    each plugin invents its own file beside the application's.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-settings-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "settings.json")

    def test_what_a_plugin_keeps_comes_back(self):
        Settings(self.path).plugin("transcribe").set("model", "small")
        self.assertEqual(
            Settings(self.path).plugin("transcribe").get("model"), "small")

    def test_two_plugins_do_not_share_a_drawer(self):
        settings = Settings(self.path)
        settings.plugin("one").set("key", "first")
        settings.plugin("two").set("key", "second")
        self.assertEqual(settings.plugin("one").get("key"), "first")
        self.assertEqual(settings.plugin("two").get("key"), "second")

    def test_nothing_kept_yet_is_the_default(self):
        self.assertEqual(
            Settings(self.path).plugin("nobody").get("model", "base"), "base")

    def test_switching_one_off_does_not_lose_what_it_kept(self):
        settings = Settings(self.path)
        settings.plugin("transcribe").set("model", "small")
        settings.set_enabled("transcribe", False)
        back = Settings(self.path)
        self.assertEqual(back.plugin("transcribe").get("model"), "small")
        self.assertFalse(back.is_enabled("transcribe"))


class TestTheApplicationsOwn(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-settings-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "settings.json")

    def test_a_preference_comes_back(self):
        Settings(self.path).set("theme", "dark")
        self.assertEqual(Settings(self.path).get("theme"), "dark")

    def test_one_nobody_set_has_its_default(self):
        self.assertEqual(Settings(self.path).get("theme", "light"), "light")


class TestReadingTheFileThisReplaced(unittest.TestCase):
    """The old shape was ``{"disabled": [...]}`` in plugins.json."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-settings-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "settings.json")

    def test_a_plugin_switched_off_in_the_old_shape_stays_off(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"disabled": ["noisy"]}')
        settings = Settings(self.path)
        self.assertFalse(settings.is_enabled("noisy"))
        self.assertTrue(settings.is_enabled("quiet"))

    def test_the_file_is_not_rewritten_just_for_starting(self):
        """Rewriting a user's file on sight is a change they did not ask for."""
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"disabled": ["noisy"]}')
        Settings(self.path)
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), '{"disabled": ["noisy"]}')
