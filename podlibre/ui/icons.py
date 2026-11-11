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
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QImage,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtSvg import QSvgRenderer

from .. import paths
from .theme import in_force as theme_in_force, palette as theme_palette

#: Where the bundled font and its glyph map live. From `paths`, like every
#: other bundled directory, so a frozen build finds it in the extraction
#: directory rather than beside a source file that is no longer there.
FONTS = paths.FONTS

#: What this project calls an icon -> what the desktop calls it. Symbolic
#: names, which are the ones that take the foreground colour.
#:
#: `assistant` is deliberately absent: the desktop's nearest icon is a star,
#: which already means "favourite" everywhere else, so the spark drawn below is
#: used instead. And so is `bookmark`: Adwaita's fills its box top to bottom,
#: so beside a bookmark's name -- in a column whose other marks come from
#: PodcastFont, which draws well inside its own -- it towered over the words
#: it belongs to. The ribbon painted below is drawn to the same proportions
#: as the rest.
#:
#: `sidebar` and `ribbon` are both absent, and that is one decision: they sit
#: side by side in the header and mean the same kind of thing, so they have to
#: be one drawing turned a quarter. No desktop has a symbolic name for a strip
#: across the top of a window, so a borrowed sidebar icon beside a painted
#: ribbon is a heavier stroke in a wider box next to a lighter one -- which
#: reads as two unrelated controls, which is what they are not.
DESKTOP_NAMES = {
    "search": "edit-find-symbolic",
    "back": "go-previous-symbolic",
    "forward": "go-next-symbolic",
    "home": "go-home-symbolic",
    "menu": "open-menu-symbolic",
    "bookmarks": "user-bookmarks-symbolic",
    "minimise": "window-minimize-symbolic",
    "maximise": "window-maximize-symbolic",
    "restore": "window-restore-symbolic",
    "close": "window-close-symbolic",
    "history": "document-open-recent-symbolic",
    "pause": "media-playback-pause-symbolic",
    "rewind": "media-seek-backward-symbolic",
    "advance": "media-seek-forward-symbolic",
    "volume": "audio-volume-high-symbolic",
    "remove": "edit-delete-symbolic",
    "expand": "list-add-symbolic",
    "collapse": "list-remove-symbolic",
    "link": "adw-external-link-symbolic",
    "edit": "document-edit-symbolic",
    "folder": "folder-symbolic",
    # Yaru has one; Adwaita does not, so the pin below is what most
    # desktops will actually draw.
    "pin": "view-pin-symbolic",
    "down": "pan-down-symbolic",
    # The Metadata step. It asked PodcastFont for `podcastdata`, which is a
    # product's logo and not a word in the vocabulary: putting somebody
    # else's brand on one of our own steps says the step belongs to them.
    # The font has no plain label or form -- its `tag-*` glyphs are the
    # Podcasting 2.0 tags, one pictogram each -- so this is the one step
    # whose mark comes from the desktop, with the shape below behind it.
    "tag": "document-properties-symbolic",
}

#: What only PodcastFont has: the vocabulary of podcasting itself.
#:
#: The second group is what the workflow's steps ask for. They come from the
#: font rather than from the desktop on purpose: a column of steps drawn half
#: in Adwaita and half in PodcastFont is a column in two different hands, and
#: these are podcasting's own concepts anyway.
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

    "plus": "add",
    "upload": "upload",
    "download": "download",
    "save": "disc",
    "text": "tag-transcript",
    "pencil": "edit",
    "scissors": "cut",
    "music": "musicnote",
    "meter": "chart",

    # The third group is what the buttons ask for. Every button in Podlibre
    # carries an icon, and most of what they do -- stop, play, duplicate,
    # delete -- the desktop also has a name for; these come from the font
    # anyway, so that a row of buttons is drawn in one hand rather than half
    # in Adwaita and half here.
    "stop": "stop",
    "play": "play",
    "file": "file",
    "settings": "settings",
    "language": "language",
    "warning": "warning",
    "plugin": "code",
    "running": "refresh",
    "check": "check",
    "duplicate": "tag-images",
    "delete": "delete",
    "filter": "filter",
    "listing": "playlist",
    "home": "home",
    "menu": "hamburger",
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
                 ratio: float = 2.0) -> QPixmap | None:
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
    return pixmap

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
    elif name in ("sidebar", "ribbon"):
        # A panel with one band shaded: down the side for the sidebar,
        # across the top for the strip. The two sit beside each other in
        # the header and say the same kind of thing, so they are the same
        # drawing turned a quarter -- and the shading is the desktop's own
        # convention for which part of the window the button is about.
        # Filled solid it reads as a block at fifteen pixels, which is the
        # size this is actually drawn at.
        panel = QRectF(2.5, 3.5, 13.0, 11.0)
        painter.drawRoundedRect(panel, 2.5, 2.5)
        shade = QColor(colour)
        shade.setAlphaF(0.35)
        painter.save()
        rounded = QPainterPath()
        rounded.addRoundedRect(panel, 2.5, 2.5)
        painter.setClipPath(rounded)
        # The shaded edge is the divider: a line drawn there as well reads
        # as a double stroke at fifteen pixels.
        painter.fillRect(QRectF(2.5, 3.5, 4.5, 11.0) if name == "sidebar"
                         else QRectF(2.5, 3.5, 13.0, 4.0), shade)
        painter.restore()
    elif name == "back":
        painter.drawLine(11, 4, 6, 9)
        painter.drawLine(6, 9, 11, 14)
    elif name == "forward":
        # Back, mirrored. The pair has to be drawn in one hand: a forward
        # arrow from somewhere else beside this back one reads as two
        # different controls.
        painter.drawLine(7, 4, 12, 9)
        painter.drawLine(12, 9, 7, 14)
    elif name == "history":
        # A clock, which is what every desktop draws for "recently".
        painter.drawEllipse(QRectF(3.0, 3.0, 12.0, 12.0))
        painter.drawPolyline([QPointF(9, 5.5), QPointF(9, 9.5),
                              QPointF(12.5, 11)])
    elif name == "bookmark":
        # A ribbon: a tab with a notch cut out of the bottom. Outlined rather
        # than filled, because at fifteen pixels a filled one is a blob. As
        # tall as the capital letters it sits beside and no taller, which is
        # what the desktop's own bookmark was not.
        painter.drawPolyline([QPointF(5, 4), QPointF(13, 4), QPointF(13, 14.5),
                              QPointF(9, 11), QPointF(5, 14.5), QPointF(5, 4)])
    elif name == "bookmarks":
        # Two ribbons, one behind the other: the list of them, against the
        # single ribbon that makes one. Drawn here because Adwaita's own is
        # one ribbon filling its box, which says "bookmark" and not "the
        # bookmarks".
        painter.drawPolyline([QPointF(4, 14.5), QPointF(4, 4),
                              QPointF(10, 4), QPointF(10, 14.5),
                              QPointF(7, 11.5), QPointF(4, 14.5)])
        painter.drawPolyline([QPointF(12, 12), QPointF(12, 6),
                              QPointF(14.5, 6)])
    elif name == "down":
        # The chevron that says a menu opens here. A bare one, because
        # beside a name it can mean nothing else -- the arrow with a stem
        # drawn above is `up`, which means "out of this and into what it
        # belongs to" and is a different promise.
        painter.drawPolyline([QPointF(5, 7), QPointF(9, 11.5),
                              QPointF(13, 7)])
    elif name == "tip":
        # A bulb: the glass, and two lines of the screw under it. What every
        # application draws beside a hint, and the one mark somebody reads
        # as "this is worth knowing" rather than "something is wrong".
        painter.drawEllipse(QRectF(5.0, 2.0, 8.0, 8.0))
        painter.drawLine(7.0, 13.5, 11.0, 13.5)
    elif name == "pin":
        # A thumbtack, head on: the ring of the head, the collar it is
        # pressed by, and the needle. Not a star -- a star means "favourite"
        # everywhere else, and this is about where a thing stays rather than
        # about liking it.
        painter.drawEllipse(QRectF(6.0, 2.5, 6.0, 6.0))
        painter.drawLine(4.5, 9.5, 13.5, 9.5)
        painter.drawLine(9, 9.5, 9, 15.5)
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
    elif name == "folder":
        # A folder: the tab, then the body. Painted as well as taken from the
        # desktop because PodcastFont has no folder -- it is a vocabulary of
        # podcasting, and a folder is a computer's idea -- and Windows and
        # macOS ship no icon theme to ask.
        painter.drawPolyline([QPointF(2.5, 14.5), QPointF(2.5, 4.5),
                              QPointF(7, 4.5), QPointF(8.5, 6.5),
                              QPointF(15.5, 6.5), QPointF(15.5, 14.5),
                              QPointF(2.5, 14.5)])
    elif name == "tag":
        # A form: the sheet, and the fields on it. What the Metadata step
        # is, which is filling them in. Windows and macOS have no Adwaita
        # to ask, and this is the step every workflow has.
        painter.drawRoundedRect(QRectF(3.5, 2.5, 11.0, 13.0), 1.5, 1.5)
        for y in (6, 9, 12):
            painter.drawLine(6, y, 12, y)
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
    elif name == "minimise":
        painter.drawLine(4, 12, 14, 12)
    elif name == "maximise":
        painter.drawRect(QRectF(4.5, 4.5, 9.0, 9.0))
    elif name == "restore":
        painter.drawRect(QRectF(4.5, 6.5, 7.0, 7.0))
        painter.drawPolyline([QPointF(7, 4.5), QPointF(13.5, 4.5),
                              QPointF(13.5, 11)])
    elif name == "close":
        painter.drawLine(5, 5, 13, 13)
        painter.drawLine(13, 5, 5, 13)
    elif name == "waiting":
        # A ring, for a step there is nothing in yet. Drawn rather than taken
        # from the font, which has every mark podcasting needs and no empty
        # circle: the one shape that says "this exists and is still empty".
        painter.drawEllipse(QPointF(9, 9), 4.5, 4.5)
    elif name in ("rewind", "advance"):
        # Two triangles, filled like the play and pause beside them. Drawn
        # pointing right and mirrored for the other, so the pair cannot
        # drift apart.
        arrows = QPainterPath()
        arrows.moveTo(2.0, 4.0)
        arrows.lineTo(8.0, 9.0)
        arrows.lineTo(2.0, 14.0)
        arrows.closeSubpath()
        arrows.moveTo(9.0, 4.0)
        arrows.lineTo(15.0, 9.0)
        arrows.lineTo(9.0, 14.0)
        arrows.closeSubpath()
        if name == "rewind":
            painter.save()
            painter.translate(18.0, 0.0)
            painter.scale(-1.0, 1.0)
        painter.fillPath(arrows, QColor(colour))
        if name == "rewind":
            painter.restore()
    elif name == "pause":
        # Two bars. Drawn filled, because the play triangle beside it comes
        # from the font filled, and an outlined pause next to a solid play
        # reads as two buttons from different sets.
        painter.fillRect(QRectF(5.0, 4.0, 2.8, 10.0), QColor(colour))
        painter.fillRect(QRectF(10.2, 4.0, 2.8, 10.0), QColor(colour))
    elif name == "volume":
        # A speaker and one arc. Two arcs is the desktop's drawing and needs
        # more room than fifteen pixels gives before they merge into a blur.
        speaker = QPainterPath()
        speaker.moveTo(3.0, 7.0)
        speaker.lineTo(5.5, 7.0)
        speaker.lineTo(9.0, 4.0)
        speaker.lineTo(9.0, 14.0)
        speaker.lineTo(5.5, 11.0)
        speaker.lineTo(3.0, 11.0)
        speaker.closeSubpath()
        painter.fillPath(speaker, QColor(colour))
        painter.drawArc(QRectF(8.0, 5.5, 6.0, 7.0), -60 * 16, 120 * 16)
    elif name == "link":
        painter.drawPolyline([QPointF(10, 4), QPointF(14, 4), QPointF(14, 8)])
        painter.drawLine(14, 4, 9, 9)
        painter.drawPolyline([QPointF(12, 11), QPointF(12, 14), QPointF(4, 14),
                              QPointF(4, 6), QPointF(7, 6)])
    else:
        raise ValueError(f"no icon called {name!r}")

    painter.end()
    return pixmap


def _tinted(source: QIcon, colour: str, size: int, ratio: float) -> QPixmap:
    """A desktop icon repainted in *colour*.

    A symbolic icon arrives in the colour its own theme chose -- near-black for
    Adwaita -- and Qt does not recolour it. On the dark theme that is a dark
    glyph on a dark ground: the icon is there, correct, and invisible. They are
    drawn as flat silhouettes precisely so they can be recoloured, so the shape
    is kept and the colour replaced.
    """
    pixmap = source.pixmap(int(size * ratio), int(size * ratio))
    if pixmap.isNull():
        return pixmap
    pixmap.setDevicePixelRatio(ratio)
    painter = QPainter(pixmap)
    painter.setCompositionMode(
        QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(colour))
    painter.end()
    return pixmap


#: Podlibre's own mark, which comes from Podlibre's own file rather than
#: from the desktop or from a font: it is this project's squid, simplified
#: to one shape so that it reads at the size an icon is drawn at.
MARK = "podlibre"


def mark(colour: str, size: int = SIZE, ratio: float = 2.0) -> QPixmap:
    """The squid, as an icon, in *colour*.

    One path with no colour of its own, so it is filled with the ink it is
    asked for -- the same treatment a symbolic icon from the desktop gets,
    and what lets the mark sit in a row of them without looking pasted in.

    A null pixmap when the file is missing, which is what a build that
    forgot to bundle it looks like: the caller draws nothing rather than a
    broken image.
    """
    renderer = QSvgRenderer(paths.MARK)
    if not renderer.isValid():
        return QPixmap()
    drawn = QPixmap(int(size * ratio), int(size * ratio))
    drawn.setDevicePixelRatio(ratio)
    drawn.fill(Qt.GlobalColor.transparent)
    painter = QPainter(drawn)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    # The shape is the mask and the colour is the ink, which is how every
    # icon here is coloured.
    painter.setCompositionMode(
        QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(drawn.rect(), QColor(colour))
    painter.end()
    return drawn


def pixmap(name: str, colour: str, size: int = SIZE,
           ratio: float = 2.0) -> QPixmap:
    """An icon, from the desktop if it has one and from here if it does not.

    *colour* applies only to the ones painted here; a desktop symbolic icon
    takes its colour from the palette, which is what makes it match everything
    else on screen.

    A pixmap rather than a QIcon, because a label is drawn with one and
    because a QIcon asked for a pixmap afterwards hands back one at the size
    asked for and forgets the device pixel ratio -- which is a blurred icon on
    every screen that has one.
    """
    if name == MARK:
        drawn = mark(colour, size, ratio)
        if not drawn.isNull():
            return drawn
    wanted = DESKTOP_NAMES.get(name)
    if wanted:
        from_desktop = QIcon.fromTheme(wanted)
        if not from_desktop.isNull():
            tinted = _tinted(from_desktop, colour, size, ratio)
            if not tinted.isNull():
                return tinted
    if name in PODCAST_NAMES:
        drawn = podcast_icon(name, colour, size, ratio)
        if drawn is not None:
            return drawn
    return _pixmap(name, colour, size, ratio)


def icon(name: str, colour: str, size: int = SIZE, ratio: float = 2.0) -> QIcon:
    """The same, for a button."""
    return QIcon(pixmap(name, colour, size, ratio))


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


def _greyed(image: QImage) -> QImage:
    """The same picture with the colour taken out of it, alpha and all.

    Qt's own grayscale format has no alpha channel, so converting a picture
    to it turns everything the picture does not cover into black. The alpha
    is lifted off first and put back afterwards.
    """
    alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
    grey = image.convertToFormat(QImage.Format.Format_Grayscale8)
    out = grey.convertToFormat(QImage.Format.Format_ARGB32)
    out.setAlphaChannel(alpha)
    return out


#: The stand-in, by the size it was asked for. It is one file rendered
#: and greyed, and a home page with no covers on it asks a dozen times.
_STAND_INS: dict = {}


def stand_in(size: int, ratio: float = 1.0) -> QPixmap:
    """Podlibre's square mark in grey: the artwork of a podcast with none.

    Square, and from the icon rather than the logo, because it stands where
    a cover goes. Grey because it is standing in for a picture rather than
    claiming to be one -- a row of tiles in Podlibre's pink would read as a
    row of podcasts belonging to Podlibre.

    Comes back null when the file is missing, as `logo` does, so a build
    that forgot to bundle the mark draws nothing rather than a broken
    picture.
    """
    if (size, ratio) in _STAND_INS:
        return _STAND_INS[(size, ratio)]
    renderer = QSvgRenderer(paths.ICON)
    if not renderer.isValid():
        return QPixmap()
    pixmap = QPixmap(int(size * ratio), int(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    grey = QPixmap.fromImage(_greyed(pixmap.toImage()))
    grey.setDevicePixelRatio(ratio)
    _STAND_INS[(size, ratio)] = grey
    return grey


def ink(widget=None, token: str = "") -> str:
    """What colour a widget's icon is drawn in, from the theme in force.

    One answer for the whole application, because the alternative is every
    screen choosing its own -- and the screens that chose a colour once, at
    the moment they were built, went on drawing in it after the theme
    changed.

    *token* names a colour when the caller wants a particular one: "text_dim"
    for a mark that is there to be recognised rather than read. Left out, the
    colour follows the widget: a primary button's ground is the accent
    colour, on which the ordinary ink is close to invisible. There may be no
    widget at all -- a row of a list is not one -- and then the token, or the
    ordinary text colour, is the whole answer.

    Being switched off is not handled here -- `apply` hands the icon a faint
    pixmap for that state, so a button greys itself without anybody asking.
    """
    colours = theme_palette(theme_in_force())
    if token:
        return colours[token]
    if widget is not None and widget.property("variant") == "primary":
        return colours["accent_text"]
    return colours["text"]


def apply(widget, name: str, token: str = "", text: str | None = None) -> None:
    """Put an icon on a widget, and remember enough to draw it again.

    A button takes an icon; a label that is nothing but an icon -- a step's
    mark in the workflow -- takes a pixmap. The name is kept on the widget so
    that :func:`repaint` can redraw the lot when the theme changes.

    *text* is set here when it is given, because a caller that puts an icon on
    a button usually knows what the button says; left out, the label is left
    alone.
    """
    widget.setProperty("icon_name", name)
    widget.setProperty("icon_token", token)
    colour = ink(widget, token)
    if hasattr(widget, "setIcon"):
        drawn = icon(name, colour)
        # Qt greys a disabled icon itself only when the icon offers no pixmap
        # for that state -- and one built from a single pixmap offers one for
        # every state. So the faint version is handed over here, and a button
        # switched off is drawn as unavailable rather than merely
        # unresponsive, without whoever switched it off having to know.
        drawn.addPixmap(pixmap(name, ink(token="text_faint")),
                        QIcon.Mode.Disabled)
        widget.setIcon(drawn)
        widget.setIconSize(QSize(SIZE, SIZE))
        if text is not None:
            widget.setText(text)
    else:
        widget.setPixmap(pixmap(name, colour,
                                ratio=widget.devicePixelRatioF() or 2.0))


#: Where a list row keeps the name of its mark. A row is not a widget: it has
#: no properties to keep one on, and `repaint` cannot reach it by walking
#: children, so it goes in a data role of the list's own.
ITEM_MARK = int(Qt.ItemDataRole.UserRole) + 1


def mark_item(item, name: str, token: str = "") -> None:
    """Put an icon on a row of a list, and remember enough to draw it again."""
    item.setData(ITEM_MARK, (name, token))
    item.setIcon(icon(name, ink(token=token)))


def repaint(root) -> None:
    """Redraw every icon under *root* in the colours now in force.

    An icon is a pixmap painted in one colour, so a theme change leaves every
    one of them in the old theme's ink: dark marks on the dark theme, which
    are there, correct and invisible. Walking the widgets costs a few hundred
    property reads, once, when somebody clicks Dark.

    The rows of a list are walked too, because they are not widgets and the
    first loop cannot see them.
    """
    from PySide6.QtWidgets import QListWidget, QWidget

    for widget in [root, *root.findChildren(QWidget)]:
        name = widget.property("icon_name")
        if name:
            apply(widget, name, widget.property("icon_token") or "")
    for listing in root.findChildren(QListWidget):
        for row in range(listing.count()):
            item = listing.item(row)
            said = item.data(ITEM_MARK)
            if said:
                mark_item(item, *said)
