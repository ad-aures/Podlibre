"""The instruments: what the sound looks like, before the filters and after.

Four of them, and each answers one question a dial raises. The spectrum:
what did noise reduction take out, and from where? The meters: how loud is
it, and how hard is the compressor working? The wave: where in the passage
am I? The curve: what does this threshold and this ratio actually do?

None of them measures anything. The numbers come from :mod:`metering`, as
arrays worked out for the whole passage; these are handed the reading for
the moment being played and draw it. That is why they hold no audio and
import no numpy: an instrument here is paint and a little memory -- how far
a bar has fallen back since the last reading, where a peak was held.

Every colour is the theme's, asked for at the moment of painting.
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QLocale, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QFontMetricsF, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QSizePolicy, QWidget

from .dials import blend, ink, sized

#: The bottom of every level axis here, in dB. Below a 16-bit file's floor
#: nothing is worth a pixel.
DEEPEST = -60.0

#: How fast a bar falls back when the sound under it stops, in dB a second.
#: A bar that drops instantly flickers; one that falls at this rate is what
#: a peak programme meter does, and is slow enough to read.
FALL = 26.0

#: How long the highest point reached stays marked, in seconds.
HOLD = 1.6

#: Where a level stops being comfortable and where it stops being safe, in
#: dBFS. Speech sits under the first; the second is headroom being used up.
WARM = -18.0
HOT = -6.0


def formatted(value, digits: int = 1) -> str:
    """A level as a figure, with a real minus sign and a dash for none.

    The hyphen a computer prints for a negative number is half the width
    of a figure, so a column of them does not line up. The decimal mark is
    the one the boxes under the dials use, which is the reader's own: a
    page that writes 3,0 in one place and 3.0 in another reads as two
    programs.
    """
    if value is None:
        return "–"
    return (f"{value:.{digits}f}".replace("-", "−")
            .replace(".", QLocale().decimalPoint()))


class Scope(QWidget):
    """What every instrument is drawn on: a recessed panel."""

    RADIUS = 10.0

    def ground(self, painter: QPainter) -> QRectF:
        """Paint the panel, and give back where it is."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(ink("line"), 1.0))
        painter.setBrush(ink("sunk"))
        painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)
        # Left set, the brush fills every line drawn afterwards: a curve
        # stroked with `drawPath` is closed along its chord and painted in,
        # over whatever was underneath.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        return box


class Spectrum(Scope):
    """Level against frequency, for the passage as it was and as it is now.

    Two curves on one axis, because the point is the difference between
    them: the hiss that is no longer under the top end, the rumble that is
    gone from the bottom. The original is the grey ground and the filtered
    one is drawn over it in the accent, so what was taken away is the grey
    left showing.

    While nothing plays it shows the whole passage averaged; while
    something does, the instant being heard.
    """

    TOP_DB = 0.0
    BOTTOM_DB = -84.0
    #: The frequencies that get a line, and the ones that also get a label.
    LINES = (50, 100, 200, 500, 1000, 2000, 5000, 10000)
    NAMED = {100: "100", 1000: "1k", 10000: "10k"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.centres = None
        self._before = None
        self._after = None
        self._seen = time.monotonic()
        #: What is said in the legend, and in the middle when there is
        #: nothing to draw. Set by the page, which knows the language.
        self.words = {"before": "", "after": "", "empty": ""}
        self.setMinimumSize(260, 150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(520, 190)

    def clear(self) -> None:
        self.centres = self._before = self._after = None
        self.update()

    def rest(self, centres, before, after) -> None:
        """Show the whole passage: two curves that do not move."""
        self.centres = [float(one) for one in centres]
        self._before = [float(one) for one in before]
        self._after = [float(one) for one in after]
        self.update()

    def feed(self, before, after) -> None:
        """Show one instant, falling back from the last one rather than
        jumping: a spectrum redrawn raw thirty times a second is a
        flicker nobody can read a shape in."""
        now = time.monotonic()
        drop = FALL * min(max(now - self._seen, 0.0), 0.25)
        self._seen = now
        self._before = self._settle(self._before, before, drop)
        self._after = self._settle(self._after, after, drop)
        self.update()

    @staticmethod
    def _settle(shown, new, drop: float) -> list:
        new = [float(one) for one in new]
        if shown is None or len(shown) != len(new):
            return new
        return [max(fresh, old - drop) for fresh, old in zip(new, shown)]

    # ---- the drawing -----------------------------------------------------
    def _plot(self, box: QRectF) -> QRectF:
        return box.adjusted(34, 10, -10, -20)

    def _x(self, plot: QRectF, hertz: float) -> float:
        low = 20.0
        top = self.centres[-1] if self.centres else 20000.0
        top = max(top, 2000.0)
        share = math.log(max(hertz, low) / low) / math.log(top / low)
        return plot.left() + plot.width() * min(max(share, 0.0), 1.0)

    def _y(self, plot: QRectF, level: float) -> float:
        share = (self.TOP_DB - level) / (self.TOP_DB - self.BOTTOM_DB)
        return plot.top() + plot.height() * min(max(share, 0.0), 1.0)

    def _curve(self, plot: QRectF, levels) -> QPainterPath:
        """A line through the points, rounded where it turns.

        Drawn through the midpoints with each reading as the control
        point between them, so it passes close to every one and has no
        corners: seventy-six straight segments read as a staircase.
        """
        points = [QPointF(self._x(plot, hertz), self._y(plot, level))
                  for hertz, level in zip(self.centres, levels)]
        path = QPainterPath(points[0])
        for here, there in zip(points[1:], points[2:]):
            path.quadTo(here, (here + there) / 2)
        path.lineTo(points[-1])
        return path

    def _filled(self, plot: QRectF, line: QPainterPath) -> QPainterPath:
        area = QPainterPath(line)
        area.lineTo(plot.right(), plot.bottom())
        area.lineTo(plot.left(), plot.bottom())
        area.closeSubpath()
        return area

    def paintEvent(self, _event):
        painter = QPainter(self)
        box = self.ground(painter)
        plot = self._plot(box)
        small = sized(self.font(), 0.78)
        painter.setFont(small)
        metrics = QFontMetricsF(small)

        # The grid: quiet, so that it is there when looked for.
        grid = QPen(ink("line"), 1.0)
        for level in range(int(self.TOP_DB), int(self.BOTTOM_DB) - 1, -12):
            y = round(self._y(plot, level)) + 0.5
            painter.setPen(grid)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            if level % 24 == 0 and level > self.BOTTOM_DB:
                painter.setPen(ink("text_faint"))
                painter.drawText(
                    QRectF(box.left(), y - 8, plot.left() - box.left() - 6,
                           16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    formatted(level, 0))
        for hertz in self.LINES:
            x = round(self._x(plot, hertz)) + 0.5
            if x >= plot.right() - 1:
                continue
            painter.setPen(grid)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            name = self.NAMED.get(hertz)
            if name:
                painter.setPen(ink("text_faint"))
                wide = metrics.horizontalAdvance(name)
                painter.drawText(QPointF(x - wide / 2, plot.bottom() + 14),
                                 name)

        if not self.centres or self._after is None:
            painter.setPen(ink("text_faint"))
            painter.setFont(sized(self.font(), 0.95))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter
                             | Qt.TextFlag.TextWordWrap, self.words["empty"])
            return

        painter.save()
        painter.setClipRect(plot)
        before = self._curve(plot, self._before)
        painter.fillPath(self._filled(plot, before), ink("text_faint", 52))
        painter.setPen(QPen(ink("text_faint", 190), 1.1))
        painter.drawPath(before)

        after = self._curve(plot, self._after)
        glow = QLinearGradient(plot.topLeft(), plot.bottomLeft())
        glow.setColorAt(0.0, ink("accent", 120))
        glow.setColorAt(1.0, ink("accent", 14))
        painter.fillPath(self._filled(plot, after), glow)
        painter.setPen(QPen(ink("accent"), 1.9))
        painter.drawPath(after)
        painter.restore()

        # The legend, top right, inside the plot where it costs no room.
        painter.setFont(small)
        x = plot.right() - 6
        for word, colour in ((self.words["after"], ink("accent")),
                             (self.words["before"], ink("text_faint"))):
            wide = metrics.horizontalAdvance(word)
            painter.setPen(ink("text_dim"))
            painter.drawText(QPointF(x - wide, plot.top() + 12), word)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawRoundedRect(
                QRectF(x - wide - 14, plot.top() + 5, 9, 7), 2, 2)
            x -= wide + 28


class _Bar:
    """One bar's memory: where it is drawn, and the peak it is holding."""

    def __init__(self, rest: float):
        self.rest = rest
        self.level = rest
        self.held = rest
        self._held_at = 0.0

    def take(self, level: float, peak: float, drop: float, now: float):
        self.level = max(level, self.level - drop)
        if peak >= self.held or now - self._held_at > HOLD:
            self.held, self._held_at = peak, now

    def clear(self) -> None:
        self.level = self.held = self.rest


class Bridge(Scope):
    """The meters, side by side: in, out, what the compressor took, and
    loudness.

    In and out share one scale and stand next to each other, because the
    question is always the difference. Each bar is the level a VU needle
    would show -- averaged over a third of a second, so it reads speech as
    a level rather than a flicker -- with a mark above it for the peak,
    held long enough to read. Gain reduction hangs from the top, the way it
    does on every compressor ever built. Loudness has its own scale, in
    LUFS, with a line across it where the target is.
    """

    #: How much gain reduction the third meter can show.
    MOST_TAKEN = -18.0
    #: The ends of the loudness scale, in LUFS.
    QUIETEST, LOUDEST = -42.0, -6.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.words = {"in": "", "out": "", "reduction": "", "loudness": ""}
        self._in = [_Bar(DEEPEST), _Bar(DEEPEST)]
        self._out = [_Bar(DEEPEST), _Bar(DEEPEST)]
        self._taken = 0.0
        self._most_taken = 0.0
        self._loudness = self.QUIETEST
        self._seen = time.monotonic()
        #: Where the loudness is meant to end up, or None when nothing is
        #: setting it; and where the whole passage did.
        self.target = None
        self.integrated = None
        #: The highest each side reached over the whole passage: what the
        #: figure under each pair says while nothing is playing.
        self.peaks = (None, None)
        self.setMinimumSize(250, 150)
        self.setSizePolicy(QSizePolicy.Policy.Fixed,
                           QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(270, 190)

    def clear(self) -> None:
        for bar in (*self._in, *self._out):
            bar.clear()
        self._taken = self._most_taken = 0.0
        self._loudness = self.QUIETEST
        self.update()

    def feed(self, in_peak, in_rms, out_peak, out_rms, taken, loudness):
        """One reading. Each level is a sequence, one per channel."""
        now = time.monotonic()
        drop = FALL * min(max(now - self._seen, 0.0), 0.25)
        self._seen = now
        for bars, peak, rms in ((self._in, in_peak, in_rms),
                                (self._out, out_peak, out_rms)):
            for index, bar in enumerate(bars):
                # One channel is drawn on both bars: a mono recording is
                # the same sound in each ear, not silence in the right.
                at = min(index, len(rms) - 1)
                bar.take(float(rms[at]), float(peak[at]), drop, now)
        taken = 0.0 if taken is None else float(taken)
        # Gain reduction falls back towards zero the way the bars fall
        # back towards silence.
        self._taken = min(taken, self._taken + drop)
        self._most_taken = min(self._most_taken, taken)
        self._loudness = max(float(loudness), self._loudness - drop)
        self.update()

    def at_rest(self) -> bool:
        """Whether every needle is down and no peak is still being held."""
        return (all(bar.level <= DEEPEST and bar.held <= DEEPEST
                    for bar in (*self._in, *self._out))
                and self._taken >= 0.0 and self._loudness <= self.QUIETEST)

    def settle(self) -> bool:
        """Let everything fall back, with nothing new arriving. Gives back
        whether anything is still moving.

        At rest it does nothing at all, not even ask to be painted: this
        is called for as long as the page is on screen, and a meter
        repainting thirty times a second to show nothing is a laptop fan.
        """
        if self.at_rest():
            return False
        quiet = [DEEPEST, DEEPEST]
        self.feed(quiet, quiet, quiet, quiet, 0.0, self.QUIETEST)
        return True

    # ---- the drawing -----------------------------------------------------
    @staticmethod
    def _share(level: float, low: float, high: float) -> float:
        return min(max((level - low) / (high - low), 0.0), 1.0)

    def _lit(self, painter, slot: QRectF, bar: _Bar) -> None:
        """One level bar: a column of segments, lit up to the level."""
        self._trough(painter, slot)
        step = 4.0
        rows = int(slot.height() // step)
        lit = self._share(bar.level, DEEPEST, 0.0) * rows
        for row in range(rows):
            level = DEEPEST + (row + 0.5) / rows * -DEEPEST
            token = "ok" if level < WARM else "warn" if level < HOT else "crit"
            if row >= lit:
                continue
            painter.fillRect(
                QRectF(slot.left(), slot.bottom() - (row + 1) * step + 1,
                       slot.width(), step - 1), ink(token))
        if bar.held > DEEPEST + 0.5:
            token = ("ok" if bar.held < WARM else
                     "warn" if bar.held < HOT else "crit")
            y = slot.bottom() - self._share(bar.held, DEEPEST, 0.0) * slot.height()
            painter.fillRect(QRectF(slot.left(), y - 1, slot.width(), 2),
                             ink(token))

    @staticmethod
    def _trough(painter, slot: QRectF) -> None:
        painter.fillRect(slot, blend("text", "sunk", 0.07))

    def paintEvent(self, _event):
        painter = QPainter(self)
        box = self.ground(painter)
        small = sized(self.font(), 0.74)
        caption = sized(self.font(), 0.74, bold=True)
        top, bottom = box.top() + 26, box.bottom() - 24
        tall = bottom - top
        wide = 11.0

        # Where each column goes, from the left: in, the shared scale, out,
        # then the two that have scales of their own.
        left = box.left() + 14
        ins = [QRectF(left + index * (wide + 2), top, wide, tall)
               for index in range(2)]
        scale = left + 2 * wide + 2
        outs = [QRectF(scale + 34 + index * (wide + 2), top, wide, tall)
                for index in range(2)]
        taken = QRectF(outs[1].right() + 26, top, wide, tall)
        loud = QRectF(taken.right() + 44, top, wide + 2, tall)

        def named(word: str, over: QRectF, span: float) -> None:
            painter.setFont(caption)
            painter.setPen(ink("text_dim"))
            painter.drawText(QRectF(over.left() - 20, box.top() + 6,
                                    span + 40, 16),
                             Qt.AlignmentFlag.AlignHCenter
                             | Qt.AlignmentFlag.AlignVCenter, word)

        def figure(text: str, under: QRectF, span: float, token="text"):
            painter.setFont(small)
            painter.setPen(ink(token))
            painter.drawText(QRectF(under.left() - 20, bottom + 5,
                                    span + 40, 16),
                             Qt.AlignmentFlag.AlignHCenter
                             | Qt.AlignmentFlag.AlignVCenter, text)

        pair = 2 * wide + 2
        named(self.words["in"], ins[0], pair)
        named(self.words["out"], outs[0], pair)
        named(self.words["reduction"], taken, wide)
        named(self.words["loudness"], loud, wide + 2)

        for slot, bar in zip(ins, self._in):
            self._lit(painter, slot, bar)
        for slot, bar in zip(outs, self._out):
            self._lit(painter, slot, bar)

        # The scale the two pairs share, between them.
        painter.setFont(small)
        painter.setPen(ink("text_faint"))
        for level in (0, -12, -24, -36, -48, -60):
            y = bottom - self._share(level, DEEPEST, 0.0) * tall
            painter.drawText(QRectF(scale, y - 8, 32, 16),
                             Qt.AlignmentFlag.AlignCenter,
                             formatted(level, 0))

        for held, slots, whole in ((self._in, ins, self.peaks[0]),
                                   (self._out, outs, self.peaks[1])):
            now = max(bar.held for bar in held)
            shown = now if now > DEEPEST + 0.5 else whole
            token = "text"
            if shown is not None and shown >= HOT:
                token = "crit" if shown > -0.05 else "warn"
            figure(formatted(shown), slots[0], pair, token)

        # Gain reduction: from the top, downwards.
        self._trough(painter, taken)
        depth = self._share(-self._taken, 0.0, -self.MOST_TAKEN) * tall
        if depth > 0.5:
            painter.fillRect(QRectF(taken.left(), top, wide, depth),
                             ink("warn"))
        painter.setFont(small)
        painter.setPen(ink("text_faint"))
        for level in (0, -6, -12, -18):
            y = top + self._share(-level, 0.0, -self.MOST_TAKEN) * tall
            painter.drawText(QRectF(taken.right() + 3, y - 8, 22, 16),
                             Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter,
                             formatted(level, 0))
        figure(formatted(self._most_taken if self._most_taken < -0.05
                         else None), taken, wide)

        # Loudness, with the target drawn across it.
        self._trough(painter, loud)
        height = self._share(self._loudness, self.QUIETEST,
                             self.LOUDEST) * tall
        if height > 0.5:
            painter.fillRect(QRectF(loud.left(), bottom - height,
                                    loud.width(), height), ink("accent"))
        painter.setPen(ink("text_faint"))
        for level in (-12, -24, -36):
            y = bottom - self._share(level, self.QUIETEST, self.LOUDEST) * tall
            painter.drawText(QRectF(loud.right() + 4, y - 8, 26, 16),
                             Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter,
                             formatted(level, 0))
        if self.target is not None:
            y = bottom - self._share(self.target, self.QUIETEST,
                                     self.LOUDEST) * tall
            painter.setPen(QPen(ink("text"), 1.6))
            painter.drawLine(QPointF(loud.left() - 4, y),
                             QPointF(loud.right() + 4, y))
        if self.integrated is not None:
            # A small arrow at where the whole passage came out: on the
            # line when the filter did its job.
            y = bottom - self._share(self.integrated, self.QUIETEST,
                                     self.LOUDEST) * tall
            arrow = QPainterPath()
            arrow.moveTo(loud.left() - 2, y)
            arrow.lineTo(loud.left() - 8, y - 4)
            arrow.lineTo(loud.left() - 8, y + 4)
            arrow.closeSubpath()
            painter.fillPath(arrow, ink("accent"))
        figure(formatted(self._loudness if self._loudness > self.QUIETEST + 0.5
                         else self.integrated), loud, wide + 2)


class Figures(QWidget):
    """The three numbers that sum a passage up, before and after.

    How loud, how high the peak, and how quiet the quiet is. A meter shows
    a moment; these are what would be written on the tape box. The loudness
    afterwards is drawn in green when it landed within a decibel of the
    target and in amber when it did not, which is the tolerance Apple gives
    and so the one worth being told about.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.words = {"before": "", "after": "", "loudness": "", "peak": "",
                      "floor": ""}
        #: ``[(before, after), …]`` for loudness, true peak and noise floor.
        self.rows = [(None, None)] * 3
        self.target = None
        self.ceiling = None
        self.setMinimumSize(250, 84)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(270, 84)

    def show_as(self, rows, target=None, ceiling=None) -> None:
        self.rows, self.target, self.ceiling = list(rows), target, ceiling
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        small = sized(self.font(), 0.78)
        figures = sized(self.font(), 0.95)
        strong = sized(self.font(), 0.95, bold=True)
        row = self.height() / 4.0
        name_w = self.width() * 0.44
        col_w = (self.width() - name_w) / 2.0

        painter.setFont(small)
        painter.setPen(ink("text_faint"))
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRectF(name_w, 0, col_w - 8, row), right,
                         self.words["before"])
        painter.drawText(QRectF(name_w + col_w, 0, col_w - 8, row), right,
                         self.words["after"])

        names = (self.words["loudness"], self.words["peak"],
                 self.words["floor"])
        for index, (name, (before, after)) in enumerate(zip(names, self.rows)):
            y = row * (index + 1)
            painter.setPen(QPen(ink("hairline"), 1.0))
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
            painter.setFont(small)
            painter.setPen(ink("text_dim"))
            painter.drawText(QRectF(2, y, name_w, row),
                             Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter, name)
            painter.setFont(figures)
            painter.setPen(ink("text_dim"))
            painter.drawText(QRectF(name_w, y, col_w - 8, row), right,
                             formatted(before))
            painter.setFont(strong)
            painter.setPen(ink(self._verdict(index, after)))
            painter.drawText(QRectF(name_w + col_w, y, col_w - 8, row), right,
                             formatted(after))

    def _verdict(self, index: int, after) -> str:
        """The colour a result is drawn in: whether it is what was asked."""
        if after is None:
            return "text_faint"
        if index == 0 and self.target is not None:
            return "ok" if abs(after - self.target) <= 1.0 else "warn"
        if index == 1 and self.ceiling is not None:
            if after > 0.0:
                # Over full scale is not "a little high": it is clipped.
                return "crit"
            return "ok" if after <= self.ceiling + 0.3 else "warn"
        return "text"


class Wave(Scope):
    """The passage as a wave, with the place being heard marked on it.

    The original behind, the filtered over it. A compressor shows here as
    nothing else shows it: the tall parts come down and the short ones come
    up. Clicking is how to hear a particular moment again, and dragging is
    how to keep to one part of it: a word that hisses, a breath, the one
    sentence a setting is being turned for.
    """

    #: Somebody clicked: how far along, from 0 to 1.
    sought = Signal(float)
    #: A part was chosen or let go of: ``(from, to)`` in the same terms, or
    #: None.
    chosen = Signal(object)

    #: How far a press has to travel before it is a drag and not a click
    #: with an unsteady hand, in pixels; and the least a part can be wide.
    DRAG = 5
    #: The cross that lets go of the part, across.
    CROSS = 14

    def __init__(self, parent=None):
        super().__init__(parent)
        self._before = None
        self._after = None
        self._head = None
        #: The part that is kept to, ``(from, to)`` from 0 to 1, or None.
        self.selection = None
        self._pressed = None        # where the button went down, in pixels
        self._drawing = None        # the part while it is being dragged out
        self.setMinimumSize(260, 54)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # Clicked, it takes the keys, so that Escape lets go of the part
        # from here as it does from anywhere else on the page.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    def sizeHint(self) -> QSize:
        return QSize(520, 58)

    def clear(self) -> None:
        self._before = self._after = self._head = None
        self._pressed = self._drawing = None
        self.select(None)
        self.update()

    def rest(self, before, after) -> None:
        """*before* and *after* are each ``(lowest, highest)`` per column."""
        self._before, self._after = before, after
        self.update()

    def head(self, share) -> None:
        """Where the player is, from 0 to 1, or None when it is not here."""
        if share != self._head:
            self._head = share
            self.update()

    def select(self, part) -> None:
        """Keep to *part*, ``(from, to)`` from 0 to 1, or to all of it."""
        if part is not None:
            low, high = sorted(min(max(float(edge), 0.0), 1.0)
                               for edge in part)
            part = (low, high) if high > low else None
        if part != self.selection:
            self.selection = part
            self.update()
            self.chosen.emit(part)

    # ---- where things are ------------------------------------------------
    def _inner(self) -> QRectF:
        return QRectF(self.rect()).adjusted(8, 0, -8, 0)

    def _share(self, x: float) -> float:
        inner = self._inner()
        return min(max((x - inner.left()) / inner.width(), 0.0), 1.0)

    def cross(self) -> QRectF | None:
        """Where the cross is drawn, or None with no part chosen.

        In the part's top corner; beside it when the part is too narrow to
        hold a cross and leave anything of itself to be seen.
        """
        if self.selection is None:
            return None
        inner = self._inner()
        left = inner.left() + inner.width() * self.selection[0]
        right = inner.left() + inner.width() * self.selection[1]
        side = self.CROSS
        x = right - side - 3 if right - left >= side + 10 else right + 3
        x = min(max(x, 2.0), self.width() - side - 2.0)
        return QRectF(x, 5, side, side)

    # ---- the hand --------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self._after:
            return
        cross = self.cross()
        if cross is not None and cross.adjusted(-3, -3, 3, 3).contains(
                event.position()):
            self.select(None)
            return
        self._pressed = event.position().x()

    def mouseMoveEvent(self, event):
        if self._pressed is None:
            return
        x = event.position().x()
        if self._drawing is None and abs(x - self._pressed) < self.DRAG:
            return
        self._drawing = tuple(sorted((self._share(self._pressed),
                                      self._share(x))))
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton \
                or self._pressed is None:
            return
        pressed, drawn = self._pressed, self._drawing
        self._pressed = self._drawing = None
        if drawn is not None and (
                (drawn[1] - drawn[0]) * self._inner().width() >= self.DRAG):
            self.select(drawn)
            return
        self.update()
        # A click. Outside the part it lets go of it, as it does in every
        # editor: the part was where to listen, and this says elsewhere.
        share = self._share(pressed)
        if self.selection is not None and not (
                self.selection[0] <= share <= self.selection[1]):
            self.select(None)
        self.sought.emit(share)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.selection is not None:
            self.select(None)
            return
        super().keyPressEvent(event)

    def _shape(self, inner: QRectF, edges) -> QPainterPath:
        low, high = edges
        count = len(low)
        wide = max(2, int(inner.width()))
        middle = inner.center().y()
        reach = inner.height() / 2 - 2
        tops, bottoms = [], []
        for column in range(wide):
            first = column * count // wide
            last = max(first + 1, (column + 1) * count // wide)
            x = inner.left() + column
            tops.append(QPointF(x, middle - reach * min(
                1.0, max(0.0, float(max(high[first:last]))))))
            bottoms.append(QPointF(x, middle - reach * max(
                -1.0, min(0.0, float(min(low[first:last]))))))
        path = QPainterPath(tops[0])
        for point in tops[1:]:
            path.lineTo(point)
        for point in reversed(bottoms):
            path.lineTo(point)
        path.closeSubpath()
        return path

    def paintEvent(self, _event):
        painter = QPainter(self)
        box = self.ground(painter)
        inner = box.adjusted(8, 4, -8, -4)
        painter.setPen(QPen(ink("line"), 1.0))
        painter.drawLine(QPointF(inner.left(), inner.center().y()),
                         QPointF(inner.right(), inner.center().y()))
        if self._after is None:
            return
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink("text_faint", 110))
        painter.drawPath(self._shape(inner, self._before))
        painter.setBrush(ink("accent", 190))
        painter.drawPath(self._shape(inner, self._after))

        part = self._drawing or self.selection
        if part is not None:
            left = inner.left() + inner.width() * part[0]
            right = inner.left() + inner.width() * part[1]
            # What is not kept to steps back, so that the part is what is
            # left standing; then the part itself, edged.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink("sunk", 170))
            painter.drawRect(QRectF(box.left() + 1, box.top() + 1,
                                    left - box.left() - 1, box.height() - 2))
            painter.drawRect(QRectF(right, box.top() + 1,
                                    box.right() - right - 1,
                                    box.height() - 2))
            painter.setBrush(ink("accent", 34))
            painter.drawRect(QRectF(left, box.top() + 1, right - left,
                                    box.height() - 2))
            painter.setPen(QPen(ink("accent"), 1.4))
            for x in (left, right):
                painter.drawLine(QPointF(x, box.top() + 2),
                                 QPointF(x, box.bottom() - 2))

        if self._head is not None:
            x = inner.left() + inner.width() * self._head
            painter.setPen(QPen(ink("text"), 1.6))
            painter.drawLine(QPointF(x, box.top() + 3),
                             QPointF(x, box.bottom() - 3))

        cross = None if self._drawing else self.cross()
        if cross is not None:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink("accent"))
            painter.drawEllipse(cross)
            stroke = QPen(ink("accent_text"), 1.6)
            stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(stroke)
            arm = cross.width() * 0.2
            centre = cross.center()
            painter.drawLine(centre + QPointF(-arm, -arm),
                             centre + QPointF(arm, arm))
            painter.drawLine(centre + QPointF(-arm, arm),
                             centre + QPointF(arm, -arm))


class Curve(Scope):
    """What the compressor does, as the line every manual draws.

    Level in along the bottom, level out up the side. Below the threshold
    the line is the diagonal -- what goes in comes out -- and above it the
    line bends over by the ratio. Turning either dial moves the line while
    the hand is still on it, which teaches what the two numbers mean faster
    than a paragraph does. While a passage plays, a dot rides the line at
    the level going in.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.threshold = -18.0
        self.ratio = 3.0
        self.makeup = 0.0
        self.lit = True
        self._dot = None
        self.setFixedSize(84, 84)

    def show_as(self, threshold: float, ratio: float, makeup: float,
                lit: bool) -> None:
        self.threshold, self.ratio = threshold, max(1.0, ratio)
        self.makeup, self.lit = makeup, lit
        self.update()

    def dot(self, level) -> None:
        """The level going in right now, in dBFS, or None."""
        level = None if level is None else float(level)
        if level != self._dot:
            self._dot = level
            self.update()

    def out(self, level: float) -> float:
        """What comes out for *level* going in."""
        if level > self.threshold:
            level = self.threshold + (level - self.threshold) / self.ratio
        return level + self.makeup

    def paintEvent(self, _event):
        painter = QPainter(self)
        box = self.ground(painter)
        plot = box.adjusted(8, 8, -8, -8)

        def at(level_in: float, level_out: float) -> QPointF:
            x = plot.left() + plot.width() * (level_in - DEEPEST) / -DEEPEST
            y = plot.bottom() - plot.height() * (
                min(max(level_out, DEEPEST), 0.0) - DEEPEST) / -DEEPEST
            return QPointF(x, y)

        painter.setPen(QPen(ink("line"), 1.0))
        for level in (-48, -36, -24, -12):
            painter.drawLine(at(level, DEEPEST), at(level, 0))
            painter.drawLine(at(DEEPEST, level), at(0, level))
        # What goes in comes out: the line the curve leaves.
        dashed = QPen(ink("text_faint"), 1.0, Qt.PenStyle.DashLine)
        painter.setPen(dashed)
        painter.drawLine(at(DEEPEST, DEEPEST), at(0, 0))

        painter.save()
        painter.setClipRect(plot.adjusted(-1, -1, 1, 1))
        line = QPainterPath(at(DEEPEST, self.out(DEEPEST)))
        line.lineTo(at(self.threshold, self.out(self.threshold)))
        line.lineTo(at(0, self.out(0)))
        pen = QPen(ink("accent") if self.lit else ink("text_faint"), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(line)
        if self.lit and self._dot is not None and self._dot > DEEPEST:
            where = at(self._dot, self.out(self._dot))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink("accent", 70))
            painter.drawEllipse(where, 6.5, 6.5)
            painter.setBrush(ink("text"))
            painter.drawEllipse(where, 3.0, 3.0)
        painter.restore()
