"""What the page's instruments are drawn from, against signals whose
reading is known.

A meter is believed. One that reads three decibels high makes somebody turn
their podcast down by three, so each measurement here is checked against a
signal with one right answer: a full-scale sine peaks at zero and sits three
below it, a tone lands in the band its frequency is in, a compressor that
took six decibels off reads minus six.
"""
import importlib.util
import math
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))

HAVE_AUDIO = all(importlib.util.find_spec(name) is not None
                 for name in ("numpy", "pedalboard"))
if HAVE_AUDIO:
    import numpy as np
    from audio_filters import metering

RATE = 48000


def tone(seconds: float, dbfs: float, hz: float = 1000.0, channels: int = 1):
    t = np.arange(int(seconds * RATE)) / RATE
    wave = (10 ** (dbfs / 20) * np.sin(2 * np.pi * hz * t)).astype(np.float32)
    return np.tile(wave, (channels, 1))


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestTheShapeOfTheAudio(unittest.TestCase):
    def test_one_channel_given_flat_is_still_one_channel(self):
        self.assertEqual(metering.channels(np.zeros(100)).shape, (1, 100))

    def test_frames_first_is_turned_the_right_way_up(self):
        self.assertEqual(metering.channels(np.zeros((100, 2))).shape,
                         (2, 100))

    def test_two_channels_of_nothing_are_still_two_channels(self):
        """The end of a file read as a passage: no frames, and not no
        channels."""
        self.assertEqual(metering.channels(np.zeros((2, 0))).shape, (2, 0))
        self.assertEqual(metering.channels(np.zeros((2, 1))).shape, (2, 1))

    def test_nothing_is_minus_ninety_and_not_minus_infinity(self):
        """Infinity cannot be drawn, and it cannot be averaged."""
        self.assertEqual(float(metering.decibels(0.0)), metering.FLOOR_DB)
        self.assertAlmostEqual(float(metering.decibels(1.0)), 0.0, places=6)
        self.assertAlmostEqual(float(metering.decibels(0.5)), -6.02,
                               places=2)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestLevels(unittest.TestCase):
    def test_a_full_scale_sine_peaks_at_zero_and_sits_three_under(self):
        peak, rms = metering.levels(tone(2.0, 0.0), RATE)
        middle = len(peak) // 2
        self.assertAlmostEqual(float(peak[middle, 0]), 0.0, delta=0.1)
        self.assertAlmostEqual(float(rms[middle, 0]), -3.01, delta=0.1)

    def test_there_is_one_reading_per_frame_drawn(self):
        peak, rms = metering.levels(tone(2.0, -12.0), RATE)
        self.assertEqual(len(peak), 2 * metering.FPS)
        self.assertEqual(peak.shape, rms.shape)

    def test_each_channel_has_a_reading_of_its_own(self):
        audio = tone(1.0, -6.0, channels=2)
        audio[1] *= 0.5
        peak, _rms = metering.levels(audio, RATE)
        middle = len(peak) // 2
        self.assertAlmostEqual(float(peak[middle, 0] - peak[middle, 1]),
                               6.02, delta=0.1)

    def test_silence_reads_the_floor(self):
        peak, rms = metering.levels(np.zeros((1, RATE), np.float32), RATE)
        self.assertTrue(np.all(peak == metering.FLOOR_DB))
        self.assertTrue(np.all(rms == metering.FLOOR_DB))

    def test_the_needle_follows_a_step_and_does_not_jump_to_it(self):
        """A VU meter's weight: the level a moment ago still counts."""
        audio = np.concatenate([tone(1.0, -40.0), tone(1.0, -6.0)], axis=1)
        _peak, rms = metering.levels(audio, RATE)
        just_after = metering.FPS + 2
        self.assertLess(float(rms[just_after, 0]), -10.0)
        self.assertAlmostEqual(float(rms[-1, 0]), -9.0, delta=0.3)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestTheSpectrum(unittest.TestCase):
    def test_the_bands_are_spaced_by_ratio_from_bottom_to_top(self):
        centres, low, high = metering.bands(RATE)
        self.assertEqual(len(centres), metering.BANDS)
        self.assertAlmostEqual(float(low[0]), metering.LOW_HZ, places=6)
        self.assertAlmostEqual(float(high[-1]), metering.HIGH_HZ, places=3)
        steps = centres[1:] / centres[:-1]
        self.assertAlmostEqual(float(steps.min()), float(steps.max()),
                               places=6)

    def test_each_band_ends_where_the_next_begins(self):
        """A gap between two bands is sound nobody is shown."""
        _centres, low, high = metering.bands(RATE)
        self.assertTrue(np.allclose(high[:-1], low[1:]))

    def test_a_low_sample_rate_stops_where_it_has_to(self):
        """Nothing above half the rate exists to be drawn."""
        _centres, _low, high = metering.bands(16000)
        self.assertAlmostEqual(float(high[-1]), 8000.0, places=3)

    def test_a_tone_lands_in_the_band_its_frequency_is_in(self):
        for hz in (100.0, 1000.0, 6000.0):
            centres, levels = metering.spectra(tone(1.0, -12.0, hz), RATE)
            loudest = int(np.argmax(levels[len(levels) // 2]))
            self.assertLess(abs(math.log2(centres[loudest] / hz)), 0.12, hz)

    def test_and_reads_as_loud_as_it_is(self):
        """Within the three decibels a tone between two bands can lose."""
        for hz in (100.0, 1000.0, 6000.0):
            _centres, levels = metering.spectra(tone(1.0, -12.0, hz), RATE)
            self.assertAlmostEqual(float(levels[len(levels) // 2].max()),
                                   -12.0, delta=3.2, msg=hz)

    def test_a_quieter_tone_reads_that_much_lower(self):
        _c, loud = metering.spectra(tone(1.0, -10.0), RATE)
        _c, soft = metering.spectra(tone(1.0, -30.0), RATE)
        self.assertAlmostEqual(float(loud.max() - soft.max()), 20.0,
                               delta=0.2)

    def test_the_average_is_of_the_power_and_not_of_the_decibels(self):
        """Half a second of tone and half of silence is three decibels
        down, not halfway to the floor."""
        audio = np.concatenate([tone(1.0, -12.0),
                                np.zeros((1, RATE), np.float32)], axis=1)
        _c, levels = metering.spectra(audio, RATE)
        _c, whole = metering.spectra(tone(1.0, -12.0), RATE)
        self.assertAlmostEqual(
            float(metering.average(levels).max()),
            float(metering.average(whole).max()) - 3.0, delta=0.6)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestLoudnessAndPeaks(unittest.TestCase):
    def test_a_kilohertz_at_full_scale_is_about_minus_three_lufs(self):
        readings = metering.momentary(tone(2.0, 0.0, channels=2), RATE)
        self.assertAlmostEqual(float(readings[-1]), -0.0, delta=0.4)
        mono = metering.momentary(tone(2.0, 0.0), RATE)
        self.assertAlmostEqual(float(mono[-1]), -3.0, delta=0.4)

    def test_there_are_ten_readings_a_second(self):
        self.assertEqual(len(metering.momentary(tone(3.0, -20.0), RATE)),
                         3 * metering.LOUDNESS_FPS)

    def test_a_peak_between_two_samples_is_found(self):
        """Why it is called a true peak. A sine at a quarter of the rate,
        sampled 45 degrees off its crest, never shows a sample above -3
        and reaches full scale between them."""
        t = np.arange(RATE) / RATE
        audio = np.sin(2 * np.pi * (RATE / 4) * t + np.pi / 4)
        audio = audio.astype(np.float32)[None, :]
        self.assertAlmostEqual(float(20 * np.log10(np.abs(audio).max())),
                               -3.01, delta=0.05)
        self.assertAlmostEqual(metering.true_peak_dbfs(audio), 0.0,
                               delta=0.2)

    def test_an_ordinary_peak_is_read_as_what_it_is(self):
        self.assertAlmostEqual(metering.true_peak_dbfs(tone(1.0, -6.0)),
                               -6.0, delta=0.1)

    def test_silence_has_a_peak_at_the_floor(self):
        self.assertEqual(
            metering.true_peak_dbfs(np.zeros((2, RATE), np.float32)),
            metering.FLOOR_DB)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestTheWave(unittest.TestCase):
    def test_each_column_holds_the_lowest_and_the_highest_in_it(self):
        audio = tone(1.0, -6.0, hz=50.0)
        low, high = metering.envelope(audio, 100)
        self.assertEqual((len(low), len(high)), (100, 100))
        self.assertAlmostEqual(float(high.max()), 0.5, delta=0.01)
        self.assertAlmostEqual(float(low.min()), -0.5, delta=0.01)
        self.assertTrue(np.all(low <= high))

    def test_a_passage_shorter_than_the_columns_still_draws(self):
        low, high = metering.envelope(tone(0.001, -6.0), 1200)
        self.assertEqual(len(low), len(high))
        self.assertGreater(len(low), 0)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestGainReduction(unittest.TestCase):
    def test_a_sound_turned_down_six_reads_minus_six(self):
        before = tone(2.0, -10.0)
        taken = metering.reduction(before, before * 0.5, RATE)
        self.assertAlmostEqual(float(taken[len(taken) // 2]), -6.02,
                               delta=0.2)

    def test_a_sound_left_alone_reads_nothing(self):
        before = tone(2.0, -10.0)
        taken = metering.reduction(before, before, RATE)
        self.assertAlmostEqual(float(np.abs(taken).max()), 0.0, delta=0.05)

    def test_make_up_gain_is_not_counted_as_reduction_undone(self):
        """A compressor that took six off and gave six back has still
        compressed by six."""
        before = tone(2.0, -10.0)
        taken = metering.reduction(before, before, RATE, makeup_db=6.0)
        self.assertAlmostEqual(float(taken[len(taken) // 2]), -6.0,
                               delta=0.2)

    def test_it_never_reads_above_nothing(self):
        before = tone(2.0, -30.0)
        taken = metering.reduction(before, before * 2.0, RATE)
        self.assertLessEqual(float(taken.max()), 0.0)

    def test_silence_is_not_compression(self):
        """Nothing in, nothing out, is a ratio of nothing to nothing."""
        silent = np.zeros((1, RATE), np.float32)
        taken = metering.reduction(silent, silent, RATE)
        self.assertTrue(np.all(taken == 0.0))


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestAWholePassage(unittest.TestCase):
    def setUp(self):
        self.before = tone(3.0, -20.0, channels=2)
        self.after = self.before * 2.0
        self.analysis = metering.analyse(self.before, self.after, RATE)

    def test_both_sides_are_measured_the_same_way(self):
        a, b = self.analysis.before, self.analysis.after
        self.assertEqual(a.peak.shape, b.peak.shape)
        self.assertEqual(a.spectrum.shape, b.spectrum.shape)
        self.assertAlmostEqual(b.lufs - a.lufs, 6.02, delta=0.1)
        self.assertAlmostEqual(b.true_peak - a.true_peak, 6.02, delta=0.1)

    def test_it_knows_how_long_it_is(self):
        self.assertAlmostEqual(self.analysis.seconds, 3.0, places=3)
        self.assertEqual(self.analysis.readings, 3 * metering.FPS)

    def test_a_moment_in_it_is_a_reading(self):
        self.assertEqual(self.analysis.reading_at(0), 0)
        self.assertEqual(self.analysis.reading_at(1000), metering.FPS)
        self.assertEqual(self.analysis.loudness_at(1000),
                         metering.LOUDNESS_FPS)

    def test_and_a_moment_outside_it_is_its_nearest_end(self):
        """The player overshoots by a few milliseconds at the end, and an
        index past the last reading is a crash thirty times a second."""
        last = self.analysis.readings - 1
        self.assertEqual(self.analysis.reading_at(10_000_000), last)
        self.assertEqual(self.analysis.reading_at(-50), 0)
        self.assertEqual(self.analysis.loudness_at(10_000_000),
                         len(self.analysis.after.momentary) - 1)

    def test_with_no_compressor_there_is_no_reduction_to_draw(self):
        self.assertIsNone(self.analysis.reduction)
        self.assertIsNone(self.analysis.fed)

    def test_with_one_there_is_a_reading_for_every_frame(self):
        analysis = metering.analyse(
            self.before, self.after, RATE,
            compressor=(self.before, self.before * 0.5))
        self.assertEqual(len(analysis.reduction), analysis.readings)
        self.assertEqual(len(analysis.fed), analysis.readings)
        middle = analysis.readings // 2
        self.assertAlmostEqual(float(analysis.reduction[middle]), -6.0,
                               delta=0.3)

    def test_the_noise_floor_is_the_quiet_part_and_not_the_average(self):
        loud, quiet = tone(2.0, -12.0), tone(2.0, -60.0)
        side = metering.measure(np.concatenate([loud, quiet], axis=1), RATE)
        self.assertLess(side.floor, -50.0)


if __name__ == "__main__":
    unittest.main()
