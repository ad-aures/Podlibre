"""Importing a recording, the way Podlibre does it.

The payoff is the last test here: four audio steps that say "waiting for
audio_file" for ever until something imports audio. That was the state of the
tree before this plugin -- the filters were finished and unreachable.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import time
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
    from podlibre import workflow as W
    from podlibre.show import Show
    from podlibre.tasks import TaskRegistry

PLUGINS = os.path.join(ROOT, "plugins")
RATE = 44100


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
class ImportTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language(os.path.join(ROOT, "locales"), "en")
        self.tmp = tempfile.mkdtemp(prefix="podlibre-import-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")

        self.shell = Shell(self.show, TaskRegistry())
        self.manager = loader.manager()
        failures = []
        loaded = loader.load_all(self.manager, [PLUGINS], context=self.shell,
                                 report=failures.append)
        self.assertEqual(failures, [])
        self.plugin, = loaded["local_audio"]
        for declared in self.manager.hook.podlibre_fields():
            self.show.register_fields(
                [d for d in declared
                 if self.show.catalogue.get(d.target, d.key) is None])
        self.plugin.episode_id = self.episode.id

    def a_recording(self, name="interview.wav", seconds=3) -> str:
        """A real audio file, outside the show, like one a user would have."""
        from pedalboard.io import AudioFile

        path = os.path.join(self.tmp, name)
        t = np.arange(int(seconds * RATE)) / RATE
        samples = (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        with AudioFile(path, "w", samplerate=RATE, num_channels=1) as handle:
            handle.write(samples.reshape(1, -1))
        return path

    def import_it(self, path):
        """Run the step the way Podlibre runs it: on its own thread."""
        self.plugin._chosen = path
        self.plugin.start("import_audio")
        deadline = time.time() + 60
        while time.time() < deadline:
            if not any(t.name.startswith("local_audio:")
                       for t in threading.enumerate()):
                break
            time.sleep(0.01)
        else:
            self.fail("the worker thread did not finish")
        self.app.processEvents()

    def inside(self) -> list:
        folder = os.path.join(self.show.directory, self.episode.directory)
        return sorted(os.listdir(folder))


class TestWhatItAddsToTheWorkflow(ImportTestCase):
    def test_it_serves_the_shipped_step(self):
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result]
        mine, = [a for a in declared if a.provides == ("local_audio",)]
        self.assertEqual(mine.id, "import_audio")
        self.assertEqual(mine.scope, W.SCOPE_EPISODE)

    def test_it_keeps_the_completion_test_the_shipped_step_had(self):
        """Declaring a shipped id replaces the activity, so a step that did
        not bring its own test would quietly lose the one it had."""
        known = W.registry([a for result in
                            self.manager.hook.podlibre_activities()
                            for a in result])
        context = W.Context(self.show, self.episode.id)
        self.assertFalse(known["import_audio"].is_complete(context))
        self.import_it(self.a_recording())
        context.invalidate()
        self.assertTrue(known["import_audio"].is_complete(context))

    def test_it_defines_the_field_the_filters_wait_for(self):
        self.assertIsNotNone(self.show.catalogue.get(F.EPISODE, "audio_file"))


class TestImportingOne(ImportTestCase):
    def test_the_file_is_copied_into_the_episodes_folder(self):
        source = self.a_recording()
        self.import_it(source)
        self.assertIn("interview.wav", self.inside())
        self.assertTrue(os.path.isfile(source), "the original was moved")

    def test_the_episode_has_a_clip_of_the_right_length(self):
        self.import_it(self.a_recording(seconds=3))
        clip, = self.show.clips(self.episode.id)
        self.assertAlmostEqual(clip.duration_ms, 3000, delta=60)
        self.assertEqual(clip.source,
                         os.path.join(self.episode.directory, "interview.wav"))

    def test_the_path_it_records_is_relative_so_the_show_can_move(self):
        self.import_it(self.a_recording())
        where = self.show.field(F.EPISODE, self.episode.id, "audio_file")
        self.assertFalse(os.path.isabs(where))
        self.assertTrue(os.path.isfile(os.path.join(self.show.directory, where)))

    def test_it_fills_in_how_long_the_episode_is(self):
        self.import_it(self.a_recording(seconds=3))
        self.assertEqual(self.show.field(F.EPISODE, self.episode.id,
                                         "duration"), 3)

    def test_it_says_so_afterwards(self):
        self.import_it(self.a_recording())
        self.assertTrue(any("interview.wav" in said
                            for said in self.shell.said), self.shell.said)

    def test_the_other_plugins_are_told_something_changed(self):
        """Otherwise the workflow goes on saying the step is not done."""
        self.import_it(self.a_recording())
        self.assertIn("show_changed", [name for name, _data in self.shell.events])

    def test_a_second_recording_follows_the_first(self):
        self.import_it(self.a_recording("one.wav", seconds=2))
        self.import_it(self.a_recording("two.wav", seconds=2))
        first, second = self.show.clips(self.episode.id)
        self.assertEqual(first.start_ms, 0)
        self.assertGreaterEqual(second.start_ms, first.duration_ms)

    def test_two_recordings_of_the_same_name_do_not_overwrite_each_other(self):
        self.import_it(self.a_recording("take.wav"))
        other = os.path.join(self.tmp, "second", "take.wav")
        os.makedirs(os.path.dirname(other), exist_ok=True)
        shutil.copy(self.a_recording("take.wav"), other)
        self.import_it(other)
        self.assertEqual(self.inside(), ["take-2.wav", "take.wav"])


class TestTakingTheAudioBackOff(ImportTestCase):
    """Importing was a one-way door.

    A second recording joins the first rather than replacing it, so the wrong
    file could be added to and never taken away -- and every audio step after
    this one works on whatever is there.
    """

    def forget(self, answer=None):
        from PySide6.QtWidgets import QMessageBox

        said = (QMessageBox.StandardButton.Yes if answer is None else answer)
        with mock.patch("local_audio.local_audio_plugin.QMessageBox.question",
                        return_value=said):
            self.plugin.forget_the_audio()
        self.app.processEvents()

    def test_the_clip_goes(self):
        self.import_it(self.a_recording())
        self.forget()
        self.assertEqual(self.show.clips(self.episode.id), [])

    def test_and_the_copy_it_made_is_deleted(self):
        self.import_it(self.a_recording())
        self.forget()
        self.assertEqual(self.inside(), [])

    def test_but_the_recording_it_came_from_is_left_alone(self):
        source = self.a_recording()
        self.import_it(source)
        self.forget()
        self.assertTrue(os.path.isfile(source))

    def test_the_fields_it_filled_in_are_emptied(self):
        self.import_it(self.a_recording(seconds=3))
        self.forget()
        self.assertEqual(self.show.field(F.EPISODE, self.episode.id,
                                         "audio_file"), "")
        self.assertIsNone(self.show.field(F.EPISODE, self.episode.id,
                                          "duration"))

    def test_the_step_is_waiting_to_be_done_again(self):
        self.import_it(self.a_recording())
        self.forget()
        context = W.Context(self.show, self.episode.id)
        self.assertFalse(
            W.builtin_registry()["import_audio"].is_complete(context))

    def test_the_other_plugins_are_told(self):
        """The filters wait on `audio_file`; the workflow reads the clips."""
        self.import_it(self.a_recording())
        self.shell.events.clear()
        self.forget()
        self.assertIn("show_changed",
                      [name for name, _data in self.shell.events])

    def test_saying_no_changes_nothing(self):
        from PySide6.QtWidgets import QMessageBox

        self.import_it(self.a_recording())
        self.forget(answer=QMessageBox.StandardButton.No)
        self.assertEqual(len(self.show.clips(self.episode.id)), 1)
        self.assertEqual(self.inside(), ["interview.wav"])

    def test_it_is_off_until_there_is_something_to_remove(self):
        self.plugin.show_changed()
        self.assertFalse(self.plugin.forget.isEnabled())
        self.import_it(self.a_recording())
        self.assertTrue(self.plugin.forget.isEnabled())

    def test_a_file_that_cannot_be_deleted_is_said_rather_than_hidden(self):
        self.import_it(self.a_recording())
        with mock.patch("os.remove", side_effect=OSError(13, "Permission denied")):
            self.forget()
        self.assertTrue(any("interview.wav" in said for said in self.shell.said),
                        self.shell.said)
        # The episode still stops claiming audio it no longer plays.
        self.assertEqual(self.show.clips(self.episode.id), [])


class TestWhenItCannot(ImportTestCase):
    def test_a_file_that_is_not_audio_leaves_nothing_behind(self):
        path = os.path.join(self.tmp, "notes.wav")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("this is not audio")
        self.import_it(path)
        self.assertEqual(self.inside(), [])
        self.assertEqual(self.show.clips(self.episode.id), [])

    def test_and_says_what_happened(self):
        path = os.path.join(self.tmp, "notes.wav")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("this is not audio")
        self.import_it(path)
        self.assertTrue(self.shell.said, "it failed silently")

    def test_with_no_episode_open_it_asks_for_one(self):
        self.plugin.episode_id = None
        self.plugin.ask_for_a_file()
        self.assertTrue(self.shell.said)

    def test_choosing_nothing_imports_nothing(self):
        with mock.patch("local_audio.local_audio_plugin.QFileDialog"
                        ".getOpenFileName", return_value=("", "")):
            self.plugin.ask_for_a_file()
        self.assertEqual(self.show.clips(self.episode.id), [])


class TestItUnblocksTheFilters(ImportTestCase):
    """The point of the whole thing.

    The four filters require `audio_file`, nothing wrote it, and nothing
    defined it either -- so they read as waiting, for ever, in a tree where
    the filters themselves were finished and tested.
    """

    def states(self) -> dict:
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result]
        installed = {"local_audio", "audio_filters"}
        rows = W.progress(W.FULL_EPISODE, W.registry(declared),
                          W.Context(self.show, self.episode.id), installed)
        return {activity.id: state for activity, state in rows}

    def test_before_the_import_they_are_waiting(self):
        states = self.states()
        self.assertEqual(states["import_audio"], W.STATE_READY)
        for step in ("reduce_noise", "compress_audio", "normalise_audio"):
            self.assertEqual(states[step], W.STATE_NOT_READY, step)

    def test_after_it_they_can_be_started(self):
        self.import_it(self.a_recording())
        states = self.states()
        self.assertEqual(states["import_audio"], W.STATE_DONE)
        for step in ("reduce_noise", "compress_audio", "normalise_audio"):
            self.assertEqual(states[step], W.STATE_READY, step)


class FakeStream:
    """What `sounddevice.OutputStream` gives back, less the sound card."""

    def __init__(self, device, **settings):
        self.device = device
        self.settings = settings

    def __enter__(self):
        return self

    def __exit__(self, *_exception):
        return False

    def write(self, block):
        self.device.written.append(block.shape)
        if self.device.stop_after_a_block is not None:
            self.device.stop_after_a_block()


class FakeDevice:
    """Stands in for `sounddevice`: a test must not make a noise.

    Only the sound card is pretended. The file is real audio, read by
    pedalboard, and the loop under test is the real one.
    """

    def __init__(self):
        self.written = []
        self.streams = []
        self.stop_after_a_block = None

    def OutputStream(self, **settings):                     # noqa: N802
        self.streams.append(settings)
        return FakeStream(self, **settings)

    def frames(self) -> int:
        return sum(shape[0] for shape in self.written)


class TestPlayingItBack(ImportTestCase):
    """A page that lists a recording and will not let you hear it asks the
    user to open a file manager to find out whether the right file arrived."""

    def setUp(self):
        super().setUp()
        self.device = FakeDevice()
        self.plugin.page.show()
        self.app.processEvents()

    def press_play(self):
        """The button, with a real click on it."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        with mock.patch.dict(sys.modules, {"sounddevice": self.device}):
            QTest.mouseClick(self.plugin.play, Qt.MouseButton.LeftButton)
            deadline = time.time() + 60
            while time.time() < deadline:
                if not any(t.name.startswith("local_audio:")
                           for t in threading.enumerate()):
                    break
                time.sleep(0.01)
            else:
                self.fail("the worker thread did not finish")
        self.app.processEvents()

    def test_with_nothing_imported_there_is_nothing_to_play(self):
        self.assertFalse(self.plugin.play.isEnabled())

    def test_once_there_is_audio_the_button_is_live(self):
        self.import_it(self.a_recording())
        self.assertTrue(self.plugin.play.isEnabled())

    def test_pressing_it_plays_the_whole_recording(self):
        self.import_it(self.a_recording(seconds=3))
        self.press_play()
        self.assertEqual(self.device.frames(), 3 * RATE)

    def test_through_a_stream_the_file_itself_describes(self):
        """Not a rate assumed here: a 48 kHz recording played at 44.1 is a
        recording played slowly."""
        self.import_it(self.a_recording())
        self.press_play()
        self.assertEqual(self.device.streams,
                         [{"samplerate": RATE, "channels": 1,
                           "dtype": "float32"}])

    def test_the_blocks_are_frames_first_as_the_stream_wants(self):
        """pedalboard reads channels first. Handing that over unturned plays
        one channel of noise."""
        self.import_it(self.a_recording())
        self.press_play()
        self.assertTrue(all(shape[1] == 1 for shape in self.device.written),
                        self.device.written[:3])

    def test_two_clips_are_both_played(self):
        self.import_it(self.a_recording("one.wav", seconds=1))
        self.import_it(self.a_recording("two.wav", seconds=2))
        self.press_play()
        self.assertEqual(self.device.frames(), 3 * RATE)
        self.assertEqual(len(self.device.streams), 2)

    def test_stop_stops_inside_the_recording(self):
        """Cancelled between two blocks, which is what makes Stop immediate
        on a two-hour interview rather than at the end of it."""
        self.import_it(self.a_recording(seconds=3))
        self.device.stop_after_a_block = lambda: self.shell.tasks.cancel(
            self.shell.tasks.running()[0].id)
        self.press_play()
        self.assertEqual(len(self.device.written), 1)

    def test_it_says_so_when_this_machine_has_no_sound(self):
        """PortAudio is a system library, and everything else here works
        without it."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        self.import_it(self.a_recording())
        self.shell.said.clear()
        # `None` in `sys.modules` is what the import machinery raises on.
        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            QTest.mouseClick(self.plugin.play, Qt.MouseButton.LeftButton)
            deadline = time.time() + 60
            while any(t.name.startswith("local_audio:")
                      for t in threading.enumerate()):
                if time.time() > deadline:
                    self.fail("the worker thread did not finish")
                time.sleep(0.01)
        self.assertTrue(any("PortAudio" in said for said in self.shell.said),
                        self.shell.said)

    def test_the_button_says_stop_while_it_plays_and_play_after(self):
        self.import_it(self.a_recording())
        self.device.stop_after_a_block = lambda: self.assertEqual(
            self.plugin.play.text(), "Stop")
        self.press_play()
        self.assertEqual(self.plugin.play.text(), "Play")

    def test_and_is_marked_with_whichever_it_says(self):
        """One button saying two things. The mark went on saying Play while
        the word said Stop."""
        self.import_it(self.a_recording())
        self.device.stop_after_a_block = lambda: self.assertEqual(
            self.plugin.play.property("icon_name"), "stop")
        self.press_play()
        self.assertEqual(self.plugin.play.property("icon_name"), "play")


class TestItStaysCheapToDescribe(ImportTestCase):
    def test_reading_the_plugin_does_not_import_pedalboard(self):
        """The Plugins screen describes a plugin by importing its module, and
        a plugin switched off should not cost a user anything at launch."""
        source = os.path.join(PLUGINS, "local_audio", "local_audio_plugin.py")
        with open(source, encoding="utf-8") as handle:
            head = handle.read().split("class LocalAudioPlugin")[0]
        self.assertNotIn("\nfrom pedalboard", head)
        self.assertNotIn("\nimport pedalboard", head)
