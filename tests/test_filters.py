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
from unittest import mock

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


def speech(seconds: float, dbfs: float = -12.0, channels: int = 1):
    """Something shaped like a person talking: words, gaps, a moving pitch.

    A steady tone is the wrong stand-in for speech and flatters a denoiser
    into looking broken. Real speech is intermittent in time *and* in
    frequency -- the pitch wanders, the harmonics come and go with the
    syllables -- and that is exactly what tells it apart from a fan.
    """
    samples = int(seconds * RATE)
    t = np.arange(samples) / RATE
    pitch = 150 + 40 * np.sin(2 * np.pi * 0.7 * t)
    phase = 2 * np.pi * np.cumsum(pitch) / RATE
    voice = sum(np.sin(k * phase) / k for k in (1, 2, 3, 6, 12))
    voice /= np.max(np.abs(voice))
    # Words: 550 ms on, 450 ms off, with the edges eased so that the breaks
    # are the ends of words rather than cuts.
    said = np.convolve(((t % 1.0) < 0.55).astype(np.float32),
                       np.ones(int(RATE * 0.01)) / (RATE * 0.01), mode="same")
    one = (voice * said * 10 ** (dbfs / 20)).astype(np.float32)
    return np.tile(one, (channels, 1))


def when_talking(seconds: float) -> np.ndarray:
    """The samples :func:`speech` is in the middle of a word for."""
    t = np.arange(int(seconds * RATE)) / RATE
    return ((t % 1.0) > 0.1) & ((t % 1.0) < 0.5)


def between_words(seconds: float) -> np.ndarray:
    """The quiet ones, clear of the gate's release."""
    t = np.arange(int(seconds * RATE)) / RATE
    return ((t % 1.0) > 0.75) & ((t % 1.0) < 0.98)


def above(audio, hz: float = 6000.0) -> float:
    """The level above *hz* in dB, where :func:`speech` has nothing at all.

    What is up there is the hiss, and measuring it while somebody is talking
    is the only way to see whether a filter reaches underneath a voice or
    only works in the gaps.
    """
    one = np.asarray(audio, dtype=np.float64).ravel()
    spectrum = np.fft.rfft(one)
    freqs = np.fft.rfftfreq(len(one), 1 / RATE)
    kept = np.abs(spectrum[freqs > hz])
    value = float(np.sqrt(np.sum(kept ** 2))) / len(one)
    return -math.inf if value == 0 else 20 * math.log10(value)


def peak_db(audio) -> float:
    peak = float(np.max(np.abs(np.asarray(audio)), initial=0.0))
    return -math.inf if peak == 0 else 20 * math.log10(peak)


def rms_db(audio) -> float:
    value = float(np.sqrt(np.mean(np.asarray(audio, dtype=np.float64) ** 2)))
    return -math.inf if value == 0 else 20 * math.log10(value)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestReducingNoise(unittest.TestCase):
    """The step somebody opens because their recording has a fan in it.

    Each of these is a recording with a known noise floor under a voice
    whose level is known too, so that "it got quieter" can be told apart
    from "it got quieter and took the voice with it".
    """

    SECONDS = 8.0

    def noisy(self, floor_dbfs: float):
        """``(recording, voice, hiss)`` at a given noise floor."""
        voice = speech(self.SECONDS)
        room = hiss(self.SECONDS, floor_dbfs)
        return voice + room, voice, room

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
        """A filter that chews the ends off words is worse than the noise."""
        voice = speech(2.0)
        after = filters.reduce_noise(voice, RATE)
        said = when_talking(2.0)
        self.assertAlmostEqual(rms_db(np.asarray(after).ravel()[said]),
                               rms_db(np.asarray(voice).ravel()[said]),
                               delta=2.0)

    def test_it_quietens_a_noisy_room_as_well_as_a_quiet_one(self):
        """The recording somebody actually opens this step for.

        A gate at a fixed threshold did nothing whatever to a floor at -45
        dBFS -- a laptop fan an arm's length from the microphone -- because
        the hiss sat above the threshold and the gate stood open from the
        first word to the last.
        """
        for floor_dbfs in (-45.0, -55.0, -65.0):
            with self.subTest(floor=floor_dbfs):
                noisy, _voice, _room = self.noisy(floor_dbfs)
                after = np.asarray(
                    filters.reduce_noise(noisy, RATE)).ravel()
                gaps = between_words(self.SECONDS)
                self.assertLess(
                    rms_db(after[gaps]),
                    rms_db(np.asarray(noisy).ravel()[gaps]) - 10.0)

    def test_it_reaches_under_the_voice_and_not_only_between_words(self):
        """What a gate cannot do at all: a gate is one number for the whole
        spectrum, so while somebody is talking it passes the hiss with
        them. Measured above six kilohertz, where this voice has nothing
        and the hiss has everything."""
        noisy, _voice, _room = self.noisy(-45.0)
        after = np.asarray(filters.reduce_noise(noisy, RATE)).ravel()
        said = when_talking(self.SECONDS)
        self.assertLess(above(after[said]),
                        above(np.asarray(noisy).ravel()[said]) - 4.0)

    def test_the_voice_itself_is_left_where_it_was(self):
        """The same recording as the test above, from the other side: the
        hiss goes and the words stay put."""
        noisy, voice, _room = self.noisy(-45.0)
        after = np.asarray(filters.reduce_noise(noisy, RATE)).ravel()
        said = when_talking(self.SECONDS)
        self.assertAlmostEqual(rms_db(after[said]),
                               rms_db(np.asarray(voice).ravel()[said]),
                               delta=2.5)

    def test_what_it_is_handed_back_when_nothing_counts_as_noise(self):
        """With the reduction set to nothing, the transform has to give back
        exactly what it was given. A window is zero at its own edges, so
        without the padding around the recording the first and last forty
        milliseconds come back as rubbish -- and that is the one part of a
        file a listener hears first."""
        voice = speech(2.0)
        back = np.asarray(filters.spectral_denoise(
            voice, RATE, reduction_db=0.0))
        self.assertEqual(back.shape, np.asarray(voice).shape)
        self.assertLess(float(np.max(np.abs(back - voice))), 1e-5)

    def test_a_steady_tone_is_treated_as_background(self):
        """The limit of measuring the background rather than being told it:
        a sound at one frequency for the whole recording is what a hum is,
        and nothing in the signal tells it apart from a fan. It is removed,
        which is right for a hum and is why this is a filter for speech.
        """
        hum = tone(4.0, -40.0, hz=120.0)
        self.assertLess(rms_db(filters.reduce_noise(hum, RATE)),
                        rms_db(hum) - 8.0)

    def test_it_removes_rumble_below_speech(self):
        """A high-pass goes first: rumble is the loudest thing the stages
        after it would otherwise have to make a decision about."""
        rumble = tone(2.0, -20.0, hz=30.0)
        self.assertLess(rms_db(filters.reduce_noise(rumble, RATE)),
                        rms_db(rumble) - 10.0)

    def test_a_short_sound_survives_it(self):
        """A plosive is ten milliseconds of broadband nothing-in-particular,
        which is what the background looks like to a measurement. Smoothing
        the mask over time is what keeps it."""
        voice, said = speech(self.SECONDS), when_talking(self.SECONDS)
        burst = np.zeros_like(voice)
        at = int(RATE * 2.2)
        burst[:, at:at + int(RATE * 0.01)] = hiss(0.01, -26.0)
        after = np.asarray(filters.reduce_noise(voice + burst, RATE)).ravel()
        around = slice(at - 200, at + int(RATE * 0.01) + 200)
        self.assertGreater(
            rms_db(after[around]),
            rms_db(np.asarray(voice + burst).ravel()[around]) - 3.0)

    def test_both_channels_of_a_stereo_recording_are_treated(self):
        """Each on its own: the hiss in one is not the hiss in the other,
        and a measurement made across the pair is a measurement of neither.
        """
        noisy, _voice, _room = self.noisy(-45.0)
        pair = np.concatenate([noisy, noisy * 0.5])
        after = np.asarray(filters.reduce_noise(pair, RATE))
        self.assertEqual(after.shape[0], 2)
        self.assertEqual(after.shape[1], pair.shape[1])
        gaps = between_words(self.SECONDS)
        for channel in (0, 1):
            self.assertLess(rms_db(after[channel][gaps]),
                            rms_db(pair[channel][gaps]) - 10.0)

    def test_it_does_not_turn_silence_into_something(self):
        self.assertEqual(peak_db(filters.reduce_noise(
            np.zeros((1, RATE), dtype=np.float32), RATE)), -math.inf)

    def test_audio_shorter_than_a_window_is_handed_straight_back(self):
        """There is nothing to measure in 40 milliseconds, and a filter that
        guesses from one window is a filter that invents."""
        scrap = speech(0.02)
        self.assertEqual(
            float(np.max(np.abs(np.asarray(filters.spectral_denoise(
                scrap, RATE)) - scrap))), 0.0)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestMeasuringTheNoiseFloor(unittest.TestCase):
    """What the gate's threshold is set from. Measured, because nobody can
    tell you the level of their own fan."""

    def test_it_finds_the_floor_under_the_speech(self):
        for floor_dbfs in (-45.0, -55.0, -65.0):
            with self.subTest(floor=floor_dbfs):
                recording = speech(8.0) + hiss(8.0, floor_dbfs)
                self.assertAlmostEqual(
                    filters.noise_floor_dbfs(recording, RATE), floor_dbfs,
                    delta=3.0)

    def test_silence_has_no_floor_to_report(self):
        self.assertEqual(filters.noise_floor_dbfs(
            np.zeros((1, RATE), dtype=np.float32), RATE), -math.inf)

    def test_and_neither_has_a_scrap_too_short_to_measure(self):
        self.assertEqual(filters.noise_floor_dbfs(
            np.zeros((1, 100), dtype=np.float32), RATE), -math.inf)

    def test_the_gate_follows_the_room_it_is_given(self):
        """A fixed threshold is the bug this replaces: at -40 dBFS it stood
        open through a recording with a -45 dBFS floor, which is the one
        kind of recording the step exists for."""
        loud = speech(8.0) + hiss(8.0, -45.0)
        quiet = speech(8.0) + hiss(8.0, -65.0)
        self.assertGreater(filters.noise_floor_dbfs(loud, RATE),
                           filters.noise_floor_dbfs(quiet, RATE) + 10.0)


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
class TestSettingTheCompressor(unittest.TestCase):
    """Its dials. Each is checked for doing what the word on it says: a
    dial wired to the wrong parameter still turns, and still changes the
    sound."""

    def burst(self):
        """Quiet, then suddenly loud: what an attack time is about."""
        return np.concatenate([tone(0.5, -40.0), tone(0.5, -3.0)], axis=1)

    def onset(self, audio) -> float:
        """The peak in the first few milliseconds of the loud part."""
        start = RATE // 2
        return peak_db(np.asarray(audio)[:, start:start + RATE // 250])

    def test_a_slow_attack_lets_the_start_of_a_word_through(self):
        fast = filters.compress(self.burst(), RATE, threshold_db=-30.0,
                                ratio=8.0, attack_ms=0.5)
        slow = filters.compress(self.burst(), RATE, threshold_db=-30.0,
                                ratio=8.0, attack_ms=80.0)
        self.assertGreater(self.onset(slow), self.onset(fast) + 3.0)

    def test_a_long_release_holds_the_level_down_afterwards(self):
        """Loud then quiet: what follows a shout stays turned down for as
        long as the release says."""
        audio = np.concatenate([tone(0.5, -3.0), tone(0.5, -35.0)], axis=1)

        def tail(release_ms: float) -> float:
            after = filters.compress(audio, RATE, threshold_db=-30.0,
                                     ratio=8.0, release_ms=release_ms)
            start = RATE // 2 + RATE // 20
            return rms_db(np.asarray(after)[:, start:start + RATE // 20])

        self.assertLess(tail(1000.0), tail(20.0) - 3.0)

    def test_make_up_gain_brings_everything_up_by_that_much(self):
        soft = tone(2.0, -40.0)
        plain = filters.compress(soft, RATE)
        lifted = filters.compress(soft, RATE, makeup_db=6.0)
        self.assertAlmostEqual(rms_db(lifted) - rms_db(plain), 6.0,
                               delta=0.5)

    def test_but_never_through_the_ceiling(self):
        """Gain after a compressor is how a podcast gets clipped. The most
        the dial gives, on something already loud, still ends under full
        scale."""
        loud = tone(2.0, -2.0)
        lifted = filters.compress(loud, RATE, threshold_db=0.0,
                                  makeup_db=18.0)
        self.assertLessEqual(peak_db(lifted), filters.CEILING_DBFS + 0.5)

    def test_with_no_make_up_gain_nothing_is_limited(self):
        """The limiter is there for the gain. Without it the compressor is
        the compressor it always was."""
        soft = tone(1.0, -40.0)
        self.assertAlmostEqual(
            rms_db(filters.compress(soft, RATE, makeup_db=0.0)),
            rms_db(soft), delta=1.0)

    def test_the_timing_it_has_when_nobody_sets_it_is_for_speech(self):
        """Fast enough to catch a consonant, slow enough not to pump."""
        self.assertTrue(1.0 <= filters.ATTACK_MS <= 25.0)
        self.assertTrue(50.0 <= filters.RELEASE_MS <= 250.0)


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestSettingTheNoiseReduction(unittest.TestCase):
    def noisy(self):
        return speech(6.0) + hiss(6.0, -50.0)

    def test_more_strength_takes_more_of_the_noise_out(self):
        gaps = between_words(6.0)
        light = filters.reduce_noise(self.noisy(), RATE, reduction_db=4.0)
        heavy = filters.reduce_noise(self.noisy(), RATE, reduction_db=24.0)
        self.assertLess(above(np.asarray(heavy)[:, when_talking(6.0)]),
                        above(np.asarray(light)[:, when_talking(6.0)]) - 3.0)
        self.assertLessEqual(rms_db(np.asarray(heavy)[:, gaps]),
                             rms_db(np.asarray(light)[:, gaps]) + 0.5)

    def test_the_low_cut_moves_with_its_dial(self):
        """A hum at 120 Hz is under a cut at 200 and over one at 40."""
        hum = tone(3.0, -20.0, hz=120.0)
        kept = filters.reduce_noise(hum, RATE, highpass_hz=40.0,
                                    reduction_db=0.0)
        cut = filters.reduce_noise(hum, RATE, highpass_hz=200.0,
                                   reduction_db=0.0)
        self.assertLess(rms_db(cut), rms_db(kept) - 6.0)

    def test_and_leaves_the_voice_above_it_alone(self):
        voice = tone(3.0, -20.0, hz=1000.0)
        cut = filters.reduce_noise(voice, RATE, highpass_hz=200.0,
                                   reduction_db=0.0)
        self.assertAlmostEqual(rms_db(cut), rms_db(voice), delta=1.5)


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

    # ---- when the limiter takes some of the gain back ---------------------
    @staticmethod
    def spiky(seconds: float = 12.0, dbfs: float = -34.0):
        """A voice that is hard on a limiter: its harmonics in step, so
        each cycle is one tall spike over very little, in syllables. They
        fall off as a voice's do -- level with one another they make
        something no limiter brings to the target inside its bound."""
        t = np.arange(int(seconds * RATE)) / RATE
        wave = sum(np.cos(2 * np.pi * 110 * k * t) / k ** 0.9
                   for k in range(1, 30))
        wave = wave * (0.2 + np.clip(np.sin(2 * np.pi * 2.5 * t), 0, None))
        wave = wave / np.sqrt(np.mean(wave ** 2)) * 10 ** (dbfs / 20)
        return np.tile(wave.astype(np.float32), (2, 1))

    def tries(self, audio, **how):
        """``(what came out, the gain of every try, what each try was given)``."""
        real, gains, given = filters._levelled, [], []

        def watched(samples, rate, gain_db, ceiling_dbfs):
            gains.append(gain_db)
            given.append(samples)
            return real(samples, rate, gain_db, ceiling_dbfs)

        with mock.patch.object(filters, "_levelled", watched):
            after = filters.normalise_loudness(audio, RATE, **how)
        return after, gains, given

    def test_sharp_peaks_do_not_leave_it_short_of_the_target(self):
        """The limiter took back most of two units and nobody measured
        again: an episode asked for at -16 was published at -17.7."""
        audio = self.spiky()
        once = filters._levelled(
            audio, RATE,
            loudness.gain_towards(audio, RATE, filters.TARGET_LUFS),
            filters.CEILING_DBFS)
        self.assertLess(loudness.integrated(once, RATE),
                        filters.TARGET_LUFS - 0.5)      # what it used to do

        after = filters.normalise_loudness(audio, RATE)
        self.assertAlmostEqual(loudness.integrated(after, RATE),
                               filters.TARGET_LUFS, delta=0.2)

    def test_and_it_still_does_not_clip(self):
        after = filters.normalise_loudness(self.spiky(), RATE)
        self.assertLessEqual(peak_db(after), filters.CEILING_DBFS + 0.1)

    def test_it_comes_up_to_the_target_and_never_past_it(self):
        after = filters.normalise_loudness(self.spiky(), RATE)
        self.assertLessEqual(loudness.integrated(after, RATE),
                             filters.TARGET_LUFS + filters.CLOSE_ENOUGH_LU)

    def test_every_try_starts_from_the_audio_as_it_came_in(self):
        """Limiting what was already limited would be two limiters."""
        _after, gains, given = self.tries(self.spiky())
        self.assertGreater(len(gains), 1)
        self.assertTrue(all(samples is given[0] for samples in given))
        self.assertEqual(gains, sorted(gains))

    def test_a_recording_with_room_above_it_goes_through_once(self):
        """Nothing for the limiter to do, so nothing to measure again: an
        hour of audio is not read twice to be told so."""
        with mock.patch.object(loudness, "integrated",
                               wraps=loudness.integrated) as measured:
            _after, gains, _given = self.tries(tone(20.0, -30.0, channels=2))
        self.assertEqual(len(gains), 1)
        self.assertEqual(measured.call_count, 1)        # to find the gain

    def test_the_limiter_is_only_pushed_so_far(self):
        """Clicks over near silence cannot be brought to -16 without being
        flattened. Left short, where the page shows it, and not crushed."""
        clicks = np.zeros((2, 10 * RATE), dtype=np.float32)
        clicks[:, ::RATE // 4] = 0.5
        clicks += (0.0005 * np.random.default_rng(1).standard_normal(
            clicks.shape)).astype(np.float32)
        after, gains, _given = self.tries(clicks)
        self.assertLessEqual(len(gains), filters.MOST_TRIES)
        self.assertLessEqual(max(gains) - gains[0],
                             filters.MOST_PUSH_DB + 1e-9)
        self.assertLess(loudness.integrated(after, RATE), filters.TARGET_LUFS)
        self.assertLessEqual(peak_db(after), filters.CEILING_DBFS + 0.1)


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
