"""
The icons the shell draws, from three sources in order of preference.

**The desktop's own**, through `QIcon.fromTheme`. On GNOME that is Adwaita, and
an icon the user already recognises from every other application beats one this
project invented. Qt finds nothing unless the theme is named, so `use_desktop()`
names it.

**PodcastFont**, for the things the desktop has no icon for because they are
not desktop concepts: a transcript, a chapter list, a soundbite, the Podcasting
2.0 mark. Bundled under the SIL Open Font License, which is why `fonts/OFL.txt`
sits beside it.

**Painted here**, as the fallback. Windows and macOS ship no Adwaita, so
without these the buttons would be empty there; and the obvious alternative --
putting ⌕ and ☰ in a button -- is wrong twice: ⌕ is U+2315 TELEPHONE RECORDER
rather than a magnifier, and an interface font like Cantarell has neither, so
Qt falls back per glyph and the result looks like a mistake.
"""
from __future__ import annotations

import json
import os

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QPainter, QPen,
                           QPixmap)
from PySide6.QtSvg import QSvgRenderer

from .. import paths

#: Where the bundled font and its glyph map live. From `paths`, like every
#: other bundled directory, so a frozen build finds it in the extraction
#: directory rather than beside a source file that is no longer there.
FONTS = paths.FONTS

#: What this project calls an icon -> what the desktop calls it. Symbolic
#: names, which are the ones that take the foreground colour.
#:
#: `assistant` is deliberately absent: the desktop's nearest icon is a star,
#: which already means "favourite" everywhere else, so the spark drawn below is
#: used instead.
DESKTOP_NAMES = {
    "search": "edit-find-symbolic",
    "sidebar": "sidebar-show-symbolic",
    "back": "go-previous-symbolic",
    "bookmark": "user-bookmarks-symbolic",
    "remove": "edit-delete-symbolic",
    "expand": "list-add-symbolic",
    "collapse": "list-remove-symbolic",
    "workflow": "view-list-symbolic",
    "link": "adw-external-link-symbolic",
    "edit": "document-edit-symbolic",
}

#: What only PodcastFont has: the vocabulary of podcasting itself.
PODCAST_NAMES = {
    "transcript": "tag-transcript",
    "chapters": "tag-chapters",
    "person": "tag-person",
    "soundbite": "tag-soundbite",
    "podcasting2": "podcasting2",
    "rss": "rss",
    "explicit": "explicit",
    "microphone": "microphone",
    "wave": "wave",
    "episode": "tag-episode",
    "funding": "tag-funding",
    "value": "tag-value",
    "season": "tag-season",
    "location": "tag-location",
    "podlibre": "podlibre",
}

_podcast_family: str | None = None
_podcast_glyphs: dict = {}


#: What to fall back to when the desktop names no theme of its own. GNOME's,
#: because it is the shape Podlibre's interface borrows.
FALLBACK_THEME = "Adwaita"


def use_desktop() -> None:
    """Let the desktop's own icon theme be found.

    Qt leaves the theme unnamed under a non-Qt desktop, so `fromTheme` finds
    nothing at all until this is called. The desktop's own choice wins.
    """
    for directory in ("/usr/share/icons",
                      os.path.expanduser("~/.local/share/icons")):
        if os.path.isdir(directory) and directory not in QIcon.themeSearchPaths():
            QIcon.setThemeSearchPaths(QIcon.themeSearchPaths() + [directory])
    if not QIcon.themeName():
        QIcon.setThemeName(QIcon.fallbackThemeName() or FALLBACK_THEME)


def load_podcast_font() -> bool:
    """Register PodcastFont, and say whether it is available."""
    global _podcast_family, _podcast_glyphs
    if _podcast_family is not None:
        return bool(_podcast_family)

    ttf = os.path.join(FONTS, "PodcastFont.ttf")
    mapping = os.path.join(FONTS, "PodcastFont.json")
    _podcast_family = ""
    if not (os.path.isfile(ttf) and os.path.isfile(mapping)):
        return False
    loaded = QFontDatabase.addApplicationFont(ttf)
    if loaded == -1:
        return False
    families = QFontDatabase.applicationFontFamilies(loaded)
    if not families:
        return False
    _podcast_family = families[0]
    with open(mapping, encoding="utf-8") as handle:
        _podcast_glyphs = json.load(handle)
    return True


def podcast_icon(name: str, colour: str, size: int = 16,
                 ratio: float = 2.0) -> QIcon | None:
    """One of podcasting's own symbols, or None if the font is not there."""
    if not load_podcast_font():
        return None
    point = _podcast_glyphs.get(PODCAST_NAMES.get(name, name))
    if point is None:
        return None

    pixmap = QPixmap(int(size * ratio), int(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    font = QFont(_podcast_family)
    font.setPixelSize(size)
    painter.setFont(font)
    painter.setPen(QColor(colour))
    painter.drawText(QRectF(0, 0, size, size),
                     int(Qt.AlignmentFlag.AlignCenter), chr(point))
    painter.end()
    return QIcon(pixmap)

#: The shapes below are drawn in a box this many units across; asking for any
#: other size scales them. Kept separate from the default so that drawing one
#: large -- for a test, or a bigger button -- does not clip it.
UNITS = 18

#: What the header uses. Small: these are three quiet controls beside a title,
#: not the point of the bar.
SIZE = 15


def _pixmap(name: str, colour: str, size: int, ratio: float) -> QPixmap:
    pixmap = QPixmap(int(size * ratio), int(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(colour))
    pen.setWidthF(1.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    # Into the drawing's own coordinate space. Only `size / UNITS`: a pixmap
    # with a device pixel ratio already paints in logical coordinates, so
    # scaling by the ratio as well draws at twice the size and clips to the
    # corner -- which looks exactly like a font missing a glyph.
    scale = size / UNITS
    pen.setWidthF(1.5 * UNITS / size)      # ~1.5 logical pixels, whatever the size
    painter.setPen(pen)
    painter.scale(scale, scale)

    if name == "search":
        painter.drawEllipse(QRectF(3.5, 3.5, 9.0, 9.0))
        painter.drawLine(11, 11, 15, 15)
    elif name == "sidebar":
        # An outline and a divider. A filled panel reads as a solid block at
        # fifteen pixels, which is the size this is actually drawn at.
        painter.drawRoundedRect(QRectF(2.5, 3.5, 13.0, 11.0), 2.5, 2.5)
        painter.drawLine(7, 4, 7, 14)
    elif name == "back":
        painter.drawLine(11, 4, 6, 9)
        painter.drawLine(6, 9, 11, 14)
    elif name == "bookmark":
        # A ribbon: a tab with a notch cut out of the bottom. Outlined rather
        # than filled, because at fifteen pixels a filled one is a blob.
        painter.drawPolyline([QPointF(5, 3), QPointF(13, 3), QPointF(13, 15),
                              QPointF(9, 11), QPointF(5, 15), QPointF(5, 3)])
    elif name == "remove":
        # Drawn rather than typed. A multiplication sign in a button is at the
        # mercy of whatever font the desktop substitutes, and this project has
        # already shipped one glyph that turned out to be something else.
        painter.drawLine(5, 5, 13, 13)
        painter.drawLine(13, 5, 5, 13)
    elif name in ("expand", "collapse"):
        # Plus to bring the workflow back, minus to put it away. Drawn here as
        # well as taken from the desktop: Windows and macOS ship no icon theme
        # to ask, and an empty button is worse than a plain one.
        painter.drawLine(4, 9, 14, 9)
        if name == "expand":
            painter.drawLine(9, 4, 9, 14)
    elif name == "workflow":
        # A list: what the full workflow page is.
        for y in (5, 9, 13):
            painter.drawPoint(QPointF(4, y))
            painter.drawLine(7, y, 15, y)
    elif name == "assistant":
        # A four-pointed spark, the common mark for an assistant.
        painter.drawPolyline([QPointF(9, 3), QPointF(10.6, 7.4),
                              QPointF(15, 9), QPointF(10.6, 10.6),
                              QPointF(9, 15), QPointF(7.4, 10.6),
                              QPointF(3, 9), QPointF(7.4, 7.4),
                              QPointF(9, 3)])
    elif name == "edit":
        # A pencil: the nib, the body, and the line it is writing on.
        painter.drawPolyline([QPointF(3, 15), QPointF(4.2, 11.4),
                              QPointF(11.8, 3.8), QPointF(14.2, 6.2),
                              QPointF(6.6, 13.8), QPointF(3, 15)])
        painter.drawLine(10.2, 5.4, 12.6, 7.8)
    elif name == "link":
        painter.drawPolyline([QPointF(10, 4), QPointF(14, 4), QPointF(14, 8)])
        painter.drawLine(14, 4, 9, 9)
        painter.drawPolyline([QPointF(12, 11), QPointF(12, 14), QPointF(4, 14),
                              QPointF(4, 6), QPointF(7, 6)])
    else:
        raise ValueError(f"no icon called {name!r}")

    painter.end()
    return pixmap


def _tinted(source: QIcon, colour: str, size: int, ratio: float) -> QIcon:
    """A desktop icon repainted in *colour*.

    A symbolic icon arrives in the colour its own theme chose -- near-black for
    Adwaita -- and Qt does not recolour it. On the dark theme that is a dark
    glyph on a dark ground: the icon is there, correct, and invisible. They are
    drawn as flat silhouettes precisely so they can be recoloured, so the shape
    is kept and the colour replaced.
    """
    pixmap = source.pixmap(int(size * ratio), int(size * ratio))
    if pixmap.isNull():
        return source
    pixmap.setDevicePixelRatio(ratio)
    painter = QPainter(pixmap)
    painter.setCompositionMode(
        QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(colour))
    painter.end()
    return QIcon(pixmap)


def icon(name: str, colour: str, size: int = SIZE, ratio: float = 2.0) -> QIcon:
    """An icon, from the desktop if it has one and from here if it does not.

    *colour* applies only to the ones painted here; a desktop symbolic icon
    takes its colour from the palette, which is what makes it match everything
    else on screen.
    """
    wanted = DESKTOP_NAMES.get(name)
    if wanted:
        from_desktop = QIcon.fromTheme(wanted)
        if not from_desktop.isNull():
            return _tinted(from_desktop, colour, size, ratio)
    if name in PODCAST_NAMES:
        drawn = podcast_icon(name, colour, size, ratio)
        if drawn is not None:
            return drawn
    return QIcon(_pixmap(name, colour, size, ratio))


def logo(height: int, ratio: float = 1.0) -> QPixmap:
    """Podlibre's logo, drawn from the vector at *height* logical pixels.

    A height rather than a size: the logo is a tall squid, so the width is
    whatever its own proportions make it. Rendered rather than scaled from a
    raster, for the same reason the window icon is an SVG -- a mark resampled
    from one bitmap is mud at every size but the one it was made at.

    Comes back null when the file is missing, which is what a build that forgot
    to bundle it looks like. The callers put nothing there rather than drawing
    a broken image.
    """
    renderer = QSvgRenderer(paths.LOGO)
    if not renderer.isValid():
        return QPixmap()
    size = renderer.defaultSize()
    width = round(height * size.width() / size.height())
    pixmap = QPixmap(int(width * ratio), int(height * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    return pixmap


def apply(button, name: str, colour: str, text: str = "") -> None:
    """Put an icon on a button, with *text* beside it or in place of it.

    The text is set here because setting the icon clears it: a caller that
    wanted both had to write the label, lose it, and write it again.
    """
    button.setIcon(icon(name, colour))
    button.setIconSize(QSize(SIZE, SIZE))
    button.setText(text)
