"""The audio plugin, loaded the way Podlibre loads it, on a real file.

The filters themselves are tested in test_filters.py against signals whose
answer is known. What is tested here is everything around them: that the step
reaches the workflow, that which filters are on is read from the show file and
written back to it, and that running them finds the episode's audio, writes a
new file beside the original rather than over it, and points the clip at it.

That last part is the one worth guarding. A filter that overwrote the original
would be a data-loss bug that only shows up after somebody has lost something.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HAVE_ALL = all(importlib.util.find_spec(name) is not None
               for name in ("pluggy", "numpy", "pedalboard"))

from PySide6.QtWidgets import QApplication                  # noqa: E402

if HAVE_ALL:
    import numpy as np
    from podlibre import fields as F
    from podlibre import i18n, loader
    from podlibre.show import Show
    from podlibre.tasks import TaskRegistry

PLUGINS = os.path.join(ROOT, "plugins")
RATE = 48000


class Shell:
    def __init__(self, show, tasks):
        self.current_show = show
        self.tasks = tasks
        self.said = []
        self.events = []
        self.language = "en"

    def set_status(self, message):
        self.said.append(message)

    def emit_event(self, name, data=None):
        self.events.append((name, data or {}))
        return data or {}


@unittest.skipUnless(HAVE_ALL, "pluggy, numpy or pedalboard is not installed")
class AudioPluginTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from audio_filters import filters

        i18n.set_language(os.path.join(ROOT, "locales"), "en")
        self.tmp = tempfile.mkdtemp(prefix="podlibre-audio-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")

        # A real file, quiet enough that normalising has something to do.
        self.relative = os.path.join("episodes", self.episode.slug, "take.wav")
        self.absolute = os.path.join(self.show.directory, self.relative)
        os.makedirs(os.path.dirname(self.absolute), exist_ok=True)
        t = np.arange(5 * RATE) / RATE
        audio = np.tile((0.02 * np.sin(2 * np.pi * 200 * t)).astype(np.float32),
                        (2, 1))
        filters.write(self.absolute, audio, RATE)

        with self.show._write() as db:
            track = db.execute(
                "INSERT INTO track (episode_id, name) VALUES (?, 'A')",
                (self.episode.id,)).lastrowid
            db.execute(
                "INSERT INTO clip (track_id, source, start_ms, duration_ms) "
                "VALUES (?, ?, 0, 5000)", (track, self.relative))

        self.shell = Shell(self.show, TaskRegistry())
        self.manager = loader.manager()
        self.failures = []
        loaded = loader.load_all(self.manager, [PLUGINS], context=self.shell,
                                 report=self.failures.append)
        self.assertEqual(self.failures, [])
        self.plugin, = loaded["audio_filters"]
        for declared in self.manager.hook.podlibre_fields():
            self.show.register_fields(declared)
        self.plugin.episode_id = self.episode.id

    def only(self, filter_id: str, **numbers) -> None:
        """Switch one filter on and the rest off, as the page would.

        Through the show file, which is where the page keeps them: a test
        that reached into the plugin's widgets would not be testing the path
        the application uses.
        """
        from audio_filters.audio_filters_plugin import FILTERS

        values = {}
        for one in FILTERS:
            values[one.id] = {"on": one.id == filter_id}
            for knob in one.knobs:
                values[one.id][knob.key] = numbers.get(knob.key, knob.default)
        self.show.set_plugin_settings("audio_filters", values)

    def run_step(self, step="filter_audio"):
        """Run one step the way Podlibre runs it, and wait for its thread.

        `start` rather than `run`: it is what puts the work on a thread and
        what tells the other plugins afterwards, so calling `run` directly
        would test a path nothing uses.
        """
        import threading
        import time

        self.plugin.start(step)
        deadline = time.time() + 120
        while time.time() < deadline:
            if not any(t.name.startswith("audio_filters:")
                       for t in threading.enumerate()):
                break
            time.sleep(0.01)
        else:
            self.fail("the worker thread did not finish")
        self.app.processEvents()


class TestWhatItAddsToTheWorkflow(AudioPluginTestCase):
    def test_it_declares_one_step_and_not_one_per_filter(self):
        declared = {a.id for result in self.manager.hook.podlibre_activities()
                    for a in result}
        self.assertIn("filter_audio", declared)
        self.assertEqual(declared & {"reduce_noise", "compress_audio",
                                     "normalise_audio", "normalise_loudness"},
                         set())

    def test_it_replaces_the_shipped_step_rather_than_doubling_it(self):
        from podlibre import workflow as W

        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result]
        known = W.registry(declared)
        self.assertEqual(known["filter_audio"].provides, ("audio_filters",))

    def test_it_is_no_longer_a_step_nothing_can_serve(self):
        """The shipped workflow drew it nowhere until this plugin existed
        to serve it."""
        from podlibre import workflow as W

        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result]
        known = W.registry(declared)
        context = W.Context(self.show, self.episode.id)
        states = dict((a.id, s) for a, s in
                      W.progress(W.FULL_EPISODE, known, context,
                                 installed={"audio_filters"}))
        self.assertIn("filter_audio", states)
        self.assertNotEqual(states["filter_audio"], W.STATE_NEEDS_PLUGIN)

    def test_it_is_named_in_the_plugins_own_words(self):
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result if a.id == "filter_audio"]
        self.assertEqual(declared[0].title, "Filter audio")


class TestWhichFiltersAreOn(AudioPluginTestCase):
    """The page's four checkboxes and their numbers, kept in the show file
    against the workflow in use."""

    def test_by_default_three_of_the_four_are_on(self):
        """Reducing noise is the one that is off: it is the only filter that
        changes what the recording sounds like."""
        stored = self.plugin.stored()
        self.assertFalse(stored["reduce_noise"]["on"])
        self.assertTrue(stored["compress"]["on"])
        self.assertTrue(stored["normalise_peak"]["on"])
        self.assertTrue(stored["normalise_loudness"]["on"])

    def test_the_numbers_say_what_they_are_for(self):
        """Each box carries its filter's hint, as the label beside it does."""
        from audio_filters.audio_filters_plugin import FILTERS

        for one in FILTERS:
            said = self.plugin.t(f"filter.{one.id}.hint")
            for knob in one.knobs:
                self.assertEqual(
                    self.plugin.knobs[(one.id, knob.key)].toolTip(), said,
                    f"{one.id}.{knob.key}")

    def test_the_defaults_are_the_filters_own(self):
        from audio_filters import filters

        stored = self.plugin.stored()
        self.assertEqual(stored["reduce_noise"]["reduction_db"],
                         filters.NOISE_DOWN_DB)
        self.assertEqual(stored["normalise_loudness"]["target_lufs"],
                         filters.TARGET_LUFS)

    def test_what_the_page_is_told_is_what_is_stored(self):
        self.plugin.boxes["compress"].setChecked(False)
        self.plugin.knobs[("reduce_noise", "reduction_db")].setValue(6.0)
        self.plugin.knobs[("reduce_noise", "reduction_db")].editingFinished.emit()
        stored = self.show.plugin_settings("audio_filters")
        self.assertFalse(stored["compress"]["on"])
        self.assertEqual(stored["reduce_noise"]["reduction_db"], 6.0)

    def test_and_it_is_read_back_onto_the_page(self):
        self.only("compress", ratio=7.5)
        self.plugin.show_changed()
        # One that is on by default, so the page is reading the show file
        # rather than agreeing with it by accident.
        self.assertFalse(self.plugin.boxes["normalise_loudness"].isChecked())
        self.assertTrue(self.plugin.boxes["compress"].isChecked())
        self.assertEqual(self.plugin.knobs[("compress", "ratio")].value(), 7.5)

    def test_a_filter_that_is_off_does_not_take_numbers(self):
        self.only("compress")
        self.plugin.show_changed()
        self.assertTrue(
            self.plugin.knobs[("compress", "ratio")].isEnabled())
        self.assertFalse(
            self.plugin.knobs[("normalise_loudness", "target_lufs")].isEnabled())

    def test_another_workflow_has_its_own_settings(self):
        """They belong to the way this podcast is made, so changing the way
        of working changes them with it."""
        self.only("compress")
        self.show.use_workflow("quick")
        self.assertTrue(self.plugin.stored()["normalise_loudness"]["on"])
        self.show.use_workflow("full")
        self.assertFalse(self.plugin.stored()["normalise_loudness"]["on"])

    def test_a_number_the_filter_would_refuse_is_brought_into_range(self):
        """A show file written by hand, or by a later version."""
        self.show.set_plugin_settings(
            "audio_filters", {"compress": {"on": True, "ratio": 500.0}})
        self.assertEqual(self.plugin.stored()["compress"]["ratio"], 20.0)

    def test_with_nothing_on_it_says_so_and_writes_nothing(self):
        from audio_filters.audio_filters_plugin import FILTERS

        self.show.set_plugin_settings(
            "audio_filters", {one.id: {"on": False} for one in FILTERS})
        self.run_step()
        self.assertTrue(any("no filter" in said.lower()
                            for said in self.shell.said), self.shell.said)
        clip, = self.show.clips(self.episode.id)
        self.assertEqual(clip.source, self.relative)


class TestApplyingAStep(AudioPluginTestCase):
    def test_the_original_file_is_left_alone(self):
        """A filter that overwrote the original would be a data-loss bug that
        only surfaces once somebody has lost something."""
        self.only("normalise_peak")
        with open(self.absolute, "rb") as handle:
            before = handle.read()
        self.run_step()
        with open(self.absolute, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_a_new_file_is_written_beside_it(self):
        self.only("normalise_peak")
        self.run_step()
        expected = self.absolute.replace(".wav", ".normalised.wav")
        self.assertTrue(os.path.isfile(expected), os.listdir(
            os.path.dirname(self.absolute)))

    def test_a_format_that_cannot_be_written_becomes_a_wav(self):
        """An .m4a can be imported and read, and nothing here can write
        one: the filtered copy kept the extension and the step failed."""
        from audio_filters.audio_filters_plugin import written_as

        for source in ("episodes/a/take.m4a", "episodes/a/take.OPUS"):
            with self.subTest(source):
                self.assertEqual(written_as(source, "filtered"),
                                 "episodes/a/take.filtered.wav")
        self.assertEqual(written_as("episodes/a/take.flac", "filtered"),
                         "episodes/a/take.filtered.flac")

    def test_the_clip_points_at_the_new_one(self):
        self.only("normalise_peak")
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        self.assertTrue(clip.source.endswith(".normalised.wav"))
        self.assertFalse(os.path.isabs(clip.source))

    def test_several_filters_write_one_file_between_them(self):
        """Not one each: four passes meant four whole copies of the episode
        on disk, and a filename nobody could read."""
        self.run_step()                      # the defaults: three of them
        clip, = self.show.clips(self.episode.id)
        self.assertTrue(clip.source.endswith(".filtered.wav"), clip.source)
        beside = os.listdir(os.path.dirname(self.absolute))
        self.assertEqual(sorted(beside), ["take.filtered.wav", "take.wav"])

    def test_filtering_again_starts_from_the_recording(self):
        """It started from the filtered copy: compressed twice, and written
        as `take.filtered.filtered.wav`."""
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        with open(clip.path, "rb") as handle:
            once = handle.read()
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        self.assertTrue(clip.source.endswith("take.filtered.wav"), clip.source)
        with open(clip.path, "rb") as handle:
            self.assertEqual(handle.read(), once)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.absolute))),
                         ["take.filtered.wav", "take.wav"])

    def test_the_recording_is_the_one_the_show_names(self):
        """Not one guessed from the file's name: a recording called
        `take.filtered.wav` beside a `take.wav` is still the recording."""
        from audio_filters import filters

        named = self.relative.replace("take.wav", "take.filtered.wav")
        loud = np.full((2, RATE), 0.5, dtype=np.float32)
        filters.write(os.path.join(self.show.directory, named), loud, RATE)
        with self.show._write() as db:
            db.execute("UPDATE clip SET source = ?, original = ?",
                       (named, named))
        self.only("normalise_peak")
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        self.assertTrue(clip.source.endswith("take.filtered.normalised.wav"),
                        clip.source)

    def test_and_the_copy_it_replaces_is_not_left_behind(self):
        self.only("normalise_peak")
        self.run_step()
        self.only("compress")
        self.run_step()
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.absolute))),
                         ["take.compressed.wav", "take.wav"])

    def test_the_work_actually_changed_the_audio(self):
        from audio_filters import filters

        self.only("normalise_peak")
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        samples, _rate = filters.read(clip.path)
        peak = float(np.max(np.abs(np.asarray(samples))))
        self.assertAlmostEqual(20 * np.log10(peak), -1.0, delta=0.2)

    def test_a_number_from_the_page_reaches_the_filter(self):
        """The ceiling, because it is the one a peak can be measured against
        exactly: ask for -6 dBFS and the loudest sample is at -6 dBFS."""
        from audio_filters import filters

        self.only("normalise_peak", ceiling_dbfs=-6.0)
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        samples, _rate = filters.read(clip.path)
        peak = float(np.max(np.abs(np.asarray(samples))))
        self.assertAlmostEqual(20 * np.log10(peak), -6.0, delta=0.2)

    def test_loudness_is_recorded_so_anything_else_can_read_it(self):
        self.only("normalise_loudness")
        self.run_step()
        value = self.show.field(F.EPISODE, self.episode.id, "loudness_lufs")
        self.assertIsNotNone(value)
        self.assertAlmostEqual(float(value), filters_target(), delta=1.0)

    def test_a_task_is_registered_so_it_can_be_watched_and_stopped(self):
        self.only("compress")
        self.run_step()
        self.assertTrue(self.shell.tasks.all())
        self.assertTrue(all(task.owner == "audio_filters"
                            for task in self.shell.tasks.all()))

    def test_it_says_so_afterwards(self):
        self.only("compress")
        self.run_step()
        self.assertTrue(any("applied" in said.lower()
                            for said in self.shell.said), self.shell.said)

    def test_and_tells_the_other_plugins_the_show_changed(self):
        self.only("compress")
        self.run_step()
        self.assertIn("show_changed", [name for name, _ in self.shell.events])


class TestWhenThereIsNothingToWorkOn(AudioPluginTestCase):
    def test_an_episode_with_no_audio_says_so_rather_than_failing(self):
        empty = self.show.add_episode("Nothing here")
        self.plugin.episode_id = empty.id
        self.run_step()
        self.assertTrue(any("no audio" in said.lower()
                            for said in self.shell.said), self.shell.said)

    def test_with_no_show_open_nothing_happens(self):
        self.shell.current_show = None
        self.plugin.run("filter_audio")               # must not raise

    def test_a_step_it_does_not_know_is_ignored(self):
        self.plugin.run("something_else")             # must not raise


def filters_target():
    from audio_filters import filters
    return filters.TARGET_LUFS


class TestWhatImportingItCosts(unittest.TestCase):
    """Listing a plugin should not load its heavy dependencies.

    The Plugins screen describes a plugin by importing its module and reading
    the class. If that pulled in numpy and pedalboard, opening the screen --
    or, before the rows were made lazy, every launch -- paid for a plugin that
    may well be switched off.
    """

    def test_reading_the_class_does_not_import_numpy(self):
        import subprocess

        source = textwrap.dedent('''
            import sys
            sys.path.insert(0, %r)
            sys.path.insert(0, %r)
            from podlibre import loader
            said = loader.describe("audio_filters", %r)
            assert said["name"], said
            heavy = [name for name in ("numpy", "pedalboard", "soundfile")
                     if name in sys.modules]
            print(",".join(heavy))
        ''') % (ROOT, os.path.join(ROOT, "plugins"),
                os.path.join(ROOT, "plugins", "audio_filters"))
        done = subprocess.run([sys.executable, "-c", source],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "",
                         "describing the plugin imported its heavy dependencies")
