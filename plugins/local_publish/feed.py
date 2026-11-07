"""
Writing a podcast feed.

The counterpart of the importer's parser, and separate for the same reason:
hand it values and tags, get back a document. Nothing of Podlibre is in here
but the field catalogue it writes by, so it is tested against expected output
with no show file -- and read back with the importer's own parser, which is
the only test that proves the two halves agree.

**What goes in the feed is not a list kept here.** The caller walks the field
catalogue and passes every field that declares an `rss_tag`, so a field a
plugin invented reaches the feed without this module having heard of it. That
is what `shared=True` and `rss_tag` have promised since the data model was
written, and this is the first thing to keep the promise.

What this module does know is RSS itself: which tags carry their value in an
attribute, how a boolean is spelled, and what a date looks like.
"""
from __future__ import annotations

import datetime
from email.utils import format_datetime
from xml.etree import ElementTree

from podlibre import fields as F

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
PODCAST = "https://podcastindex.org/namespace/1.0"
ATOM = "http://www.w3.org/2005/Atom"

NAMESPACES = {"itunes": ITUNES, "podcast": PODCAST, "atom": ATOM}

#: Tags whose value is an attribute rather than the element's text. The feed
#: format's own business, which is why it is here and not in the catalogue:
#: `itunes:image` is an empty element with an `href`, and a field saying so
#: would be Podlibre's data model describing somebody else's XML.
#: The one tag that carries another of its own kind inside it.
CATEGORY = "itunes:category"

IN_ATTRIBUTE = {
    "itunes:image": "href",
    # Not element text, which is the mistake this table exists to prevent:
    # a category written as text is a category every directory ignores.
    CATEGORY: "text",
    "podcast:funding": "url",
    "podcast:transcript": "url",
    "podcast:chapters": "url",
}

#: The order a feed is conventionally written in. The caller hands fields
#: over in whatever order the catalogue holds them -- alphabetical, as it
#: happens -- and a channel beginning `itunes:author` before `title` is valid
#: XML that reads like a mistake to anyone who opens it. Tags not named here
#: keep their order and follow, which is what lets a plugin's own tag through
#: without this list having to know about it.
ORDER = (
    "title", "link", "description", "itunes:subtitle", "itunes:summary",
    "language", "copyright", "itunes:author", "itunes:owner/itunes:name",
    "itunes:owner/itunes:email", "itunes:image", "itunes:category",
    "itunes:explicit", "itunes:type", "itunes:complete", "itunes:new-feed-url",
    "guid", "pubDate", "itunes:duration", "itunes:episode", "itunes:season",
    "itunes:episodeType", "itunes:block",
)


def _rank(tag: str) -> int:
    return ORDER.index(tag) if tag in ORDER else len(ORDER)


#: What `type="bool"` is spelled as in a feed. iTunes reads yes/no, and so
#: does every parser that has had to cope with iTunes.
YES, NO = "yes", "no"


def _qualified(tag: str) -> str:
    """``itunes:author`` as the name ElementTree wants."""
    if ":" not in tag:
        return tag
    prefix, rest = tag.split(":", 1)
    return f"{{{NAMESPACES[prefix]}}}{rest}" if prefix in NAMESPACES else rest


def _child(parent, tag: str):
    """The child *tag* of *parent*, made if it is not there.

    Reused rather than repeated, so `itunes:owner/itunes:name` and
    `itunes:owner/itunes:email` end up in one owner element rather than two.
    """
    name = _qualified(tag)
    found = parent.find(name)
    return found if found is not None else ElementTree.SubElement(parent, name)


def rfc_822(value) -> str:
    """A stored date as a feed date. ``2026-10-11`` → ``Sun, 11 Oct 2026 …``.

    A feed reader that cannot parse the date shows the episode as undated or
    drops it, so a date written in the wrong format is worse than none.
    """
    if not value:
        return ""
    text = str(value).strip()
    for shape in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            when = datetime.datetime.strptime(text, shape)
        except ValueError:
            continue
        return format_datetime(when.replace(tzinfo=datetime.timezone.utc))
    return ""


def _written(value, kind: str):
    """One value as the feed spells it, or None for nothing to write."""
    if value is None or value == "" or value == []:
        return None
    if kind == "bool":
        return YES if value else NO
    if kind == "duration":
        return F.spoken(value) or None
    if kind == "date":
        return rfc_822(value) or None
    if kind == "list":
        values = value if isinstance(value, (list, tuple)) else [value]
        return [str(v) for v in values if str(v).strip()] or None
    return str(value)


def _nested(tag: str, value: str):
    """*value* split into the tag's own value and the one nested inside it.

    Only categories nest, and only one deep -- which is what Apple reads.
    Anything else is handed back whole, so a funding URL with a chevron in it
    stays a URL.
    """
    if tag != CATEGORY:
        return value, ""
    head, _separator, inside = value.partition(F.SUBCATEGORY)
    return head, inside


def _put(parent, tag: str, value) -> None:
    """Write one already-spelled value under *parent*, at *tag*.

    Handles the three shapes a feed uses: an element with text, an element
    whose value is an attribute, and an attribute on an element of its own
    (`podcast:season/@name`).
    """
    if "/@" in tag:
        path, attribute = tag.split("/@", 1)
        _child(parent, path).set(attribute, value)
        return
    element = parent
    *ancestors, last = tag.split("/")
    for step in ancestors:
        element = _child(element, step)
    if last in IN_ATTRIBUTE:
        # A new element every time, never a reused one: a show has several
        # categories, and setting the attribute again on the one already
        # there kept the last and lost the rest. Only the *path* above is
        # shared, which is what puts both owner tags in one owner element.
        written = ElementTree.SubElement(element, _qualified(last))
        head, inside = _nested(last, value)
        written.set(IN_ATTRIBUTE[last], head)
        if inside:
            # Apple nests a subcategory inside its category and reads it
            # nowhere else, so a flat "Arts > Books" is a category every
            # directory ignores.
            ElementTree.SubElement(written, _qualified(last)).set(
                IN_ATTRIBUTE[last], inside)
        return
    ElementTree.SubElement(element, _qualified(last)).text = value


def _fill(parent, fields) -> None:
    """*fields* is ``[(tag, type, value), …]`` -- what the catalogue says."""
    for tag, kind, value in sorted(fields, key=lambda f: _rank(f[0])):
        written = _written(value, kind)
        if written is None:
            continue
        for one in (written if isinstance(written, list) else [written]):
            _put(parent, tag, one)


def build(channel, items, *, generator: str = "Podlibre") -> str:
    """The whole feed, as text.

    :param channel: ``[(tag, type, value), …]`` for the show.
    :param items: one dict per episode, ``{"fields": [(tag, type, value), …],
        "enclosure": {"url": …, "length": …, "type": …}}``. An episode with no
        enclosure is written without one rather than left out: it is still an
        episode, and a feed that silently drops things is worse than one with
        a gap somebody can see.
    """
    for prefix, uri in NAMESPACES.items():
        ElementTree.register_namespace(prefix, uri)

    # The declarations are ElementTree's to write, from the names actually
    # used. Setting them here as well produced each one twice, which is not
    # XML -- and a feed that will not parse is worse than one missing a tag.
    rss = ElementTree.Element("rss", {"version": "2.0"})
    feed = ElementTree.SubElement(rss, "channel")
    _fill(feed, channel)
    ElementTree.SubElement(feed, "generator").text = generator

    for item in items:
        entry = ElementTree.SubElement(feed, "item")
        _fill(entry, item.get("fields", ()))
        enclosure = item.get("enclosure")
        if enclosure and enclosure.get("url"):
            ElementTree.SubElement(entry, "enclosure", {
                "url": str(enclosure["url"]),
                "length": str(enclosure.get("length", 0)),
                "type": str(enclosure.get("type", "audio/mpeg"))})

    ElementTree.indent(rss, space="  ")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            + ElementTree.tostring(rss, encoding="unicode") + "\n")
