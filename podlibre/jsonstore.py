"""
Reading and writing the small JSON files Podlibre keeps for itself.

The library of shows and the record of what each plugin may touch. Both are
short, both are read at startup, and both would be a bad day to lose: a
half-written library is a person's podcasts apparently vanishing.

So a write goes to a temporary file in the same directory, is flushed and
fsynced, and only then replaces the old one. os.replace is atomic on every
platform Podlibre targets, so a reader sees the old file or the new one and
never a partial one.
"""
from __future__ import annotations

import json
import os
import tempfile


def read(path: str, default=None):
    """The contents of *path*, or *default* if it is missing or damaged.

    A damaged file is not an error worth stopping for: the alternative to
    starting with an empty library is not starting at all. It is set aside
    as ``<path>.damaged`` first, because the next write would replace it.

    A file that is there and cannot be read raises: only a missing one means
    nothing was kept.
    """
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        pass
    except ValueError:
        os.replace(path, path + ".damaged")
    return {} if default is None else default


def write(path: str, payload) -> None:
    """Write *payload* to *path*, completely or not at all."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path) or ".",
                                         suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(payload, out, ensure_ascii=False, indent=2)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
