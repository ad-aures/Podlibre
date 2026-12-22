"""Which filters there are, what each one takes, and running the ones that
are on.

The page draws from this, the preview and the step both run through it, and
the presets are written against it -- so what a dial can be turned to, what a
show file is allowed to hold and what the filter is finally handed are one
list rather than three that agree by being careful.

Nothing here is drawn and nothing here does signal processing. The first is
the page's, the second is :mod:`filters`'; this is the table between them.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Knob:
    """One number a filter takes, and what it is allowed to be.

    The bounds are the filter's, not the dial's: a ratio below 1 inverts
    a compressor and a target above -9 LUFS is louder than any host accepts,
    and a number nobody should enter should not be enterable.
    """

    key: str
    default: float
    low: float
    high: float
    step: float
    suffix: str = ""
    decimals: int = 1
    #: Whether the dial is geometric. A time or a ratio is heard that way:
    #: from one millisecond to two is as much of a change as from fifty to a
    #: hundred, and a dial that gives the first of those a hundredth of its
    #: travel cannot be set to either.
    log: bool = False


@dataclass(frozen=True)
class AFilter:
    """One filter: what to call it, what runs it, and what it takes."""

    id: str
    #: The function in :mod:`filters`.
    runs: str
    knobs: tuple = ()
    #: Whether it is on until somebody says otherwise.
    on: bool = True
    #: The one filter that does not want the sample rate.
    wants_rate: bool = True
    #: The glyph beside it, matching the mark the workflow draws.
    mark: str = "wave"


#: In the order they have to run, which is not a choice. Rumble and hiss come
#: out before anything decides how loud the words are; the level is set last,
#: because compressing after it would undo it.
#:
#: `reduce_noise` is the one that is off to begin with. It is the only filter
#: here that changes what the recording sounds like rather than how loud it
#: is, and on a clean recording it has something to take away and should not.
FILTERS = (
    AFilter("reduce_noise", "reduce_noise",
            (Knob("reduction_db", 14.0, 0.0, 30.0, 1.0, " dB", 0),
             Knob("highpass_hz", 80.0, 20.0, 200.0, 5.0, " Hz", 0)),
            on=False),
    AFilter("compress", "compress",
            (Knob("threshold_db", -18.0, -60.0, 0.0, 1.0, " dBFS", 0),
             Knob("ratio", 3.0, 1.0, 20.0, 0.5, ":1", log=True),
             Knob("attack_ms", 5.0, 0.5, 100.0, 0.5, " ms", log=True),
             Knob("release_ms", 100.0, 20.0, 1000.0, 10.0, " ms", 0,
                  log=True),
             Knob("makeup_db", 0.0, 0.0, 18.0, 0.5, " dB"))),
    AFilter("normalise_peak", "normalise_peak",
            (Knob("ceiling_dbfs", -1.0, -12.0, 0.0, 0.5, " dBFS"),),
            wants_rate=False),
    AFilter("normalise_loudness", "normalise_loudness",
            (Knob("target_lufs", -16.0, -31.0, -9.0, 0.5, " LUFS"),
             Knob("ceiling_dbfs", -1.0, -12.0, 0.0, 0.5, " dBTP")),
            mark="meter"),
)

BY_ID = {one.id: one for one in FILTERS}

#: What each filter writes into a filename, when it is the only one chosen.
#: Several at once write `.filtered`, because a chain of five suffixes names
#: nothing anybody can read.
ALONE = {"reduce_noise": "denoised", "compress": "compressed",
         "normalise_peak": "normalised", "normalise_loudness": "levelled"}
TOGETHER = "filtered"


def defaults() -> dict:
    """Every filter as it is before anybody has touched it."""
    return {one.id: {"on": one.on,
                     **{knob.key: knob.default for knob in one.knobs}}
            for one in FILTERS}


def clamped(kept, fallback: dict | None = None) -> dict:
    """*kept*, as a whole mapping every filter can be run from.

    What is missing is filled in from *fallback*, and from the filters' own
    defaults where that says nothing either. What is out of range is brought
    into it: a show file can be written by hand, or by a version of this
    with wider dials, and a number the filter would refuse must not reach
    it.

    Anything that is not a number reads as missing rather than raising. A
    settings file somebody edited is not a reason for the page not to open.
    """
    kept = kept if isinstance(kept, dict) else {}
    fallback = fallback if isinstance(fallback, dict) else {}
    out = {}
    for one in FILTERS:
        mine = kept.get(one.id)
        mine = mine if isinstance(mine, dict) else {}
        theirs = fallback.get(one.id)
        theirs = theirs if isinstance(theirs, dict) else {}
        out[one.id] = {"on": bool(mine.get("on", theirs.get("on", one.on)))}
        for knob in one.knobs:
            value = mine.get(knob.key, theirs.get(knob.key, knob.default))
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                value = knob.default
            out[one.id][knob.key] = min(max(float(value), knob.low),
                                        knob.high)
    return out


def chosen(values: dict) -> list:
    """``[(filter, {knob: value}), …]`` for the ones that are on, in the
    order they run."""
    return [(one, {knob.key: values[one.id][knob.key] for knob in one.knobs})
            for one in FILTERS if values[one.id]["on"]]


def suffix(values: dict) -> str:
    """What the filtered copy is named for: the one filter, or all of them."""
    on = [one.id for one in FILTERS if values[one.id]["on"]]
    return ALONE[on[0]] if len(on) == 1 else TOGETHER


def process(samples, rate: int, values: dict, tap=None):
    """Run the filters that are on over *samples*, and give back the result.

    *tap* is called as ``tap(filter id, samples before, samples after)`` at
    each one that ran. It is how the page learns what the compressor alone
    did -- the needle that shows gain reduction is drawn from the audio
    either side of it, and nothing else in the chain can say.
    """
    from . import filters            # numpy and pedalboard, when needed

    for one, numbers in chosen(values):
        run = getattr(filters, one.runs)
        after = (run(samples, rate, **numbers) if one.wants_rate
                 else run(samples, **numbers))
        if tap is not None:
            tap(one.id, samples, after)
        samples = after
    return samples
