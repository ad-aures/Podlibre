"""
Loudness, measured the way broadcasters and podcast hosts measure it.

ITU-R BS.1770-4: K-weight the signal, take the mean square over overlapping
400 ms blocks, throw away the quiet ones, and report the rest in LUFS. The
gating is the part that matters -- without it, silence between sentences drags
the number down and a podcast normalised on it comes out too loud.

This module imports nothing from Podlibre and knows nothing about shows. It
takes an array of samples and gives back numbers, which is why it can be tested
against the EBU's own conformance signals with no application around it.

**How the filtering is done, and why.** BS.1770 specifies two biquads: a high
shelf and a second-order high-pass. Applying a biquad in the time domain is a
sample-by-sample recursion, which in Python is far too slow for an hour of
audio, and the project has no SciPy. So each block is weighted in the frequency
domain instead: the standard's own coefficients are evaluated at the real
frequency of every bin, and Parseval's theorem gives the mean square of the
weighted block.

That is an approximation in one respect only -- it is a circular convolution
rather than a linear one, so the first few milliseconds of each block wrap
around. The K-weighting impulse response decays within about 10 ms and a block
is 400 ms, so the error is far below the 0.1 LU the EBU asks conformance to be
within, which the tests check directly.
"""
from __future__ import annotations

import numpy as np

#: The K-weighting filters, exactly as BS.1770-4 prints them for 48 kHz.
#:
#: Taken rather than derived. The standard also gives the analog prototype, and
#: deriving the coefficients from it by bilinear transform is a well-known
#: exercise -- but an error in that derivation produces a meter that is wrong by
#: a fraction of a decibel everywhere, which no listening test would catch and
#: which would be published into every episode. These numbers are checked
#: against the EBU's own conformance signal in the tests instead.
SHELF_B = np.array([1.53512485958697, -2.69169618940638, 1.19839281085285])
SHELF_A = np.array([1.0, -1.69065929318241, 0.73248077421585])
HIGHPASS_B = np.array([1.0, -2.0, 1.0])
HIGHPASS_A = np.array([1.0, -1.99004745483398, 0.99007225036621])

#: The rate those coefficients are for. Audio at another rate is weighted by
#: evaluating the same filters at the real frequency of each bin, which is what
#: resampling to 48 kHz first would amount to, without the resampling.
DESIGN_RATE = 48000

#: The standard's offset. It cancels the +0.698 dB the K-weighting has at
#: 1 kHz, which is why a full-scale 1 kHz tone reads 0 LUFS.
OFFSET = -0.691

#: Blocks are 400 ms with 75% overlap, which is what the gating is defined on.
BLOCK_SECONDS = 0.400
OVERLAP = 4

#: Anything below this is silence and is not measured at all.
ABSOLUTE_GATE = -70.0
#: And anything more than this far below the ungated average is a pause.
RELATIVE_GATE = -10.0


def weighting(bins: int, rate: int) -> np.ndarray:
    """|H(f)|² of the two stages together, at each bin of an rFFT.

    Squared because what is wanted is a power response: the mean square of the
    weighted signal, not the signal itself.

    Evaluated at each bin's real frequency, so a 44.1 kHz file is weighted by
    the same curve as a 48 kHz one. Above the design rate's Nyquist the filters
    say nothing, so those bins are dropped rather than being given a response
    that is an artefact of the design.
    """
    frequencies = np.fft.rfftfreq(bins, 1 / rate)
    z = np.exp(-2j * np.pi * frequencies / DESIGN_RATE)

    response = np.ones_like(z)
    for b, a in ((SHELF_B, SHELF_A), (HIGHPASS_B, HIGHPASS_A)):
        response = response * ((b[0] + b[1] * z + b[2] * z ** 2)
                               / (a[0] + a[1] * z + a[2] * z ** 2))
    power = np.abs(response) ** 2
    power[frequencies > DESIGN_RATE / 2] = 0.0
    return power


def _block_power(samples: np.ndarray, rate: int) -> np.ndarray:
    """Mean square of the K-weighted signal, per block, per channel.

    Returns ``(blocks, channels)``. Empty when the audio is shorter than one
    block, which is not a failure: a clip of 200 ms has no integrated loudness
    and saying so is better than inventing one.
    """
    samples = np.atleast_2d(samples)
    if samples.shape[0] > samples.shape[1]:          # (frames, channels)
        samples = samples.T

    size = int(round(BLOCK_SECONDS * rate))
    hop = size // OVERLAP
    channels, length = samples.shape
    if length < size:
        return np.empty((0, channels))

    starts = range(0, length - size + 1, hop)
    gains = weighting(size, rate)
    # Parseval: the mean square of the weighted block, without ever building
    # the weighted block itself.
    scale = 1.0 / (size * size)
    power = np.empty((len(list(starts)), channels))
    for index, start in enumerate(range(0, length - size + 1, hop)):
        spectrum = np.fft.rfft(samples[:, start:start + size], axis=1)
        energy = np.abs(spectrum) ** 2 * gains
        # Every bin but DC and Nyquist stands for a conjugate pair.
        energy[:, 1:-1] *= 2
        power[index] = energy.sum(axis=1) * scale
    return power


def integrated(samples, rate: int) -> float | None:
    """Integrated loudness in LUFS, gated as BS.1770 defines it.

    None when there is nothing to measure -- audio shorter than one block, or
    silence all the way through. A caller that treats that as "very quiet" and
    applies a huge gain is the failure this guards against.
    """
    power = _block_power(np.asarray(samples, dtype=np.float64), rate)
    if power.size == 0:
        return None

    # Channel weights: 1.0 for left, right and centre. Podlibre has no
    # surround, so there are no 1.41 channels to apply.
    summed = power.sum(axis=1)
    with np.errstate(divide="ignore"):
        blocks = OFFSET + 10 * np.log10(summed)

    loud = summed[blocks > ABSOLUTE_GATE]
    if loud.size == 0:
        return None

    threshold = OFFSET + 10 * np.log10(loud.mean()) + RELATIVE_GATE
    kept = summed[(blocks > ABSOLUTE_GATE) & (blocks > threshold)]
    if kept.size == 0:
        return None
    return float(OFFSET + 10 * np.log10(kept.mean()))


def gain_towards(samples, rate: int, target_lufs: float) -> float:
    """The gain in dB that would bring this audio to *target_lufs*.

    Zero when there is nothing to measure, so a caller that applies it blindly
    changes nothing rather than destroying the file.
    """
    measured = integrated(samples, rate)
    if measured is None:
        return 0.0
    return float(target_lufs - measured)


def peak_dbfs(samples) -> float:
    """The loudest sample, in dBFS. -inf for silence."""
    peak = float(np.max(np.abs(np.asarray(samples, dtype=np.float64)), initial=0.0))
    return -np.inf if peak == 0 else float(20 * np.log10(peak))
