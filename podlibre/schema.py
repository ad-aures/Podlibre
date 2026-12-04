"""
The shape of a show file.

A show is a folder; everything in it that is not audio lives in one SQLite
database beside the audio. This module holds that database's schema and the
migrations that carry an older one forward.

Two decisions are visible in the tables below and worth stating plainly.

**Audio is not in the database.** A show is tens of gigabytes of audio and a few
megabytes of everything else, and the two want different treatment: files for the
audio, so any other tool can read it and a backup can deduplicate it; a
transaction log for the rest, so an interrupted edit never leaves half a change
behind. A clip names its source as a path *relative to the show folder*, so the
folder can be moved, renamed or copied to another operating system and still open.

**Metadata is rows, not columns.** iTunes defines a set of podcast tags,
Podcasting 2.0 defines more each year, and a plugin may invent one tomorrow.
Making each a column would mean a schema migration — and a release of Podlibre —
for every field anyone ever wants. So a field is described by a row in
``field_def`` and its values live in ``field_value``. See :mod:`podlibre.fields`.

The exception is the handful of fields that every list and every search touches:
an episode's title is a column, because a join for it on every row of every list
is a cost paid forever to avoid a special case paid once. Such a field is still
in the catalogue, marked with where it is really stored, so nothing outside this
layer has to know the difference.
"""

#: Bumped whenever the statements below change. :data:`MIGRATIONS` must grow a
#: matching entry, or an existing show file cannot be opened by the new code.
SCHEMA_VERSION = 3

#: Applied in order to a brand-new file.
SCHEMA = """
CREATE TABLE schema_version (
    version     INTEGER NOT NULL
);

-- Exactly one row: the show this file describes.
CREATE TABLE show (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    slug        TEXT    NOT NULL,
    title       TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE TABLE episode (
    id          INTEGER PRIMARY KEY,
    -- Also the folder name under episodes/, so it is a slug and it is unique.
    slug        TEXT    NOT NULL UNIQUE,
    title       TEXT    NOT NULL DEFAULT '',
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

-- A lane in the editor: a microphone, a music bed.
CREATE TABLE track (
    id          INTEGER PRIMARY KEY,
    episode_id  INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    position    INTEGER NOT NULL DEFAULT 0,
    muted       INTEGER NOT NULL DEFAULT 0,
    solo        INTEGER NOT NULL DEFAULT 0,
    gain_db     REAL    NOT NULL DEFAULT 0
);

-- A piece of audio on a track. `source` is relative to the show folder, and
-- so is `original`: the recording the clip was first given, which `source`
-- stops being once a filter points the clip at a copy. Null in a clip made
-- before the column was, where `source` is all there is.
--
-- The last line is laid out as `ALTER TABLE ... ADD COLUMN` leaves it, so a
-- migrated file and a fresh one hold the same statement.
CREATE TABLE clip (
    id              INTEGER PRIMARY KEY,
    track_id        INTEGER NOT NULL REFERENCES track(id) ON DELETE CASCADE,
    source          TEXT    NOT NULL,
    start_ms        INTEGER NOT NULL,
    source_start_ms INTEGER NOT NULL DEFAULT 0,
    duration_ms     INTEGER NOT NULL
, original TEXT);

CREATE TABLE chapter (
    id          INTEGER PRIMARY KEY,
    episode_id  INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
    start_ms    INTEGER NOT NULL,
    title       TEXT    NOT NULL,
    image       TEXT,
    url         TEXT
);

-- A voice. Diarisation invents the label; the user supplies the name, once.
CREATE TABLE speaker (
    id          INTEGER PRIMARY KEY,
    episode_id  INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
    label       TEXT    NOT NULL,
    name        TEXT
);

CREATE TABLE segment (
    id          INTEGER PRIMARY KEY,
    episode_id  INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
    speaker_id  INTEGER REFERENCES speaker(id) ON DELETE SET NULL,
    start_ms    INTEGER NOT NULL,
    end_ms      INTEGER NOT NULL,
    text        TEXT    NOT NULL
);

-- What a field *is*. Shipped for iTunes and Podcasting 2.0; added to by plugins.
-- Keyed by (key, target): the iTunes vocabulary deliberately uses one name on
-- a show and on an episode -- title, description, image, explicit -- and they
-- are different fields with different values.
CREATE TABLE field_def (
    key         TEXT    NOT NULL,
    target      TEXT    NOT NULL CHECK (target IN ('show', 'episode')),
    type        TEXT    NOT NULL,
    choices     TEXT,              -- JSON array, for 'choice' and 'list'
    label_key   TEXT,              -- translation key; NULL means use the key
    rss_tag     TEXT,              -- where it goes on the way out, if anywhere
    id3_frame   TEXT,
    owner       TEXT    NOT NULL,  -- 'itunes', 'podcast2', or a plugin id
    shared      INTEGER NOT NULL DEFAULT 1,
    -- Set when the value really lives in a column, e.g. 'episode.title'.
    stored      TEXT,
    PRIMARY KEY (key, target)
);

CREATE TABLE field_value (
    key         TEXT    NOT NULL,
    target      TEXT    NOT NULL,
    target_id   INTEGER NOT NULL,
    value       TEXT,
    PRIMARY KEY (key, target, target_id),
    FOREIGN KEY (key, target) REFERENCES field_def(key, target) ON DELETE CASCADE
);

-- Which workflow this show uses, and anything else the engine must remember.
CREATE TABLE workflow_state (
    key         TEXT    PRIMARY KEY,
    value       TEXT
);

-- Activities the user marked done by hand, for the ones that leave no trace.
CREATE TABLE mark (
    scope       TEXT    NOT NULL,
    target_id   INTEGER NOT NULL,
    activity    TEXT    NOT NULL,
    PRIMARY KEY (scope, target_id, activity)
);

-- A correction rule. Travels with the show, which is the point of keeping it here.
CREATE TABLE dictionary_rule (
    id          INTEGER PRIMARY KEY,
    pattern     TEXT    NOT NULL,
    replacement TEXT    NOT NULL,
    regex       INTEGER NOT NULL DEFAULT 0,
    position    INTEGER NOT NULL DEFAULT 0
);

-- Somewhere the user wants to come back to. An episode, or a moment inside
-- one: `at_ms` is null for "this episode" and set for "this point in it".
--
-- In the show file rather than in the application's own state, so a bookmark
-- travels when a show is copied to another machine. A note saying "pickup to
-- re-record" is about the work, not about this installation.
CREATE TABLE bookmark (
    id          INTEGER PRIMARY KEY,
    episode_id  INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
    label       TEXT    NOT NULL,
    at_ms       INTEGER,
    created_at  TEXT    NOT NULL
);

CREATE INDEX idx_track_episode   ON track(episode_id, position);
CREATE INDEX idx_clip_track      ON clip(track_id, start_ms);
CREATE INDEX idx_chapter_episode ON chapter(episode_id, start_ms);
CREATE INDEX idx_speaker_episode ON speaker(episode_id);
CREATE INDEX idx_segment_episode ON segment(episode_id, start_ms);
CREATE INDEX idx_value_target    ON field_value(target, target_id);
CREATE INDEX idx_episode_pos     ON episode(position);
CREATE INDEX idx_bookmark_ep     ON bookmark(episode_id, at_ms);
"""

#: ``{version_it_produces: sql}``. A file at version *n* is brought to
#: :data:`SCHEMA_VERSION` by running every entry above *n*, in order, each in
#: a transaction of its own.
#:
#: Each entry must produce exactly what :data:`SCHEMA` produces at that version,
#: or a migrated file and a fresh one quietly differ -- which is the failure
#: that only appears on the machines of people who have been using Podlibre
#: longest. ``tests/test_show.py`` compares the two for every version.
MIGRATIONS: dict[int, str] = {
    # Bookmarks. Added after the first show files existed, which is why the
    # table appears both here and in SCHEMA: a new file gets it from SCHEMA,
    # an existing one from this.
    2: """
    CREATE TABLE bookmark (
        id          INTEGER PRIMARY KEY,
        episode_id  INTEGER NOT NULL REFERENCES episode(id) ON DELETE CASCADE,
        label       TEXT    NOT NULL,
        at_ms       INTEGER,
        created_at  TEXT    NOT NULL
    );
    CREATE INDEX idx_bookmark_ep ON bookmark(episode_id, at_ms);
    """,
    # The recording a clip was first given.
    3: """
    ALTER TABLE clip ADD COLUMN original TEXT;
    """,
}
