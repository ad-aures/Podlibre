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


class TestWhoServesAContestedStep(unittest.TestCase):
    """Two plugins may serve one step, and which of them does has to be kept.

    Plugins load in discovery order, which is alphabetical, so a choice that
    lived only in the loaded order was handed back to whichever plugin sorts
    last at every launch.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-holders-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "settings.json")

    def test_a_step_nobody_chose_has_no_holder(self):
        self.assertIsNone(Settings(self.path).holder("transcribe"))

    def test_choosing_one_is_remembered(self):
        Settings(self.path).set_holders({"transcribe": "zeta_whisper"})
        self.assertEqual(Settings(self.path).holder("transcribe"),
                         "zeta_whisper")

    def test_choosing_another_replaces_it(self):
        settings = Settings(self.path)
        settings.set_holders({"transcribe": "zeta_whisper"})
        settings.set_holders({"transcribe": "alpha_whisper"})
        self.assertEqual(Settings(self.path).holder("transcribe"),
                         "alpha_whisper")

    def test_each_step_is_held_on_its_own(self):
        settings = Settings(self.path)
        settings.set_holders({"transcribe": "zeta_whisper"})
        settings.set_holders({"chapters": "alpha_whisper"})
        self.assertEqual(settings.holder("transcribe"), "zeta_whisper")
        self.assertEqual(settings.holder("chapters"), "alpha_whisper")

    def test_a_plugins_steps_are_recorded_together(self):
        """A plugin is switched on as one act. Four steps used to mean four
        writes of the whole file, on the thread that draws."""
        settings = Settings(self.path)
        writes = []
        settings.save = lambda: writes.append(True)
        settings.set_holders(dict.fromkeys(
            ("reduce_noise", "compress_audio", "normalise_audio"), "filters"))
        self.assertEqual(len(writes), 1)
        self.assertEqual(settings.holder("compress_audio"), "filters")

    def test_recording_nothing_writes_nothing(self):
        """A plugin with no steps at all is the normal case."""
        settings = Settings(self.path)
        writes = []
        settings.save = lambda: writes.append(True)
        settings.set_holders({})
        self.assertEqual(writes, [])

    def test_switching_a_plugin_off_does_not_forget_it_was_chosen(self):
        """Switching off is how you try the other one; switching back on is how
        you say you meant it."""
        settings = Settings(self.path)
        settings.set_holders({"transcribe": "zeta_whisper"})
        settings.set_enabled("zeta_whisper", False)
        self.assertEqual(settings.holder("transcribe"), "zeta_whisper")

    def test_a_hand_edited_file_holding_nonsense_reads_as_no_choice(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"steps": "whatever"}')
        self.assertIsNone(Settings(self.path).holder("transcribe"))

    def test_and_so_does_a_holder_that_is_not_a_name(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"steps": {"transcribe": 7}}')
        self.assertIsNone(Settings(self.path).holder("transcribe"))

    def test_a_choice_does_not_disturb_what_is_switched_off(self):
        settings = Settings(self.path)
        settings.set_enabled("noisy", False)
        settings.set_holders({"transcribe": "zeta_whisper"})
        self.assertEqual(list(Settings(self.path)), ["noisy"])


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


class TestForgettingEverything(unittest.TestCase):
    """What the Settings page's reset calls: back to a first run."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-reset-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "settings.json")

    def filled(self) -> Settings:
        settings = Settings(self.path)
        settings.set("theme", "dark")
        settings.set_enabled("noisy", False)
        settings.set_holders({"import_show": "rss_import"})
        settings.plugin("rss_import").set("key", "secret")
        return settings

    def test_every_kind_of_setting_goes(self):
        settings = self.filled()
        settings.clear()
        self.assertIsNone(settings.get("theme"))
        self.assertTrue(settings.is_enabled("noisy"))
        self.assertIsNone(settings.holder("import_show"))
        self.assertIsNone(settings.plugin("rss_import").get("key"))

    def test_and_the_next_launch_reads_the_same(self):
        """In the file, not only in memory: the point is the next run."""
        self.filled().clear()
        settings = Settings(self.path)
        self.assertEqual(list(settings), [])
        self.assertIsNone(settings.plugin("rss_import").get("key"))

    def test_the_file_is_there_and_empty_rather_than_gone(self):
        self.filled().clear()
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "{}")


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
