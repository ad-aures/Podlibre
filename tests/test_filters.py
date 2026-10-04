"""The audio filters, against signals whose answer is known.

Audio is the easiest thing to test badly: run the filter, see no exception,
call it working. These check what each filter is actually for -- that the gate
quietens the silence and leaves the speech, that the compressor narrows the
range, that normalising lands on the number it aimed at and nothing clips.

A filter that quietly does nothing passes a smoke test and fails every one of
these.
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
    from audio_filters import filters, loudness

RATE = 48000


def tone(seconds: float, dbfs: float, hz: float = 440.0, channels: int = 1):
    amplitude = 10 ** (dbfs / 20)
    t = np.arange(int(seconds * RATE)) / RATE
    return np.tile(amplitude * np.sin(2 * np.pi * hz * t), (channels, 1))


def hiss(seconds: float, dbfs: float, channels: int = 1):
    """Steady broadband noise, which is what a fan or a cheap preamp gives."""
    generator = np.random.default_rng(12345)
    amplitude = 10 ** (dbfs / 20)
    return amplitude * generator.standard_normal(
        (channels, int(seconds * RATE))).astype(np.float32)


def peak_db(audio) -> float:
    peak = float(np.max(np.abs(np.asarray(audio)), initial=0.0))
    return -math.inf if peak == 0 else 20 * math.log10(peak)


def rms_db(audio) -> float:
    value = float(np.sqrt(np.mean(np.asarray(audio, dtype=np.float64) ** 2)))
    return -math.inf if value == 0 else 20 * math.log10(value)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestReducingNoise(unittest.TestCase):
    def test_it_quietens_the_hiss_between_words(self):
        quiet = hiss(2.0, -55.0)
        self.assertLess(rms_db(filters.reduce_noise(quiet, RATE)),
                        rms_db(quiet) - 6.0)

    def test_the_threshold_is_above_what_a_gate_has_to_see(self):
        """Broadband hiss peaks about 13 dB above its RMS, and a gate measures
        level. A threshold set at the hiss's RMS never engages at all, which
        looks exactly like a filter that works and does nothing."""
        quiet = hiss(2.0, -55.0)
        self.assertGreater(filters.GATE_DB, rms_db(quiet) + 10.0)

    def test_it_leaves_the_speech_alone(self):
        """A gate that chews the ends off words is worse than the noise."""
        speech = tone(2.0, -20.0)
        after = filters.reduce_noise(speech, RATE)
        self.assertAlmostEqual(rms_db(after), rms_db(speech), delta=1.5)

    def test_it_removes_rumble_below_speech(self):
        """A high-pass goes first: rumble is the loudest thing a gate would
        otherwise have to make a decision about."""
        rumble = tone(2.0, -20.0, hz=30.0)
        self.assertLess(rms_db(filters.reduce_noise(rumble, RATE)),
                        rms_db(rumble) - 10.0)

    def test_it_does_not_turn_silence_into_something(self):
        self.assertEqual(peak_db(filters.reduce_noise(
            np.zeros((1, RATE), dtype=np.float32), RATE)), -math.inf)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestCompressing(unittest.TestCase):
    def test_it_narrows_the_distance_between_loud_and_quiet(self):
        loud, soft = tone(2.0, -6.0), tone(2.0, -30.0)
        before = rms_db(loud) - rms_db(soft)
        after = (rms_db(filters.compress(loud, RATE))
                 - rms_db(filters.compress(soft, RATE)))
        self.assertLess(after, before - 3.0)

    def test_it_leaves_quiet_passages_where_they_are(self):
        """Below the threshold there is nothing to compress."""
        soft = tone(2.0, -40.0)
        self.assertAlmostEqual(rms_db(filters.compress(soft, RATE)),
                               rms_db(soft), delta=1.0)

    def test_it_does_not_invert_the_signal(self):
        """A sign error is inaudible on its own and cancels in a mix."""
        original = tone(0.5, -12.0)
        after = filters.compress(original, RATE)
        overlap = float(np.sum(np.asarray(original)[0][:1000]
                               * np.asarray(after)[0][:1000]))
        self.assertGreater(overlap, 0)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestNormalisingThePeak(unittest.TestCase):
    def test_a_quiet_recording_is_brought_up_to_the_ceiling(self):
        self.assertAlmostEqual(
            peak_db(filters.normalise_peak(tone(1.0, -30.0))), -1.0, delta=0.1)

    def test_a_hot_one_is_brought_down(self):
        self.assertAlmostEqual(
            peak_db(filters.normalise_peak(tone(1.0, -0.1))), -1.0, delta=0.1)

    def test_the_ceiling_leaves_room_for_the_encoder(self):
        """A file peaking at exactly 0 comes out of an MP3 encoder clipped."""
        self.assertLess(peak_db(filters.normalise_peak(tone(1.0, -20.0))), 0.0)

    def test_silence_is_left_alone_rather_than_amplified_infinitely(self):
        silence = np.zeros((1, RATE), dtype=np.float32)
        self.assertEqual(peak_db(filters.normalise_peak(silence)), -math.inf)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestNormalisingTheLoudness(unittest.TestCase):
    """What a podcast is actually published at."""

    def test_it_lands_on_the_target(self):
        after = filters.normalise_loudness(tone(20.0, -30.0, channels=2), RATE)
        self.assertAlmostEqual(loudness.integrated(after, RATE),
                               filters.TARGET_LUFS, delta=0.5)

    def test_a_loud_recording_is_brought_down_too(self):
        after = filters.normalise_loudness(tone(20.0, -6.0, channels=2), RATE)
        self.assertAlmostEqual(loudness.integrated(after, RATE),
                               filters.TARGET_LUFS, delta=0.5)

    def test_nothing_clips_even_when_the_gain_is_large(self):
        """Twelve decibels of gain on a quiet recording would otherwise clip
        on its loudest consonant, and the limiter is why it does not."""
        after = filters.normalise_loudness(tone(20.0, -35.0, channels=2), RATE)
        self.assertLessEqual(peak_db(after), 0.0)

    def test_silence_is_returned_untouched(self):
        """Reading silence as "very quiet" and applying the gain that implies
        is how a filter destroys a file."""
        silence = np.zeros((2, 5 * RATE), dtype=np.float32)
        after = filters.normalise_loudness(silence, RATE)
        self.assertEqual(peak_db(after), -math.inf)

    def test_audio_too_short_to_measure_is_returned_untouched(self):
        short = tone(0.2, -30.0, channels=2)
        after = filters.normalise_loudness(short, RATE)
        self.assertAlmostEqual(peak_db(after), peak_db(short), delta=0.01)

    def test_the_target_is_what_hosts_expect(self):
        self.assertEqual(filters.TARGET_LUFS, -16.0)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestReadingAndWriting(unittest.TestCase):
    def test_a_file_survives_a_round_trip(self):
        import shutil
        import tempfile

        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "a.wav")

        original = tone(1.0, -12.0, channels=2)
        filters.write(path, original, RATE)
        back, rate = filters.read(path)

        self.assertEqual(rate, RATE)
        self.assertEqual(np.asarray(back).shape[0], 2)
        self.assertAlmostEqual(peak_db(back), peak_db(original), delta=0.01)
