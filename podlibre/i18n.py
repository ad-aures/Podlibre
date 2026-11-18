"""
Strings, in six languages.

Catalogues are gettext — ``.po`` files — because that is what Weblate,
translators and every existing tool already speak. Podlibre ships English,
French, German, Dutch, Italian and Spanish; a plugin ships its own and is
translated independently of the application.

``.mo`` is read when it is there and ``.po`` when it is not. Requiring a plugin
author to run ``msgfmt`` before their strings appear is the kind of small
friction that stops people writing plugins, and the parser below is forty lines.
"""
from __future__ import annotations

import gettext
import functools
import os
import re

from . import paths

#: Shipped languages. English is the source; the rest are translations of it.
LANGUAGES = {
    "en": "English", "fr": "Français", "de": "Deutsch",
    "nl": "Nederlands", "it": "Italiano", "es": "Español",
}

DEFAULT = "en"

#: Where the application's own catalogues live.
DIRECTORY = paths.LOCALES

#: The application's own catalogue. Set at startup and when the user changes
#: language; read through :func:`t`.
_current = None


def set_language(directory: str, language: str) -> "Catalogue":
    """Point the application at a language. Returns the catalogue it loaded."""
    global _current
    _current = load(directory, language)
    return _current


def t(key: str, **kw) -> str:
    """One of the application's own strings.

    Loads English on first use if nobody has chosen a language. Returning the
    key instead would mean any entry point that forgets to set a language --
    a script, a test, a screenshot -- shows `shows.title` where a word belongs,
    and the mistake is easy to make and embarrassing to find later.
    """
    global _current
    if _current is None:
        _current = load(DIRECTORY, DEFAULT)
    return _current.get(key, **kw)

_PO_ENTRY = re.compile(r'^(msgid|msgstr)\s+"(.*)"$')
_PO_MORE = re.compile(r'^"(.*)"$')


def parse_po(text: str) -> dict[str, str]:
    """``{msgid: msgstr}`` from a ``.po``.

    Handles what a catalogue actually contains: comments, blank lines, and
    strings continued across several lines. Plural forms and contexts are not
    supported — no string in Podlibre needs them yet, and inventing support for
    them now would be guessing at a shape.
    """
    catalogue: dict[str, str] = {}
    key = value = None
    field = None

    def flush():
        # An empty msgstr is an untranslated entry, which is how every
        # translation starts. Storing it would shadow the English fallback and
        # show the key instead of the word.
        if key and value:
            catalogue[key] = value

    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _PO_ENTRY.match(line)
        if match:
            which, content = match.groups()
            if which == "msgid":
                flush()
                key, value, field = _unescape(content), None, "msgid"
            else:
                value, field = _unescape(content), "msgstr"
            continue
        more = _PO_MORE.match(line)
        if more and field:
            addition = _unescape(more.group(1))
            if field == "msgid":
                key = (key or "") + addition
            else:
                value = (value or "") + addition
    flush()
    catalogue.pop("", None)          # the header entry
    return catalogue


#: What a backslash and the character after it stand for in a .po file.
_ESCAPES = {"n": "\n", "t": "\t"}


def _unescape(text: str) -> str:
    # One pass, left to right: replacing each escape in turn read the second
    # half of an escaped backslash as the first half of the next escape.
    return re.sub(r"\\(.)", lambda found: _ESCAPES.get(found.group(1),
                                                       found.group(1)), text)


class Catalogue:
    """The strings for one language, with a fallback to the key itself.

    A missing key returns the key. That is deliberate: it is visible in the
    interface, obvious in a screenshot, and harmless — far better than an empty
    label nobody notices until a user asks what the blank button does.
    """

    def __init__(self, strings: dict[str, str] | None = None,
                 fallback: "Catalogue | None" = None):
        self.strings = dict(strings or {})
        self.fallback = fallback

    def get(self, key: str, **kw) -> str:
        text = self.strings.get(key)
        if text is None and self.fallback is not None:
            text = self.fallback.strings.get(key)
        if text is None:
            text = key
        if kw:
            try:
                return text.format(**kw)
            except (KeyError, IndexError, ValueError):
                # ValueError is a stray brace in a translation.
                return text
        return text


@functools.lru_cache(maxsize=None)
def load(directory: str, language: str = DEFAULT) -> Catalogue:
    """The catalogue in *directory* for *language*, falling back to English.

    *directory* holds ``<language>.po`` or ``<language>.mo`` — the flat layout a
    plugin uses. Nothing here raises: a plugin with no catalogue at all shows
    its keys, which is ugly and still works.

    Remembered, because the same catalogue was read and parsed again for every
    plugin, every time the Plugins screen was rebuilt, and once more by each
    plugin that already held it. `forget()` drops the cache for a test or a
    translator editing a catalogue in place.
    """
    english = _read(directory, DEFAULT) if language != DEFAULT else None
    return Catalogue(_read(directory, language),
                     Catalogue(english) if english else None)


def _read(directory: str, language: str) -> dict[str, str]:
    compiled = os.path.join(directory, f"{language}.mo")
    if os.path.isfile(compiled):
        try:
            with open(compiled, "rb") as handle:
                return dict(gettext.GNUTranslations(handle)._catalog)  # noqa: SLF001
        except (OSError, ValueError):
            pass
    source = os.path.join(directory, f"{language}.po")
    if os.path.isfile(source):
        try:
            with open(source, encoding="utf-8") as handle:
                return parse_po(handle.read())
        except OSError:
            pass
    return {}
