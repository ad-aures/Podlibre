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
from unittest import mock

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
    from podlibre.settings import Settings
    from podlibre.show import Show
    from podlibre.tasks import TaskRegistry

PLUGINS = os.path.join(ROOT, "plugins")
RATE = 48000


class Shell:
    """What the page reaches of the window: the show, the tasks, the
    settings file, and Podlibre's one player."""

    def __init__(self, show, tasks, settings=None):
        self.current_show = show
        self.tasks = tasks
        self.settings = settings
        self.said = []
        self.events = []
        self.language = "en"
        #: What was handed to the player, and where the player now is.
        self.played = []
        self.loaded = None
        self.position = 0
        self.playing = False
        #: What a worker thread asked to have run on the drawing thread.
        self.jobs = []

    def set_status(self, message):
        self.said.append(message)

    def emit_event(self, name, data=None):
        self.events.append((name, data or {}))
        return data or {}

    def when_drawing(self, job):
        self.jobs.append(job)

    def play_episode(self, title, clips, folder="", *, at=None,
                     reveal=True):
        self.played.append({"title": title, "clips": list(clips), "at": at,
                            "reveal": reveal})
        self.loaded = tuple(path for path, _length in clips)
        if at is not None:
            self.position = at
        self.playing = True
        return bool(clips)

    def playhead(self):
        if self.loaded is None:
            return None
        return self.loaded, self.position, self.playing

    def pause_player(self):
        self.playing = False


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

        self.shell = Shell(self.show, TaskRegistry(),
                           Settings(os.path.join(self.tmp, "settings.json")))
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
        # What the thread left for the thread that draws: telling the
        # other plugins, redrawing its own page.
        jobs, self.shell.jobs = self.shell.jobs, []
        for job in jobs:
            job()
        self.app.processEvents()


    def wait_for_the_passage(self) -> None:
        """Let the render finish on its thread, then draw what it made."""
        import threading
        import time

        deadline = time.time() + 120
        while time.time() < deadline:
            if self.shell.jobs and not any(
                    t.name.startswith("audio_filters:")
                    for t in threading.enumerate()):
                break
            time.sleep(0.01)
        else:
            self.fail("the passage was never rendered")
        jobs, self.shell.jobs = self.shell.jobs, []
        for job in jobs:
            job()
        self.app.processEvents()

    def listen(self) -> None:
        """Press Play and wait for the sound."""
        self.addCleanup(self.plugin._forget_the_passage)
        self.plugin.toggle_preview()
        self.wait_for_the_passage()

    def turn(self, filter_id: str, key: str, value: float) -> None:
        """Turn one dial and let go of it, as a hand would."""
        control = self.plugin.controls[(filter_id, key)]
        control.box.setValue(value)
        control.box.editingFinished.emit()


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

    def test_what_is_recorded_is_the_nearest_whole_number(self):
        """A number field keeps whole numbers by cutting, so -17.7 handed
        over as it was came back as -17: a unit louder than the truth."""
        from audio_filters import loudness

        self.only("normalise_loudness")
        with mock.patch.object(loudness, "integrated", return_value=-17.68):
            self.run_step()
        self.assertEqual(
            self.show.field(F.EPISODE, self.episode.id, "loudness_lufs"), -18)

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


class TestTheRack(AudioPluginTestCase):
    """The page: a switch and a set of dials for each filter."""

    def test_every_filter_has_a_switch_and_every_number_a_dial(self):
        from audio_filters.audio_filters_plugin import FILTERS

        self.assertEqual(list(self.plugin.boxes),
                         [one.id for one in FILTERS])
        self.assertEqual(set(self.plugin.controls),
                         {(one.id, knob.key)
                          for one in FILTERS for knob in one.knobs})

    def test_the_panels_stand_in_the_order_the_sound_takes(self):
        from audio_filters.audio_filters_plugin import FILTERS

        self.assertEqual(self.plugin.rack.modules,
                         [self.plugin.modules[one.id] for one in FILTERS])

    def test_every_switch_says_on_or_off_in_words(self):
        from audio_filters.audio_filters_plugin import FILTERS

        for one in FILTERS:
            switch = self.plugin.boxes[one.id]
            self.assertEqual(switch.words, ("On", "Off"))
            self.assertEqual(switch.word(),
                             "On" if switch.isChecked() else "Off")

    def test_a_filter_that_is_out_is_drawn_as_out(self):
        self.assertFalse(self.plugin.modules["reduce_noise"].lit)
        self.assertTrue(self.plugin.modules["compress"].lit)
        self.plugin.boxes["reduce_noise"].setChecked(True)
        self.assertTrue(self.plugin.modules["reduce_noise"].lit)

    def test_turning_a_dial_and_letting_go_stores_it(self):
        self.turn("compress", "attack_ms", 12.0)
        kept = self.show.plugin_settings("audio_filters")
        self.assertEqual(kept["compress"]["attack_ms"], 12.0)

    def test_while_it_is_still_being_turned_nothing_is_written(self):
        """Each change is a write to the show file, and turning from -18
        to -24 passes through five numbers nobody chose."""
        control = self.plugin.controls[("compress", "threshold_db")]
        control.dial._turn_to(-24.0)
        self.assertEqual(self.show.plugin_settings("audio_filters"), {})
        control.dial.settled.emit()
        self.assertEqual(
            self.show.plugin_settings("audio_filters")["compress"]
            ["threshold_db"], -24.0)

    def test_the_compressors_curve_follows_the_hand(self):
        control = self.plugin.controls[("compress", "threshold_db")]
        control.dial._turn_to(-30.0)
        self.assertEqual(self.plugin.curve.threshold, -30.0)
        self.turn("compress", "ratio", 6.0)
        self.assertEqual(self.plugin.curve.ratio, 6.0)

    def test_the_meter_is_marked_with_the_loudness_being_aimed_at(self):
        self.assertEqual(self.plugin.bridge.target, -16.0)
        self.turn("normalise_loudness", "target_lufs", -19.0)
        self.assertEqual(self.plugin.bridge.target, -19.0)

    def test_and_with_no_loudness_filter_there_is_nothing_to_aim_at(self):
        self.plugin.boxes["normalise_loudness"].setChecked(False)
        self.assertIsNone(self.plugin.bridge.target)
        self.assertEqual(self.plugin.figures.ceiling, -1.0)   # the peak's

    def test_every_dial_can_be_named_by_a_screen_reader(self):
        for (filter_id, key), control in self.plugin.controls.items():
            self.assertTrue(control.dial.accessibleName(), (filter_id, key))
        self.assertTrue(self.plugin.play_button.accessibleName())

    def test_the_page_draws(self):
        """Every widget on it is painted by hand."""
        page = self.plugin.page
        page.resize(1018, 680)
        self.assertFalse(page.grab().toImage().isNull())

    def test_side_by_side_where_there_is_room_and_two_rows_where_not(self):
        """A row that scrolled sideways would hide the last filter in the
        chain, which is the one that sets the level."""
        page = self.plugin.page
        page.resize(1400, 700)
        page.show()
        self.addCleanup(page.hide)
        self.app.processEvents()
        self.assertEqual(self.plugin.rack._across, 4)
        page.resize(640, 900)
        self.app.processEvents()
        self.assertEqual(self.plugin.rack._across, 2)

    def test_it_speaks_the_language_it_is_told_to(self):
        self.plugin._language, self.plugin._catalogue = "fr", None
        self.plugin.retranslate()
        self.assertEqual(self.plugin.boxes["compress"].text(), "Compresseur")
        self.assertEqual(self.plugin.preset_list.itemText(0),
                         "Voix — standard")


class TestPresets(AudioPluginTestCase):
    def ids(self) -> list:
        return [self.plugin.preset_list.itemData(index)
                for index in range(self.plugin.preset_list.count())]

    def choose(self, preset_id: str) -> None:
        self.plugin._preset_chosen(self.plugin.preset_list.findData(preset_id))

    def test_the_list_offers_every_preset_there_is(self):
        from audio_filters import presets

        self.assertEqual(self.ids(), list(presets.PRESETS))

    def test_a_new_show_is_on_the_everyday_one(self):
        self.assertEqual(self.plugin.preset_list.currentData(), "voice")

    def test_choosing_one_turns_every_dial_to_where_it_has_them(self):
        from audio_filters import presets

        self.choose("noisy_room")
        self.assertEqual(self.plugin.stored(), presets.values("noisy_room"))
        self.assertTrue(self.plugin.boxes["reduce_noise"].isChecked())
        self.assertEqual(
            self.plugin.controls[("reduce_noise", "highpass_hz")].value(),
            100.0)

    def test_and_it_is_kept_in_the_show(self):
        from audio_filters import presets

        self.choose("broadcast")
        self.assertEqual(self.show.plugin_settings("audio_filters"),
                         presets.values("broadcast"))

    def test_a_preset_nudged_is_no_longer_that_preset(self):
        self.choose("interview")
        self.turn("compress", "ratio", 5.0)
        self.assertEqual(self.plugin.preset_list.currentIndex(), -1)
        self.assertEqual(self.plugin.preset_list.placeholderText(),
                         "Your own settings")

    def test_and_one_arrived_at_by_hand_is(self):
        self.turn("normalise_loudness", "target_lufs", -19.0)
        self.assertEqual(self.plugin.preset_list.currentData(), "mono")

    def test_a_show_that_stored_a_preset_opens_on_it(self):
        from audio_filters import presets

        self.show.set_plugin_settings("audio_filters",
                                      presets.values("loud"))
        self.plugin.show_changed()
        self.assertEqual(self.plugin.preset_list.currentData(), "loud")


class TestMyOwnDefault(AudioPluginTestCase):
    """Saved for this person, on this computer -- not in the podcast."""

    def save(self, ratio: float = 5.0) -> None:
        """Set the compressor's ratio and make the page the default."""
        self.turn("compress", "ratio", ratio)
        self.plugin.save_default.click()

    def test_saving_it_does_not_touch_the_show(self):
        before = self.show.plugin_settings("audio_filters")
        self.plugin.save_default.click()
        self.assertEqual(self.show.plugin_settings("audio_filters"), before)

    def test_it_is_kept_in_the_settings_under_this_plugins_name(self):
        self.save()
        kept = self.shell.settings.plugin("audio_filters").get("default")
        self.assertEqual(kept["compress"]["ratio"], 5.0)

    def test_it_outlives_the_application(self):
        self.save()
        again = Settings(os.path.join(self.tmp, "settings.json"))
        self.assertEqual(
            again.plugin("audio_filters").get("default")["compress"]["ratio"],
            5.0)

    def test_it_says_so(self):
        self.plugin.save_default.click()
        self.assertEqual(self.shell.said[-1], "Saved as your default.")

    def test_it_joins_the_list_ahead_of_the_shipped_ones(self):
        self.save()
        self.assertEqual(self.plugin.preset_list.itemData(0), "mine")
        self.assertEqual(self.plugin.preset_list.itemText(0), "My default")
        self.assertEqual(self.plugin.preset_list.currentData(), "mine")

    def test_a_show_with_nothing_stored_starts_from_it(self):
        self.save()
        other = Show.create(os.path.join(self.tmp, "Another"), "")
        self.addCleanup(other.close)
        self.shell.current_show = other
        self.plugin.episode_id = None           # that episode was the other's
        self.plugin.show_changed()
        self.assertEqual(self.plugin.stored()["compress"]["ratio"], 5.0)
        self.assertEqual(
            self.plugin.controls[("compress", "ratio")].value(), 5.0)

    def test_but_a_show_that_stored_its_own_keeps_them(self):
        """The way this podcast is made travels with its folder. Another
        person's default must not change how it sounds."""
        self.only("compress", ratio=2.0)
        self.shell.settings.plugin("audio_filters").set(
            "default", {"compress": {"ratio": 9.0, "on": True}})
        self.plugin.show_changed()
        self.assertEqual(self.plugin.stored()["compress"]["ratio"], 2.0)

    def test_and_what_an_older_show_lacks_is_the_filters_own_not_mine(self):
        """A show stored before the compressor had an attack dial was
        being processed with the built-in attack, and still should be."""
        self.show.set_plugin_settings(
            "audio_filters", {"compress": {"on": True, "ratio": 2.0}})
        self.shell.settings.plugin("audio_filters").set(
            "default", {"compress": {"attack_ms": 50.0}})
        self.plugin.show_changed()
        self.assertEqual(self.plugin.stored()["compress"]["attack_ms"], 5.0)

    def test_choosing_it_from_the_list_brings_it_back(self):
        self.save()
        self.plugin._preset_chosen(self.plugin.preset_list.findData("voice"))
        self.assertEqual(self.plugin.stored()["compress"]["ratio"], 3.0)
        self.plugin._preset_chosen(self.plugin.preset_list.findData("mine"))
        self.assertEqual(self.plugin.stored()["compress"]["ratio"], 5.0)

    def test_a_default_somebody_broke_by_hand_does_not_stop_the_page(self):
        self.shell.settings.plugin("audio_filters").set("default", "loud!")
        self.plugin.show_changed()
        self.assertEqual(self.plugin.stored()["compress"]["ratio"], 3.0)

    def test_with_nowhere_to_keep_one_the_button_is_out(self):
        self.shell.settings = None
        self.plugin.retranslate()
        self.assertFalse(self.plugin.save_default.isEnabled())


class TestListeningToAPassage(AudioPluginTestCase):
    """Play renders part of the episode through the filters and hands it to
    Podlibre's player. Nothing about the podcast changes."""

    def test_the_filtered_passage_is_what_is_played(self):
        self.listen()
        played, = self.shell.played
        (path, length), = played["clips"]
        self.assertEqual(path, self.plugin._rendering.filtered)
        self.assertTrue(os.path.exists(path))
        self.assertEqual(length, 5000)

    def test_in_the_one_player_there_is_with_the_drawer_left_shut(self):
        """The sound is drawn on this page; the drawer would open over
        the dials being turned to hear it."""
        self.listen()
        self.assertFalse(self.shell.played[0]["reveal"])
        self.assertIn(self.episode.title, self.shell.played[0]["title"])

    def test_nothing_is_written_into_the_podcast(self):
        folder = os.path.dirname(self.absolute)
        before = sorted(os.listdir(folder))
        self.listen()
        self.assertEqual(sorted(os.listdir(folder)), before)
        self.assertFalse(
            self.plugin._rendering.filtered.startswith(self.show.directory))

    def test_and_the_clip_still_points_at_the_recording(self):
        self.listen()
        clip, = self.show.clips(self.episode.id)
        self.assertEqual(clip.source, self.relative)
        self.assertIsNone(self.show.field(F.EPISODE, self.episode.id,
                                          "loudness_lufs"))

    def test_it_is_rendered_with_what_the_dials_say(self):
        self.turn("normalise_loudness", "target_lufs", -23.0)
        self.listen()
        self.assertAlmostEqual(self.plugin._rendering.analysis.after.lufs,
                               -23.0, delta=0.6)

    def test_it_starts_from_the_recording_and_not_from_last_times_copy(self):
        """The step always does, so the preview has to."""
        from audio_filters import filters, loudness

        recording = loudness.integrated(*filters.read(self.absolute))
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        self.assertNotEqual(clip.path, self.absolute)       # now a copy
        self.listen()
        self.assertAlmostEqual(self.plugin._rendering.analysis.before.lufs,
                               recording, delta=0.2)

    def test_it_is_a_task_so_it_can_be_watched_and_stopped(self):
        self.listen()
        self.assertIn("Rendering a passage",
                      [task.title for task in self.shell.tasks.all()])

    def test_the_figures_say_what_the_filters_did(self):
        self.listen()
        (was, now), (peak_was, peak_now), _floor = self.plugin.figures.rows
        self.assertLess(was, -30.0)
        self.assertAlmostEqual(now, -16.0, delta=0.6)
        self.assertLessEqual(peak_now, -0.5)
        self.assertEqual(self.plugin.bridge.integrated, now)

    def test_pressing_it_again_stops(self):
        self.listen()
        self.plugin.toggle_preview()
        self.assertFalse(self.shell.playing)
        self.assertEqual(len(self.shell.played), 1)

    def test_and_again_carries_on_from_there_without_rendering_twice(self):
        self.listen()
        self.shell.position = 2000
        self.plugin.toggle_preview()                         # stop
        asked = self.plugin._asked
        self.plugin.toggle_preview()                         # and on
        self.assertEqual(self.plugin._asked, asked)
        self.assertEqual(self.shell.played[-1]["at"], 2000)

    def test_stopped_at_the_end_it_starts_again_from_the_top(self):
        """Asked for by name: no place given would mean "wherever it is",
        which is the end."""
        self.listen()
        self.shell.position, self.shell.playing = 5000, False
        self.plugin.toggle_preview()
        self.assertEqual(self.shell.played[-1]["at"], 0)

    def test_every_handover_says_where_to_start(self):
        self.listen()
        self.shell.position = 1800
        self.plugin.bypass.setChecked(True)
        self.plugin.wave.sought.emit(0.25)
        for played in self.shell.played:
            self.assertIsInstance(played["at"], int)

    def test_bypass_plays_the_recording_from_the_same_word(self):
        self.listen()
        self.shell.position = 1800
        self.plugin.bypass.setChecked(True)
        last = self.shell.played[-1]
        self.assertEqual(last["clips"][0][0], self.plugin._rendering.original)
        self.assertEqual(last["at"], 1800)
        self.plugin.bypass.setChecked(False)
        self.assertEqual(self.shell.played[-1]["clips"][0][0],
                         self.plugin._rendering.filtered)

    def test_bypass_set_while_nothing_plays_starts_nothing(self):
        self.plugin.bypass.setChecked(True)
        self.assertEqual(self.shell.played, [])

    def test_and_is_what_the_next_play_then_plays(self):
        self.plugin.bypass.setChecked(True)
        self.listen()
        self.assertEqual(self.shell.played[0]["clips"][0][0],
                         self.plugin._rendering.original)

    def test_a_click_on_the_wave_plays_from_there(self):
        self.listen()
        self.plugin.wave.sought.emit(0.5)
        self.assertEqual(self.shell.played[-1]["at"], 2500)

    def test_an_episode_with_no_audio_says_so(self):
        empty = self.show.add_episode("Nothing yet")
        self.plugin.episode_id = empty.id
        self.plugin.episode_opened(empty.id, {})
        self.assertFalse(self.plugin.play_button.isEnabled())
        self.plugin.toggle_preview()
        self.assertEqual(self.shell.said[-1],
                         "This episode has no audio yet.")
        self.assertEqual(self.shell.played, [])

    def test_a_recording_that_has_gone_is_said_and_the_button_comes_back(self):
        os.remove(self.absolute)
        self.addCleanup(self.plugin._forget_the_passage)
        self.plugin.toggle_preview()
        self.wait_for_the_passage()
        self.assertFalse(self.plugin._busy)
        self.assertFalse(self.plugin._listening)
        self.assertTrue(self.shell.said)
        self.assertEqual(self.shell.played, [])


class TestWhatIsHeardIsWhatIsWritten(AudioPluginTestCase):
    """The passage that is played and the file Apply writes come out of the
    same chain with the same settings. The recording here is shorter than a
    passage, so the two are the whole of it and can be laid side by side."""

    def switch(self, *on) -> None:
        from audio_filters.audio_filters_plugin import FILTERS

        self.show.set_plugin_settings("audio_filters", {
            one.id: {"on": one.id in on,
                     **{knob.key: knob.default for knob in one.knobs}}
            for one in FILTERS})
        self.plugin.show_changed()

    def heard_and_written(self):
        from audio_filters import filters

        self.listen()
        heard, _rate = filters.read(self.plugin._rendering.filtered)
        self.run_step()
        clip, = self.show.clips(self.episode.id)
        written, _rate = filters.read(clip.path)
        return np.asarray(heard), np.asarray(written)

    def same(self, *on) -> None:
        self.switch(*on)
        heard, written = self.heard_and_written()
        self.assertEqual(heard.shape, written.shape)
        # Two steps of a 16-bit file: each was rounded on its way to disk.
        self.assertLess(float(np.max(np.abs(heard - written))), 2 / 32768)

    def differs(self, *on) -> None:
        """A filter that is on is in what is heard."""
        from audio_filters import filters

        self.switch(*on)
        self.listen()
        recorded, _rate = filters.read(self.absolute)
        heard, _rate = filters.read(self.plugin._rendering.filtered)
        self.assertGreater(float(np.max(np.abs(
            np.asarray(heard) - np.asarray(recorded)))), 0.001)

    def test_noise_reduction_alone(self):
        self.same("reduce_noise")

    def test_the_compressor_alone(self):
        self.same("compress")

    def test_peak_normalisation_alone(self):
        self.same("normalise_peak")

    def test_loudness_normalisation_alone(self):
        self.same("normalise_loudness")

    def test_all_four_together(self):
        self.same("reduce_noise", "compress", "normalise_peak",
                  "normalise_loudness")

    def test_noise_reduction_is_in_what_is_heard(self):
        self.differs("reduce_noise")

    def test_the_compressor_is_in_what_is_heard(self):
        from audio_filters import filters

        # With its threshold under the recording: at the default one this
        # quiet take never reaches it, and a compressor that has nothing
        # to do rightly does nothing.
        self.only("compress", threshold_db=-50.0)
        self.plugin.show_changed()
        self.listen()
        recorded, _rate = filters.read(self.absolute)
        heard, _rate = filters.read(self.plugin._rendering.filtered)
        self.assertGreater(float(np.max(np.abs(
            np.asarray(heard) - np.asarray(recorded)))), 0.001)

    def test_peak_normalisation_is_in_what_is_heard(self):
        self.differs("normalise_peak")

    def test_loudness_normalisation_is_in_what_is_heard(self):
        self.differs("normalise_loudness")

    def test_with_every_filter_off_what_is_heard_is_the_recording(self):
        from audio_filters import filters

        self.switch()
        self.listen()
        recorded, _rate = filters.read(self.absolute)
        heard, _rate = filters.read(self.plugin._rendering.filtered)
        self.assertLess(float(np.max(np.abs(np.asarray(heard)
                                            - np.asarray(recorded)))),
                        2 / 32768)


class TestOnePartOfThePassage(AudioPluginTestCase):
    """A part dragged out on the wave is all that plays, until it is let go
    of. The recording here is five seconds, so a fifth of it is a second."""

    PART = (0.2, 0.6)               # from 1000 ms to 3000 ms

    def stop(self) -> None:
        self.plugin.toggle_preview()
        self.plugin._tick()

    def test_chosen_while_it_plays_it_is_heard_from_its_start_at_once(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.assertEqual(self.shell.played[-1]["at"], 1000)
        self.assertTrue(self.shell.playing)

    def test_chosen_while_stopped_it_waits_for_play(self):
        self.listen()
        self.stop()
        played = len(self.shell.played)
        self.plugin.wave.select(self.PART)
        self.assertEqual(len(self.shell.played), played)    # not a sound
        self.plugin._tick()
        self.assertAlmostEqual(self.plugin.wave._head, 0.2, delta=0.001)
        self.plugin.toggle_preview()
        self.assertEqual(self.shell.played[-1]["at"], 1000)

    def test_it_plays_up_to_the_end_of_the_part(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.shell.position = 2900
        self.plugin._tick()
        self.assertTrue(self.shell.playing)

    def test_and_at_its_end_goes_round_again(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        played = len(self.shell.played)
        self.shell.position = 3010
        self.plugin._tick()
        self.assertEqual(len(self.shell.played), played + 1)
        self.assertEqual(self.shell.played[-1]["at"], 1000)
        self.assertTrue(self.shell.playing)
        self.assertTrue(self.plugin._listening)
        self.plugin._tick()
        self.assertTrue(self.plugin.play_button.playing)

    def test_and_again_for_as_long_as_nobody_stops_it(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        played = len(self.shell.played)
        for _round in range(3):
            self.shell.position = 3010
            self.plugin._tick()
            self.assertEqual(self.shell.position, 1000)
        self.assertEqual(len(self.shell.played), played + 3)

    def test_a_part_up_to_the_end_goes_round_before_the_player_runs_out(self):
        """At the very end the player has stopped, and starting it again
        is a click where there should be a loop."""
        self.listen()
        self.plugin.wave.select((0.6, 1.0))
        self.shell.position = 4900
        self.plugin._tick()
        self.assertEqual(self.shell.played[-1]["at"], 3000)

    def test_and_if_the_player_ran_out_first_it_goes_round_all_the_same(self):
        self.listen()
        self.plugin.wave.select((0.6, 1.0))
        self.shell.position = 4000
        self.plugin._tick()
        self.shell.position, self.shell.playing = 5000, False
        self.plugin._tick()
        self.assertEqual(self.shell.played[-1]["at"], 3000)
        self.assertTrue(self.shell.playing)

    def test_stopped_inside_it_play_carries_on_from_there(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.shell.position = 2000
        self.plugin._tick()
        self.stop()
        self.assertFalse(self.shell.playing)
        self.plugin.toggle_preview()
        self.assertEqual(self.shell.played[-1]["at"], 2000)

    def test_stopped_it_does_not_start_again_by_itself(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.shell.position = 2990
        self.stop()
        self.shell.position = 3010          # where the player came to rest
        self.plugin._tick()
        self.assertFalse(self.shell.playing)

    def test_the_passage_as_a_whole_plays_once(self):
        self.listen()
        self.plugin._tick()
        played = len(self.shell.played)
        self.shell.position, self.shell.playing = 5000, False
        self.plugin._moved_at -= 5.0        # and it has stayed stopped
        self.plugin._tick()
        self.plugin._tick()
        self.assertEqual(len(self.shell.played), played)
        self.assertFalse(self.plugin._listening)

    def test_a_click_inside_it_is_heard_from_there(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.plugin.wave.sought.emit(0.5)
        self.assertEqual(self.shell.played[-1]["at"], 2500)

    def test_nothing_starts_outside_it(self):
        """Bypass, or a dial turned, hands the player the place it had
        reached; a place outside the part is the part's start."""
        self.listen()
        self.plugin.wave.select(self.PART)
        self.shell.position = 4200
        self.plugin.bypass.setChecked(True)
        self.assertEqual(self.shell.played[-1]["at"], 1000)

    def test_a_dial_turned_while_listening_keeps_the_part(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.shell.position = 1800
        self.turn("compress", "ratio", 6.0)
        self.plugin._render_again()
        self.wait_for_the_passage()
        self.assertEqual(self.plugin.wave.selection, self.PART)
        self.assertEqual(self.shell.played[-1]["at"], 1800)

    def test_another_half_minute_lets_go_of_it(self):
        """A part of the last passage is a part of nothing in the next."""
        import dataclasses

        self.listen()
        self.plugin.wave.select(self.PART)
        self.stop()
        # As if the passage on the page had been another half minute.
        self.plugin._rendering = dataclasses.replace(
            self.plugin._rendering, start_ms=30_000)
        self.plugin.toggle_preview()
        self.wait_for_the_passage()
        self.assertIsNone(self.plugin.wave.selection)
        self.assertEqual(self.shell.played[-1]["at"], 0)

    def test_another_episode_lets_go_of_it(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.plugin._new_episode()
        self.assertIsNone(self.plugin.wave.selection)
        self.assertIsNone(self.plugin._part())

    def test_let_go_of_the_whole_passage_plays_again(self):
        self.listen()
        self.plugin.wave.select(self.PART)
        self.plugin.wave.select(None)
        self.assertIsNone(self.plugin._part())
        self.shell.position = 3500
        self.plugin._tick()
        self.assertTrue(self.shell.playing)         # past where it ended

    def test_escape_lets_go_of_it_from_anywhere_on_the_page(self):
        self.listen()
        self.assertFalse(self.plugin._escape.isEnabled())
        self.plugin.wave.select(self.PART)
        self.assertTrue(self.plugin._escape.isEnabled())
        self.plugin._escape.activated.emit()
        self.assertIsNone(self.plugin.wave.selection)
        # And gives the key back: Escape closes other things too.
        self.assertFalse(self.plugin._escape.isEnabled())

    def test_the_page_says_which_part_in_the_episodes_own_time(self):
        self.listen()
        whole = self.plugin.passage_span.text()
        self.plugin.wave.select(self.PART)
        self.assertIn("part 0:01 – 0:03", self.plugin.passage_span.text())
        self.plugin.wave.select(None)
        self.assertEqual(self.plugin.passage_span.text(), whole)


class TestTheSpaceBar(AudioPluginTestCase):
    """Space is Play and Stop wherever the keyboard happens to be, and a
    press is never lost or taken for its opposite."""

    def space(self) -> None:
        self.plugin._space.activated.emit()

    def test_it_is_the_windows_and_not_one_buttons(self):
        """A button takes Space only while it was the last thing clicked:
        after Bypass, Space was Bypass again."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence

        space = self.plugin._space
        self.assertEqual(space.key(), QKeySequence(Qt.Key.Key_Space))
        self.assertEqual(space.context(), Qt.ShortcutContext.WindowShortcut)
        # On the page, so Qt keeps it quiet while another page is showing.
        self.assertIs(space.parent(), self.plugin.page)

    def test_held_down_it_is_pressed_once(self):
        self.assertFalse(self.plugin._space.autoRepeat())

    def test_it_plays_and_it_stops_and_it_carries_on(self):
        self.addCleanup(self.plugin._forget_the_passage)
        self.space()
        self.wait_for_the_passage()
        self.assertTrue(self.shell.playing)
        self.shell.position = 1800
        self.space()
        self.assertFalse(self.shell.playing)
        self.space()
        self.assertTrue(self.shell.playing)
        self.assertEqual(self.shell.played[-1]["at"], 1800)

    def test_pressed_again_while_it_renders_it_is_a_stop(self):
        """Nothing is moving yet, and a second press still means Stop:
        taken for Play, it started the render over and played anyway."""
        self.addCleanup(self.plugin._forget_the_passage)
        asked = self.plugin._asked
        self.space()
        self.assertTrue(self.plugin._busy)
        self.space()
        self.assertFalse(self.plugin._listening)
        self.wait_for_the_passage()
        self.assertEqual(self.shell.played, [])
        self.assertEqual(self.plugin._asked, asked + 1)

    def test_and_a_third_time_it_plays_what_was_already_being_rendered(self):
        self.addCleanup(self.plugin._forget_the_passage)
        asked = self.plugin._asked
        self.space()
        self.space()
        self.space()
        self.wait_for_the_passage()
        self.assertEqual(len(self.shell.played), 1)
        self.assertEqual(self.plugin._asked, asked + 1)  # not rendered twice

    def test_unless_a_dial_was_turned_in_between(self):
        self.addCleanup(self.plugin._forget_the_passage)
        asked = self.plugin._asked
        self.space()
        self.space()
        self.turn("compress", "ratio", 6.0)
        self.space()
        self.assertEqual(self.plugin._asked, asked + 2)
        self.wait_for_the_passage()
        self.assertTrue(self.shell.playing)
        self.assertFalse(self.plugin._stale())

    def test_while_it_renders_for_somebody_the_button_is_a_stop(self):
        self.addCleanup(self.plugin._forget_the_passage)
        self.space()
        self.plugin._tick()
        self.assertTrue(self.plugin.play_button.playing)
        self.assertTrue(self.plugin.play_button.busy)
        self.space()
        self.plugin._tick()
        self.assertFalse(self.plugin.play_button.playing)
        self.wait_for_the_passage()

    def test_pressed_while_the_player_opens_a_file_it_is_a_stop(self):
        """Said to be stopped, and about to go on: a press taken for Play
        there started the passage again instead of stopping it."""
        self.listen()
        played = len(self.shell.played)
        self.shell.playing = False               # the file is being opened
        self.space()
        self.assertEqual(len(self.shell.played), played)
        self.assertFalse(self.plugin._listening)

    def test_but_a_player_that_never_started_does_not_swallow_a_press(self):
        import time

        self.listen()
        played = len(self.shell.played)
        self.shell.playing = False
        self.plugin._moved_at = time.monotonic() - 5.0
        self.space()
        self.assertEqual(len(self.shell.played), played + 1)
        self.assertTrue(self.shell.playing)

    def test_the_button_and_the_key_never_disagree(self):
        """What the button shows is what a press does."""
        self.listen()
        for playing in (True, False, True):
            self.shell.playing = playing
            self.plugin._moved_at = 0.0
            self.plugin._listening = playing
            self.plugin._tick()
            shown = self.plugin.play_button.playing
            self.space()
            self.assertEqual(self.shell.playing, not shown)

    def test_a_number_being_typed_does_not_keep_the_space_bar(self):
        """A box that takes typing takes Space as typing."""
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        box = self.plugin.controls[("compress", "ratio")].box
        space = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Space,
                          Qt.KeyboardModifier.NoModifier, " ")
        space.ignore()
        box.event(space)
        self.assertFalse(space.isAccepted())
        digit = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_5,
                          Qt.KeyboardModifier.NoModifier, "5")
        digit.ignore()
        box.event(digit)
        self.assertTrue(digit.isAccepted())             # still typed

    def test_every_button_on_the_page_is_pressed_by_return_instead(self):
        """Space was how the keyboard pressed them."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence, QShortcut

        buttons = [self.plugin.rewind, self.plugin.play_button,
                   self.plugin.bypass, self.plugin.save_default,
                   self.plugin.run_button, *self.plugin.boxes.values()]
        for button in buttons:
            keys = {shortcut.key() for shortcut in button.findChildren(
                        QShortcut)
                    if shortcut.context()
                    == Qt.ShortcutContext.WidgetShortcut}
            self.assertEqual(keys, {QKeySequence(Qt.Key.Key_Return),
                                    QKeySequence(Qt.Key.Key_Enter)})

    def test_return_on_a_filters_switch_switches_it(self):
        from PySide6.QtGui import QShortcut

        switch = self.plugin.boxes["compress"]
        was = switch.isChecked()
        for pressed in switch.findChildren(QShortcut):      # Return, Enter
            pressed.activated.emit()
            self.assertNotEqual(switch.isChecked(), was)
            was = switch.isChecked()

    def test_with_no_audio_there_is_no_start_to_go_back_to(self):
        self.plugin._measure_the_slider()
        self.assertTrue(self.plugin.rewind.isEnabled())
        for clip in self.show.clips(self.episode.id):
            self.show.remove_clip(clip.id)
        self.plugin._measure_the_slider()
        self.assertFalse(self.plugin.rewind.isEnabled())
        self.assertFalse(self.plugin.play_button.isEnabled())


class TestGoingBackToTheStart(AudioPluginTestCase):
    def setUp(self):
        super().setUp()
        # The page was built before it was given the episode, and a button
        # that is greyed out is not pressed by a click.
        self.plugin._measure_the_slider()

    def test_while_it_plays_it_plays_from_the_start(self):
        self.listen()
        self.shell.position = 3000
        self.plugin.rewind.click()
        self.assertEqual(self.shell.played[-1]["at"], 0)
        self.assertTrue(self.shell.playing)

    def test_of_the_part_when_there_is_one(self):
        self.listen()
        self.plugin.wave.select((0.2, 0.6))
        self.shell.position = 2400
        self.plugin.rewind.click()
        self.assertEqual(self.shell.played[-1]["at"], 1000)

    def test_while_stopped_it_goes_there_and_makes_no_sound(self):
        self.listen()
        self.shell.position = 3000
        self.plugin.toggle_preview()
        self.plugin._tick()
        played = len(self.shell.played)
        self.plugin.rewind.click()
        self.assertEqual(len(self.shell.played), played)
        self.assertFalse(self.shell.playing)
        self.plugin._tick()
        self.assertEqual(self.plugin.wave._head, 0.0)

    def test_and_play_then_starts_from_there(self):
        self.listen()
        self.shell.position = 3000
        self.plugin.toggle_preview()
        self.plugin.rewind.click()
        self.plugin.toggle_preview()
        self.assertEqual(self.shell.played[-1]["at"], 0)

    def test_with_nothing_rendered_there_is_no_start_to_go_to(self):
        self.plugin.rewind.click()
        self.assertEqual(self.shell.played, [])

    def test_it_says_what_it_is_to_whoever_cannot_see_it(self):
        self.assertEqual(self.plugin.rewind.accessibleName(),
                         "Back to the start")
        self.assertTrue(self.plugin.rewind.toolTip())
        self.assertTrue(self.plugin.wave.toolTip())


class TestChangingASettingWhileListening(AudioPluginTestCase):
    def test_with_nobody_listening_nothing_is_rendered(self):
        """A render is a task. One per turn of a dial with nobody
        listening would push the tasks that matter off the list."""
        self.listen()
        self.plugin.toggle_preview()                         # stop
        asked = self.plugin._asked
        self.turn("compress", "ratio", 6.0)
        self.assertFalse(self.plugin._patience.isActive())
        self.assertEqual(self.plugin._asked, asked)

    def test_the_page_says_the_passage_is_out_of_date(self):
        self.listen()
        self.plugin.toggle_preview()
        self.assertEqual(self.plugin.status.text(), "")
        self.turn("compress", "ratio", 6.0)
        self.assertIn("changed", self.plugin.status.text())

    def test_and_play_brings_it_up_to_date(self):
        self.listen()
        self.plugin.toggle_preview()
        self.turn("normalise_loudness", "target_lufs", -23.0)
        self.plugin.toggle_preview()
        self.wait_for_the_passage()
        self.assertAlmostEqual(self.plugin._rendering.analysis.after.lufs,
                               -23.0, delta=0.6)
        self.assertEqual(self.plugin.status.text(), "")

    def test_while_listening_it_is_rendered_again_once_the_hand_is_still(self):
        self.listen()
        self.turn("compress", "ratio", 6.0)
        self.turn("compress", "ratio", 7.0)
        self.assertTrue(self.plugin._patience.isActive())
        asked = self.plugin._asked
        self.plugin._patience.stop()
        self.plugin._render_again()                          # the timer
        self.assertEqual(self.plugin._asked, asked + 1)
        self.wait_for_the_passage()
        self.assertEqual(self.plugin._rendering.values["compress"]["ratio"],
                         7.0)

    def test_and_the_new_one_carries_on_from_the_same_word(self):
        self.listen()
        self.shell.position = 2200
        self.turn("compress", "ratio", 6.0)
        self.plugin._patience.stop()
        self.plugin._render_again()
        self.wait_for_the_passage()
        self.assertEqual(self.shell.played[-1]["at"], 2200)

    def test_the_one_it_replaces_is_deleted(self):
        self.listen()
        first = self.plugin._rendering
        self.turn("compress", "ratio", 6.0)
        self.plugin._patience.stop()
        self.plugin._render_again()
        self.wait_for_the_passage()
        self.assertFalse(os.path.exists(first.filtered))
        self.assertTrue(os.path.exists(self.plugin._rendering.filtered))

    def test_a_rendering_that_arrives_late_is_thrown_away(self):
        """The dial moved again while it was being made."""
        from audio_filters import preview

        self.listen()
        current = self.plugin._rendering
        late = preview.render(self.absolute, 0, self.plugin.stored())
        self.plugin._rendered(self.plugin._asked - 1, late, None)
        self.assertIs(self.plugin._rendering, current)
        self.assertFalse(os.path.exists(late.filtered))

    def test_choosing_a_preset_counts_as_changing_the_settings(self):
        self.listen()
        self.plugin._preset_chosen(
            self.plugin.preset_list.findData("broadcast"))
        self.assertTrue(self.plugin._patience.isActive())

    def test_moving_the_passage_does_too(self):
        self.listen()
        self.plugin.toggle_preview()
        self.plugin.passage.setRange(0, 4000)
        self.plugin.passage.setValue(2000)
        self.assertTrue(self.plugin._stale())


class TestThePassageAndTheEpisode(AudioPluginTestCase):
    def test_leaving_the_episode_deletes_the_passage(self):
        self.listen()
        made = self.plugin._rendering
        self.plugin.episode_closed()
        self.assertIsNone(self.plugin._rendering)
        self.assertFalse(os.path.exists(made.filtered))
        self.assertFalse(os.path.exists(made.original))

    def test_and_stops_it_if_it_was_playing(self):
        self.listen()
        self.plugin.episode_closed()
        self.assertFalse(self.shell.playing)

    def test_but_does_not_stop_something_else_the_player_has(self):
        """The episode itself, started from the drawer since."""
        self.listen()
        self.shell.loaded, self.shell.playing = (self.absolute,), True
        self.plugin.episode_closed()
        self.assertTrue(self.shell.playing)

    def test_the_player_on_something_else_is_not_this_pages_passage(self):
        self.listen()
        self.shell.loaded = (self.absolute,)
        self.assertIsNone(self.plugin._where())
        self.plugin._tick()
        self.assertFalse(self.plugin.play_button.playing)

    def test_a_long_episode_is_listened_to_a_fifth_of_the_way_in(self):
        """The first half minute of an episode is its jingle."""
        with self.show._write() as db:
            db.execute("UPDATE clip SET duration_ms = 600000")
        self.plugin.episode_opened(self.episode.id, {})
        self.assertEqual(self.plugin.passage.maximum(), 570_000)
        self.assertEqual(self.plugin.passage.value(), 120_000)
        self.assertEqual(self.plugin.passage_span.text(), "2:00 – 2:30")

    def test_an_episode_shorter_than_a_passage_is_heard_whole(self):
        self.plugin.episode_opened(self.episode.id, {})
        self.assertEqual(self.plugin.passage.maximum(), 0)
        self.assertEqual(self.plugin.passage_span.text(), "0:00 – 0:05")


class TestTheInstrumentsWhilePlaying(AudioPluginTestCase):
    def test_the_clock_runs_only_while_the_page_is_on_screen(self):
        """Thirty wake-ups a second under a page nobody is looking at."""
        self.assertFalse(self.plugin._clock.isActive())
        self.plugin.page.show()
        self.assertTrue(self.plugin._clock.isActive())
        self.plugin.page.hide()
        self.assertFalse(self.plugin._clock.isActive())

    def test_each_tick_draws_the_moment_the_player_has_reached(self):
        self.listen()
        self.shell.position = 2000
        self.plugin._tick()
        self.assertTrue(self.plugin.play_button.playing)
        self.assertAlmostEqual(self.plugin.wave._head, 0.4, delta=0.06)
        self.assertGreater(self.plugin.bridge._out[0].level, -40.0)

    def test_a_position_past_the_end_does_not_raise(self):
        """The player overshoots by a few milliseconds at the end."""
        self.listen()
        self.shell.position = 99_000
        self.plugin._tick()
        self.assertEqual(self.plugin.wave._head, 1.0)

    def test_when_it_stops_the_button_and_the_spectrum_go_back_to_rest(self):
        self.listen()
        self.shell.position = 2000
        self.plugin._tick()
        self.shell.playing = False
        self.plugin._moved_at -= 10             # and has been for a while
        self.plugin._tick()
        self.assertFalse(self.plugin.play_button.playing)
        self.assertFalse(self.plugin._listening)
        self.assertEqual(
            list(self.plugin.spectrum._after),
            list(self.plugin._rendering.analysis.after.mean_spectrum))

    def test_a_player_opening_another_file_has_not_stopped(self):
        """Handed the other rendering of the passage, a player says it is
        not playing for the moment it takes to open it. A page that took
        that for Stop stopped listening every time a dial was turned."""
        self.listen()
        self.shell.position = 2000
        self.plugin._tick()
        held = self.plugin.wave._head
        self.shell.playing = False               # for a moment
        self.plugin._tick()
        self.assertTrue(self.plugin._listening)
        self.assertTrue(self.plugin.play_button.playing)
        self.assertEqual(self.plugin.wave._head, held)   # the frame is held
        self.shell.playing = True
        self.plugin._tick()
        self.assertTrue(self.plugin._listening)

    def test_so_a_dial_turned_just_after_bypass_still_renders_again(self):
        self.listen()
        self.plugin.bypass.setChecked(True)
        self.shell.playing = False               # the file is being opened
        self.plugin._tick()
        self.turn("compress", "ratio", 6.0)
        self.assertTrue(self.plugin._patience.isActive())

    def test_but_pressing_stop_is_believed_at_once(self):
        self.listen()
        self.plugin._tick()
        self.plugin.toggle_preview()
        self.plugin._tick()
        self.assertFalse(self.plugin.play_button.playing)
        self.assertFalse(self.plugin._listening)

    def test_while_rendering_the_button_shows_it_is_busy(self):
        self.addCleanup(self.plugin._forget_the_passage)
        self.plugin.toggle_preview()
        self.plugin._tick()
        self.assertTrue(self.plugin.play_button.busy)
        self.assertEqual(self.plugin.status.text(), "Rendering…")
        self.wait_for_the_passage()
        self.plugin._tick()
        self.assertFalse(self.plugin.play_button.busy)

    def test_between_two_reports_from_the_player_the_needle_keeps_moving(self):
        """A player says where it is a few times a second. Drawn from
        those alone, the instruments move in steps."""
        with mock.patch("audio_filters.audio_filters_plugin.time.monotonic",
                        side_effect=[10.0, 10.1, 10.2]):
            first = self.plugin._smoothly(1000)
            second = self.plugin._smoothly(1000)
            third = self.plugin._smoothly(1000)
        self.assertEqual(first, 1000.0)
        self.assertAlmostEqual(second, 1100.0, delta=1.0)
        self.assertAlmostEqual(third, 1200.0, delta=1.0)

    def test_but_not_for_ever_if_the_player_has_gone_quiet(self):
        with mock.patch("audio_filters.audio_filters_plugin.time.monotonic",
                        side_effect=[10.0, 99.0]):
            self.plugin._smoothly(1000)
            self.assertEqual(self.plugin._smoothly(1000), 1250.0)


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
