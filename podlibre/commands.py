"""
The command registry: everything Podlibre can be asked to do.

Every action is a command with an id, a title and the scope it makes sense in.
Menus, keyboard shortcuts and the command palette are three views of this one
registry, which is the point: a plugin that adds a command gets all three at
once, and nothing can be reachable by one route and not another.

The palette is not a shortcut for experts bolted onto a menu system. It is the
primary way to reach anything, and this registry is what it searches.

No Qt here. The registry is a list of callables and some matching, so it is
tested without a window — and the matching is the part worth testing, because
search that ranks badly is search nobody uses.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

#: Where a command makes sense. A command out of scope is not offered.
ANYWHERE = "anywhere"
SHOW = "show"
EPISODE = "episode"


#: Where a scattered match starts. Below it the letters are in the text as
#: they were typed; at or above it they are merely all present in order.
SUBSEQUENCE = 1000


def score(haystack: str, query: str) -> int | None:
    """How well *haystack* answers *query*, or ``None``. Lower is better.

    Subsequence matching, the way editors do it: ``tra`` finds *Transcribe* and
    also *Correct the transcript*. The score prefers a match that starts a word,
    then an earlier match, so typing two letters gets the obvious thing rather
    than the alphabetically first one.

    A free function because the palette scores more than commands: an episode
    title is matched by exactly these rules, and two matchers that drifted apart
    would mean the same letters finding different things in one list.
    """
    if not query:
        return 0
    needle = query.lower().strip()
    if not needle:
        return 0
    haystack = haystack.lower()

    position = haystack.find(needle)
    if position >= 0:
        at_word_start = position == 0 or haystack[position - 1] in " -·/"
        return position + (0 if at_word_start else 500)

    # Subsequence: every letter in order, somewhere.
    total, index = 0, 0
    # Scored above SUBSEQUENCE, so a caller can tell the two kinds of
    # match apart: "pieds" is in "Les Pieds sur Terre" and is only
    # scattered through "Episode details".
    for letter in needle:
        index = haystack.find(letter, index)
        if index < 0:
            return None
        total += index
        index += 1
    return SUBSEQUENCE + total


@dataclass(frozen=True)
class Command:
    """One thing Podlibre can be asked to do."""

    id: str
    title: str
    run: Callable
    scope: str = ANYWHERE
    #: Shown on the right of the palette row: where this came from.
    where: str = ""
    shortcut: str = ""
    #: Extra words to match on that are not in the title.
    keywords: tuple[str, ...] = ()

    def matches(self, query: str) -> int | None:
        """How well this matches *query*, or ``None``. Lower is better."""
        return score(" ".join((self.title, self.where, *self.keywords)), query)


class Registry:
    """Every command, and the search over them."""

    def __init__(self):
        self._commands: dict[str, Command] = {}

    def add(self, command: Command) -> Command:
        if command.id in self._commands:
            raise ValueError(f"{command.id!r} is already registered")
        self._commands[command.id] = command
        return command

    def register(self, command_id: str, title: str, run: Callable, **kw) -> Command:
        return self.add(Command(id=command_id, title=title, run=run, **kw))

    def remove(self, command_id: str) -> None:
        """Forget one command.

        `where` is what the palette prints beside a command, so it cannot also
        be an identifier to delete by without a group of one being named after
        its own removal key -- which is how `bookmark` ended up on screen in
        lower case among Shows and Podlibre.
        """
        self._commands.pop(command_id, None)

    def remove_where(self, where: str) -> None:
        """Forget everything a given plugin contributed."""
        for command_id in [c.id for c in self._commands.values() if c.where == where]:
            del self._commands[command_id]

    def get(self, command_id: str) -> Command:
        try:
            return self._commands[command_id]
        except KeyError:
            raise KeyError(f"no command {command_id!r}") from None

    def run(self, command_id: str, *args, **kw):
        return self.get(command_id).run(*args, **kw)

    def all(self) -> list[Command]:
        return sorted(self._commands.values(), key=lambda c: c.title.lower())

    def in_scope(self, scope: str) -> list[Command]:
        return [c for c in self.all() if c.scope in (ANYWHERE, scope)]

    def search(self, query: str, scope: str = ANYWHERE, limit: int = 20
               ) -> list[Command]:
        """The commands worth offering for *query*, best first."""
        candidates = self.in_scope(scope) if scope != ANYWHERE else self.all()
        scored = []
        for command in candidates:
            score = command.matches(query)
            if score is not None:
                scored.append((score, command.title.lower(), command))
        scored.sort(key=lambda row: (row[0], row[1]))
        if scored and scored[0][0] < SUBSEQUENCE:
            # Something holds the letters as they were typed. The
            # scattered matches earn their place when nothing else
            # answers -- `xprt` finding *Export locally* -- but beside a
            # real match they are five lines of noise above it: typing
            # `home` offered Rename this episode.
            scored = [row for row in scored if row[0] < SUBSEQUENCE]
        return [command for _, _, command in scored[:limit]]

    def __len__(self) -> int:
        return len(self._commands)

    def __iter__(self):
        return iter(self.all())
