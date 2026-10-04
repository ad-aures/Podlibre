"""RSS Import.

A plugin directory is a package, so its own modules are imported as part of it
-- `from . import feed` -- rather than from a directory put on the path. Two
plugins may then each ship a `feed.py` without colliding, which matters now
that plugins share one process.
"""
