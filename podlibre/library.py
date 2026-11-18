"""
Which shows this person has.

A show is a folder, and a folder can be anywhere — on a second disk, in a sync
folder, on a drive that is not plugged in this morning. So Podlibre keeps a list
of where they are rather than scanning a directory, and the list is the only
thing that says a show is yours.

That has two consequences worth stating, because both are user-visible:

**Removing is not deleting.** Taking a show out of the library forgets the path
and leaves every file alone. Deleting the files is a separate decision, made
somewhere else, with a different word on the button.

**A show that has gone missing stays listed.** An unplugged drive is not a
reason to lose a podcast from the library; the entry is marked unavailable and
comes back when the drive does.

No Qt here: the path to the list is passed in, so the application can put it
where the platform wants and the tests can put it in a temporary folder.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace

from . import jsonstore

from .show import SUFFIX, Show

VERSION = 1


@dataclass(frozen=True)
class Entry:
    """One show in the library."""

    name: str
    path: str

    @property
    def available(self) -> bool:
        """Whether the folder is there and still holds a show."""
        try:
            return Show.find_file(self.path) is not None
        except Exception:               # noqa: BLE001 — two show files, say
            return False


class Library:
    """The list of shows, and the file it lives in."""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self._entries: list[Entry] = []
        self.load()

    # -- the file ----------------------------------------------------------
    def load(self) -> None:
        raw = jsonstore.read(self.path)
        shows = raw.get("shows") if isinstance(raw, dict) else None
        self._entries = [
            Entry(e.get("name") or os.path.basename(e["path"]), e["path"])
            for e in (shows if isinstance(shows, list) else [])
            if isinstance(e, dict) and e.get("path")]

    def save(self) -> None:
        jsonstore.write(self.path, {
            "version": VERSION,
            "shows": [{"name": e.name, "path": e.path} for e in self._entries]})

    # -- the list ----------------------------------------------------------
    def all(self) -> list[Entry]:
        return list(self._entries)

    def available(self) -> list[Entry]:
        return [e for e in self._entries if e.available]

    def find(self, path: str) -> Entry | None:
        path = os.path.abspath(path)
        return next((e for e in self._entries if _same(e.path, path)), None)

    def add(self, path: str, name: str = "") -> Entry:
        """Put a show in the library. Adding one twice is not an error."""
        path = os.path.abspath(path)
        existing = self.find(path)
        if existing is not None:
            # An entry written by an older version carries the slug off the
            # filename. Recognising exactly that -- and nothing else -- lets it
            # correct itself without touching a name the user chose with
            # rename(). An Entry is frozen, so this replaces it.
            better = name or _name_of(path)
            if better and better != existing.name and existing.name == _old_rule(path):
                index = self._entries.index(existing)
                existing = replace(existing, name=better)
                self._entries[index] = existing
                self.save()
            return existing
        if Show.find_file(path) is None:
            raise ValueError(f"there is no show in {path}")
        entry = Entry(name or _name_of(path), path)
        self._entries.append(entry)
        self.save()
        return entry

    def remove(self, path: str) -> None:
        """Forget a show. Every file stays exactly where it is."""
        path = os.path.abspath(path)
        self._entries = [e for e in self._entries if not _same(e.path, path)]
        self.save()

    def clear(self) -> None:
        """Forget every show. Every file stays exactly where it is.

        What the Settings page's reset calls: this list is the only thing
        that says a show is yours, so forgetting everything Podlibre
        remembers leaves it as empty as a first run.
        """
        self._entries = []
        self.save()

    def rename(self, path: str, name: str) -> None:
        path = os.path.abspath(path)
        self._entries = [Entry(name, e.path) if _same(e.path, path) else e
                         for e in self._entries]
        self.save()

    def create(self, path: str, title: str) -> Entry:
        """Make a show and add it, which is what the New button does."""
        show = Show.create(path, title)
        show.close()
        return self.add(path, title or _name_of(path))

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self):
        return iter(self._entries)


def _same(a: str, b: str) -> bool:
    """Whether two paths are one folder.

    Equal strings are not enough: macOS file systems treat the composed and
    decomposed spellings of an accented name as one folder, so the same show
    can arrive under either. The file system decides, rather than normalising
    here, because on Linux the two spellings are two different folders. A
    folder that is not there -- an unplugged drive -- matches only exactly.
    """
    if a == b:
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _name_of(path: str) -> str:
    """A show's name when nobody gave one.

    What the show calls itself, which is what the user typed; failing that, the
    folder, which they also typed. Never the file beside it: that is named from
    a slug -- lowercased, punctuation gone -- so reading the name off it put
    `ondes-courtes` in the sidebar for a show called *Ondes Courtes*.
    """
    try:
        title = Show.title_of(path)
    except Exception:                   # noqa: BLE001
        title = ""
    return title.strip() or os.path.basename(os.path.normpath(path))


def _old_rule(path: str) -> str:
    """What versions before this one would have called the show.

    Kept only so an entry written by them can be recognised and replaced. A
    name that matches this was derived, not chosen.
    """
    try:
        found = Show.find_file(path)
    except Exception:                   # noqa: BLE001
        return ""
    return os.path.basename(found)[: -len(SUFFIX)] if found else ""
