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


#: How much audio is read or written between two reports, in frames: about
#: four seconds at 48 kHz. Small enough that a percentage moves while a long
#: episode is encoded and that Stop is answered within a few hundred
#: milliseconds, large enough that the reporting costs nothing measurable.
BLOCK = 1 << 18


def _read(path: str, rate: int, progress=None, already: int = 0):
    """One clip's samples at *rate*, as ``(channels, frames)``.

    Read a block at a time when somebody is watching, into an array of the
    final size: an hour of stereo is 1.2 GB, so collecting blocks and joining
    them at the end would hold two copies of it to report a percentage.

    *already* is how many frames earlier clips reported, because *progress*
    is told the whole mix's count rather than this clip's. Nothing when
    *progress* says to stop.
    """
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        with handle.resampled_to(rate) as resampled:
            if progress is None:
                return resampled.read(resampled.frames)
            samples = np.zeros((resampled.num_channels, resampled.frames),
                               dtype=np.float32)
            at = 0
            while at < samples.shape[1]:
                block = resampled.read(min(BLOCK, samples.shape[1] - at))
                frames = block.shape[1]
                if not frames:
                    # Fewer frames than the header promised. What arrived is
                    # the clip; a tail of silence is not.
                    samples = samples[:, :at]
                    break
                samples[:, at:at + frames] = block
                at += frames
                if not progress(already + at):
                    return None
            return samples


#: The fastest an MP3 can be. A field recorder writes 96 kHz.
FASTEST = 48000


def rate_of(path: str) -> int:
    """The sample rate of the first clip, which the mix is made at.

    Rather than a rate chosen here: re-sampling audio nobody asked to have
    re-sampled is a quiet loss, and the common case is one recording. Brought
    down only when it is more than an MP3 can hold.
    """
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        rate = int(handle.samplerate)
    if rate <= FASTEST:
        return rate
    # A whole division where there is one: 88.2 kHz halves to 44.1.
    return 44100 if rate % 44100 == 0 else FASTEST


def mix(pieces, *, rate: int, channels: int = 2, progress=None):
    """``[(path, start_ms), …]`` as one array of samples.

    Clips are summed rather than laid over one another, so an overlap behaves
    the way an editor expects. The result is limited to the range a sample can
    hold: a sum of two loud clips clips the file otherwise, and a wrapped
    sample is the loudest noise a listener will hear all year.

    *progress* is called with the number of frames read so far and says
    whether to carry on, so a caller can draw a percentage and answer Stop
    in the middle of an hour of audio. It gives back nothing when told to
    stop: half a mix is not a mix.
    """
    if not pieces:
        return np.zeros((channels, 0), dtype=np.float32)

    read = []
    frames_read = 0
    for path, start_ms in pieces:
        samples = _read(path, rate, progress, frames_read)
        if samples is None:
            return None
        frames_read += samples.shape[1]
        if samples.shape[0] == 1 and channels > 1:
            samples = np.repeat(samples, channels, axis=0)
        elif samples.shape[0] > channels:
            samples = samples[:channels]
        read.append((samples, round(start_ms * rate / 1000)))

    length = max(start + samples.shape[1] for samples, start in read)
    out = np.zeros((channels, length), dtype=np.float32)
    for samples, start in read:
        out[:samples.shape[0], start:start + samples.shape[1]] += samples
    # In place: an hour of stereo is 1.2 GB, and `np.clip` allocates a second
    # one while every decoded clip is still in `read`.
    np.clip(out, -1.0, 1.0, out=out)
    return out


def write(path: str, samples, rate: int, progress=None) -> bool:
    """Write the mix. The extension decides the format; we ask for MP3.

    *progress* is called with the number of frames written so far and says
    whether to carry on; it is told often enough to draw a percentage, since
    encoding is the long half of laying an episode out -- 22 seconds against
    6 for reading, on a 56-minute MP3.

    Gives back whether it wrote the whole mix. The file a stopped write
    leaves behind is a partial one, and the caller is expected to take it
    away: a short MP3 that looks like an export is worse than no export.
    """
    from pedalboard.io import AudioFile

    with AudioFile(path, "w", samplerate=rate,
                   num_channels=samples.shape[0]) as handle:
        if progress is None:
            handle.write(samples)
            return True
        at = 0
        while at < samples.shape[1]:
            block = samples[:, at:at + BLOCK]
            handle.write(block)
            at += block.shape[1]
            if not progress(at):
                return False
    return True
