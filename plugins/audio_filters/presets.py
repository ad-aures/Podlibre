"""Settings somebody else has already thought about.

A page of nine dials asks the reader to know what a compressor's attack
should be, and most people making a podcast do not and should not have to.
Each of these is a whole configuration -- every filter, on or off, and every
number -- for one situation a recording is commonly in.

They are starting points and say so by being ordinary settings: choosing one
turns the dials, and every dial can then be turned again.

Where the numbers come from. The loudness targets are the published ones:
-16 LUFS is what Apple asks of a stereo podcast, -19 is the same loudness
out of one loudspeaker, -23 is EBU R 128 for broadcast, and -14 is where the
music services sit, for a podcast that will be heard between songs. The rest
is the range voice engineers converge on -- two to four to one, a release
the length of a syllable, ten to fifteen decibels of noise reduction and no
more -- rather than any standard, because there is none.
"""
from __future__ import annotations

from . import chain

#: ``id -> what differs from the filters' own defaults``. Written as
#: differences so that a preset says what it is *for*: a reader sees that
#: "noisy room" is the default with noise reduction on and the rumble filter
#: higher, without comparing two tables of twelve numbers.
#:
#: In the order the list offers them: the everyday one first, then by how
#: much is wrong with the recording, then the ones for a particular
#: destination.
PRESETS = {
    "voice": {},
    "gentle": {
        "compress": {"threshold_db": -16.0, "ratio": 2.0, "attack_ms": 10.0,
                     "release_ms": 120.0},
    },
    "noisy_room": {
        "reduce_noise": {"on": True, "reduction_db": 12.0,
                         "highpass_hz": 100.0},
        "compress": {"threshold_db": -20.0},
    },
    "interview": {
        "compress": {"threshold_db": -24.0, "ratio": 4.0, "attack_ms": 3.0,
                     "release_ms": 150.0, "makeup_db": 3.0},
    },
    "mono": {
        "normalise_loudness": {"target_lufs": -19.0},
    },
    "broadcast": {
        "compress": {"threshold_db": -20.0, "ratio": 2.0},
        "normalise_loudness": {"target_lufs": -23.0},
    },
    "loud": {
        "compress": {"threshold_db": -22.0, "ratio": 4.0, "makeup_db": 2.0},
        "normalise_loudness": {"target_lufs": -14.0},
    },
}

#: The one a show starts on when nobody has saved a default of their own:
#: the filters as they come.
STANDARD = "voice"


def values(preset_id: str) -> dict:
    """The whole configuration a preset stands for."""
    return chain.clamped(PRESETS[preset_id])


def matching(settings: dict) -> str | None:
    """Which preset *settings* is, or None when it is nobody's but the
    user's.

    Compared as the numbers the filters would be handed, so a show file
    holding ``3`` and a preset holding ``3.0`` are the same thing.
    """
    asked = chain.clamped(settings)
    for preset_id in PRESETS:
        if values(preset_id) == asked:
            return preset_id
    return None
