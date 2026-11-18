"""
Where Podlibre's own files are.

Four modules were each working out the project root from their own ``__file__``,
which is the same expression written four times and four places to change if the
layout ever moves.
"""
from __future__ import annotations

import os

#: The project root — the folder holding ``podlibre/``, ``locales/``, ``themes/``
#: and ``plugins/``. In a frozen build this is the extraction directory, which
#: is where the last three land as bundled data.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LOCALES = os.path.join(ROOT, "locales")
THEMES = os.path.join(ROOT, "themes")
PLUGINS = os.path.join(ROOT, "plugins")
#: PodcastFont and its glyph map: the icons only podcasting has.
FONTS = os.path.join(ROOT, "fonts")

#: The application's own mark, drawn from the vector at whatever size the
#: desktop asks for. `tools/make-icons.py` turns the same file into the .ico and
#: .icns that Windows and macOS want embedded in the executable.
ICON = os.path.join(ROOT, "podlibre.svg")

#: The logo: the whole squid, rather than the square mark cropped out of it for
#: the icon. Tall, so it is given a height and takes whatever width it needs.
LOGO = os.path.join(ROOT, "ondine.svg")

#: The same squid as one flat shape, for the places an icon goes: a single
#: path with no colour in it, drawn in whatever ink the theme is using, the
#: way every other icon on screen is.
MARK = os.path.join(ROOT, "bw-ico.svg")

#: What the project has to say about this build, as it shipped. The same file
#: is read from the repository at every launch; this copy is what a first run
#: with no network draws. See `podlibre/notice.py`.
NOTICE = os.path.join(ROOT, "notice.json")
