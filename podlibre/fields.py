"""
Fields: what a show and an episode can be said to have.

Almost nothing about podcast metadata is fixed. The iTunes podcast tags are one
vocabulary, Podcasting 2.0 adds to itself every year, and a plugin may invent a
field tomorrow that nobody has thought of. So a field is not a column and not a
class: it is a :class:`FieldDef`, which is a row.

Three layers, one mechanism:

* **base** — the iTunes vocabulary, shipped, always present
* **extended** — Podcasting 2.0, shipped, and left out of a show made without it
* **added** — whatever a plugin registers when it is installed

None of the three is special-cased anywhere. Adding a field is inserting a row,
and only the third layer needs anyone's permission.

Because a definition carries ``rss_tag`` and ``id3_frame``, an exporter written
before a field existed still emits it correctly: it walks the catalogue rather
than a list of tags it was taught. And ``shared`` is what lets one plugin read
another's field — the show-notes writer declares ``notes_html``, the publisher
reads it, and neither needs to know the other exists.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

#: Who a definition came from. Plugins use their own id.
OWNER_ITUNES = "itunes"
OWNER_PODCAST2 = "podcast2"

#: What a value may be. The editor picks a widget from this, and so does a
#: plugin's ``field_editor`` surface.
TYPES = ("text", "longtext", "html", "url", "email", "number", "duration",
         "date", "bool", "choice", "list", "image")

SHOW = "show"
EPISODE = "episode"


@dataclass(frozen=True)
class FieldDef:
    """One field, as data.

    :param key: unique, with *target*, across every layer. A plugin should
        prefix its own.
    :param target: ``show`` or ``episode`` — what it attaches to.
    :param type: one of :data:`TYPES`.
    :param choices: the permitted values of a ``choice``, or the vocabulary
        a ``list`` is picked from.
    :param label_key: translation key for the label. ``None`` means the key
        itself is shown, which is only reasonable for a field nobody sees.
    :param rss_tag: the tag to emit on export, if any.
    :param id3_frame: the ID3 frame to write into an exported MP3, if any.
    :param owner: :data:`OWNER_ITUNES`, :data:`OWNER_PODCAST2`, or a plugin id.
    :param shared: whether other plugins may read it. Shipped fields always are.
    :param required: whether a feed is invalid without it. Marked in the form,
        and not enforced: a half-filled show is a normal state to be in while
        the work is going on, and a form that refuses to be left is worse than
        a feed one directory complains about. Not stored in the show file --
        :meth:`podlibre.show.Show._load_catalogue` reads it from the shipped
        vocabulary, so the rules a show is held to are the ones this build
        knows, and a plugin's own field is marked while it is loaded.
    :param stored: set when the value really lives in a column, as
        ``"episode.title"``. The catalogue stays complete; only this layer knows.
    """

    key: str
    target: str
    type: str = "text"
    choices: tuple[str, ...] = ()
    label_key: str | None = None
    rss_tag: str | None = None
    id3_frame: str | None = None
    owner: str = OWNER_ITUNES
    shared: bool = True
    required: bool = False
    stored: str | None = None

    def __post_init__(self):
        if not self.key:
            raise ValueError("a field needs a key")
        if self.target not in (SHOW, EPISODE):
            raise ValueError(f"unknown field target {self.target!r}")
        if self.type not in TYPES:
            raise ValueError(f"unknown field type {self.type!r}")
        if self.type == "choice" and not self.choices:
            raise ValueError(f"{self.key}: a choice field needs choices")

    @property
    def column(self) -> str | None:
        """The column name when :attr:`stored` names one, else ``None``."""
        return self.stored.split(".", 1)[1] if self.stored else None

    def coerce(self, value):
        """Return *value* in the shape this field stores, or raise.

        Values are kept as text in the database — SQLite is forgiving and the
        catalogue is the authority — so this is where a number becomes a number
        on the way back out, and where a choice is held to its choices.
        """
        if value is None:
            return None
        if self.type == "choice" and value not in self.choices:
            raise ValueError(f"{self.key}: {value!r} is not one of {self.choices}")
        if self.type == "bool":
            return bool(value)
        if self.type in ("number", "duration"):
            return int(value)
        if self.type == "list":
            return list(value) if not isinstance(value, str) else json.loads(value)
        return str(value)

    def to_text(self, value) -> str | None:
        """Render a coerced value for storage."""
        if value is None:
            return None
        if self.type == "bool":
            return "1" if value else "0"
        if self.type == "list":
            return json.dumps(list(value), ensure_ascii=False)
        return str(value)

    def from_text(self, text: str | None):
        """The inverse of :meth:`to_text`.

        Text that cannot be read as this field's type comes back as the text:
        a damaged value should not stop a show opening.
        """
        if text is None:
            return None
        if self.type == "bool":
            return text not in ("", "0", "false", "False")
        try:
            return self.coerce(text)
        except ValueError:
            return text


def spoken(seconds) -> str:
    """``3723`` as ``1:02:03``. Hours only when there are any.

    Here because this module owns the ``duration`` type. One spelling of the
    convention: the length of a clip on the import page, the length in the
    feed and a bookmark's timecode in the window were three copies of these
    five lines, and a fix to any of them reached one caller.

    Anything that is not a number comes back empty rather than raising: a
    feed is written from whatever the catalogue holds, and a field a user
    typed into is not guaranteed to hold an integer.
    """
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return ""
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    return (f"{hours}:{minutes:02d}:{seconds:02d}" if hours
            else f"{minutes}:{seconds:02d}")


def _f(key, target, **kw) -> FieldDef:
    """A base-layer definition; its label key is derived from its own key."""
    return FieldDef(key=key, target=target, label_key=f"field.{key}", **kw)


def _p(key, target, **kw) -> FieldDef:
    """An extended-layer definition."""
    return _f(key, target, owner=OWNER_PODCAST2, **kw)


#: How a category and the one inside it are joined in a single value, as
#: "Arts > Books". One string per category, because a field holds values and
#: not trees -- the feed writer is what turns it back into Apple's nesting.
SUBCATEGORY = " > "

#: Apple Podcasts' categories, which are the ones every directory reads: a
#: podcast with a category Apple does not list is a podcast listed under
#: nothing. Nineteen of them, with the subcategories Apple publishes beside
#: them, flattened with :data:`SUBCATEGORY` and kept in Apple's own order.
#:
#: Data rather than a form: the metadata editor offers these and the feed
#: writer nests them, and neither has a list of its own.
#:
#: Copied from Apple's own page, which is the only authority on it:
#: https://podcasters.apple.com/support/1691-apple-podcasts-categories
APPLE_CATEGORIES: tuple[str, ...] = tuple(
    parent if child is None else f"{parent}{SUBCATEGORY}{child}"
    for parent, children in (
        ("Arts", ("Books", "Design", "Fashion & Beauty", "Food",
                  "Performing Arts", "Visual Arts")),
        ("Business", ("Careers", "Entrepreneurship", "Investing",
                      "Management", "Marketing", "Non-Profit")),
        ("Comedy", ("Comedy Interviews", "Improv", "Stand-Up")),
        ("Education", ("Courses", "How To", "Language Learning",
                       "Self-Improvement")),
        ("Fiction", ("Comedy Fiction", "Drama", "Science Fiction")),
        ("Government", ()),
        ("History", ()),
        ("Health & Fitness", ("Alternative Health", "Fitness", "Medicine",
                              "Mental Health", "Nutrition", "Sexuality")),
        ("Kids & Family", ("Education for Kids", "Parenting",
                           "Pets & Animals", "Stories for Kids")),
        ("Leisure", ("Animation & Manga", "Automotive", "Aviation", "Crafts",
                     "Games", "Hobbies", "Home & Garden", "Video Games")),
        ("Music", ("Music Commentary", "Music History", "Music Interviews")),
        ("News", ("Business News", "Daily News", "Entertainment News",
                  "News Commentary", "Politics", "Sports News", "Tech News")),
        ("Religion & Spirituality",
         ("Buddhism", "Christianity", "Hinduism", "Islam", "Judaism",
          "Religion", "Spirituality")),
        ("Science", ("Astronomy", "Chemistry", "Earth Sciences",
                     "Life Sciences", "Mathematics", "Natural Sciences",
                     "Nature", "Physics", "Social Sciences")),
        ("Society & Culture", ("Documentary", "Personal Journals",
                               "Philosophy", "Places & Travel",
                               "Relationships")),
        # "Football" and "Soccer" are the values a feed carries; Apple shows
        # them as "American Football" and "Football (Soccer)". The value is
        # what a directory matches on, so the value is what is offered.
        ("Sports", ("Baseball", "Basketball", "Cricket", "Fantasy Sports",
                    "Football", "Golf", "Hockey", "Rugby", "Running",
                    "Soccer", "Swimming", "Tennis", "Volleyball",
                    "Wilderness", "Wrestling")),
        ("Technology", ()),
        ("True Crime", ()),
        ("TV & Film", ("After Shows", "Film History", "Film Interviews",
                       "Film Reviews", "TV Reviews")),
    )
    for child in (None, *children))

#: What Apple reads: the first three categories of a feed, and no more.
CATEGORY_LIMIT = 3

#: The iTunes podcast vocabulary. The base layer: always present, never off.
#: Shown first in the metadata editor because it is what every directory reads.
#:
#: The ones marked ``required`` are the ones Apple's directory refuses a feed
#: without -- a channel title, description, language, image, category and
#: explicit mark, and a title per episode. An episode's guid is required too
#: and is not marked, because the publisher writes one when it is empty rather
#: than asking the user for it.
ITUNES_FIELDS: tuple[FieldDef, ...] = (
    # --- the show ---------------------------------------------------------
    _f("title", SHOW, rss_tag="title", stored="show.title", required=True),
    _f("description", SHOW, type="longtext", rss_tag="description",
       required=True),
    _f("link", SHOW, type="url", rss_tag="link"),
    _f("language", SHOW, rss_tag="language", required=True),
    _f("copyright", SHOW, rss_tag="copyright"),
    _f("author", SHOW, rss_tag="itunes:author", id3_frame="TPE1"),
    _f("owner_name", SHOW, rss_tag="itunes:owner/itunes:name"),
    _f("owner_email", SHOW, type="email", rss_tag="itunes:owner/itunes:email"),
    _f("image", SHOW, type="image", rss_tag="itunes:image", id3_frame="APIC",
       required=True),
    # A list with choices: a podcaster picks from Apple's own categories
    # rather than typing one, because a category spelled anything but
    # Apple's way is a category no directory matches.
    _f("category", SHOW, type="list", rss_tag="itunes:category",
       choices=APPLE_CATEGORIES, required=True),
    _f("explicit", SHOW, type="bool", rss_tag="itunes:explicit",
       required=True),
    _f("show_type", SHOW, type="choice", choices=("episodic", "serial"),
       rss_tag="itunes:type"),
    _f("complete", SHOW, type="bool", rss_tag="itunes:complete"),
    _f("new_feed_url", SHOW, type="url", rss_tag="itunes:new-feed-url"),

    # --- an episode -------------------------------------------------------
    _f("title", EPISODE, rss_tag="title", stored="episode.title",
       required=True),
    _f("description", EPISODE, type="html", rss_tag="description"),
    _f("subtitle", EPISODE, rss_tag="itunes:subtitle"),
    _f("summary", EPISODE, type="longtext", rss_tag="itunes:summary"),
    _f("guid", EPISODE, rss_tag="guid"),
    _f("pub_date", EPISODE, type="date", rss_tag="pubDate", id3_frame="TDRC"),
    _f("duration", EPISODE, type="duration", rss_tag="itunes:duration",
       id3_frame="TLEN"),
    _f("episode_number", EPISODE, type="number", rss_tag="itunes:episode",
       id3_frame="TRCK"),
    _f("season", EPISODE, type="number", rss_tag="itunes:season"),
    _f("episode_type", EPISODE, type="choice",
       choices=("full", "trailer", "bonus"), rss_tag="itunes:episodeType"),
    _f("explicit", EPISODE, type="bool", rss_tag="itunes:explicit"),
    _f("image", EPISODE, type="image", rss_tag="itunes:image", id3_frame="APIC"),
    _f("block", EPISODE, type="bool", rss_tag="itunes:block"),
)

#: Podcasting 2.0. The extended layer: shipped, and switchable off for a
#: podcaster whose host does not understand it. A starting set rather than the
#: whole namespace — the catalogue is a table precisely so this can grow without
#: a release of Podlibre.
PODCAST2_FIELDS: tuple[FieldDef, ...] = (
    # --- the show ---------------------------------------------------------
    _p("podcast_guid", SHOW, rss_tag="podcast:guid"),
    _p("locked", SHOW, type="bool", rss_tag="podcast:locked"),
    _p("funding", SHOW, type="url", rss_tag="podcast:funding"),
    _p("license", SHOW, rss_tag="podcast:license"),
    _p("medium", SHOW, type="choice",
       choices=("podcast", "music", "video", "film", "audiobook",
                "newsletter", "blog"),
       rss_tag="podcast:medium"),

    # --- an episode -------------------------------------------------------
    _p("transcript", EPISODE, type="url", rss_tag="podcast:transcript"),
    _p("chapters_url", EPISODE, type="url", rss_tag="podcast:chapters"),
    _p("person", EPISODE, type="list", rss_tag="podcast:person"),
    _p("soundbite", EPISODE, type="list", rss_tag="podcast:soundbite"),
    _p("episode_license", EPISODE, rss_tag="podcast:license"),
    _p("season_name", EPISODE, rss_tag="podcast:season/@name"),

    # `podcast:location`, on either the show or an episode, is deliberately
    # absent. The tag is of no use without the `geo` or `osm` attribute
    # beside it, and turning a place somebody typed into coordinates means
    # asking a geocoding service over the network. That belongs to a plugin
    # that can do the asking; a plain text field here would write a name no
    # directory can place.
)


def shipped_fields(include_podcast2: bool = True) -> tuple[FieldDef, ...]:
    """Every field Podlibre itself defines."""
    return ITUNES_FIELDS + (PODCAST2_FIELDS if include_podcast2 else ())


class Catalogue:
    """The fields a particular show knows about, keyed by ``(target, key)``.

    A key may be used once per target, so ``title`` and ``explicit`` can mean one
    thing on a show and another on an episode — which is exactly what the iTunes
    vocabulary does.
    """

    def __init__(self, defs=()):
        self._by_target: dict[tuple[str, str], FieldDef] = {}
        for definition in defs:
            self.add(definition)

    def add(self, definition: FieldDef) -> None:
        """Register *definition*, refusing to shadow a field someone else owns.

        A plugin replacing another plugin's field would be a silent way for one
        extension to change another's data, so it is an error rather than a
        last-one-wins race.
        """
        slot = (definition.target, definition.key)
        existing = self._by_target.get(slot)
        if existing is not None and existing.owner != definition.owner:
            raise ValueError(
                f"{definition.owner} cannot define {definition.key!r} on "
                f"{definition.target}: {existing.owner} already defines it")
        self._by_target[slot] = definition

    def get(self, target: str, key: str) -> FieldDef | None:
        return self._by_target.get((target, key))

    def require(self, target: str, key: str) -> FieldDef:
        definition = self.get(target, key)
        if definition is None:
            raise KeyError(f"no field {key!r} on {target}")
        return definition

    def for_target(self, target: str) -> tuple[FieldDef, ...]:
        return tuple(d for (t, _), d in sorted(self._by_target.items()) if t == target)

    def exportable(self, target: str) -> tuple[FieldDef, ...]:
        """Fields that know where they go in a feed — what an exporter walks."""
        return tuple(d for d in self.for_target(target) if d.rss_tag)

    def __len__(self) -> int:
        return len(self._by_target)

    def __iter__(self):
        return iter(self._by_target.values())
