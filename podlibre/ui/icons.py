"""
The handful of icons the shell draws for itself.

Painted rather than typed. The obvious thing — putting ⌕ and ☰ in a button — is
wrong twice: ⌕ is U+2315 TELEPHONE RECORDER rather than a magnifier, and an
interface font like Cantarell has neither, so Qt falls back per glyph to
whatever it can find and the result looks like a mistake.

Three shapes, a dozen lines each, drawn in whatever colour is asked for so they
follow the theme. No image files, no icon font, nothing to ship.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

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
    elif name == "menu":
        for y in (5, 9, 13):
            painter.drawLine(3, y, 15, y)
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
    else:
        raise ValueError(f"no icon called {name!r}")

    painter.end()
    return pixmap


def icon(name: str, colour: str, size: int = SIZE, ratio: float = 2.0) -> QIcon:
    """A themed icon. *colour* is anything QColor understands."""
    return QIcon(_pixmap(name, colour, size, ratio))


def apply(button, name: str, colour: str) -> None:
    """Put an icon on a button, in place of its text."""
    button.setText("")
    button.setIcon(icon(name, colour))
    button.setIconSize(QSize(SIZE, SIZE))
