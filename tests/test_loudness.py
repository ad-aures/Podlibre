"""Loudness measurement, against the EBU's own conformance signals.

EBU Tech 3341 publishes test signals with the answer printed beside them, which
is the only honest way to test a meter: a measurement that is merely plausible
is indistinguishable from one that is wrong, and a podcast normalised on a
wrong meter is wrong everywhere it is published.

The signals are generated here rather than downloaded. They are defined as
tones, so generating them is exact and needs no network.

Tolerance is the EBU's own: +/- 0.1 LU.
"""
import importlib.util
import math
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins", "audio_filters"))

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
if HAVE_NUMPY:
    import numpy as np
    import loudness

RATE = 48000
TOLERANCE = 0.1


def sine(seconds: float, dbfs: float, hz: float = 1000.0, channels: int = 1):
    """A tone at a given level, which is what the EBU's cases are made of."""
    amplitude = 10 ** (dbfs / 20)
    t = np.arange(int(seconds * RATE)) / RATE
    wave = amplitude * np.sin(2 * np.pi * hz * t)
    return np.tile(wave, (channels, 1))


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed")
class TestTheEbuConformanceCases(unittest.TestCase):
    """EBU Tech 3341, the cases a meter must pass to claim BS.1770."""

    def test_case_1_a_stereo_minus_23_dbfs_tone_reads_minus_23(self):
        """The case the whole scale is anchored on: 1 kHz, -23 dBFS peak in
        both channels, in phase, for 20 seconds."""
        self.assertAlmostEqual(
            loudness.integrated(sine(20, -23.0, channels=2), RATE), -23.0,
            delta=TOLERANCE)

    def test_case_2_a_stereo_minus_33_dbfs_tone_reads_minus_33(self):
        self.assertAlmostEqual(
            loudness.integrated(sine(20, -33.0, channels=2), RATE), -33.0,
            delta=TOLERANCE)

    def test_stereo_reads_3_db_louder_than_the_same_tone_in_mono(self):
        """Two channels carry twice the power, and BS.1770 sums them."""
        mono = loudness.integrated(sine(20, -23.0, channels=1), RATE)
        stereo = loudness.integrated(sine(20, -23.0, channels=2), RATE)
        self.assertAlmostEqual(stereo - mono, 10 * math.log10(2), delta=TOLERANCE)

    def test_the_k_weighting_is_flat_at_1_kHz(self):
        """Where the standard anchors it. A meter wrong here is wrong
        everywhere, and the error would be invisible without this."""
        gains = loudness.weighting(RATE, RATE)
        # +0.691 dB, which is exactly what the standard's offset cancels.
        self.assertAlmostEqual(10 * math.log10(gains[1000]), -loudness.OFFSET,
                               delta=0.02)

    def test_the_k_weighting_lifts_the_treble(self):
        """Stage 1 is a +4 dB shelf: that is what K-weighting is for."""
        gains = loudness.weighting(RATE, RATE)
        self.assertGreater(10 * math.log10(gains[10000]), 3.0)

    def test_and_cuts_the_rumble(self):
        gains = loudness.weighting(RATE, RATE)
        self.assertLess(10 * math.log10(gains[20]), -10.0)


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed")
class TestTheGating(unittest.TestCase):
    """The gating is the reason this is not just an RMS meter.

    Without it, the silence between sentences drags the measurement down and a
    podcast normalised on it is published too loud. This is the part worth
    testing hardest, because the number looks reasonable either way.
    """

    def test_silence_between_speech_does_not_drag_the_measurement_down(self):
        speech = sine(10, -23.0, channels=2)
        quiet = np.zeros((2, 10 * RATE))
        both = np.concatenate([speech, quiet], axis=1)
        self.assertAlmostEqual(loudness.integrated(both, RATE), -23.0,
                               delta=TOLERANCE)

    def test_a_passage_far_below_the_rest_is_gated_out(self):
        loud = sine(10, -23.0, channels=2)
        soft = sine(10, -50.0, channels=2)
        both = np.concatenate([loud, soft], axis=1)
        self.assertAlmostEqual(loudness.integrated(both, RATE), -23.0,
                               delta=TOLERANCE)

    def test_a_passage_just_below_the_rest_is_kept(self):
        """The relative gate is 10 LU down, not any quieter passage at all."""
        loud = sine(10, -23.0, channels=2)
        nearly = sine(10, -28.0, channels=2)
        both = np.concatenate([loud, nearly], axis=1)
        measured = loudness.integrated(both, RATE)
        self.assertLess(measured, -23.0 + TOLERANCE)
        self.assertGreater(measured, -28.0)


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed")
class TestWhenThereIsNothingToMeasure(unittest.TestCase):
    """None, never a number. A caller treating silence as "very quiet" and
    applying the gain that implies would destroy the file."""

    def test_silence_has_no_loudness(self):
        self.assertIsNone(loudness.integrated(np.zeros((1, 5 * RATE)), RATE))

    def test_audio_shorter_than_one_block_has_none_either(self):
        self.assertIsNone(loudness.integrated(sine(0.2, -23.0), RATE))

    def test_and_the_gain_towards_a_target_is_then_nothing(self):
        self.assertEqual(
            loudness.gain_towards(np.zeros((1, 5 * RATE)), RATE, -16.0), 0.0)


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed")
class TestAimingAtATarget(unittest.TestCase):
    def test_the_gain_is_the_distance_to_the_target(self):
        self.assertAlmostEqual(
            loudness.gain_towards(sine(20, -23.0, channels=2), RATE, -16.0), 7.0,
            delta=TOLERANCE)

    def test_applying_it_lands_on_the_target(self):
        audio = sine(20, -23.0, channels=2)
        gain = loudness.gain_towards(audio, RATE, -16.0)
        louder = audio * (10 ** (gain / 20))
        self.assertAlmostEqual(loudness.integrated(louder, RATE), -16.0,
                               delta=TOLERANCE)

    def test_a_quiet_recording_is_brought_up(self):
        self.assertGreater(loudness.gain_towards(sine(20, -30.0, channels=2), RATE, -16.0), 0)

    def test_a_loud_one_is_brought_down(self):
        self.assertLess(loudness.gain_towards(sine(20, -6.0, channels=2), RATE, -16.0), 0)


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed")
class TestTheSampleRateIsNotAssumed(unittest.TestCase):
    """The coefficients are derived for the file's own rate. A meter that
    assumes 48 kHz reads a 44.1 kHz file wrong, and podcasts are full of them."""

    def test_44100_measures_the_same_as_48000(self):
        global RATE
        at_48 = loudness.integrated(sine(20, -23.0, channels=2), 48000)
        RATE = 44100
        try:
            at_44 = loudness.integrated(sine(20, -23.0, channels=2), 44100)
        finally:
            RATE = 48000
        self.assertAlmostEqual(at_44, at_48, delta=TOLERANCE)
