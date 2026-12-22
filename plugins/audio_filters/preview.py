"""Hearing what the filters would do, before they do it.

Applying the filters writes a copy of the whole episode. That is the right
thing to do once, and the wrong way to find out whether twelve decibels of
noise reduction is too much: an hour of audio processed to hear ten seconds
of it, then processed again for nine decibels.

So a passage -- half a minute -- is read out of the recording, run through
the same chain the step runs, measured, and written to a scratch file that
Podlibre's own player plays. Nothing in the show is touched: no clip is
pointed anywhere, no file is written beside the recording.

**What a preview cannot know.** The two filters that set a level work from
a measurement of all the audio they are given, and here they are given
thirty seconds. A quiet passage previewed alone is brought up to the target
as if it were the whole episode; in the real pass it is brought up by what
the *episode* needs. The preview is true to what the filters do to the
sound, and approximate about how loud this passage ends up among the rest.

Nothing here is drawn. It takes a path and gives back files and numbers, so
it runs on a worker thread and can be tested without a window.
"""
from __future__ import annotations

import atexit
import itertools
import os
import shutil
import tempfile
from dataclasses import dataclass

from . import chain

#: How much is rendered. Long enough to hold a loud moment and a quiet one,
#: which is what a compressor has to be judged on; short enough to render
#: in the time it takes to look up from the dial.
LENGTH_MS = 30_000

_folder = None
_numbers = itertools.count(1)


def folder() -> str:
    """Where the scratch files go: a temporary folder of this run's own.

    Not in the show -- a preview is not part of the podcast, and a folder
    somebody copies to another machine should not carry thirty seconds of
    every setting they tried. Removed when Podlibre exits.
    """
    global _folder
    if _folder is None or not os.path.isdir(_folder):
        _folder = tempfile.mkdtemp(prefix="podlibre-preview-")
        atexit.register(shutil.rmtree, _folder, ignore_errors=True)
    return _folder


@dataclass(frozen=True)
class Rendering:
    """One passage, as recorded and as filtered, on disk and measured."""

    #: Where in the episode it begins, and how long it turned out to be.
    start_ms: int
    length_ms: int
    #: The two files, both the same length, so one can be swapped for the
    #: other mid-word.
    original: str
    filtered: str
    analysis: object
    #: The settings it was rendered with, to tell a current one from a
    #: stale one.
    values: dict

    def forget(self) -> None:
        """Delete the two files. They are scratch, and each is megabytes."""
        for path in (self.original, self.filtered):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except PermissionError:
                # Windows will not delete a file the player still has open.
                # The folder goes when Podlibre exits, and this file with it.
                pass


def locate(clips, at_ms: int):
    """``(clip, ms into it)`` for a point in the whole episode.

    *clips* are the show's, in the order they play. A point past the end is
    the end of the last one; an episode with no clips has no such point.
    """
    if not clips:
        return None, 0
    at_ms = max(0, int(at_ms))
    for index, clip in enumerate(clips):
        if at_ms < clip.duration_ms or index == len(clips) - 1:
            return clip, min(at_ms, max(0, clip.duration_ms))
        at_ms -= clip.duration_ms
    return clips[-1], 0


def render(path: str, offset_ms: int, values: dict, *, start_ms: int = 0,
           length_ms: int = LENGTH_MS, stopped=None) -> Rendering | None:
    """Filter one passage of *path* and measure it both ways.

    *path* is the recording, not a filtered copy of it: the step always
    starts from the original, and a preview that started from last time's
    result would be previewing something the step never does.

    *stopped* is asked between the stages and None is given back if it says
    yes, with nothing left on disk. A passage that turns out to be empty --
    the point was at the very end of the file -- is None too.
    """
    from . import filters, metering

    stopped = stopped or (lambda: False)
    samples, rate = filters.read_part(path, offset_ms, length_ms)
    audio = metering.channels(samples)
    if audio.shape[1] == 0 or stopped():
        return None

    taps = {}
    after = chain.process(
        audio, rate, values,
        tap=lambda which, was, now: taps.__setitem__(which, (was, now)))
    if stopped():
        return None
    after = metering.channels(after)

    analysis = metering.analyse(
        audio, after, rate, compressor=taps.get("compress"),
        makeup_db=values["compress"]["makeup_db"])
    if stopped():
        return None

    number = next(_numbers)
    original = os.path.join(folder(), f"{number:04d}-original.wav")
    filtered = os.path.join(folder(), f"{number:04d}-filtered.wav")
    filters.write(original, audio, rate)
    filters.write(filtered, after, rate)
    return Rendering(start_ms=int(start_ms),
                     length_ms=int(audio.shape[1] * 1000 / rate),
                     original=original, filtered=filtered,
                     analysis=analysis, values=values)
