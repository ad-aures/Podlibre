"""
What the home page shows, and in what order.

Three things are remembered about each podcast and each episode on that page:
when it was last opened, whether it is **pinned** there, and whether it has
been **taken off** it. None of them belongs in a show file — they are about
this person's window rather than about the podcast, and copying a show folder
to another machine should not carry somebody else's home page with it. So they
live in the application's own settings, beside the chosen theme and whether the
sidebar is open.

The rules, in one place:

* **Opening something puts it back.** Opening a podcast or an episode moves it
  to the front and clears any removal, because asking for a thing is the
  clearest possible statement that it belongs on the page.
* **A pin outranks recency.** Pinned things come first and are never pushed off
  the end by a morning's worth of opening other ones.
* **Removing is not deleting.** Nothing here touches a show file, a folder or
  the library; the page simply stops offering it until it is opened again.
"""
from __future__ import annotations

import json

from PySide6.QtCore import QSettings

#: Where the whole of it is kept, as one JSON string. One key rather than
#: three because the three are written together and read together, and a
#: half-written set of them is a home page that contradicts itself.
SETTING = "home/recents"

#: The other things a window remembers between runs, named here beside this
#: one because they are the same kind of thing and because a settings key
#: spelled out in two modules is a key that can be renamed in one.
LAST_PAGE = "ui/last_page"
OPEN_ON = "ui/open_on"
#: Which of `theme.TEXT_SIZES` the interface is drawn at.
TEXT_SIZE = "ui/text_size"
#: Which theme is drawn, by its id, and which language it is drawn in.
THEME = "ui/theme"
LANGUAGE = "ui/language"
#: How large the window was, and where. Qt's own blob: it carries the size,
#: the place, which screen and whether the window was maximised, and it is
#: the only thing that can put all four back.
GEOMETRY = "ui/geometry"

#: How many openings are remembered. Longer than any home page is, so that
#: pinning something a fortnight old still finds it in the order; short
#: enough that the setting stays a line rather than a log.
REMEMBERED = 60


def key(path: str, episode_id: int | None = None) -> str:
    """What one podcast or one episode is called in here.

    An episode's id is only its own inside its own show -- every show has an
    episode 1 -- so an episode is named by both.
    """
    return path if episode_id is None else f"{path}\0{episode_id}"


class Recents:
    """The order the home page draws things in, kept across restarts."""

    def __init__(self, settings: QSettings | None = None):
        #: Passed in so a test can put it in a temporary file, the way the
        #: rest of the application's settings are.
        self._settings = settings if settings is not None else QSettings()
        self._opened: list[str] = []
        self._pinned: list[str] = []
        self._removed: list[str] = []
        self._read()

    # -- the file ----------------------------------------------------------
    def _read(self) -> None:
        """What was kept last time, if any of it is still readable.

        A settings file is a text file somebody can edit, so this says what
        it does with nonsense rather than refusing to start: an unreadable
        home page is an empty one, and the next thing opened fills it in.
        """
        said = self._settings.value(SETTING, "")
        if not said:
            return
        try:
            state = json.loads(said)
        except (TypeError, ValueError):
            return
        if not isinstance(state, dict):
            return
        for name in ("opened", "pinned", "removed"):
            kept = state.get(name)
            if isinstance(kept, list):
                setattr(self, f"_{name}",
                        [one for one in kept if isinstance(one, str)])

    def _write(self) -> None:
        self._settings.setValue(SETTING, json.dumps({
            "opened": self._opened[:REMEMBERED],
            "pinned": self._pinned,
            "removed": self._removed,
        }))

    # -- what happened -----------------------------------------------------
    def opened(self, path: str, episode_id: int | None = None) -> None:
        """This was just opened: first in the order, and back on the page."""
        name = key(path, episode_id)
        self._opened = [name] + [one for one in self._opened if one != name]
        del self._opened[REMEMBERED:]
        self._removed = [one for one in self._removed if one != name]
        self._write()

    def pin(self, path: str, episode_id: int | None = None,
            pinned: bool = True) -> None:
        """Keep this on the page however much else is opened -- or stop."""
        name = key(path, episode_id)
        self._pinned = [one for one in self._pinned if one != name]
        if pinned:
            self._pinned.append(name)
            self._removed = [one for one in self._removed if one != name]
        self._write()

    def forget(self, path: str, episode_id: int | None = None) -> None:
        """Take this off the page until it is opened again.

        A pin goes with it: keeping a thing and taking it away are the same
        decision made twice, and the second one is the one just made.
        """
        name = key(path, episode_id)
        if name not in self._removed:
            self._removed.append(name)
        self._pinned = [one for one in self._pinned if one != name]
        self._write()

    def clear(self) -> None:
        """Forget the page: the order, the pins and what was taken off it.

        The key is removed rather than written empty, because this is what a
        reset of the settings calls and a reset should leave nothing behind.
        The copy held here goes with it: it is written back whole on the next
        opening, which would otherwise bring all three lists straight back.
        """
        self._opened, self._pinned, self._removed = [], [], []
        self._settings.remove(SETTING)
        # Now rather than whenever Qt gets round to it: this is called while
        # everything else is being forgotten, and an instance holding an
        # unwritten copy of the file is one that can put a key back.
        self._settings.sync()

    # -- what to draw ------------------------------------------------------
    def is_pinned(self, path: str, episode_id: int | None = None) -> bool:
        return key(path, episode_id) in self._pinned

    def last(self) -> tuple[str, int | None] | None:
        """What was opened most recently: ``(path, episode id or None)``.

        `None` when nothing has been opened yet, which is what a first run
        looks like.
        """
        if not self._opened:
            return None
        path, _, episode = self._opened[0].partition("\0")
        return (path, int(episode)) if episode.isdigit() else (path, None)

    def choose(self, items, name_of, limit: int) -> list:
        """*items* as the home page should show them, longest first.

        *name_of* says what each item is called -- a path for a podcast,
        a path and an episode for an episode. What has been taken off the
        page is dropped, what is pinned comes first, and the rest follow in
        the order they were last opened in. Anything never opened keeps the
        order it arrived in, which for podcasts is the library's own and for
        episodes is newest first.
        """
        order = {one: at for at, one in enumerate(self._opened)}
        pinned, removed = set(self._pinned), set(self._removed)
        kept = [item for item in items if name_of(item) not in removed]
        # Stable, so items nobody has opened keep the order they came in.
        kept.sort(key=lambda item: (
            0 if name_of(item) in pinned else 1,
            order.get(name_of(item), len(order))))
        return kept[:limit]
