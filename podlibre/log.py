"""Everything the application has said, kept so it can be handed over.

Somebody reporting a problem is asked for *the log*, and there was none to
give. The status line says one thing at a time and forgets it, the Errors
panel holds what is wrong *now* rather than what happened, and anything a
library printed went to a terminal that a windowed build does not have at
all -- on Windows there is no console behind the window to go and read.

So: one list, in memory, a line per thing said. Not a file, because this
exists to be copied into an issue and a log nobody can find is a log nobody
sends. In memory also means it goes when Podlibre goes, which is the right
trade for something that holds whatever a user typed into a form.

Nothing here imports Qt. The panel that draws it does; the list itself is
written to from worker threads and from the `logging` module, neither of
which may touch a widget.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass

#: How many lines are kept. A session's worth of what was said, not a
#: lifetime's: long enough that the cause of what just went wrong is still
#: in it, short enough to paste into an issue without apology.
KEEP = 500

INFO = "info"
ERROR = "error"


@dataclass(frozen=True)
class Line:
    """One thing said: when, how loudly, by whom, and what."""

    at: float
    said: str
    level: str = INFO
    source: str = ""

    #: How much room the source is given. Padded rather than left to run:
    #: once most lines had one, `session`, `plugins` and `status` were
    #: different lengths and what each line actually said began in a
    #: different column. A longer source pushes its own line out and no
    #: other.
    WIDTH = 13

    def __str__(self) -> str:
        """The shape it is copied out in.

        The clock rather than the date: a log that is read in the minutes
        after something went wrong is read by the minute it happened.
        """
        when = time.strftime("%H:%M:%S", time.localtime(self.at))
        return (f"{when}  {self.level.upper():<5}  "
                f"{self.source:<{self.WIDTH}}  {self.said}")


class Log:
    """The lines said, and how many have been said in all.

    Written to from any thread -- a task fails on its own one, and the
    `logging` module is called from wherever the caller happens to be -- so
    the list is guarded. Reading gives a copy for the same reason: a panel
    drawing the log must not be walking a deque that a worker is appending
    to.

    Nobody is told when a line arrives, deliberately. This is one list for
    the whole process and it outlives any window that draws it: a listener
    would have to be taken off again by every panel that had registered
    one, and a line said on a worker thread afterwards would reach a widget
    that has gone. The panel reads this while it is on screen instead. The
    Tasks list is told rather than reading, because its registry belongs to
    one window and goes when the window goes.
    """

    def __init__(self, keep: int = KEEP):
        self._lines: deque[Line] = deque(maxlen=keep)
        self._lock = threading.Lock()
        #: How many lines have been said in all, including the ones dropped
        #: off the front. What a panel compares against to know whether
        #: anything has happened since it last drew.
        self.count = 0

    def say(self, said: str, *, level: str = INFO, source: str = "") -> Line:
        line = Line(at=time.time(), said=said, level=level, source=source)
        with self._lock:
            self._lines.append(line)
            self.count += 1
        return line

    def lines(self) -> list[Line]:
        with self._lock:
            return list(self._lines)

    def text(self) -> str:
        """The whole log as it is copied out."""
        return "\n".join(str(line) for line in self.lines())

    def handler(self) -> logging.Handler:
        """A `logging` handler that writes here.

        Podlibre itself does not use `logging`, but a plugin may, and so do
        the libraries underneath it -- and on a windowed build their warnings
        go nowhere at all. Installed on the root logger, this is how
        everything that was going to be printed is kept instead.
        """
        handler = _Handler(self)
        # With its own floor, because the root logger's level filters only
        # the loggers that inherit it: a library or a plugin that sets its
        # own to DEBUG would otherwise narrate itself through the whole
        # five-hundred-line budget, which is what the level is set to avoid.
        handler.setLevel(logging.INFO)
        return handler


class _Handler(logging.Handler):
    def __init__(self, log: Log):
        super().__init__()
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        # `format` and not `record.getMessage()`: an exception logged with
        # `exc_info` carries its traceback in the formatting, and the
        # traceback is the half of the report that is worth having.
        self._log.say(self.format(record),
                      level=ERROR if record.levelno >= logging.WARNING else INFO,
                      source=record.name)


#: The one every part of the application writes to. A module-level default,
#: like the catalogue and the theme in force: the window, the panel that
#: draws it and whatever a plugin logs all have to reach the same list, and
#: handing one around through five constructors would be the same thing with
#: more steps.
LOG = Log()


def say(said: str, *, level: str = INFO, source: str = "") -> Line:
    """Put a line in the default log."""
    return LOG.say(said, level=level, source=source)


def begin(facts) -> None:
    """Open the log with the facts of the session. *facts* is ``[(name,
    value), …]``.

    Every report starts with the same questions -- which build, on what
    desktop, with which plugins switched on -- and none of them was in the
    log, so the answer was a conversation rather than a paste. One line per
    fact and not one line of all of them: the log is a column of times, and
    a name at the front of a line is what makes one findable in five
    hundred.

    What the facts are is the caller's business. Qt's version belongs in
    here and Qt does not, and the same goes for the settings and the file
    system: this module writes down what it is handed.
    """
    for name, value in facts:
        say(f"{name}: {value}", source="session")
