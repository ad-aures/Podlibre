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
#:
#: It is a ceiling rather than the threshold itself: the gate is set from the
#: noise this recording actually has, and a fixed -40 dBFS did nothing at all
#: to a room with a fan in it -- which is the recording somebody reaches for
#: this step to fix.
GATE_DB = -40.0

#: How far above the measured floor the gate sits. Twelve decibels is clear
#: of the floor's own peaks and far below speech, which stands thirty to
#: forty-five decibels above it.
GATE_HEADROOM_DB = 12.0

#: How near the target the loudness has to land before the gain is left
#: alone: a tenth of a unit, which is what the EBU asks a meter to be within.
CLOSE_ENOUGH_LU = 0.1

#: How many times the gain may be tried. Each try is the whole episode
#: through the limiter again -- about half a minute for an hour of audio --
#: so this is a bound on waiting as much as on arithmetic. Three is what a
#: recording with sharp peaks takes; five leaves room.
MOST_TRIES = 5

#: How far past the measured gain the limiter may be pushed to make up what
#: it took back, in decibels. Up to here it is shaving consonants; much
#: further and it is holding the whole programme down, which is heard as
#: pumping. A recording that would need more is left short of the target,
#: where the page shows it, rather than crushed to reach it.
MOST_PUSH_DB = 6.0

#: How quickly the compressor takes hold and lets go, in milliseconds.
#: Five is inside a consonant, so a plosive is caught rather than let through
#: and then squashed; a hundred is the length of a syllable, which is what
#: makes the release follow the speech rather than pump against it.
ATTACK_MS = 5.0
RELEASE_MS = 100.0

#: How far the steady background is pushed down by the spectral stage.
#: Not to silence: a bed of very quiet hiss is what a recording sounds like,
#: and a passage cut to digital black between words is the one artefact every
#: listener notices. Fourteen decibels is most of the way and still sounds
#: like a room.
NOISE_DOWN_DB = 14.0

#: How far above the measured background a bin has to be to count as sound.
#: It reads large because of what it multiplies: the measurement is the mean
#: of each bin's quiet fifth, which sits about 2.9 times below that bin's own
#: average, so six puts the line at roughly twice the average noise. Twice,
#: rather than at it, because noise is noisy: a line drawn at the average
#: leaves the louder half of it behind, and what is left chirps -- the
#: "musical noise" that gives spectral subtraction its bad name.
NOISE_OVER = 6.0

#: How long the window the spectrum is measured over is, in seconds. Forty
#: three milliseconds is long enough to resolve the harmonics of a voice and
#: short enough that a plosive is not smeared over the words either side of
#: it. In seconds rather than samples because a recording is whatever rate it
#: was made at: 2048 samples is 43 ms at 48 kHz and 93 ms at 22 kHz, and the
#: second of those smears every consonant in the file.
WINDOW_SECONDS = 0.043

#: How many windows cover each sample. Four is the overlap a Hann window
#: needs to add back up to what it started as.
OVERLAP = 4

#: How far the mask is smoothed before it is applied: three bins across the
#: spectrum, five frames along the recording. Wider changes nothing
#: measurable -- it was tried at nine by twenty-five -- and costs the short
#: sounds, a plosive being ten milliseconds of broadband nothing-in-
#: particular that looks like background to any measurement.
SMOOTH_BINS = 3
SMOOTH_FRAMES = 5

#: How many frames are held at once. The whole of an hour's spectrum is a
#: gigabyte and a half; this is eleven seconds of it.
BLOCK = 1024

#: The frames the noise is measured from: the quietest tenth of the
#: recording, which in speech is the gaps between words. Measured rather
#: than asked for, because nobody can tell you the spectrum of their own fan.
QUIETEST = 0.10

#: The share of each frequency's own history that counts as background.
#: A fifth, read bin by bin: speech moves about the spectrum, so even where
#: the talking never stops, most of the time any one frequency holds nothing
#: but the room.
QUIETEST_PER_BIN = 0.20


def _as_board_input(samples) -> np.ndarray:
    """pedalboard wants float32 shaped (channels, frames)."""
    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim == 1:
        audio = audio[np.newaxis, :]
    if audio.shape[0] > audio.shape[1]:
        audio = audio.T
    return audio


def window_for(rate: int) -> int:
    """How many samples 43 ms is at this rate, as a power of two.

    A power of two because that is what an FFT is quick at, and the rounding
    costs a few milliseconds of a figure that was never exact.
    """
    wanted = max(256.0, rate * WINDOW_SECONDS)
    return 1 << int(round(np.log2(wanted)))


def noise_floor_dbfs(samples, rate: int, window: int | None = None,
                     hop: int | None = None,
                     quietest: float = QUIETEST) -> float:
    """How loud this recording is when nobody is speaking, in dBFS.

    The quietest tenth of it, measured in windows rather than over the whole
    file: an average over a recording is an average of speech, and what the
    filters need to know is what is left when the speech stops.

    ``-inf`` for digital silence, and for audio too short to have a quiet
    tenth -- both mean "nothing to measure" to every caller here.
    """
    window = window or window_for(rate)
    hop = hop or window // OVERLAP
    audio = _as_board_input(samples)
    mono = audio.mean(axis=0)
    if mono.size < window:
        return -np.inf
    frames = _frames(mono, window, hop)
    power = np.mean(frames.astype(np.float64) ** 2, axis=1)
    kept = max(1, int(len(power) * quietest))
    floor = float(np.mean(np.sort(power)[:kept]))
    return 10 * np.log10(floor) if floor > 0 else -np.inf


def _frames(mono: np.ndarray, window: int, hop: int) -> np.ndarray:
    """*mono* as overlapping windows, without copying it.

    A view rather than an array: an hour of audio cut into 43 ms windows
    four times over is four copies of the hour.
    """
    count = 1 + (len(mono) - window) // hop
    return np.lib.stride_tricks.as_strided(
        mono, shape=(count, window),
        strides=(mono.strides[0] * hop, mono.strides[0]))


def _noise_spectrum(frames: np.ndarray, shape: np.ndarray) -> np.ndarray:
    """One level per frequency: what this room sounds like, bin by bin.

    Read from the quiet fifth of *each bin's own* history rather than from
    the quietest frames of the recording. A frequency a voice uses is one a
    voice leaves alone most of the time -- speech moves about the spectrum,
    syllable by syllable -- so the low end of a bin's own range is the
    background in that bin even where the talking never stops. Picking whole
    frames instead needs the recording to have silences in it, and a
    recording with none had its voice measured as the noise and then
    subtracted from itself.

    The mean of the quiet fifth, not the single lowest: one frame is a
    sample of a random process and the lowest of a thousand samples is an
    outlier, which would put the threshold under the noise and leave it all
    behind.
    """
    # In blocks, because the whole spectrum of an hour does not fit in
    # memory: each block offers its own quiet fifth and the quietest of
    # those is what the recording is measured from.
    low = []
    for start in range(0, len(frames), BLOCK):
        spectra = np.abs(np.fft.rfft(frames[start:start + BLOCK] * shape,
                                     axis=1))
        take = max(1, int(spectra.shape[0] * QUIETEST_PER_BIN))
        low.append(np.sort(spectra, axis=0)[:take])
    offered = np.concatenate(low, axis=0)
    kept = max(1, min(int(len(frames) * QUIETEST_PER_BIN), len(offered)))
    return np.mean(np.sort(offered, axis=0)[:kept], axis=0)


def _box(values: np.ndarray, across: int, axis: int) -> np.ndarray:
    """A moving average *across* cells wide, along *axis*.

    The mask is smoothed before it is applied. An unsmoothed one turns a bin
    on and off between neighbouring frames, and that flicker is audible as
    the chirping -- "musical noise" -- that makes a denoiser sound worse than
    the noise it removed.
    """
    if across <= 1:
        return values
    pad = [(0, 0)] * values.ndim
    pad[axis] = (across // 2, across - 1 - across // 2)
    padded = np.pad(values, pad, mode="edge")
    running = np.cumsum(padded, axis=axis, dtype=np.float64)
    nothing = np.zeros_like(np.take(running, [0], axis=axis))
    running = np.concatenate([nothing, running], axis=axis)
    wide = values.shape[axis]
    ahead = np.take(running, np.arange(across, across + wide), axis=axis)
    behind = np.take(running, np.arange(0, wide), axis=axis)
    return ((ahead - behind) / across).astype(values.dtype)


def spectral_denoise(samples, rate: int, *,
                     reduction_db: float = NOISE_DOWN_DB,
                     over: float = NOISE_OVER, window: int | None = None,
                     hop: int | None = None) -> np.ndarray:
    """Attenuate the steady background, including underneath the speech.

    A gate can only act between words: it is one number for the whole
    spectrum, so while somebody is talking the hiss under their voice is
    passed with it. This measures what the room sounds like when nobody is
    speaking -- one level per frequency -- and turns down the bins that hold
    nothing louder than that, which works through speech as well as between
    it.

    What it is not is a learned model of voice and not-voice. A bin that
    holds only background is quietened by *reduction_db* and no more, so the
    worst it can do to a misjudged sound is make it quieter; it cannot invent
    one that was never there.

    The limit of measuring the background rather than being handed it: a
    sound that holds one frequency for the whole recording is what a hum is,
    and nothing in the signal tells the two apart. It goes, which is right
    for a hum and is why this is a filter for speech rather than for music.

    Audio shorter than one window is returned as it came: there is nothing
    to measure and nothing to subtract.
    """
    window = window or window_for(rate)
    hop = hop or window // OVERLAP
    audio = _as_board_input(samples)
    if audio.shape[1] < window:
        return audio
    out = np.empty_like(audio)
    for channel in range(audio.shape[0]):
        out[channel] = _denoise(np.ascontiguousarray(audio[channel]),
                                reduction_db, over, window, hop)
    return out


def _denoise(mono: np.ndarray, reduction_db: float, over: float,
             window: int, hop: int) -> np.ndarray:
    """One channel, in blocks, so an hour of audio fits in memory.

    The signal is padded by a window at each end before it is cut up. A Hann
    window is zero at its own edges, so without the padding the first and
    last forty milliseconds of the recording are divided by almost nothing
    and come back as noise; with it, every real sample is covered by four
    windows that add up to the same figure, and what the filter leaves alone
    it returns untouched to the last bit.
    """
    shape = np.hanning(window).astype(np.float32)
    spare = (hop - (len(mono) + window) % hop) % hop
    padded = np.concatenate([
        np.zeros(window, dtype=np.float32),
        np.asarray(mono, dtype=np.float32),
        np.zeros(window + spare, dtype=np.float32)])
    frames = _frames(padded, window, hop)
    noise = _noise_spectrum(frames, shape) * over

    floor = 10 ** (-abs(reduction_db) / 20)
    out = np.zeros(len(padded), dtype=np.float32)
    # Frames either side of each block, for the smoothing to look at and the
    # block itself to discard: without them the mask steps at every seam.
    edge = 4
    apart = window // hop
    for start in range(0, len(frames), BLOCK):
        stop = min(start + BLOCK, len(frames))
        first, last = max(0, start - edge), min(len(frames), stop + edge)
        spectra = np.fft.rfft(frames[first:last] * shape, axis=1)
        mask = (np.abs(spectra) > noise).astype(np.float32)
        mask = _box(_box(mask, SMOOTH_BINS, axis=1), SMOOTH_FRAMES, axis=0)
        gain = floor + (1.0 - floor) * mask
        kept = np.fft.irfft(
            spectra[start - first:stop - first]
            * gain[start - first:stop - first], n=window, axis=1) * shape
        # Four passes rather than a loop over every frame: at this overlap
        # every fourth frame starts exactly where the one before it ended,
        # so each pass is one contiguous stretch of untouched ground and
        # numpy lays it down in a single addition.
        for phase in range(apart):
            rows = kept[phase::apart]
            if not rows.size:
                continue
            at = (start + phase) * hop
            laid = np.ascontiguousarray(rows).reshape(-1)
            room = min(len(out) - at, laid.size)
            out[at:at + room] += laid[:room]

    _level(out, shape, hop)
    return out[window:window + len(mono)]


def _level(out: np.ndarray, shape: np.ndarray, hop: int) -> None:
    """Divide out the windows, in place.

    Four Hann windows a quarter apart add up to the same figure at every
    sample -- a figure that repeats every hop, so it is worked out once and
    tiled rather than accumulated into an array as long as the audio, which
    for an hour would be a gigabyte spent on 512 numbers.
    """
    window = len(shape)
    squared = shape.astype(np.float64) ** 2
    steady = squared.reshape(window // hop, hop).sum(axis=0)
    tile = np.tile(steady, max(1, 4096 // (window // hop))).astype(np.float32)
    at = 0
    while at < len(out):
        room = min(len(tile), len(out) - at)
        out[at:at + room] /= tile[:room]
        at += room


def reduce_noise(samples, rate: int, *, threshold_db: float | None = None,
                 ratio: float = 4.0,
                 reduction_db: float = NOISE_DOWN_DB,
                 highpass_hz: float = RUMBLE_HZ) -> np.ndarray:
    """Take the room out from under the words, then close the gaps.

    Three stages, in the order they have to go in. A high-pass first, because
    rumble is the loudest thing either of the others would otherwise have to
    make a decision about. Then :func:`spectral_denoise`, which is the one
    that works *through* speech. Then a gate, which takes what is left in the
    gaps the rest of the way down.

    The gate's threshold is measured rather than fixed. At a constant -40
    dBFS it did nothing whatever to a recording with a fan in it -- the hiss
    sat above the threshold, so the gate stood open from the first word to
    the last -- which is exactly the recording somebody opens this step for.
    It is set from this recording's own floor, and never higher than
    :data:`GATE_DB`, so a loud room cannot push it up into the speech.

    *highpass_hz* is where the rumble stops and the voice starts. Eighty
    suits most voices; a deep one wants it lower, and a recording made beside
    a road wants it higher and gives up a little chest to get it.
    """
    from pedalboard import HighpassFilter, NoiseGate, Pedalboard

    audio = _as_board_input(samples)
    board = Pedalboard([
        HighpassFilter(cutoff_frequency_hz=highpass_hz),
        HighpassFilter(cutoff_frequency_hz=highpass_hz),
    ])
    audio = board(audio, rate)
    # Measured before the spectral stage, not after. The point of the gate
    # now is to close the gaps completely, and a threshold set against what
    # is left after the subtraction sits in the middle of that residue: the
    # gate then opens and closes on the noise's own fluctuations, which is
    # the pumping a listener hears as "over-processed". Set against the
    # floor the recording came in with, it has speech far above it and the
    # treated gaps far below, so it moves at word edges and nowhere else.
    if threshold_db is None:
        floor = noise_floor_dbfs(audio, rate)
        threshold_db = (GATE_DB if floor == -np.inf
                        else min(GATE_DB, floor + GATE_HEADROOM_DB))
    audio = spectral_denoise(audio, rate, reduction_db=reduction_db)

    gate = Pedalboard([
        NoiseGate(threshold_db=threshold_db, ratio=ratio,
                  attack_ms=1.0, release_ms=120.0),
    ])
    return gate(audio, rate)


def compress(samples, rate: int, *, threshold_db: float = -18.0,
             ratio: float = 3.0, attack_ms: float = ATTACK_MS,
             release_ms: float = RELEASE_MS,
             makeup_db: float = 0.0) -> np.ndarray:
    """Even out the difference between a shout and an aside.

    Gentle by the standards of music: speech that has been compressed hard is
    exhausting over an hour, and a podcast is an hour. 3:1 at -18 dBFS narrows
    the range without the result sounding processed.

    *makeup_db* gives back the level the compressor took. It is followed by
    the same brickwall limiter every other gain here is followed by, because
    gain after a compressor is how a recording that never clipped is made to:
    the loud parts were turned down by a ratio, and the make-up turns them
    back up by a constant.
    """
    from pedalboard import BrickwallLimiter, Compressor, Gain, Pedalboard

    stages = [Compressor(threshold_db=threshold_db, ratio=ratio,
                         attack_ms=attack_ms, release_ms=release_ms)]
    if makeup_db:
        stages += [Gain(gain_db=makeup_db),
                   BrickwallLimiter(ceiling_db=CEILING_DBFS, release_ms=100.0,
                                    true_peak=True)]
    return Pedalboard(stages)(_as_board_input(samples), rate)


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


def _levelled(audio, rate: int, gain_db: float, ceiling_dbfs: float):
    """*audio* with *gain_db* applied and held under the ceiling."""
    from pedalboard import BrickwallLimiter, Gain, Pedalboard

    board = Pedalboard([
        Gain(gain_db=gain_db),
        BrickwallLimiter(ceiling_db=ceiling_dbfs, release_ms=100.0,
                         true_peak=True),
    ])
    return board(audio, rate)


def normalise_loudness(samples, rate: int, *, target_lufs: float = TARGET_LUFS,
                       ceiling_dbfs: float = CEILING_DBFS) -> np.ndarray:
    """Bring the whole episode to the loudness hosts expect.

    The measurement is gated, so pauses do not drag it down -- see
    :mod:`loudness`. A limiter follows the gain, because a quiet recording
    brought up by twelve decibels would otherwise clip on its loudest consonant
    and no amount of care in the measurement would save it.

    The limiter takes some of that gain back, and how much depends on the
    recording: nothing from one with room above it, most of two units from
    one with sharp peaks, which came out at -17.7 LUFS for a target of -16.
    So the result is measured again and the gain raised by what is missing,
    until it lands or :data:`MOST_PUSH_DB` says to stop. Every try starts
    from the audio as it came in: limiting what was already limited would be
    two limiters, and the second would be working on the first one's work.

    Audio with no measurable loudness -- silence, or shorter than one 400 ms
    block -- is returned untouched rather than being given the enormous gain
    that "very quiet" would imply.
    """
    audio = _as_board_input(samples)
    first = loudness.gain_towards(audio, rate, target_lufs)
    if first == 0.0:
        return audio

    after = _levelled(audio, rate, first, ceiling_dbfs)
    # With a decibel between its highest sample and the ceiling the limiter
    # had nothing to do, and measuring the episode again would only say so.
    # The decibel is for the peaks between samples, which it also holds.
    reach = float(np.max(np.abs(audio))) * 10 ** (first / 20)
    if reach <= 10 ** ((ceiling_dbfs - 1.0) / 20):
        return after

    gain, tried = first, []
    for _ in range(MOST_TRIES - 1):
        measured = loudness.integrated(after, rate)
        if measured is None:
            break
        missing = target_lufs - measured
        if missing <= CLOSE_ENOUGH_LU:
            break
        # What a decibel of gain is still worth, now that the limiter takes
        # part of each one back: read off the last two tries. It only gets
        # worth less as the gain goes up, so stepping by it falls short of
        # the target and never past it.
        worth = 1.0
        if tried:
            before_gain, before = tried[-1]
            worth = (measured - before) / (gain - before_gain)
        tried.append((gain, measured))
        pushed = min(gain + missing / min(max(worth, 0.25), 1.0),
                     first + MOST_PUSH_DB)
        if pushed <= gain:
            break
        gain = pushed
        after = _levelled(audio, rate, gain, ceiling_dbfs)
    return after


def read(path: str):
    """``(samples, rate)`` from any file pedalboard can decode."""
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        return handle.read(handle.frames), int(handle.samplerate)


def read_part(path: str, start_ms: int, length_ms: int):
    """``(samples, rate)`` for one passage of a file, and nothing else of it.

    For listening to what the filters would do before they do it: thirty
    seconds is enough to hear, and decoding the hour around it to get them
    is a wait before every try. Past the end, what is left is what comes
    back -- an empty array, at the very end.
    """
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        rate = int(handle.samplerate)
        start = min(max(0, int(start_ms * rate / 1000)), handle.frames)
        handle.seek(start)
        wanted = min(int(length_ms * rate / 1000), handle.frames - start)
        if wanted <= 0:
            # Asked for nothing, pedalboard takes it to mean the whole file
            # and refuses.
            return np.zeros((handle.num_channels, 0), dtype=np.float32), rate
        return handle.read(wanted), rate


def write(path: str, samples, rate: int) -> None:
    """Write samples beside the original, at the same rate."""
    from pedalboard.io import AudioFile

    audio = _as_board_input(samples)
    with AudioFile(path, "w", rate, audio.shape[0]) as handle:
        handle.write(audio)
