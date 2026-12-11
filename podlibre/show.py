"""
A show: the folder, and the one database file inside it.

Opening a show is opening a folder. The audio stays as files; everything else is
in ``<slug>.podlibre`` beside them. Nothing here stores an absolute path, so the
folder can be moved, renamed, copied to another operating system or kept in a
sync folder and still open — which is the whole reason the show *is* the folder.

This module is deliberately free of Qt and of any third party: it is the model,
it is tested without a window.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import fields as F
from . import workflow as W
from .commands import score
from .schema import MIGRATIONS, SCHEMA, SCHEMA_VERSION

#: The extension of the one database file in a show folder.
SUFFIX = ".podlibre"

#: Where an episode's audio lives, relative to the show folder.
EPISODES_DIR = "episodes"


class _Rows:
    """One statement's complete result, fetched while the lock was still held.

    The reason this exists rather than a cursor: a cursor is a window onto a
    statement that is still live on the connection. Handing one back and letting
    the caller fetch from it later puts the fetch outside the lock, and sqlite3
    keeps a cache of compiled statements per connection -- so another thread
    running its own query could reset the statement this one was about to read,
    and the row came back missing, or belonging to a different query.

    That failed perhaps one run in three, and it is exactly what Podlibre does
    all the time: the window reads episodes on the thread that draws while a
    plugin writes them on its own. So a statement is run and drained as one
    operation, and what comes back is finished.
    """

    __slots__ = ("rows", "lastrowid")

    def __init__(self, rows, lastrowid=None):
        self.rows = rows
        self.lastrowid = lastrowid

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __iter__(self):
        return iter(self.rows)

    def __len__(self) -> int:
        return len(self.rows)


class _Serialised:
    """The database connection, with one lock in front of it.

    A show is written from whichever thread is asking: the window reads on the
    main one, and each plugin's calls arrive on the thread that waits for that
    plugin. SQLite refuses a connection used from a thread other than the one
    that made it, so the connection is opened without that check and every use
    goes through this instead.

    One lock, not one connection per thread, because the show store is meant to
    be the single writer. Two connections writing would mean two transactions
    racing for the same file and a plugin occasionally finding the show
    half-changed.
    """

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection
        self._lock = threading.RLock()

    def __enter__(self):
        self._lock.acquire()
        self._connection.__enter__()
        return self._connection

    def __exit__(self, *exc):
        try:
            self._connection.__exit__(*exc)
        finally:
            self._lock.release()
        return False

    def execute(self, *args, **kw):
        with self._lock:
            cursor = self._connection.execute(*args, **kw)
            return _Rows(cursor.fetchall(), cursor.lastrowid)

    def executemany(self, *args, **kw):
        with self._lock:
            cursor = self._connection.executemany(*args, **kw)
            return _Rows(cursor.fetchall(), cursor.lastrowid)

    def close(self):
        with self._lock:
            self._connection.close()



@dataclass(frozen=True)
class Bookmark:
    """Somewhere the user wants to come back to.

    ``at_ms`` is ``None`` for the episode itself, and a position in milliseconds
    for a moment inside it.
    """

    id: int
    episode_id: int
    label: str
    at_ms: int | None
    created_at: str
    episode_title: str = ""


class ShowError(Exception):
    """Anything that stops a show being opened or changed."""


class NotAShow(ShowError):
    """The folder holds no show file."""


class TooNew(ShowError):
    """The show file was written by a later Podlibre than this one."""


def slugify(text: str, fallback: str = "untitled") -> str:
    """A filesystem- and URL-safe name, with the accents folded out.

    Used for the show file's name and for an episode's folder, so it has to be
    stable across operating systems rather than merely pretty.
    """
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text or fallback


def beside(directory: str, said: str) -> str:
    """A stored value, made sense of from outside the show folder.

    A path kept relative to the show is joined to it, so a podcast moved with
    its picture inside it still has one. Anything with a scheme is an address
    somewhere else and is handed back as it was stored. Out here because every
    reader of a field -- a card drawing a cover, a publisher deciding what to
    upload -- has to tell the two apart the same way.
    """
    if not said or os.path.isabs(said) or "://" in said:
        return said
    return os.path.join(directory, said)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Clip:
    """One piece of audio on a track, and where its file is.

    `source` is relative to the show's folder and is what is stored; `path` is
    made when it is asked for, because an absolute path in a show file is a
    show that cannot be moved.
    """

    id: int
    source: str
    start_ms: int
    duration_ms: int
    track_id: int
    path: str
    #: The recording the clip was first given, and where that is. The same
    #: as `source` and `path` until something points the clip at a copy.
    original: str
    original_path: str


@dataclass(frozen=True)
class Episode:
    """One episode, as the database holds it."""

    id: int
    slug: str
    title: str
    position: int
    created_at: str
    updated_at: str

    @property
    def directory(self) -> str:
        """Where its audio lives, relative to the show folder.

        With a forward slash on every system: it is stored, and a show made
        on Windows is opened elsewhere.
        """
        return f"{EPISODES_DIR}/{self.slug}"


@dataclass(frozen=True)
class Glance:
    """What a listing can learn about a show without opening it properly.

    `current` says whether the file is at this build's schema version. It is
    here so that a caller wanting more than this -- the workflow of the
    latest episode, say -- can open the show knowing it will not be migrated
    as a side effect of drawing a list.
    """

    title: str = ""
    description: str = ""
    #: Where its artwork is: an absolute path, or whatever was stored when
    #: that is a URL. Empty when the show has none.
    image: str = ""
    episodes: int = 0
    #: The show's own last episode: the bottom of its episode list.
    latest: str = ""
    latest_id: int | None = None
    #: The ones worked on most recently, newest first, as
    #: ``((id, title, when), …)``. A different order from the one above and
    #: a different question: which episode is last in the podcast, and
    #: which episodes somebody has been in lately.
    recent: tuple = ()
    current: bool = False


class Show:
    """An open show file.

    The only writer. Every change goes through one connection in one process, so
    nothing waits on a lock and no half-finished edit survives a plugin being
    killed mid-change.
    """

    # ---- opening ---------------------------------------------------------
    def __init__(self, directory: str, connection: sqlite3.Connection,
                 reading: bool = False):
        self.directory = os.path.abspath(directory)
        # Settings on the connection itself, before the lock goes in front of
        # it: the wrapper exists to serialise statements, not to proxy state.
        connection.row_factory = sqlite3.Row
        self._db = _Serialised(connection)
        self._db.execute("PRAGMA foreign_keys = ON")
        self.catalogue = self._load_catalogue()
        if not reading:
            self._match_shipped()

    @classmethod
    def create(cls, directory: str, title: str = "", *,
               podcast2: bool = True) -> "Show":
        """Make a new show in *directory*, which is created if it is missing."""
        directory = os.path.abspath(directory)
        if cls.find_file(directory):
            raise ShowError(f"{directory} already holds a show")
        os.makedirs(os.path.join(directory, EPISODES_DIR), exist_ok=True)

        slug = slugify(title or os.path.basename(directory), "show")
        path = os.path.join(directory, slug + SUFFIX)
        db = sqlite3.connect(path, check_same_thread=False)
        with db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO schema_version (version) VALUES (?)",
                       (SCHEMA_VERSION,))
            now = _now()
            db.execute(
                "INSERT INTO show (id, slug, title, created_at, updated_at) "
                "VALUES (1, ?, ?, ?, ?)", (slug, title, now, now))
            cls._install_fields(db, F.shipped_fields(include_podcast2=podcast2))
        return cls(directory, db)

    @classmethod
    def open(cls, directory: str, *, reading: bool = False) -> "Show":
        """Open the show in *directory*, migrating it forward if it is older.

        *reading* is for a caller that only lists: the catalogue is left as
        the file has it rather than matched to this build's, which is a write.
        """
        path = cls.find_file(directory)
        if path is None:
            raise NotAShow(f"no show file in {directory}")
        db = sqlite3.connect(path, check_same_thread=False)
        try:
            cls._migrate(db, path)
            return cls(directory, db, reading=reading)
        except Exception:
            # A file we refuse to open must not leave a connection behind: the
            # commonest case is a show written by a newer Podlibre, and a user
            # may well try several in a row.
            db.close()
            raise

    @staticmethod
    def find_file(directory: str) -> str | None:
        """The show file in *directory*, or ``None``.

        A folder holds at most one. More than one means two shows were merged by
        hand, which is a mistake worth reporting rather than guessing at.
        """
        try:
            found = sorted(n for n in os.listdir(directory) if n.endswith(SUFFIX))
        except OSError:
            return None
        if len(found) > 1:
            raise ShowError(
                f"{directory} holds {len(found)} show files: {', '.join(found)}")
        return os.path.join(directory, found[0]) if found else None

    @classmethod
    @contextmanager
    def _reading(cls, directory: str):
        """The show file in *directory*, open read-only, or ``None``.

        What a listing is allowed to do: no migration, no writes, and a
        file that will not answer -- too old, too new, not ours, not there
        -- reads as nothing rather than raising. `title_of` and `glance`
        are the two callers, and this is the half they had in common.
        """
        try:
            found = cls.find_file(directory)
        except ShowError:
            found = None            # two show files: not one a list can read
        if not found:
            yield None
            return
        try:
            # As a URI because that is how read-only is asked for, and quoted
            # because `#` and `?` in a folder's name would end the path.
            db = sqlite3.connect(f"{Path(found).as_uri()}?mode=ro", uri=True)
        except sqlite3.Error:
            yield None
            return
        try:
            yield db
        finally:
            db.close()

    @classmethod
    def title_of(cls, directory: str) -> str:
        """A show's own name, read without opening it properly.

        Read-only and without migrating: this is called to label a row in the
        library, and bringing a file forward a schema version as a side effect
        of listing it would be a surprising thing for a list to do.

        Returns an empty string when there is nothing to read, so callers can
        fall back to the folder's name.
        """
        with cls._reading(directory) as db:
            if db is None:
                return ""
            try:
                row = db.execute("SELECT title FROM show").fetchone()
            except sqlite3.Error:
                return ""           # too old, too new, or not ours to read
            return (row[0] or "") if row else ""

    #: How many of the recently worked on episodes a glance brings back.
    #: Enough for a home page to merge several shows and still have a
    #: handful left after sorting them.
    RECENT = 6

    @classmethod
    def glance(cls, directory: str) -> "Glance | None":
        """The little a listing needs about a show, without opening it.

        The same read-only look as `title_of`, for the same reason and then
        some: a home page drawing six cards should not migrate six show
        files as a side effect of saying what is in them.

        ``None`` when there is no show there to read, or when the file will
        not answer -- too old, too new, or not ours.
        """
        with cls._reading(directory) as db:
            if db is None:
                return None
            return cls._glanced(directory, db)

    @classmethod
    def _glanced(cls, directory: str, db) -> "Glance | None":
        """The queries behind `glance`, with the file already open."""
        try:
            title = db.execute("SELECT title FROM show WHERE id = 1").fetchone()
            said = dict(db.execute(
                "SELECT key, value FROM field_value "
                "WHERE target = ? AND target_id = 1", (F.SHOW,)).fetchall())
            episodes = db.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
            # The last of the order the episode list itself uses, so the one
            # named here is the one at the bottom of that list.
            latest = db.execute("SELECT id, title FROM episode "
                                "ORDER BY position DESC, id DESC "
                                "LIMIT 1").fetchone()
            recent = db.execute(
                "SELECT id, title, updated_at FROM episode "
                "ORDER BY updated_at DESC, id DESC LIMIT ?",
                (cls.RECENT,)).fetchall()
            version = db.execute(
                "SELECT version FROM schema_version").fetchone()[0]
        except sqlite3.Error:
            return None             # too old, too new, or not ours to read
        return Glance(
            title=(title[0] or "") if title else "",
            description=said.get("description") or "",
            image=beside(directory, said.get("image") or ""),
            episodes=episodes,
            latest=(latest[1] or "") if latest else "",
            latest_id=latest[0] if latest else None,
            recent=tuple((row[0], row[1] or "", row[2]) for row in recent),
            current=version == SCHEMA_VERSION)

    @staticmethod
    def _migrate(db: sqlite3.Connection, path: str) -> None:
        row = db.execute("SELECT version FROM schema_version").fetchone()
        version = row[0] if row else 0
        if version > SCHEMA_VERSION:
            raise TooNew(
                f"{path} was written by a newer Podlibre (file is version "
                f"{version}, this build understands {SCHEMA_VERSION}). "
                f"Refusing to open it rather than damage it.")
        while version < SCHEMA_VERSION:
            version += 1
            # The transaction is spelled out inside the script, because
            # `executescript` commits whatever is open before it starts: the
            # version moves with the tables or neither does.
            try:
                db.executescript(
                    f"BEGIN;\n{MIGRATIONS[version]}\n"
                    f"UPDATE schema_version SET version = {int(version)};\n"
                    f"COMMIT;")
            except sqlite3.Error:
                db.rollback()
                raise

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "Show":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @contextmanager
    def _write(self):
        """One transaction. Either the whole change lands or none of it does."""
        with self._db:
            yield self._db
            self._db.execute("UPDATE show SET updated_at = ?", (_now(),))

    # ---- the field catalogue --------------------------------------------
    @staticmethod
    def _install_fields(db: sqlite3.Connection, defs) -> None:
        db.executemany(
            "INSERT OR REPLACE INTO field_def "
            "(key, target, type, choices, label_key, rss_tag, id3_frame, "
            " owner, shared, stored) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(d.key, d.target, d.type,
              json.dumps(list(d.choices)) if d.choices else None,
              d.label_key, d.rss_tag, d.id3_frame, d.owner,
              1 if d.shared else 0, d.stored) for d in defs])

    def _load_catalogue(self) -> F.Catalogue:
        # `required` has no column and is taken from the vocabulary this build
        # ships: what a directory refuses a feed without is a fact about
        # podcasting rather than about this podcast, so a show made last year
        # is marked by today's rules rather than by the ones it was made under.
        demanded = {(d.target, d.key) for d in F.shipped_fields() if d.required}
        catalogue = F.Catalogue()
        for row in self._db.execute("SELECT * FROM field_def"):
            catalogue.add(F.FieldDef(
                key=row["key"], target=row["target"], type=row["type"],
                choices=tuple(json.loads(row["choices"])) if row["choices"] else (),
                label_key=row["label_key"], rss_tag=row["rss_tag"],
                id3_frame=row["id3_frame"], owner=row["owner"],
                shared=bool(row["shared"]),
                required=(row["target"], row["key"]) in demanded,
                stored=row["stored"]))
        return catalogue

    def _match_shipped(self) -> None:
        """Bring the show's own catalogue up to the vocabulary this build has.

        The catalogue lives in the show file, so that a podcast carries the
        fields it is written with and a plugin's field travels with the work
        it describes. It was written once, when the show was made -- so
        everything Podlibre shipped afterwards was invisible in a show made
        before it. Apple's category list went into `category` after the demo
        show existed, and that show went on offering a line to type a
        category into instead of the list to pick from; a field taken away
        stayed for ever, for the same reason.

        Only the two layers Podlibre itself ships are touched. A plugin's
        fields are the plugin's business, and a show deliberately made
        without the Podcasting 2.0 layer is not given one here.

        A field this build no longer defines is taken out, and its values go
        with it: `field_value` references `field_def` and the schema
        cascades. That is the price of the catalogue belonging to the show --
        a value no definition covers is one nothing can read, write or
        publish, and the alternative is a form offering a field this build
        does not support.
        """
        shipped_owners = (F.OWNER_ITUNES, F.OWNER_PODCAST2)
        here = [d for d in self.catalogue if d.owner in shipped_owners]
        shipped = F.shipped_fields(
            include_podcast2=any(d.owner == F.OWNER_PODCAST2 for d in here))
        if set(here) == set(shipped):
            return
        gone = ({(d.target, d.key) for d in here}
                - {(d.target, d.key) for d in shipped})
        with self._write() as db:
            db.executemany(
                "DELETE FROM field_def WHERE target = ? AND key = ?",
                sorted(gone))
            self._install_fields(db, shipped)
        self.catalogue = self._load_catalogue()

    def register_fields(self, defs) -> None:
        """Add a plugin's fields to this show.

        Called when a plugin is installed. Refuses to shadow a field another
        owner defined — one extension silently changing another's data is worse
        than a failed install.
        """
        for definition in defs:
            self.catalogue.add(definition)        # raises on a clash
        with self._write() as db:
            self._install_fields(db, defs)

    # ---- episodes --------------------------------------------------------
    def add_episode(self, title: str = "", *, slug: str | None = None) -> Episode:
        """Create an episode and the folder its audio will live in."""
        base = slugify(slug or title, "episode")
        # One indexed probe per candidate rather than reading every slug in the
        # show: importing a back catalogue calls this once per episode, and
        # reading the whole column each time makes that quadratic.
        unique, n = base, 2
        while self._db.execute("SELECT 1 FROM episode WHERE slug = ?",
                               (unique,)).fetchone():
            unique, n = f"{base}-{n}", n + 1

        now = _now()
        with self._write() as db:
            position = db.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 FROM episode").fetchone()[0]
            cursor = db.execute(
                "INSERT INTO episode (slug, title, position, created_at, updated_at) "
                "VALUES (?,?,?,?,?)", (unique, title, position, now, now))
            episode_id = cursor.lastrowid
        os.makedirs(os.path.join(self.directory, EPISODES_DIR, unique), exist_ok=True)
        return self.episode(episode_id)

    def episode(self, episode_id: int) -> Episode:
        row = self._db.execute(
            "SELECT * FROM episode WHERE id = ?", (episode_id,)).fetchone()
        if row is None:
            raise ShowError(f"no episode {episode_id}")
        return Episode(**dict(row))

    def find_episodes(self, query: str = "", limit: int = 6) -> list[Episode]:
        """Episodes whose title answers *query*, best first.

        With no query these are the most recently touched, which is what the
        palette should offer before anything is typed: the episode you were
        working on five minutes ago is almost always the one you want.

        Scored with the same matcher as commands, so one list cannot have two
        ideas about what a few letters mean.
        """
        rows = self._db.execute(
            "SELECT * FROM episode ORDER BY updated_at DESC, id DESC")
        ranked = []
        for position, row in enumerate(rows):
            episode = Episode(**dict(row))
            rank = score(episode.title, query)
            if rank is not None:
                # Recency breaks ties, so an unfiltered palette is a list of
                # what you were last doing rather than an arbitrary order.
                ranked.append((rank, position, episode))
        ranked.sort(key=lambda entry: (entry[0], entry[1]))
        return [episode for _rank, _position, episode in ranked[:limit]]

    def episodes(self) -> list[Episode]:
        return [Episode(**dict(r)) for r in self._db.execute(
            "SELECT * FROM episode ORDER BY position, id")]

    def remove_episode(self, episode_id: int) -> None:
        """Forget an episode. Its audio folder is left alone, deliberately.

        Deleting hours of recording as a side effect of tidying a list is the
        kind of thing people do not forgive; removing the files is a separate,
        louder decision.
        """
        with self._write() as db:
            db.execute("DELETE FROM episode WHERE id = ?", (episode_id,))
            # Neither table references `episode`, and SQLite hands the id to
            # the next episode made: what stayed would become that one's.
            db.execute("DELETE FROM field_value "
                       "WHERE target = ? AND target_id = ?",
                       (F.EPISODE, episode_id))
            db.execute("DELETE FROM mark WHERE scope = ? AND target_id = ?",
                       (F.EPISODE, episode_id))

    # ---- fields ----------------------------------------------------------
    def field(self, target: str, target_id: int, key: str):
        """Read one field, through the catalogue, whatever it is stored in."""
        definition = self.catalogue.require(target, key)
        if definition.stored:
            table, column = definition.stored.split(".", 1)
            row = self._db.execute(
                f"SELECT {column} FROM {table} WHERE id = ?", (target_id,)).fetchone()
            return definition.from_text(row[0]) if row else None
        row = self._db.execute(
            "SELECT value FROM field_value "
            "WHERE key = ? AND target = ? AND target_id = ?",
            (key, target, target_id)).fetchone()
        return definition.from_text(row["value"]) if row else None

    def set_field(self, target: str, target_id: int, key: str, value) -> None:
        """Write one field, holding it to its definition."""
        definition = self.catalogue.require(target, key)
        text = definition.to_text(definition.coerce(value))
        with self._write() as db:
            self._store(db, definition, target, target_id, text)

    @staticmethod
    def _store(db, definition, target: str, target_id: int,
               text: str | None) -> None:
        """One field, inside a transaction somebody else opened."""
        if definition.stored:
            table, column = definition.stored.split(".", 1)
            db.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?",
                       (text or "", target_id))
        elif text is None:
            db.execute("DELETE FROM field_value "
                       "WHERE key = ? AND target = ? AND target_id = ?",
                       (definition.key, target, target_id))
        else:
            db.execute(
                "INSERT INTO field_value (key, target, target_id, value) "
                "VALUES (?,?,?,?) ON CONFLICT(key, target, target_id) "
                "DO UPDATE SET value = excluded.value",
                (definition.key, target, target_id, text))

    def all_fields(self, target: str, target_id: int) -> dict:
        """Every field with a value, for the metadata editor and for exporters.

        One query for the values, plus one row for whichever fields are kept in
        columns. Asking per definition would be forty queries an episode, and an
        exporter walks every episode.
        """
        stored = {d.column: d for d in self.catalogue.for_target(target)
                  if d.stored}
        out = {}
        if stored:
            table = next(iter(self.catalogue.for_target(target))).target
            row = self._db.execute(
                f"SELECT {', '.join(stored)} FROM {table} WHERE id = ?",
                (target_id,)).fetchone()
            if row is not None:
                for column, definition in stored.items():
                    value = definition.from_text(row[column])
                    if value not in (None, ""):
                        out[definition.key] = value

        for key, text in self._db.execute(
                "SELECT key, value FROM field_value "
                "WHERE target = ? AND target_id = ?", (target, target_id)):
            definition = self.catalogue.get(target, key)
            if definition is None:
                continue        # a field whose plugin has gone; not ours to show
            value = definition.from_text(text)
            if value not in (None, ""):
                out[key] = value
        return out

    def set_fields(self, target: str, target_id: int, values: dict) -> None:
        """Write several fields in one transaction.

        An importer writes a dozen fields per episode. One transaction each
        would be a dozen commits per episode and a dozen round trips from the
        plugin; this is one of each.
        """
        prepared = []
        for key, value in values.items():
            definition = self.catalogue.require(target, key)
            prepared.append((definition, definition.to_text(
                definition.coerce(value))))
        with self._write() as db:
            for definition, text in prepared:
                self._store(db, definition, target, target_id, text)

    # ---- what an episode contains ---------------------------------------
    # The workflow engine asks these to work out what has been done. They live
    # here because the schema does: a predicate reaching into show._db would
    # mean the table names were known in two layers.
    def counts(self, episode_id: int) -> dict:
        """``{tracks, clips, chapters, segments, speakers}`` in one query.

        One statement rather than five, because the workflow asks for all of
        them together every time it redraws.
        """
        row = self._db.execute("""
            SELECT (SELECT COUNT(*) FROM track   WHERE episode_id = :e),
                   (SELECT COUNT(*) FROM clip JOIN track ON clip.track_id = track.id
                     WHERE track.episode_id = :e),
                   (SELECT COUNT(*) FROM chapter WHERE episode_id = :e),
                   (SELECT COUNT(*) FROM segment WHERE episode_id = :e),
                   (SELECT COUNT(*) FROM speaker WHERE episode_id = :e)
        """, {"e": episode_id}).fetchone()
        return dict(zip(("tracks", "clips", "chapters", "segments", "speakers"),
                        tuple(row)))

    def export_path(self, episode_id: int) -> str | None:
        """The exported file in the episode's folder, if there is one.

        Whatever its extension: `export.` names it and the exporter chooses
        the format, so whoever publishes it is told where it is rather than
        assuming the bundled exporter's MP3.
        """
        try:
            folder = os.path.join(self.directory,
                                  self.episode(episode_id).directory)
            found = sorted(n for n in os.listdir(folder)
                           if n.startswith("export."))
        except (OSError, ShowError):
            return None
        return os.path.join(folder, found[0]) if found else None

    def has_export(self, episode_id: int) -> bool:
        """Whether an exported file sits in the episode's folder."""
        return self.export_path(episode_id) is not None

    # ---- audio -----------------------------------------------------------
    def add_clip(self, episode_id: int, source: str, duration_ms: int,
                 *, start_ms: int = 0, track: str = "Audio") -> int:
        """Put a piece of audio on an episode, and say which clip it is.

        *source* is relative to the show's folder, like every path stored
        here, so a show copied to another machine still finds its audio.

        The only way audio becomes part of an episode. Without it a plugin
        could write the `audio_file` field and nothing else would agree that
        the episode had any: `import_audio` is done when there are clips, the
        filters work through `clips()`, and an exporter has nothing to mix.
        The tables have been in the schema since the first version and had no
        writer.

        A track is made on demand, because an episode with one recording on it
        should not ask the user to think about tracks first.
        """
        if duration_ms <= 0:
            raise ShowError("a clip needs a duration")
        with self._write() as db:
            if not db.execute("SELECT 1 FROM episode WHERE id = ?",
                              (episode_id,)).fetchone():
                raise ShowError(f"no episode {episode_id}")
            row = db.execute(
                "SELECT id FROM track WHERE episode_id = ? "
                "ORDER BY position, id LIMIT 1", (episode_id,)).fetchone()
            track_id = row[0] if row else db.execute(
                "INSERT INTO track (episode_id, name, position) VALUES (?,?,0)",
                (episode_id, track)).lastrowid
            return db.execute(
                "INSERT INTO clip (track_id, source, original, start_ms, "
                "duration_ms) VALUES (?,?,?,?,?)",
                (track_id, source, source, start_ms, duration_ms)).lastrowid

    def clips(self, episode_id: int) -> list:
        """Every clip on an episode, in the order it plays.

        A clip names a file relative to the show's folder, so a show that is
        copied to another machine still finds its audio. The absolute path is
        made here and nowhere stored.
        """
        rows = self._db.execute(
            "SELECT clip.id, clip.source, clip.start_ms, clip.duration_ms, "
            "       clip.track_id, COALESCE(clip.original, clip.source) "
            "FROM clip JOIN track ON track.id = clip.track_id "
            "WHERE track.episode_id = ? "
            "ORDER BY track.position, clip.start_ms", (episode_id,)).fetchall()
        return [Clip(id=row[0], source=row[1], start_ms=row[2],
                     duration_ms=row[3], track_id=row[4],
                     path=os.path.join(self.directory, row[1]),
                     original=row[5],
                     original_path=os.path.join(self.directory, row[5]))
                for row in rows]

    def remove_clip(self, clip_id: int) -> None:
        """Take a piece of audio off an episode.

        The counterpart of :meth:`add_clip`, which was the only way audio
        became part of an episode and had no way back: a recording imported
        by mistake could be added to and never taken away.

        The file is not touched. Whoever put the audio there owns it -- the
        importer copies a file in and is the one that knows whether the copy
        is its to delete -- and what this knows is what the episode is made
        of. The track is left too: an empty one costs nothing, says nothing,
        and is what the next clip is added to.
        """
        with self._write() as db:
            if not db.execute("SELECT 1 FROM clip WHERE id = ?",
                              (clip_id,)).fetchone():
                raise ShowError(f"no clip {clip_id}")
            db.execute("DELETE FROM clip WHERE id = ?", (clip_id,))

    def set_clip_source(self, clip_id: int, source: str) -> None:
        """Point a clip at another file, relative to the show's folder.

        What a filter does when it has written a processed copy: the original
        stays on disk and the clip goes on naming it as `original`, so the
        work can be done again from it or undone by pointing back at it.
        """
        if os.path.isabs(source):
            raise ShowError("a clip's source is relative to the show's folder")
        with self._write() as db:
            if not db.execute("SELECT 1 FROM clip WHERE id = ?",
                              (clip_id,)).fetchone():
                raise ShowError(f"no clip {clip_id}")
            # A clip from before `original` existed has none written down:
            # what it points at now is the nearest thing to one.
            db.execute("UPDATE clip SET original = COALESCE(original, source), "
                       "source = ? WHERE id = ?", (source, clip_id))

    def set_clip_span(self, clip_id: int, *, start_ms: int,
                      duration_ms: int) -> None:
        """Say where a clip sits and how long it runs.

        What cutting audio needs beside :meth:`set_clip_source`: a shorter
        file is a shorter clip. Only this clip changes; moving up whatever
        follows it is the caller's to do.
        """
        if duration_ms <= 0:
            raise ShowError("a clip needs a duration")
        if start_ms < 0:
            raise ShowError("a clip cannot start before the episode does")
        with self._write() as db:
            if not db.execute("SELECT 1 FROM clip WHERE id = ?",
                              (clip_id,)).fetchone():
                raise ShowError(f"no clip {clip_id}")
            db.execute("UPDATE clip SET start_ms = ?, duration_ms = ? "
                       "WHERE id = ?", (start_ms, duration_ms, clip_id))

    # ---- workflows -------------------------------------------------------
    # Which workflow this show uses, and any the user has made. Kept in the
    # show file rather than in the application's settings, because a workflow
    # is how *this podcast* is made: copy the show to another machine and the
    # way of working goes with it.
    #
    # `workflow_state` is a key/value table that has been in the schema since
    # the first version and was waiting for exactly this, so nothing migrates.
    IN_USE = "workflow.in_use."
    CUSTOM = "workflow.custom"
    #: What a plugin has stored against a way of working. Keyed by the
    #: workflow in use as well as by the plugin, because a setting that
    #: belongs to how this podcast is made belongs to the workflow: choose
    #: another way of working and its own settings come with it.
    PLUGIN = "plugin."

    def _state(self, key: str, default=None):
        row = self._db.execute(
            "SELECT value FROM workflow_state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def _set_state(self, key: str, value: str | None) -> None:
        with self._write() as db:
            if value is None:
                db.execute("DELETE FROM workflow_state WHERE key = ?", (key,))
            else:
                db.execute(
                    "INSERT INTO workflow_state (key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value))

    def _plugin_key(self, plugin_id: str, scope: str) -> str:
        """Where one plugin's settings for the workflow in use are kept.

        The recorded choice rather than a resolved `Workflow`: resolving one
        needs the workflows the plugins offer, which this module does not
        know about. Nothing recorded means the fallback `workflow` itself
        uses, so choosing the default explicitly does not move the settings.
        """
        chosen = self._state(self.IN_USE + scope)
        if not chosen:
            shipped = W.builtin_workflows(scope)
            chosen = shipped[0].id if shipped else ""
        return f"{self.PLUGIN}{plugin_id}.{scope}.{chosen}"

    def plugin_settings(self, plugin_id: str,
                        scope: str = W.SCOPE_EPISODE) -> dict:
        """What *plugin_id* has stored for the workflow in use."""
        stored = json.loads(self._state(self._plugin_key(plugin_id, scope),
                                        "{}"))
        if not isinstance(stored, dict):
            raise ShowError(f"{plugin_id} stored something that is not a "
                            f"mapping: {type(stored).__name__}")
        return stored

    def set_plugin_settings(self, plugin_id: str, values: dict,
                            scope: str = W.SCOPE_EPISODE) -> None:
        """Store them. The whole mapping, in one row and one write.

        A row per setting is a write, a flush and a rename per keystroke in
        a spin box.
        """
        self._set_state(self._plugin_key(plugin_id, scope),
                        json.dumps(values, ensure_ascii=False))

    def workflows(self, scope: str = W.SCOPE_EPISODE, offered=()) -> list:
        """Every workflow available at *scope*: the shipped ones, what the
        plugins offer, then yours.

        *offered* is passed in rather than looked up, so this module goes on
        knowing nothing about plugins -- the same way `W.registry` is handed
        the activities they declare. The shipped ones stay first because the
        first in the list is what a show with no choice recorded falls back to.
        """
        mine = [W.Workflow(row["id"], row["name"],
                           scope=row.get("scope", W.SCOPE_EPISODE),
                           activity_ids=tuple(row["activity_ids"]))
                for row in json.loads(self._state(self.CUSTOM, "[]"))
                if row.get("scope", W.SCOPE_EPISODE) == scope]
        return (list(W.builtin_workflows(scope))
                + [w for w in offered if w.scope == scope] + mine)

    def workflow(self, scope: str = W.SCOPE_EPISODE, offered=()):
        """The one this show uses, falling back to the first shipped one.

        A workflow that has been deleted, or that belonged to a plugin now
        gone, falls back rather than leaving the show with no way of working.
        """
        available = self.workflows(scope, offered)
        wanted = self._state(self.IN_USE + scope)
        for candidate in available:
            if candidate.id == wanted:
                return candidate
        return available[0] if available else None

    def use_workflow(self, workflow_id: str, scope: str = W.SCOPE_EPISODE,
                     offered=()) -> None:
        """Choose which one this show uses."""
        if workflow_id not in {w.id for w in self.workflows(scope, offered)}:
            raise ShowError(f"no workflow called {workflow_id!r}")
        self._set_state(self.IN_USE + scope, workflow_id)

    def save_workflow(self, workflow) -> None:
        """Store one the user made or changed.

        Not under a shipped workflow's id: the shipped one answers to it
        first, so the copy would be stored and never read.
        """
        if not workflow.id:
            raise ShowError("a workflow needs an id")
        if any(shipped.id == workflow.id
               for shipped in W.builtin_workflows(workflow.scope)):
            raise ShowError(f"{workflow.id!r} is a shipped workflow's id")
        rows = [row for row in json.loads(self._state(self.CUSTOM, "[]"))
                if row["id"] != workflow.id]
        rows.append({"id": workflow.id, "name": workflow.name,
                     "scope": workflow.scope,
                     "activity_ids": list(workflow.activity_ids)})
        self._set_state(self.CUSTOM, json.dumps(rows, ensure_ascii=False))

    def delete_workflow(self, workflow_id: str) -> None:
        """Forget one of yours. A shipped one cannot be deleted."""
        rows = [row for row in json.loads(self._state(self.CUSTOM, "[]"))
                if row["id"] != workflow_id]
        self._set_state(self.CUSTOM, json.dumps(rows, ensure_ascii=False))

    def missing_required(self, target: str, target_id: int = 1) -> list:
        """The required fields of one thing with nothing in them.

        What a directory refuses a feed over, as definitions rather than
        keys, so a caller can label them and go to them.

        A `bool` is never missing: an unticked box is an answer, and
        `itunes:explicit` is written either way, so asking the user to "fill
        in" one would be asking them to agree with a default.
        """
        values = self.all_fields(target, target_id)
        return [definition for definition in self.catalogue.for_target(target)
                if definition.required and definition.type != "bool"
                and values.get(definition.key) in (None, "", [], ())]

    # ---- bookmarks -------------------------------------------------------
    # Kept in the show file so they travel when a show is copied: a note saying
    # "pickup to re-record" is about the work, not about this installation.
    def bookmarks(self) -> list[Bookmark]:
        """Every bookmark, newest first, with the episode's title alongside."""
        return [Bookmark(**dict(row)) for row in self._db.execute(
            "SELECT b.id, b.episode_id, b.label, b.at_ms, b.created_at, "
            "       e.title AS episode_title "
            "FROM bookmark b JOIN episode e ON e.id = b.episode_id "
            "ORDER BY b.created_at DESC, b.id DESC")]

    def add_bookmark(self, episode_id: int, label: str,
                     at_ms: int | None = None) -> Bookmark:
        """Mark somewhere worth coming back to.

        *at_ms* is ``None`` for the episode itself and a position for a moment
        inside it, which is the difference between "finish this one" and
        "pickup to re-record, right here".
        """
        label = (label or "").strip()
        if not label:
            raise ShowError("a bookmark needs a label; that is the whole point")
        episode = self.episode(episode_id)          # raises if there is none
        with self._write() as db:
            cursor = db.execute(
                "INSERT INTO bookmark (episode_id, label, at_ms, created_at) "
                "VALUES (?,?,?,?)", (episode_id, label, at_ms, _now()))
            bookmark_id = cursor.lastrowid
        return Bookmark(id=bookmark_id, episode_id=episode_id, label=label,
                        at_ms=at_ms, created_at=_now(),
                        episode_title=episode.title)

    def remove_bookmark(self, bookmark_id: int) -> None:
        with self._write() as db:
            db.execute("DELETE FROM bookmark WHERE id = ?", (bookmark_id,))

    # ---- what the user marked done by hand -------------------------------
    def marks(self, scope: str, target_id: int) -> set[str]:
        return {r[0] for r in self._db.execute(
            "SELECT activity FROM mark WHERE scope = ? AND target_id = ?",
            (scope, target_id))}

    def mark(self, scope: str, target_id: int, activity: str,
             done: bool = True) -> None:
        with self._write() as db:
            if done:
                db.execute("INSERT OR IGNORE INTO mark (scope, target_id, "
                           "activity) VALUES (?,?,?)",
                           (scope, target_id, activity))
            else:
                db.execute("DELETE FROM mark WHERE scope = ? AND target_id = ? "
                           "AND activity = ?", (scope, target_id, activity))

    # ---- the show itself -------------------------------------------------
    @property
    def slug(self) -> str:
        return self._db.execute("SELECT slug FROM show").fetchone()["slug"]

    @property
    def title(self) -> str:
        return self._db.execute("SELECT title FROM show").fetchone()["title"]

    def show_field(self, key: str):
        return self.field(F.SHOW, 1, key)

    def set_show_field(self, key: str, value) -> None:
        self.set_field(F.SHOW, 1, key, value)
