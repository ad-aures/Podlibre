"""
The one thing the project has to say to whoever is running this build.

Read from the repository rather than written into the application, so that
"not production ready, use it for testing" can become something else when it
stops being true, without a release having to be cut to say so. A build
somebody installed in March is still telling them what was true in March
otherwise, and that is exactly the sentence that goes stale fastest.

Three sources, in this order, each replacing the one before it:

* **the copy that ships with Podlibre**, so a first run with no network
  still says what the project wants said;
* **the last one fetched**, kept in the settings, so the page is right the
  moment it is drawn rather than a second later;
* **the repository**, fetched once per run on a thread of its own.

Nothing here blocks, nothing here raises, and nothing here is reported to
the user: a message that cannot be fetched is a message the user does not
need to hear about. It is written to the log, where a maintainer can find
it.

**It is a request to a web server once per launch.** Nothing is sent but
the request itself -- no identifier, no version, no query -- and the whole
of what comes back is a few lines of text. Said plainly because an
application that quietly talks to its author on startup should say that it
does.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

from PySide6.QtCore import QObject, QSettings, Signal

from . import log as L
from . import paths

#: Where the message is read from: the stable branch of the repository, so
#: that what everybody sees is not whatever a development branch said this
#: morning.
URL = "https://codeberg.org/adaures/Podlibre/raw/branch/main/notice.json"

#: How long to wait for it. Short on purpose: this is a sentence on a home
#: page, and a user on a hotel network should not be waiting on a socket
#: for anything of the sort.
TIMEOUT = 5

#: Longer than any sensible notice and short enough that a wrong URL
#: answering with a web page cannot fill memory.
LIMIT = 64 * 1024

#: The last one fetched, kept so the page has something to draw at once.
SETTING = "home/notice"


def pick(said, language: str) -> str:
    """The message in *language*, or in English, or nothing.

    The file is ``{"en": "…", "fr": "…"}``: a notice is a sentence somebody
    reads, so it is translated where it is written rather than here. A
    language the file has nothing for falls back to English, because a
    notice in a language you do not read still tells you there is one.
    """
    if not isinstance(said, dict):
        return ""
    for key in (language, "en"):
        text = said.get(key)
        if isinstance(text, str) and text.strip():
            return text.strip()
    return ""


def bundled() -> dict:
    """What shipped with this build, if it is readable."""
    try:
        with open(paths.NOTICE, encoding="utf-8") as handle:
            said = json.load(handle)
    except (OSError, ValueError):
        return {}
    return said if isinstance(said, dict) else {}


def cached(settings: QSettings) -> dict:
    """The last one fetched. Nonsense in the settings file reads as none."""
    try:
        said = json.loads(settings.value(SETTING, "") or "{}")
    except (TypeError, ValueError):
        return {}
    return said if isinstance(said, dict) else {}


def remember(settings: QSettings, said: dict) -> None:
    settings.setValue(SETTING, json.dumps(said))


def fetch(url: str = URL, timeout: int = TIMEOUT) -> dict:
    """What the repository says now, or nothing at all.

    Nothing at all covers every way this can fail -- no network, a proxy
    asking for a password, a repository that has moved, a file somebody
    broke while editing it -- because every one of them means the same
    thing here: carry on with what we already had.
    """
    try:
        with urllib.request.urlopen(url, timeout=timeout) as answer:
            said = json.loads(answer.read(LIMIT).decode("utf-8"))
    except (OSError, urllib.error.URLError, ValueError) as exc:
        L.say(f"notice: {exc}", level=L.INFO, source="notice")
        return {}
    return said if isinstance(said, dict) else {}


class Notice(QObject):
    """Fetches the message on a thread and hands it back on the main one.

    A QObject so the answer arrives as a signal: `fetch` runs on a worker
    thread and a widget may only be touched from the thread it was made on.
    Qt queues an emission across threads, which is the one safe way to
    carry a string back.
    """

    #: The message, in the language asked for. Emitted once, and only when
    #: there is something new to say.
    arrived = Signal(str)

    def __init__(self, settings: QSettings, language: str = "en",
                 parent=None):
        super().__init__(parent)
        self._settings = settings
        #: Which language to read it in. Plain, because it changes: the
        #: file carries a copy per language and somebody can switch halfway
        #: through a session.
        self.language = language

    def now(self) -> str:
        """What to draw before anything has been fetched."""
        return pick(cached(self._settings) or bundled(), self.language)

    def begin(self) -> None:
        """Ask the repository, without waiting for the answer."""
        threading.Thread(target=self._ask, name="podlibre:notice",
                         daemon=True).start()

    def _ask(self) -> None:
        """**On a worker thread.**"""
        said = fetch()
        if not said:
            return
        remember(self._settings, said)
        text = pick(said, self.language)
        if text:
            self.arrived.emit(text)
