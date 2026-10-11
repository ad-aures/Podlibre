"""
Laying an episode's clips end to end, as one file.

Nothing of Podlibre in here either: it is handed ``(path, start_ms)`` pairs
and writes a file. The arithmetic -- where a clip lands, how long the result
is, what happens when two overlap -- is the part worth testing without a show
file, and the part that is wrong by one sample until it is.

MP3 because that is what a podcast is, and pedalboard writes it, so this costs
no new dependency and no ffmpeg on the user's machine.
"""
from __future__ import annotations

import numpy as np


def _read(path: str, rate: int):
    """One clip's samples at *rate*, as ``(channels, frames)``."""
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        with handle.resampled_to(rate) as resampled:
            return resampled.read(resampled.frames)


def rate_of(path: str) -> int:
    """The sample rate of the first clip, which the mix is made at.

    Rather than a rate chosen here: re-sampling audio nobody asked to have
    re-sampled is a quiet loss, and the common case is one recording.
    """
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        return int(handle.samplerate)


def mix(pieces, *, rate: int, channels: int = 2):
    """``[(path, start_ms), …]`` as one array of samples.

    Clips are summed rather than laid over one another, so an overlap behaves
    the way an editor expects. The result is limited to the range a sample can
    hold: a sum of two loud clips clips the file otherwise, and a wrapped
    sample is the loudest noise a listener will hear all year.
    """
    if not pieces:
        return np.zeros((channels, 0), dtype=np.float32)

    read = []
    for path, start_ms in pieces:
        samples = _read(path, rate)
        if samples.shape[0] == 1 and channels > 1:
            samples = np.repeat(samples, channels, axis=0)
        elif samples.shape[0] > channels:
            samples = samples[:channels]
        read.append((samples, round(start_ms * rate / 1000)))

    length = max(start + samples.shape[1] for samples, start in read)
    out = np.zeros((channels, length), dtype=np.float32)
    for samples, start in read:
        out[:samples.shape[0], start:start + samples.shape[1]] += samples
    return np.clip(out, -1.0, 1.0)


def write(path: str, samples, rate: int) -> None:
    """Write the mix. The extension decides the format; we ask for MP3."""
    from pedalboard.io import AudioFile

    with AudioFile(path, "w", samplerate=rate,
                   num_channels=samples.shape[0]) as handle:
        handle.write(samples)
