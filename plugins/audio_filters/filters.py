"""
The filters themselves: noise, dynamics and level.

Like :mod:`loudness`, this imports nothing from Podlibre. It takes samples and
gives back samples, so it can be tested against signals whose answer is known
rather than against a recording somebody has to listen to.

Every filter here is a thin arrangement of pedalboard's, which is where the
actual signal processing lives. What this module adds is the part that is
specific to speech and easy to get wrong: sensible defaults, the order the
stages go in, and refusing to do something destructive when the input is not
what the caller thinks it is.
"""
from __future__ import annotations

import numpy as np

from . import loudness

# pedalboard is imported inside the functions that use it, not here. The loader
# imports every module of a plugin directory at startup, so a module-level
# import of a large native extension is paid by every launch -- including the
# launches where nobody touches audio.

#: What podcast hosts expect. Apple and Spotify both aim at -16 LUFS for
#: stereo; the Podcast Standards Project says -16 too, and -19 for mono.
TARGET_LUFS = -16.0

#: A limiter sits after any gain so that raising a quiet recording cannot clip
#: it. -1 dBFS rather than 0 because lossy encoders overshoot, and a file that
#: peaks at exactly 0 comes out of an MP3 encoder clipped.
#:
#: It is pedalboard's BrickwallLimiter, not its Limiter. The latter is
#: described as loudness-maximising and adds makeup gain: putting it after a
#: measured gain overshot the target by 4.75 dB, which is the whole point of
#: measuring undone.
CEILING_DBFS = -1.0

#: Rumble is removed at 12 dB per octave, which is two of pedalboard's
#: first-order stages. One gives 6 dB per octave, which is 9 dB down at 30 Hz
#: -- audible, and not enough to stop a gate having to decide about it.
RUMBLE_HZ = 80.0

#: Above the noise floor of an ordinary room recording and well below speech.
#: A gate measures level, not RMS, and broadband hiss peaks about 13 dB above
#: its RMS, so a threshold set at the hiss's RMS never engages.
GATE_DB = -40.0


def _as_board_input(samples) -> np.ndarray:
    """pedalboard wants float32 shaped (channels, frames)."""
    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim == 1:
        audio = audio[np.newaxis, :]
    if audio.shape[0] > audio.shape[1]:
        audio = audio.T
    return audio


def reduce_noise(samples, rate: int, *, threshold_db: float = GATE_DB,
                 ratio: float = 4.0) -> np.ndarray:
    """Quieten what is left between words.

    A gate rather than spectral subtraction: a gate cannot invent artefacts in
    speech it misjudges, and on the hiss and hum a home recording actually has
    -- a fan, a laptop, a cheap preamp -- it is most of the benefit for none of
    the risk. A high-pass goes first because rumble is the loudest thing a gate
    would otherwise have to decide about.

    The default threshold is deliberately low. A gate set too high chews the
    ends off words, which is much worse than leaving some noise.
    """
    from pedalboard import HighpassFilter, NoiseGate, Pedalboard

    board = Pedalboard([
        HighpassFilter(cutoff_frequency_hz=RUMBLE_HZ),
        HighpassFilter(cutoff_frequency_hz=RUMBLE_HZ),
        NoiseGate(threshold_db=threshold_db, ratio=ratio,
                  attack_ms=1.0, release_ms=120.0),
    ])
    return board(_as_board_input(samples), rate)


def compress(samples, rate: int, *, threshold_db: float = -18.0,
             ratio: float = 3.0) -> np.ndarray:
    """Even out the difference between a shout and an aside.

    Gentle by the standards of music: speech that has been compressed hard is
    exhausting over an hour, and a podcast is an hour. 3:1 at -18 dBFS narrows
    the range without the result sounding processed.
    """
    from pedalboard import Compressor, Pedalboard

    board = Pedalboard([
        Compressor(threshold_db=threshold_db, ratio=ratio,
                   attack_ms=5.0, release_ms=100.0),
    ])
    return board(_as_board_input(samples), rate)


def normalise_peak(samples, *, ceiling_dbfs: float = CEILING_DBFS) -> np.ndarray:
    """Scale so the loudest sample sits at *ceiling_dbfs*.

    Not what a podcast should be published at -- that is loudness, below -- but
    what you want after editing, so nothing clips and there is headroom left.

    Silence is returned untouched: the gain that would bring a peak of zero up
    to the ceiling is infinite.
    """
    audio = np.asarray(samples, dtype=np.float32)
    peak = float(np.max(np.abs(audio), initial=0.0))
    if peak == 0:
        return audio
    return audio * (10 ** (ceiling_dbfs / 20) / peak)


def normalise_loudness(samples, rate: int, *, target_lufs: float = TARGET_LUFS,
                       ceiling_dbfs: float = CEILING_DBFS) -> np.ndarray:
    """Bring the whole episode to the loudness hosts expect.

    The measurement is gated, so pauses do not drag it down -- see
    :mod:`loudness`. A limiter follows the gain, because a quiet recording
    brought up by twelve decibels would otherwise clip on its loudest consonant
    and no amount of care in the measurement would save it.

    Audio with no measurable loudness -- silence, or shorter than one 400 ms
    block -- is returned untouched rather than being given the enormous gain
    that "very quiet" would imply.
    """
    from pedalboard import BrickwallLimiter, Gain, Pedalboard

    audio = _as_board_input(samples)
    gain_db = loudness.gain_towards(audio, rate, target_lufs)
    if gain_db == 0.0:
        return audio

    board = Pedalboard([
        Gain(gain_db=gain_db),
        BrickwallLimiter(ceiling_db=ceiling_dbfs, release_ms=100.0,
                         true_peak=True),
    ])
    return board(audio, rate)


def read(path: str):
    """``(samples, rate)`` from any file pedalboard can decode."""
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        return handle.read(handle.frames), int(handle.samplerate)


def write(path: str, samples, rate: int) -> None:
    """Write samples beside the original, at the same rate."""
    from pedalboard.io import AudioFile

    audio = _as_board_input(samples)
    with AudioFile(path, "w", rate, audio.shape[0]) as handle:
        handle.write(audio)
