"""What a passage of audio looks like: its level, its spectrum, its loudness.

Everything the page draws is worked out here first, from samples, with no
window anywhere near it. A meter that is computed where it is painted can
only be checked by looking at it; one that is an array can be checked
against a sine wave whose level is known.

The other reason is time. The page does not measure audio as it plays --
Podlibre's player does the playing and hands nothing back but a position --
so a passage is measured whole, once, at thirty readings a second, and the
page looks up the reading for wherever the player has got to. That makes the
needle exactly as accurate at the first frame as at the last, which a meter
chasing a stream never is.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import loudness

#: Readings per second. What a screen redraws at, near enough, and three
#: times what an eye can follow in a moving bar.
FPS = 30

#: Below this nothing is drawn, and nothing is distinguished: it is the
#: floor of a 16-bit file with some room under it.
FLOOR_DB = -90.0

#: How long a level meter averages over. Three hundred milliseconds is what
#: a VU meter's needle takes, and is why one reads speech as a level rather
#: than as a flicker.
RMS_SECONDS = 0.300

#: The window a spectrum is read from. Eighty-five milliseconds resolves a
#: voice's harmonics and still follows syllables.
SPECTRUM_SECONDS = 0.085

#: The ends of the spectrum's axis, and how many points are drawn along it.
#: Geometric, a little under eight to the octave: an ear hears in ratios,
#: and a linear axis spends half its width on the top octave, where a voice
#: has almost nothing.
LOW_HZ = 20.0
HIGH_HZ = 20000.0
BANDS = 76

#: What a Hann window spreads one pure tone over, in bins. A band's level is
#: the power of everything in it, and without dividing this out a tone reads
#: 1.8 dB above its own level -- the window's doing, not the sound's.
HANN_SPREAD = 1.5

#: How often the momentary loudness is read. Its window is 400 ms long, so
#: ten a second is already three quarters overlap.
LOUDNESS_FPS = 10

#: The block a true peak is searched in, and the factor it is oversampled
#: by. Four is what BS.1770 asks for.
PEAK_BLOCK = 32768
OVERSAMPLE = 4


#: More channels than this in the first dimension means the array is the
#: other way up. Not "more rows than columns": two channels of nothing at
#: all are two rows and no columns, and were being turned into no channels.
MOST_CHANNELS = 8


def channels(samples) -> np.ndarray:
    """*samples* as float32, shaped ``(channels, frames)``."""
    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim == 1:
        audio = audio[np.newaxis, :]
    if audio.shape[0] > MOST_CHANNELS >= audio.shape[1]:
        audio = audio.T
    return audio


def decibels(amplitude, floor: float = FLOOR_DB):
    """An amplitude as dBFS, with silence at *floor* rather than at minus
    infinity -- which no axis has a place for."""
    with np.errstate(divide="ignore"):
        return np.maximum(20 * np.log10(np.abs(amplitude)), floor)


def _starts(length: int, rate: int, fps: int) -> np.ndarray:
    """The sample each reading begins at. At least one, so the shortest
    passage still has a level."""
    count = max(1, int(np.ceil(length * fps / rate)))
    return (np.arange(count) * rate / fps).astype(np.int64)


def levels(samples, rate: int, fps: int = FPS):
    """``(peak, rms)``, each ``(readings, channels)`` in dBFS.

    The peak is the largest sample in each thirtieth of a second, which is
    what a peak meter shows. The RMS is averaged over the three hundred
    milliseconds *ending* there, so it lags the sound the way a needle
    does and never runs ahead of it.
    """
    audio = channels(samples)
    count, length = audio.shape
    starts = _starts(length, rate, fps)
    edges = np.append(starts, length)
    peak = np.zeros((len(starts), count), dtype=np.float32)
    square = np.zeros((len(starts), count), dtype=np.float64)
    if length:
        absolute = np.abs(audio)
        squared = audio.astype(np.float64) ** 2
        for channel in range(count):
            peak[:, channel] = np.maximum.reduceat(absolute[channel], starts)
            square[:, channel] = (np.add.reduceat(squared[channel], starts)
                                  / np.maximum(1, np.diff(edges)))
    across = max(1, int(round(RMS_SECONDS * fps)))
    padded = np.concatenate([np.zeros((across - 1, count)), square])
    running = np.cumsum(np.concatenate([np.zeros((1, count)), padded]), axis=0)
    mean = (running[across:] - running[:-across]) / across
    return decibels(peak), decibels(np.sqrt(np.maximum(mean, 0.0)))


def bands(rate: int, count: int = BANDS):
    """``(centres, low edges, high edges)`` in hertz, geometrically spaced.

    Up to 20 kHz or to this rate's Nyquist, whichever comes first: a 22 kHz
    recording has nothing above 11 kHz and an axis that pretends otherwise
    draws a cliff that is not in the sound.
    """
    top = min(HIGH_HZ, rate / 2)
    edges = LOW_HZ * (top / LOW_HZ) ** (np.arange(count + 1) / count)
    return np.sqrt(edges[:-1] * edges[1:]), edges[:-1], edges[1:]


def spectrum_window(rate: int) -> int:
    """Eighty-five milliseconds at this rate, as a power of two."""
    wanted = max(512.0, rate * SPECTRUM_SECONDS)
    return 1 << int(round(np.log2(wanted)))


def _banded(power: np.ndarray, rate: int, window: int,
            count: int) -> np.ndarray:
    """Per-bin power as per-band dB.

    A band's level is the **sum** of what is in it, the way an ear and
    every fractional-octave analyser adds it up. Bands are a constant ratio
    wide, so they hold more bins the higher they are, and summing is what
    makes sound with equal energy in every octave draw level. Speech falls
    away from that gently; a plot of single bins shows it as a cliff from
    top left to bottom right whatever the recording, and what differs
    between two recordings is lost in the slope.

    At the bottom of the axis the bands are narrower than a bin -- 20 Hz to
    22 Hz is a fifth of one at 48 kHz -- so there the level is read between
    the two bins either side, which is all an FFT this long can say about
    it, and is what keeps a mains hum standing up as a peak.
    """
    centres, low, high = bands(rate, count)
    spacing = rate / window
    first = np.ceil(low / spacing).astype(int)
    last = np.ceil(high / spacing).astype(int)
    last = np.minimum(last, power.shape[1])
    first = np.minimum(first, last)
    whole = last > first

    running = np.concatenate(
        [np.zeros((power.shape[0], 1)), np.cumsum(power, axis=1)], axis=1)
    out = np.empty((power.shape[0], count), dtype=np.float64)
    out[:, whole] = ((running[:, last[whole]] - running[:, first[whole]])
                     / HANN_SPREAD)

    at = centres[~whole] / spacing
    below = np.minimum(np.floor(at).astype(int), power.shape[1] - 2)
    share = at - below
    out[:, ~whole] = (power[:, below] * (1 - share)
                      + power[:, below + 1] * share)

    with np.errstate(divide="ignore"):
        level = 10 * np.log10(out)
    return np.maximum(level, FLOOR_DB).astype(np.float32)


def spectra(samples, rate: int, fps: int = FPS, count: int = BANDS):
    """``(centres in Hz, level in dB)``, the level ``(readings, bands)``.

    Of the channels summed to one: a spectrum is what the recording is made
    of, and left and right of a voice are made of the same thing.

    Scaled so that a full-scale sine reads 0 dB in the band that holds it,
    which is what makes the axis mean dBFS and lets it be drawn against the
    same numbers the meters use.
    """
    mono = channels(samples).mean(axis=0)
    window = spectrum_window(rate)
    shape = np.hanning(window).astype(np.float32)
    scale = (2.0 / shape.sum()) ** 2
    starts = _starts(len(mono), rate, fps)
    # A reading describes the sound *up to* its own moment, as the meters
    # do, so the window ends where the reading begins.
    padded = np.concatenate([np.zeros(window, dtype=np.float32), mono])
    reach = np.arange(window)
    out = np.empty((len(starts), count), dtype=np.float32)
    # In blocks: nine hundred windows of four thousand samples at once is
    # thirty megabytes this has no need to hold.
    for begin in range(0, len(starts), 128):
        some = starts[begin:begin + 128]
        frames = padded[some[:, None] + reach[None, :]] * shape
        power = np.abs(np.fft.rfft(frames, axis=1)) ** 2 * scale
        out[begin:begin + len(some)] = _banded(power, rate, window, count)
    return bands(rate, count)[0], out


def average(spectrum: np.ndarray) -> np.ndarray:
    """One spectrum for the whole passage: the mean power in each band.

    Of the power, not of the decibels. The mean of the decibels is dragged
    down by every pause, and reads a voice with gaps in it as a quiet voice.
    """
    power = 10 ** (spectrum.astype(np.float64) / 10)
    with np.errstate(divide="ignore"):
        return np.maximum(10 * np.log10(power.mean(axis=0)),
                          FLOOR_DB).astype(np.float32)


def momentary(samples, rate: int, fps: int = LOUDNESS_FPS) -> np.ndarray:
    """Momentary loudness in LUFS, one reading per *fps*.

    BS.1770's own 400 ms block, K-weighted, ending at each reading and not
    gated: this is the number that moves, for a meter, where
    :func:`loudness.integrated` is the one number for the whole passage.
    Silence reads as the floor.
    """
    audio = channels(samples).astype(np.float64)
    size = int(round(loudness.BLOCK_SECONDS * rate))
    starts = _starts(audio.shape[1], rate, fps)
    padded = np.concatenate([np.zeros((audio.shape[0], size)), audio], axis=1)
    gains = loudness.weighting(size, rate)
    scale = 1.0 / (size * size)
    out = np.empty(len(starts), dtype=np.float32)
    for index, start in enumerate(starts):
        spectrum = np.fft.rfft(padded[:, start:start + size], axis=1)
        energy = np.abs(spectrum) ** 2 * gains
        energy[:, 1:-1] *= 2
        summed = float(energy.sum() * scale)
        out[index] = (loudness.OFFSET + 10 * np.log10(summed)
                      if summed > 0 else FLOOR_DB)
    return np.maximum(out, FLOOR_DB)


def true_peak_dbfs(samples) -> float:
    """The highest point of the waveform *between* the samples, in dBFS.

    A file's samples are points on a curve, and the curve can rise above
    all of them: that is what clips when an encoder or a loudspeaker
    rebuilds it, and why a ceiling is given in dBTP. Found by rebuilding the
    curve at four times the rate, a block at a time, and keeping only the
    middle of each block -- the ends of a block are where the arithmetic
    that treats it as a loop is wrong.
    """
    audio = channels(samples).astype(np.float64)
    if audio.shape[1] == 0:
        return FLOOR_DB
    highest = float(np.max(np.abs(audio)))
    if highest == 0.0:
        return FLOOR_DB
    block, hop = PEAK_BLOCK, PEAK_BLOCK // 2
    quarter = block // 4
    padded = np.pad(audio, ((0, 0), (quarter, block)))
    for start in range(0, audio.shape[1] + quarter, hop):
        piece = padded[:, start:start + block]
        # Only where the samples themselves come near the top: a curve
        # cannot overshoot a block that never approaches it, and most of a
        # recording is nowhere near its own peak.
        if float(np.max(np.abs(piece[:, quarter:-quarter]))) < highest * 0.5:
            continue
        spectrum = np.fft.rfft(piece, axis=1)
        wide = np.zeros((piece.shape[0], block * OVERSAMPLE // 2 + 1),
                        dtype=np.complex128)
        wide[:, :spectrum.shape[1]] = spectrum
        rebuilt = np.fft.irfft(wide, n=block * OVERSAMPLE, axis=1) * OVERSAMPLE
        middle = rebuilt[:, quarter * OVERSAMPLE:-quarter * OVERSAMPLE]
        highest = max(highest, float(np.max(np.abs(middle))))
    return float(decibels(highest))


def envelope(samples, columns: int):
    """``(lowest, highest)`` per column, for drawing the passage as a wave.

    The two extremes rather than an average: a waveform drawn from averages
    is a ribbon that hides the very peaks somebody is looking at it to find.
    """
    mono = channels(samples).mean(axis=0)
    columns = max(1, min(int(columns), max(1, len(mono))))
    if len(mono) == 0:
        return np.zeros(columns, np.float32), np.zeros(columns, np.float32)
    starts = (np.arange(columns) * len(mono) / columns).astype(np.int64)
    return (np.minimum.reduceat(mono, starts).astype(np.float32),
            np.maximum.reduceat(mono, starts).astype(np.float32))


def reduction(before, after, rate: int, fps: int = FPS,
              makeup_db: float = 0.0) -> np.ndarray:
    """How far the compressor turned the sound down, per reading, in dB.

    Never above zero: what a compressor adds back is its make-up gain, a
    constant, and is taken off here so that the needle shows the part that
    follows the voice. Where there is nothing to measure -- a pause -- it
    reads zero, because a compressor does nothing to silence and the ratio
    of two noise floors is not a gain anybody applied.
    """
    _peak, was = levels(before, rate, fps)
    _peak, now = levels(after, rate, fps)
    was, now = was.max(axis=1), now.max(axis=1)
    count = min(len(was), len(now))
    change = now[:count] - was[:count] - makeup_db
    change[was[:count] < -70.0] = 0.0
    return np.minimum(change, 0.0).astype(np.float32)


@dataclass(frozen=True)
class Side:
    """One rendering of a passage -- as recorded, or as filtered -- measured.

    The arrays are indexed by reading: ``peak[n]`` is the level a thirtieth
    of a second times *n* into the passage.
    """

    peak: np.ndarray            # (readings, channels) dBFS
    rms: np.ndarray             # (readings, channels) dBFS
    spectrum: np.ndarray        # (readings, bands) dB
    mean_spectrum: np.ndarray   # (bands,) dB
    momentary: np.ndarray       # (loudness readings,) LUFS
    low: np.ndarray             # (columns,) the wave's lower edge
    high: np.ndarray            # (columns,) and its upper
    #: Integrated loudness in LUFS, or None where there is none to measure.
    lufs: float | None
    true_peak: float            # dBTP
    floor: float                # dBFS, what is left when nobody speaks


#: How many columns the wave is kept at. More than any strip is pixels wide,
#: so it is drawn down from, never up.
COLUMNS = 1200


def measure(samples, rate: int) -> Side:
    """Everything the page draws about one rendering."""
    from . import filters

    peak, rms = levels(samples, rate)
    _centres, spectrum = spectra(samples, rate)
    low, high = envelope(samples, COLUMNS)
    floor = filters.noise_floor_dbfs(samples, rate)
    return Side(peak=peak, rms=rms, spectrum=spectrum,
                mean_spectrum=average(spectrum),
                momentary=momentary(samples, rate),
                low=low, high=high,
                lufs=loudness.integrated(samples, rate),
                true_peak=true_peak_dbfs(samples),
                floor=float(max(floor, FLOOR_DB)))


@dataclass(frozen=True)
class Analysis:
    """A passage before and after the filters, measured the same way."""

    rate: int
    seconds: float
    #: The frequency each column of a spectrum stands for.
    centres: np.ndarray
    before: Side
    after: Side
    #: What the compressor took off, per reading, or None when it is off.
    reduction: np.ndarray | None = None
    #: What it was fed, per reading, in dBFS: where the dot sits on its
    #: curve. None with :attr:`reduction`.
    fed: np.ndarray | None = None

    @property
    def readings(self) -> int:
        return len(self.after.peak)

    def reading_at(self, ms: float) -> int:
        """Which reading describes the sound *ms* into the passage."""
        return int(min(max(0, round(ms * FPS / 1000.0)), self.readings - 1))

    def loudness_at(self, ms: float) -> int:
        return int(min(max(0, round(ms * LOUDNESS_FPS / 1000.0)),
                       len(self.after.momentary) - 1))


def analyse(before, after, rate: int, compressor=None,
            makeup_db: float = 0.0) -> Analysis:
    """Measure a passage as it was and as the filters left it.

    *compressor* is ``(what it was fed, what it gave back)``, from the tap
    in :func:`chain.process`, when it ran.
    """
    audio = channels(before)
    taken, fed = None, None
    if compressor is not None:
        taken = reduction(compressor[0], compressor[1], rate,
                          makeup_db=makeup_db)
        fed = levels(compressor[0], rate)[1].max(axis=1)
    return Analysis(rate=rate, seconds=audio.shape[1] / rate,
                    centres=bands(rate)[0],
                    before=measure(audio, rate), after=measure(after, rate),
                    reduction=taken, fed=fed)
