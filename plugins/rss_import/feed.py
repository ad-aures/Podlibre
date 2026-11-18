"""
Reading a podcast feed.

Hand it the XML, get back two dictionaries whose keys are Podlibre field names:
``{"show": {…}, "episodes": [{…}, …]}``. Nothing here opens a show file, reaches
the network or touches a widget, so it can be tested against saved documents --
and the dialects of podcast feeds stay in one place.

**Which tag holds which field is not written here.** It is read from the field
catalogue, whose ``rss_tag`` is what the publisher writes by, so the two cannot
drift: a field a plugin adds with an ``rss_tag`` is imported without this
module hearing about it, and a tag the catalogue does not name is not invented
into a field nothing can store.

The three tables below are what the catalogue cannot say, because it is the
feed format's own business: which tags keep their value in an attribute, where
a richer value hides, and that the enclosure is not a field but instructions
for a download. The publisher keeps its own copy of the first, since plugins
do not import one another.

Real feeds are not tidy, so the rule here is: read what is there, ignore what
is malformed, and never raise on one bad item -- a feed with one broken episode
should import the other forty.
"""
from __future__ import annotations

import re
from datetime import timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from podlibre import fields as F

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
PODCAST = "https://podcastindex.org/namespace/1.0"
CONTENT = "http://purl.org/rss/1.0/modules/content/"
ATOM = "http://www.w3.org/2005/Atom"

NS = {"itunes": ITUNES, "podcast": PODCAST, "content": CONTENT, "atom": ATOM}

#: Tags whose value is an attribute rather than the element's text, which the
#: catalogue does not record: a field saying so would be Podlibre's data model
#: describing somebody else's XML. Reading `<itunes:image>` as text gives the
#: empty string, which is the kind of nothing that looks like a feed with no
#: cover rather than like a bug here.
IN_ATTRIBUTE = {
    "itunes:image": "href",
    "itunes:category": "text",
    "podcast:funding": "url",
    "podcast:transcript": "url",
    "podcast:chapters": "url",
}

#: Where to look before the tag the catalogue names, for the fields a feed has
#: somewhere richer to keep. `content:encoded` is the whole post where
#: `description` is usually a summary of it, and a channel with no
#: `<description>` normally has `itunes:summary` instead. First one with
#: anything in it wins.
INSTEAD = {
    (F.EPISODE, "description"): ("content:encoded", "description"),
    (F.SHOW, "description"): ("description", "itunes:summary"),
}

#: Not fields: what to fetch, and what to call it. The enclosure is the one
#: part of an item that describes a file rather than the episode.
AUDIO = ("audio_url", "audio_type", "audio_bytes")


class NotAFeed(Exception):
    """The document parsed, but it is not a podcast feed."""


def _value(element, attribute: str | None):
    """One element's value: an attribute's, or the text inside it."""
    if element is None:
        return None
    found = (element.get(attribute) if attribute
             else (element.text or ""))
    return (found or "").strip() or None


def _bool(value) -> bool | None:
    """iTunes says yes/no; the world says true/false, 1/0, and nothing."""
    if value is None:
        return None
    return str(value).strip().lower() in ("yes", "true", "1")


def _duration(value) -> int | None:
    """Seconds, from ``3604``, ``60:04`` or ``1:00:04``.

    The inverse of :func:`podlibre.fields.spoken`, kept here rather than beside
    it because nothing in the application reads a duration back: a feed is the
    only place one arrives already written.
    """
    if not value:
        return None
    try:
        numbers = [int(float(part)) for part in str(value).strip().split(":")]
    except ValueError:
        return None
    seconds = 0
    for number in numbers:
        seconds = seconds * 60 + number
    return seconds


def _date(value) -> str | None:
    """An ISO date from an RFC 2822 one, which is what RSS uses.

    In UTC and without the offset, which is the shape Podlibre stores a date
    in and reads one back as. Keeping the feed's own offset was more faithful
    and cost the date: the publisher parses a stored date against shapes that
    carry none, so an imported episode was republished with no `<pubDate>`.
    The instant is the same either way.
    """
    if not value:
        return None
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is not None:
        when = when.astimezone(timezone.utc).replace(tzinfo=None)
    return when.isoformat()


def _number(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return None


#: How a value is read for each type the catalogue gives it. Anything else is
#: the string as the feed spells it.
READERS = {"bool": _bool, "duration": _duration, "date": _date,
           "number": _number}


def _without_none(mapping: dict) -> dict:
    return {k: v for k, v in mapping.items() if v not in (None, "", [])}


def _category(channel) -> list:
    """The channel's categories, a subcategory folded into its parent.

    Apple nests one level and reads it nowhere else, and the catalogue stores
    the pair as ``Arts > Books`` -- which is what the publisher writes back
    out, so this is the same join read the other way round.
    """
    out = []
    for found in channel.findall("itunes:category", NS):
        name = _value(found, "text")
        if name is None:
            continue
        inside = _value(found.find("itunes:category", NS), "text")
        out.append(f"{name}{F.SUBCATEGORY}{inside}" if inside else name)
    return out


def _at(element, path: str, kind: str):
    """What *path* holds under *element*, as the field's type wants it.

    The three shapes a feed uses: an element with text, an element whose value
    is an attribute, and an attribute on an element of its own
    (``podcast:season/@name``, which the catalogue does spell out).
    """
    attribute = None
    if "/@" in path:
        path, attribute = path.split("/@", 1)
    else:
        attribute = IN_ATTRIBUTE.get(path.rsplit("/", 1)[-1])

    read = READERS.get(kind, lambda value: value)
    if kind == "list":
        return [found for found in
                (read(_value(one, attribute))
                 for one in element.findall(path, NS)) if found]
    return read(_value(element.find(path, NS), attribute))


def _read(element, definition) -> dict:
    """``{key: value}`` for one field, or nothing at all.

    Nothing rather than an empty value: a feed that is silent about a field and
    a feed that says the field is empty mean the same thing to a podcaster, and
    writing the second of them over something already in a show is the way an
    import loses work.
    """
    for path in INSTEAD.get((definition.target, definition.key),
                            (definition.rss_tag,)):
        value = _at(element, path, definition.type)
        if definition.type == "choice":
            value = _offered(definition, value)
        if value not in (None, "", []):
            return {definition.key: value}
    return {}


def _offered(definition, value):
    """*value* as the field spells it, or nothing if it is not offered.

    Feeds capitalise as they please, and a value the field would refuse
    stops the import that tries to write it.
    """
    said = str(value or "").strip().lower()
    return next((choice for choice in definition.choices
                 if choice.lower() == said), None)


#: The vocabulary this reads by: every shipped field that knows where it goes
#: in a feed. Built once -- it is a dict of thirty-odd frozen definitions, and
#: a feed with four hundred items would otherwise build it four hundred times.
CATALOGUE = F.Catalogue(F.shipped_fields())


def _fields(element, target: str) -> dict:
    values = {}
    for definition in CATALOGUE.exportable(target):
        values.update(_read(element, definition))
    return _without_none(values)


def parse_show(channel) -> dict:
    """The show's fields, keyed as :mod:`podlibre.fields` names them."""
    values = _fields(channel, F.SHOW)
    categories = _category(channel)
    if categories:
        values["category"] = categories
    # The one tag older feeds keep a cover in, and the only one the catalogue
    # cannot name because `image` already names the modern one.
    if "image" not in values:
        values["image"] = _value(channel.find("image/url", NS), None)
    return _without_none(values)


def parse_episode(item) -> dict:
    """One episode. ``audio_url`` is not a field: it is what to fetch."""
    episode = _fields(item, F.EPISODE)
    enclosure = item.find("enclosure")
    if enclosure is not None and enclosure.get("url"):
        episode["audio_url"] = enclosure.get("url")
        episode["audio_type"] = enclosure.get("type") or ""
        episode["audio_bytes"] = _number(enclosure.get("length")) or 0
    return episode


def parse(xml: str | bytes) -> dict:
    """``{"show": {…}, "episodes": [{…}, …]}`` from a feed document.

    Episodes come back newest-first, as feeds order them.
    """
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise NotAFeed(f"this is not XML: {exc}") from exc

    channel = root if root.tag == "channel" else root.find("channel")
    if channel is None:
        raise NotAFeed("no <channel>: an RSS feed has exactly one")

    episodes = []
    for item in channel.findall("item"):
        try:
            episode = parse_episode(item)
        except Exception:                                  # noqa: BLE001
            continue        # one malformed item must not cost the other forty
        if episode.get("title") or episode.get("audio_url"):
            episodes.append(episode)

    return {"show": parse_show(channel), "episodes": episodes}


#: What a content type is called on disk, for a URL that will not say. Only
#: what a podcast feed points at: audio, covers, transcripts, chapters.
SUFFIXES = {
    "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a",
    "audio/aac": ".aac", "audio/ogg": ".ogg", "audio/opus": ".opus",
    "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/flac": ".flac",
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "image/gif": ".gif",
    "text/vtt": ".vtt", "text/plain": ".txt", "text/html": ".html",
    "application/srt": ".srt", "application/x-subrip": ".srt",
    "application/json": ".json", "application/json+chapters": ".json",
}


def file_name(url: str, fallback: str, kind: str = "",
              default: str = "") -> str:
    """A local name for a file, from the URL it came from.

    The URL's last segment where it has one, since that is the name whoever
    published it chose. Where it has none -- a URL that is all query string,
    which is how a host that counts downloads serves them -- *kind* is the
    content type the answer came with.
    """
    name = re.sub(r"[?#].*$", "", url or "").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")
    if name and "." in name:
        return name
    suffix = SUFFIXES.get(kind.split(";")[0].strip().lower(), default)
    return f"{fallback}{suffix}"
