"""
Reading a podcast feed.

Pure parsing, with nothing of Podlibre in it: hand it the XML, get back two
dictionaries whose keys are Podlibre field names. That makes it testable against
saved feeds with no network, no show file and no plugin host, which is most of
why it is a separate module.

Real feeds are not tidy. They mix namespaces, repeat tags the specification says
appear once, put durations in three different formats, and occasionally close
nothing. So the rule here is: read what is there, ignore what is malformed, and
never raise on one bad item — a feed with one broken episode should import the
other forty.
"""
from __future__ import annotations

import re
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
PODCAST = "https://podcastindex.org/namespace/1.0"
CONTENT = "http://purl.org/rss/1.0/modules/content/"
ATOM = "http://www.w3.org/2005/Atom"

NS = {"itunes": ITUNES, "podcast": PODCAST, "content": CONTENT, "atom": ATOM}


class NotAFeed(Exception):
    """The document parsed, but it is not a podcast feed."""


def _text(element, path: str, default=None):
    found = element.find(path, NS)
    if found is None:
        return default
    text = (found.text or "").strip()
    return text or default


def _attr(element, path: str, name: str, default=None):
    found = element.find(path, NS)
    if found is None:
        return default
    return found.get(name, default)


def _bool(value) -> bool | None:
    """iTunes says yes/no; the world says true/false, 1/0, and nothing."""
    if value is None:
        return None
    return str(value).strip().lower() in ("yes", "true", "1")


def _duration(value) -> int | None:
    """Seconds, from ``3604``, ``60:04`` or ``1:00:04``."""
    if not value:
        return None
    parts = str(value).strip().split(":")
    try:
        numbers = [int(float(p)) for p in parts]
    except ValueError:
        return None
    seconds = 0
    for number in numbers:
        seconds = seconds * 60 + number
    return seconds


def _date(value) -> str | None:
    """An ISO date from an RFC 2822 one, which is what RSS uses."""
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError):
        return None


def _int(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return None


def _without_none(mapping: dict) -> dict:
    return {k: v for k, v in mapping.items() if v not in (None, "")}


def parse_show(channel) -> dict:
    """The show's fields, keyed as :mod:`podlibre.fields` names them."""
    categories = [c.get("text") for c in channel.findall("itunes:category", NS)
                  if c.get("text")]
    return _without_none({
        "title": _text(channel, "title"),
        "description": _text(channel, "description") or _text(channel, "itunes:summary"),
        "link": _text(channel, "link"),
        "language": _text(channel, "language"),
        "copyright": _text(channel, "copyright"),
        "author": _text(channel, "itunes:author"),
        "owner_name": _text(channel, "itunes:owner/itunes:name"),
        "owner_email": _text(channel, "itunes:owner/itunes:email"),
        "image": _attr(channel, "itunes:image", "href") or _text(channel, "image/url"),
        "category": categories or None,
        "explicit": _bool(_text(channel, "itunes:explicit")),
        "show_type": _text(channel, "itunes:type"),
        "complete": _bool(_text(channel, "itunes:complete")),
        # Podcasting 2.0
        "podcast_guid": _text(channel, "podcast:guid"),
        "locked": _bool(_text(channel, "podcast:locked")),
        "funding": _attr(channel, "podcast:funding", "url"),
        "license": _text(channel, "podcast:license"),
        "medium": _text(channel, "podcast:medium"),
    })


def parse_episode(item) -> dict:
    """One episode. ``audio_url`` is not a field: it is what to fetch."""
    enclosure = item.find("enclosure")
    episode = _without_none({
        "title": _text(item, "title"),
        "description": (_text(item, "content:encoded")
                        or _text(item, "description")),
        "summary": _text(item, "itunes:summary"),
        "subtitle": _text(item, "itunes:subtitle"),
        "guid": _text(item, "guid"),
        "pub_date": _date(_text(item, "pubDate")),
        "duration": _duration(_text(item, "itunes:duration")),
        "episode_number": _int(_text(item, "itunes:episode")),
        "season": _int(_text(item, "itunes:season")),
        "episode_type": _text(item, "itunes:episodeType"),
        "explicit": _bool(_text(item, "itunes:explicit")),
        "image": _attr(item, "itunes:image", "href"),
        # Podcasting 2.0
        "transcript": _attr(item, "podcast:transcript", "url"),
        "chapters_url": _attr(item, "podcast:chapters", "url"),
        "episode_location": _text(item, "podcast:location"),
    })
    if enclosure is not None and enclosure.get("url"):
        episode["audio_url"] = enclosure.get("url")
        episode["audio_type"] = enclosure.get("type") or ""
        episode["audio_bytes"] = _int(enclosure.get("length")) or 0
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


def audio_filename(episode: dict, fallback: str = "audio") -> str:
    """A sensible local name for an episode's audio, from its URL."""
    url = episode.get("audio_url") or ""
    name = re.sub(r"[?#].*$", "", url).rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")
    if not name or "." not in name:
        extension = {"audio/mpeg": "mp3", "audio/mp4": "m4a",
                     "audio/x-m4a": "m4a", "audio/aac": "aac",
                     "audio/ogg": "ogg", "audio/opus": "opus",
                     "audio/wav": "wav", "audio/flac": "flac",
                     }.get(episode.get("audio_type", ""), "mp3")
        name = f"{fallback}.{extension}"
    return name
