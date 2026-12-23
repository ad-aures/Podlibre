"""The controls: a dial for each number, and the switches.

A spin box is the right control for a number somebody already knows. Almost
nobody arrives at this page knowing a number: they arrive with a recording
and turn something until it sounds right, and what the hand wants for that
is the thing every piece of audio equipment has had since before there were
screens. So each number is a dial -- drag it, roll the wheel over it, press
the arrows on it -- with the figure itself underneath in a box that can
still be typed into, for the person who was told "-16".

Everything here paints itself, which means the stylesheet cannot reach it:
every colour is asked of the theme at the moment of painting, so that
switching to the dark theme redraws these with the rest of the window.
"""
from __future__ import annotations

import math

from PySide6.QtCore import (QEvent, QPointF, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QLinearGradient,
                           QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import (QAbstractButton, QDoubleSpinBox, QFrame,
                               QLabel, QSizePolicy, QVBoxLayout, QWidget)

from podlibre.plugin import Plugin


def ink(token: str, alpha: int = 255) -> QColor:
    """One of the theme's colours, as it is now."""
    colour = QColor(Plugin.colour(token))
    colour.setAlpha(alpha)
    return colour


def blend(top: str, bottom: str, amount: float) -> QColor:
    """*amount* of one of the theme's colours over another."""
    a, b = ink(top), ink(bottom)
    return QColor(round(a.red() * amount + b.red() * (1 - amount)),
                  round(a.green() * amount + b.green() * (1 - amount)),
                  round(a.blue() * amount + b.blue() * (1 - amount)))


def sized(font: QFont, factor: float, bold: bool = False) -> QFont:
    """*font* at *factor* times its size, whichever unit it was given in.

    The window's stylesheet sets sizes in points and a widget outside one --
    in a test, or before it is shown -- may have them in pixels, where
    ``pointSizeF`` answers -1 and setting that is an error.
    """
    out = QFont(font)
    if font.pointSizeF() > 0:
        out.setPointSizeF(font.pointSizeF() * factor)
    elif font.pixelSize() > 0:
        out.setPixelSize(max(1, round(font.pixelSize() * factor)))
    out.setBold(bold)
    return out


class Dial(QWidget):
    """One number, as something to turn.

    Dragging up turns it up, whichever way the pointer started out: a dial
    that has to be dragged *round* needs the hand to trace a circle the
    size of a fingernail. Shift makes the same drag five times finer.
    Double-clicking puts it back where its filter's default is, which is
    the one position worth being able to find again without looking.
    """

    #: The value, every time it changes while being turned.
    moved = Signal(float)
    #: The hand has let go. What is expensive -- writing the show file,
    #: rendering a preview -- waits for this.
    settled = Signal()

    #: Where the travel starts and how far it goes, in degrees, the way Qt
    #: counts them: anticlockwise from three o'clock. From half past seven
    #: round the top to half past four.
    START = 225.0
    SWEEP = 270.0

    #: How many pixels of drag is the whole travel.
    TRAVEL = 180.0

    def __init__(self, knob, side: int = 56, tall: int | None = None,
                 parent=None):
        super().__init__(parent)
        self.knob = knob
        self.side = side
        #: How tall a slot it stands in. A smaller dial beside a larger one
        #: is given the larger one's height, so the words above the two and
        #: the figures below them stay on the same lines.
        self.tall = tall or side
        self._value = knob.default
        #: Where a drag began: the pointer's height and the dial's position.
        self._held = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        # A wheel is a burst of small steps with no "let go" at the end of
        # it, so the end is the moment it has been still for a while.
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.setInterval(300)
        self._rest.timeout.connect(self.settled)

    def sizeHint(self) -> QSize:
        return QSize(self.side, self.tall)

    # ---- the number ------------------------------------------------------
    def value(self) -> float:
        return self._value

    def setValue(self, value: float) -> None:
        """Put it somewhere, saying nothing: this is the page setting the
        dial, not somebody turning it."""
        value = self._snapped(value)
        if value != self._value:
            self._value = value
            self.update()

    def fraction(self, value: float | None = None) -> float:
        """How far round the travel a value is, from 0 to 1."""
        knob = self.knob
        value = self._value if value is None else value
        if knob.log:
            return (math.log(value / knob.low)
                    / math.log(knob.high / knob.low))
        return (value - knob.low) / (knob.high - knob.low)

    def at(self, fraction: float) -> float:
        """The value that far round."""
        knob = self.knob
        fraction = min(max(fraction, 0.0), 1.0)
        if knob.log:
            return knob.low * (knob.high / knob.low) ** fraction
        return knob.low + (knob.high - knob.low) * fraction

    def _snapped(self, value: float) -> float:
        """Onto the filter's own step, and inside its range."""
        knob = self.knob
        stepped = round((value - knob.low) / knob.step) * knob.step + knob.low
        return round(min(max(stepped, knob.low), knob.high), 6)

    def _turn_to(self, value: float) -> bool:
        value = self._snapped(value)
        if value == self._value:
            return False
        self._value = value
        self.update()
        self.moved.emit(value)
        return True

    def nudge(self, steps: int) -> None:
        """One click of the wheel, or one press of an arrow."""
        knob = self.knob
        if knob.log:
            # A fiftieth of the travel -- and never less than one step,
            # because at the bottom of a geometric dial a fiftieth of the
            # travel is less than a step and the dial would not move.
            wanted = self.at(self.fraction() + steps / 50.0)
            if self._snapped(wanted) == self._value:
                wanted = self._value + math.copysign(knob.step, steps)
        else:
            wanted = self._value + steps * knob.step
        self._turn_to(wanted)

    # ---- the hand --------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._held = (event.globalPosition().y(), self.fraction())

    def mouseMoveEvent(self, event):
        if self._held is None:
            return
        began, was = self._held
        travel = self.TRAVEL
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            travel *= 5
        self._turn_to(self.at(was + (began - event.globalPosition().y())
                              / travel))

    def mouseReleaseEvent(self, event):
        if self._held is not None:
            self._held = None
            self.settled.emit()

    def mouseDoubleClickEvent(self, event):
        self._held = None
        if self._turn_to(self.knob.default):
            self.settled.emit()

    def wheelEvent(self, event):
        clicks = event.angleDelta().y() / 120.0
        if clicks:
            self.nudge(int(math.copysign(max(1, abs(round(clicks))), clicks)))
            self._rest.start()
        event.accept()

    def keyPressEvent(self, event):
        steps = {Qt.Key.Key_Up: 1, Qt.Key.Key_Right: 1,
                 Qt.Key.Key_Down: -1, Qt.Key.Key_Left: -1,
                 Qt.Key.Key_PageUp: 10, Qt.Key.Key_PageDown: -10}
        key = event.key()
        before = self._value
        if key in steps:
            self.nudge(steps[key])
        elif key == Qt.Key.Key_Home:
            self._turn_to(self.knob.low)
        elif key == Qt.Key.Key_End:
            self._turn_to(self.knob.high)
        else:
            return super().keyPressEvent(event)
        if self._value != before:
            self._rest.start()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        self.update()

    # ---- the drawing -----------------------------------------------------
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isEnabled()
        side = min(self.width(), self.height(), self.side)
        centre = QPointF(self.width() / 2, self.height() / 2)
        ring = side / 2 - 3.5
        arc = QRectF(centre.x() - ring, centre.y() - ring, 2 * ring, 2 * ring)

        # The travel, and how much of it has been used.
        pen = QPen(ink("line"), 3.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(arc, round(self.START * 16), round(-self.SWEEP * 16))
        pen.setColor(ink("accent") if on else ink("text_faint", 120))
        painter.setPen(pen)
        turned = self.SWEEP * self.fraction()
        if turned > 0.5:
            painter.drawArc(arc, round(self.START * 16), round(-turned * 16))

        # The cap: lit from above, so it reads as something raised that a
        # hand could take hold of.
        cap = ring - 6.5
        body = QRectF(centre.x() - cap, centre.y() - cap, 2 * cap, 2 * cap)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 34 if on else 14))
        painter.drawEllipse(body.translated(0, 1.6))
        shade = QLinearGradient(body.topLeft(), body.bottomLeft())
        shade.setColorAt(0.0, blend("text", "surface", 0.02 if on else 0.05))
        shade.setColorAt(1.0, blend("text", "surface", 0.13 if on else 0.08))
        painter.setBrush(shade)
        painter.setPen(QPen(ink("focus") if self.hasFocus() else ink("line"),
                            1.6 if self.hasFocus() else 1.0))
        painter.drawEllipse(body)

        # The mark that says where it points.
        angle = math.radians(self.START - turned)
        along = QPointF(math.cos(angle), -math.sin(angle))
        pen = QPen(ink("text") if on else ink("text_faint"), 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(centre + along * cap * 0.42,
                         centre + along * cap * 0.82)


class Readout(QDoubleSpinBox):
    """The figure under a dial: read at a glance, and typed into at will.

    No arrows and no frame. The dial above it is how it is nudged, and a
    framed box under every dial is nine boxes in a row with dials for
    decoration. The stylesheet here names no colour, so the theme's own
    still apply.

    As wide as the longest thing it can say and no wider. Nine of these
    stand in a row, and a box sized for the general case is a row a
    quarter wider than the window.
    """

    def __init__(self, knob, parent=None):
        super().__init__(parent)
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setDecimals(knob.decimals)
        self.setRange(knob.low, knob.high)
        self.setSingleStep(knob.step)
        self.setSuffix(knob.suffix)
        self.setValue(knob.default)
        self.setKeyboardTracking(False)
        self.setStyleSheet("QDoubleSpinBox { border: none; "
                           "background: transparent; padding: 1px 0; }")

    def event(self, event):
        # A box that takes typing takes Space as typing, and keeps it from
        # the page, where it is Play. A space is no part of a number.
        if (event.type() == QEvent.Type.ShortcutOverride
                and event.key() == Qt.Key.Key_Space):
            event.ignore()
            return False
        return super().event(event)

    def fit(self) -> None:
        """Take the width of the longest figure, in the font it now has.

        Asked for once the page is in place rather than in the constructor:
        until then the font is the toolkit's, not the theme's.
        """
        metrics = QFontMetricsF(self.font())
        longest = max(metrics.horizontalAdvance(self.textFromValue(value)
                                                + self.suffix())
                      for value in (self.minimum(), self.maximum()))
        self.setFixedWidth(round(longest) + 12)


class Control(QWidget):
    """A dial, what it is called, and its figure, as one thing.

    The dial and the box are two ways of setting the same number, kept the
    same here so that nothing outside has to know there are two.
    """

    #: The number changed, by either route. Said while a dial is still
    #: being turned, so what is cheap to redraw can follow the hand.
    moved = Signal(float)
    #: And has stopped changing.
    settled = Signal()

    def __init__(self, knob, side: int = 56, tall: int | None = None,
                 parent=None):
        super().__init__(parent)
        self.knob = knob
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        self.caption = QLabel()
        self.caption.setObjectName("FieldLabel")
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dial = Dial(knob, side, tall)
        self.box = Readout(knob)
        column.addWidget(self.caption)
        column.addWidget(self.dial, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.box, 0, Qt.AlignmentFlag.AlignHCenter)
        self.dial.moved.connect(self._dial_moved)
        self.dial.settled.connect(self.settled)
        self.box.editingFinished.connect(self._box_edited)
        self.setFocusProxy(self.dial)

    def changeEvent(self, event):
        """The font arrived, or changed: the figure's box is fitted to it,
        and the word above is drawn a little smaller than the figure."""
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange,
                            QEvent.Type.Polish):
            self.fit()

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def fit(self) -> None:
        self.box.fit()

    def value(self) -> float:
        return self.box.value()

    def setValue(self, value: float) -> None:
        """Set both, saying nothing."""
        was = self.box.blockSignals(True)
        self.box.setValue(value)
        self.box.blockSignals(was)
        self.dial.setValue(value)

    def _dial_moved(self, value: float) -> None:
        was = self.box.blockSignals(True)
        self.box.setValue(value)
        self.box.blockSignals(was)
        self.moved.emit(value)

    def _box_edited(self) -> None:
        self.dial.setValue(self.box.value())
        self.moved.emit(self.box.value())
        self.settled.emit()


class Power(QAbstractButton):
    """What switches a filter in and out: a lamp, its name, and the word.

    A checkbox says "this is chosen". This says "this is running", which is
    what a filter in a chain is, and is lit when it is -- so the row of
    four can be read from across the room as which ones the sound passes
    through.

    The word under the name says the same thing in letters. A lamp alone
    asks whoever is looking to know what lit looks like on this page, and
    to tell two colours apart; "on" and "off" ask neither.
    """

    LAMP = 20

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        #: What is written under the name while it is in, and while it is
        #: out. Empty until the page says them in its language.
        self.words = ("", "")
        self.setCheckable(True)
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)

    def set_words(self, on: str, off: str) -> None:
        if (on, off) != self.words:
            self.words = (on, off)
            self.updateGeometry()
            self.update()

    def word(self) -> str:
        """The one that is true now."""
        return self.words[0 if self.isChecked() else 1]

    def _font(self) -> QFont:
        return sized(self.font(), 1.0, bold=True)

    def _small(self) -> QFont:
        font = sized(self.font(), 0.74, bold=True)
        font.setCapitalization(QFont.Capitalization.AllUppercase)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 112)
        return font

    def sizeHint(self) -> QSize:
        wide = QFontMetricsF(self._font()).horizontalAdvance(self.text())
        tall = self.LAMP + 10
        if any(self.words):
            small = QFontMetricsF(self._small())
            # Room for the longer of the two, so that switching a filter
            # does not move the ones beside it.
            wide = max(wide, *(small.horizontalAdvance(word)
                               for word in self.words))
            tall = max(tall, round(QFontMetricsF(self._font()).height()
                                   + small.height() + 4))
        return QSize(round(self.LAMP + 14 + wide + 4), tall)

    def minimumSizeHint(self) -> QSize:
        return QSize(self.LAMP + 10, self.sizeHint().height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        radius = self.LAMP / 2
        centre = QPointF(5 + radius, self.height() / 2)

        if on:
            # The glow a lamp throws on the panel round it.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink("accent", 46))
            painter.drawEllipse(centre, radius + 4, radius + 4)
        painter.setBrush(ink("accent") if on else ink("surface"))
        painter.setPen(QPen(ink("accent") if on else ink("line"), 1.4))
        painter.drawEllipse(centre, radius, radius)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ink("focus"), 1.6))
            painter.drawEllipse(centre, radius + 2.5, radius + 2.5)

        # The mark every power switch carries: a broken ring and a stroke.
        glyph = QPen(ink("accent_text") if on else ink("text_faint"), 1.8)
        glyph.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(glyph)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        mark = radius * 0.5
        painter.drawArc(QRectF(centre.x() - mark, centre.y() - mark + 0.6,
                               2 * mark, 2 * mark), 130 * 16, -280 * 16)
        painter.drawLine(QPointF(centre.x(), centre.y() - mark - 1.2),
                         QPointF(centre.x(), centre.y() - 0.4))

        left = self.LAMP + 14
        across = self.width() - left
        name = QRectF(left, 0, across, self.height())
        if self.word():
            tall = QFontMetricsF(self._font()).height()
            small = QFontMetricsF(self._small()).height()
            top = (self.height() - tall - small) / 2
            name = QRectF(left, top, across, tall)
            painter.setFont(self._small())
            painter.setPen(ink("accent") if on else ink("text_faint"))
            painter.drawText(QRectF(left, top + tall, across, small),
                             Qt.AlignmentFlag.AlignVCenter
                             | Qt.AlignmentFlag.AlignLeft, self.word())
        painter.setFont(self._font())
        painter.setPen(ink("text") if on else ink("text_dim"))
        painter.drawText(name, Qt.AlignmentFlag.AlignVCenter
                         | Qt.AlignmentFlag.AlignLeft, self.text())


class Lamp(QAbstractButton):
    """A switch that is a word, lit while it is in: Bypass.

    Amber rather than the accent. The accent is for what is working; this
    is the one switch on the page that takes the work *out*, and it should
    not be possible to leave it in without seeing that it is.
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def _font(self) -> QFont:
        font = sized(self.font(), 0.88, bold=True)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
        return font

    def sizeHint(self) -> QSize:
        wide = QFontMetricsF(self._font()).horizontalAdvance(self.text())
        return QSize(round(wide + 42), 30)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        on, live = self.isChecked(), self.isEnabled()
        box = QRectF(self.rect()).adjusted(1, 2, -1, -2)
        painter.setBrush(ink("warn_soft") if on else ink("surface"))
        edge = ink("warn") if on else ink("line")
        if self.hasFocus():
            edge = ink("focus")
        painter.setPen(QPen(edge, 1.2))
        painter.drawRoundedRect(box, box.height() / 2, box.height() / 2)

        dot = QPointF(box.left() + 14, box.center().y())
        painter.setPen(Qt.PenStyle.NoPen)
        if on:
            painter.setBrush(ink("warn", 60))
            painter.drawEllipse(dot, 6.5, 6.5)
        painter.setBrush(ink("warn") if on else ink("line"))
        painter.drawEllipse(dot, 3.6, 3.6)

        painter.setFont(self._font())
        painter.setPen(ink("warn") if on else
                       ink("text_dim") if live else ink("text_faint"))
        painter.drawText(box.adjusted(26, 0, -10, 0),
                         Qt.AlignmentFlag.AlignVCenter
                         | Qt.AlignmentFlag.AlignLeft, self.text())


class Transport(QAbstractButton):
    """Play, as the round button it is on everything that plays.

    It shows what pressing it would do -- a triangle while nothing is
    playing, a square while something is -- and a turning arc while the
    passage is being rendered, because the half second between pressing
    and hearing is otherwise a button that did nothing.
    """

    SIDE = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self.playing = False
        self.busy = False
        #: How far round the waiting arc is, in degrees. Moved by whoever
        #: owns the clock, so there is one timer on the page and not two.
        self.turn = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(self.SIDE + 6, self.SIDE + 6)

    def show_as(self, playing: bool, busy: bool) -> None:
        if (playing, busy) != (self.playing, self.busy):
            self.playing, self.busy = playing, busy
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        live = self.isEnabled()
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = self.SIDE / 2

        painter.setPen(Qt.PenStyle.NoPen)
        if live:
            painter.setBrush(QColor(0, 0, 0, 40))
            painter.drawEllipse(centre + QPointF(0, 1.5), radius, radius)
        painter.setBrush(ink("accent") if live else ink("line"))
        painter.drawEllipse(centre, radius, radius)
        if self.isDown():
            painter.setBrush(QColor(0, 0, 0, 40))
            painter.drawEllipse(centre, radius, radius)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ink("focus"), 1.8))
            painter.drawEllipse(centre, radius + 2.2, radius + 2.2)

        mark = ink("accent_text") if live else ink("text_faint")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mark)
        if self.busy:
            pen = QPen(mark, 2.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            reach = radius * 0.46
            painter.drawArc(QRectF(centre.x() - reach, centre.y() - reach,
                                   2 * reach, 2 * reach),
                            round(-self.turn * 16), 250 * 16)
        elif self.playing:
            half = radius * 0.34
            painter.drawRoundedRect(QRectF(centre.x() - half,
                                           centre.y() - half,
                                           2 * half, 2 * half), 2, 2)
        else:
            reach = radius * 0.44
            shape = QPainterPath()
            shape.moveTo(centre.x() - reach * 0.62, centre.y() - reach)
            shape.lineTo(centre.x() + reach, centre.y())
            shape.lineTo(centre.x() - reach * 0.62, centre.y() + reach)
            shape.closeSubpath()
            painter.drawPath(shape)


class Rewind(QAbstractButton):
    """Back to the start: the bar and the arrow every player draws for it.

    Smaller than Play and not filled, because it is not the thing to press:
    it is what is reached for after Play, to hear the same words again.
    """

    SIDE = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(self.SIDE + 6, self.SIDE + 6)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        live = self.isEnabled()
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = self.SIDE / 2

        painter.setBrush(ink("sunk") if self.isDown() else ink("surface"))
        painter.setPen(QPen(ink("focus") if self.hasFocus() else ink("line"),
                            1.6 if self.hasFocus() else 1.2))
        painter.drawEllipse(centre, radius, radius)

        mark = ink("text") if live else ink("text_faint")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mark)
        reach = radius * 0.36
        painter.drawRoundedRect(QRectF(centre.x() - reach - 2.2,
                                       centre.y() - reach, 2.4, 2 * reach),
                                1, 1)
        shape = QPainterPath()
        shape.moveTo(centre.x() + reach, centre.y() - reach)
        shape.lineTo(centre.x() - reach + 1.4, centre.y())
        shape.lineTo(centre.x() + reach, centre.y() + reach)
        shape.closeSubpath()
        painter.drawPath(shape)


class Module(QFrame):
    """One filter's panel: its switch along the top, its dials underneath.

    Drawn here rather than by the stylesheet because it has two states the
    sheet knows nothing about. A filter that is in sits on the surface with
    a line of the accent along its top edge; one that is out sinks back
    into the page behind a broken outline, so the chain reads as the
    panels that stand forward.

    The outline is what carries it. Surface against sunk is a few points
    of grey, lost on a dim screen; whole against broken is a shape.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lit = True

    def set_lit(self, on: bool) -> None:
        if on != self.lit:
            self.lit = on
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(box, 12, 12)
        painter.fillPath(shape, ink("surface") if self.lit else ink("sunk"))
        if self.lit:
            painter.save()
            painter.setClipPath(shape)
            painter.fillRect(QRectF(box.left(), box.top(), box.width(), 3),
                             ink("accent"))
            painter.restore()
            painter.setPen(QPen(ink("line"), 1.0))
        else:
            broken = QPen(ink("text_faint"), 1.0)
            broken.setDashPattern([4.0, 4.0])
            painter.setPen(broken)
        painter.drawPath(shape)
