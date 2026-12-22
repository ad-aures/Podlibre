"""Rendering a passage to listen to, before anything is applied.

A preview has one promise to keep: nothing about the podcast changes. So
what is tested here is where the scratch files go and that they go away
again, that the passage is the one asked for and no longer than it has to
be, that it is rendered from the recording through the same chain the step
uses, and that a rendering nobody is waiting for any more leaves nothing
behind.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))

HAVE_AUDIO = all(importlib.util.find_spec(name) is not None
                 for name in ("numpy", "pedalboard"))
if HAVE_AUDIO:
    import numpy as np
    from audio_filters import chain, filters, loudness, preview

RATE = 48000


class Clip:
    """What `locate` reads of one of the show's clips."""

    def __init__(self, name: str, duration_ms: int):
        self.name, self.duration_ms = name, duration_ms


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestFindingAPointInTheEpisode(unittest.TestCase):
    def setUp(self):
        self.clips = [Clip("a", 10_000), Clip("b", 5_000), Clip("c", 20_000)]

    def where(self, at_ms):
        clip, into = preview.locate(self.clips, at_ms)
        return clip.name, into

    def test_the_start_is_the_start_of_the_first_clip(self):
        self.assertEqual(self.where(0), ("a", 0))

    def test_a_point_in_a_later_clip_is_counted_from_that_clips_start(self):
        self.assertEqual(self.where(12_000), ("b", 2_000))
        self.assertEqual(self.where(15_000), ("c", 0))

    def test_a_point_past_the_end_is_the_end_of_the_last_clip(self):
        self.assertEqual(self.where(999_000), ("c", 20_000))

    def test_a_point_before_the_start_is_the_start(self):
        self.assertEqual(self.where(-5), ("a", 0))

    def test_an_episode_with_no_clips_has_no_such_point(self):
        self.assertEqual(preview.locate([], 1000), (None, 0))


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class PreviewTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-preview-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # Ten seconds: quiet, then loud, so there is a place to ask for
        # and something for a compressor to do.
        t = np.arange(5 * RATE) / RATE
        quiet = 0.01 * np.sin(2 * np.pi * 200 * t)
        loud = 0.3 * np.sin(2 * np.pi * 800 * t)
        audio = np.concatenate([quiet, loud]).astype(np.float32)
        self.path = os.path.join(self.tmp, "take.wav")
        filters.write(self.path, np.tile(audio, (2, 1)), RATE)
        self.values = chain.defaults()

    def render(self, offset_ms=0, **kw):
        made = preview.render(self.path, offset_ms, self.values, **kw)
        if made is not None:
            self.addCleanup(made.forget)
        return made


class TestRenderingAPassage(PreviewTestCase):
    def test_two_files_come_back_the_same_length(self):
        """So one can be swapped for the other in the middle of a word."""
        made = self.render(length_ms=4_000)
        before, rate = filters.read(made.original)
        after, _rate = filters.read(made.filtered)
        self.assertEqual(rate, RATE)
        self.assertEqual(before.shape, after.shape)
        self.assertEqual(made.length_ms, 4_000)

    def test_they_are_not_written_beside_the_recording(self):
        """A preview is not part of the podcast, and the folder that is
        the podcast must not collect every setting somebody tried."""
        before = sorted(os.listdir(self.tmp))
        made = self.render(length_ms=2_000)
        self.assertEqual(sorted(os.listdir(self.tmp)), before)
        self.assertFalse(made.filtered.startswith(self.tmp))
        self.assertEqual(os.path.dirname(made.filtered), preview.folder())

    def test_the_recording_itself_is_not_touched(self):
        with open(self.path, "rb") as handle:
            before = handle.read()
        self.render(length_ms=2_000)
        with open(self.path, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_the_original_is_the_passage_asked_for(self):
        """Six seconds in is the loud half, and nothing of the quiet."""
        made = self.render(6_000, length_ms=2_000)
        samples, _rate = filters.read(made.original)
        self.assertAlmostEqual(float(np.abs(samples).max()), 0.3, delta=0.01)

    def test_it_remembers_where_in_the_episode_it_was(self):
        made = self.render(1_000, start_ms=61_000, length_ms=2_000)
        self.assertEqual(made.start_ms, 61_000)

    def test_a_passage_running_off_the_end_is_as_long_as_what_is_left(self):
        made = self.render(8_000, length_ms=30_000)
        self.assertEqual(made.length_ms, 2_000)

    def test_a_passage_starting_at_the_very_end_is_no_passage(self):
        self.assertIsNone(self.render(10_000))

    def test_by_default_it_is_half_a_minute_and_no_more(self):
        self.assertEqual(preview.LENGTH_MS, 30_000)
        self.assertEqual(self.render().length_ms, 10_000)

    def test_the_filtered_one_went_through_the_chain(self):
        made = self.render(length_ms=10_000)
        samples, rate = filters.read(made.filtered)
        self.assertAlmostEqual(loudness.integrated(samples, rate), -16.0,
                               delta=0.6)

    def test_with_the_settings_it_was_given(self):
        self.values["normalise_loudness"]["target_lufs"] = -23.0
        made = self.render(length_ms=10_000)
        samples, rate = filters.read(made.filtered)
        self.assertAlmostEqual(loudness.integrated(samples, rate), -23.0,
                               delta=0.6)
        self.assertEqual(made.values, self.values)

    def test_with_nothing_on_the_two_sound_the_same(self):
        for one in chain.FILTERS:
            self.values[one.id]["on"] = False
        made = self.render(length_ms=2_000)
        before, _rate = filters.read(made.original)
        after, _rate = filters.read(made.filtered)
        self.assertTrue(np.allclose(before, after, atol=1e-4))

    def test_it_comes_back_measured_both_ways(self):
        made = self.render(length_ms=10_000)
        analysis = made.analysis
        samples, rate = filters.read(self.path)
        self.assertAlmostEqual(analysis.before.lufs,
                               loudness.integrated(samples, rate), delta=0.1)
        self.assertAlmostEqual(analysis.after.lufs, -16.0, delta=0.6)
        self.assertGreater(abs(analysis.before.lufs - analysis.after.lufs),
                           2.0)
        self.assertAlmostEqual(analysis.seconds, 10.0, places=2)

    def test_what_the_compressor_took_is_measured_on_its_own(self):
        """The loud half is above the threshold and the quiet half is not,
        whatever the normalising after it then did to both."""
        made = self.render(length_ms=10_000)
        taken = made.analysis.reduction
        quiet = float(taken[len(taken) // 4])
        loud = float(taken[3 * len(taken) // 4])
        self.assertAlmostEqual(quiet, 0.0, delta=0.5)
        self.assertLess(loud, -2.0)

    def test_with_the_compressor_off_there_is_no_reduction_to_show(self):
        self.values["compress"]["on"] = False
        self.assertIsNone(self.render(length_ms=2_000).analysis.reduction)

    def test_a_mono_recording_is_rendered_as_it_is(self):
        t = np.arange(2 * RATE) / RATE
        path = os.path.join(self.tmp, "mono.wav")
        filters.write(path, (0.1 * np.sin(2 * np.pi * 300 * t))
                      .astype(np.float32)[None, :], RATE)
        made = preview.render(path, 0, self.values, length_ms=2_000)
        self.addCleanup(made.forget)
        samples, _rate = filters.read(made.filtered)
        self.assertEqual(np.atleast_2d(samples).shape[0], 1)


class TestARenderingNobodyWants(PreviewTestCase):
    def test_stopped_before_it_started_it_writes_nothing(self):
        before = set(os.listdir(preview.folder()))
        self.assertIsNone(self.render(length_ms=2_000,
                                      stopped=lambda: True))
        self.assertEqual(set(os.listdir(preview.folder())), before)

    def test_stopped_part_of_the_way_it_still_writes_nothing(self):
        """The dial moved again while this was being made."""
        asked = []

        def stopped():
            asked.append(1)
            return len(asked) >= 3

        before = set(os.listdir(preview.folder()))
        self.assertIsNone(self.render(length_ms=2_000, stopped=stopped))
        self.assertEqual(set(os.listdir(preview.folder())), before)

    def test_forgetting_one_removes_both_its_files(self):
        made = self.render(length_ms=2_000)
        self.assertTrue(os.path.exists(made.original))
        made.forget()
        self.assertFalse(os.path.exists(made.original))
        self.assertFalse(os.path.exists(made.filtered))

    def test_and_forgetting_it_twice_is_not_an_error(self):
        made = self.render(length_ms=2_000)
        made.forget()
        made.forget()

    def test_two_renderings_do_not_write_over_each_other(self):
        """The one being listened to is still open in the player while the
        next is being written."""
        first = self.render(length_ms=2_000)
        second = self.render(length_ms=2_000)
        self.assertEqual(len({first.original, first.filtered,
                              second.original, second.filtered}), 4)

    def test_a_recording_that_is_not_there_is_an_error_and_not_silence(self):
        with self.assertRaises(Exception):
            preview.render(os.path.join(self.tmp, "gone.wav"), 0,
                           self.values)

    def test_the_scratch_folder_is_made_again_if_something_removed_it(self):
        """Temporary folders get cleaned by other things than Podlibre."""
        shutil.rmtree(preview.folder())
        made = self.render(length_ms=2_000)
        self.assertTrue(os.path.exists(made.filtered))


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestReadingPartOfAFile(PreviewTestCase):
    def test_only_the_part_asked_for_is_read(self):
        samples, rate = filters.read_part(self.path, 1_000, 500)
        self.assertEqual(rate, RATE)
        self.assertEqual(samples.shape[-1], RATE // 2)

    def test_past_the_end_what_is_left_comes_back(self):
        samples, _rate = filters.read_part(self.path, 9_500, 5_000)
        self.assertEqual(samples.shape[-1], RATE // 2)

    def test_and_at_the_very_end_nothing_does(self):
        samples, _rate = filters.read_part(self.path, 60_000, 5_000)
        self.assertEqual(samples.shape[-1], 0)

    def test_it_is_the_same_audio_the_whole_read_gives(self):
        whole, _rate = filters.read(self.path)
        part, _rate = filters.read_part(self.path, 5_500, 1_000)
        start = int(5.5 * RATE)
        self.assertTrue(np.allclose(part, whole[:, start:start + RATE],
                                    atol=1e-6))


if __name__ == "__main__":
    unittest.main()
