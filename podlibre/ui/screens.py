"""
The screens Podlibre itself provides.

Shows and Tasks. Neither runs a plugin, neither touches the network, and neither
blocks: Shows reads the library and opens show files, which is local and fast,
and Tasks is a drawing of the task registry that redraws when the registry says
something changed.
"""
from __future__ import annotations

import html
import math
import os
import platform
import random
import re
import time

from dataclasses import dataclass
from typing import NamedTuple

from PySide6.QtCore import (QPointF, QRectF, QSize, Qt, QTimer, QUrl,
                            Signal, qVersion)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontDatabase,
                           QGuiApplication, QPainter, QPainterPath,
                           QPen, QPixmap, QTextDocument)
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog,
                               QDialogButtonBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QInputDialog, QLayout,
                               QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSizePolicy,
                               QScrollArea, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from .. import fields as F
from .. import log as L
from .. import workflow as W
from ..i18n import t
from . import icons
from .theme import TEXT_SIZES as _TEXT_SIZES
from .theme import TOKENS as _THEME_TOKENS
from .theme import in_force as theme_in_force
from ..tasks import CANCELLED, DONE, FAILED, RUNNING

#: Where to read more. Not translated, because a URL is not a sentence.
#: Offered by the home page and by the About window, so it is written once.
DOCUMENTATION = "https://docs.podlibre.org/"

#: Tall enough for a name and the path under it. Two lines in a 46px row
#: clip the second, which is where the path is.
ROW_HEIGHT = 56


def _label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text)
    if name:
        label.setObjectName(name)
        if name.endswith("Heading") or name == "PaletteSection":
            font = label.font()
            font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 112)
            label.setFont(font)
        if name.startswith("Pill"):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setSizePolicy(QSizePolicy.Policy.Maximum,
                                QSizePolicy.Policy.Fixed)
    label.setWordWrap(wrap)
    return label


class CheckBox(QCheckBox):
    """A checkbox shaped the way GNOME shapes one.

    Qt's default is a small flat square with a hairline tick, which looks like
    neither this application nor the desktop it sits on. Adwaita's is a rounded
    square that fills with the accent colour and carries a thick white tick.

    It is painted rather than styled. A stylesheet can round the box and colour
    it, but the tick itself has to come from an image file, and this project
    draws its marks with a painter everywhere else.
    """

    BOX = 18            # the indicator, in logical pixels
    GAP = 10            # between it and the label
    RADIUS = 5.0

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        text = self.fontMetrics().horizontalAdvance(self.text())
        return QSize(self.BOX + self.GAP + text + 2,
                     max(hint.height(), self.BOX + 4))

    def hitButton(self, pos) -> bool:
        """The whole widget takes a click, not the style's own rectangle.

        Qt works the clickable area out from the indicator and the text --
        112 pixels of it here. Stretched across a form, this widget was 806
        pixels wide, so seven eighths of what looked like the control did
        nothing at all when clicked, and the metadata forms had five such
        fields. A control is clickable where it looks clickable.
        """
        return self.rect().contains(pos)

    def paintEvent(self, event):
        colours = theme_in_force().colours
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        top = (self.height() - self.BOX) / 2.0
        box = QRectF(0.5, top, self.BOX - 1.0, self.BOX - 1.0)

        if self.isChecked():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colours["accent"]))
            painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)

            tick = QPen(QColor(colours["accent_text"]))
            tick.setWidthF(2.2)
            tick.setCapStyle(Qt.PenCapStyle.RoundCap)
            tick.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(tick)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            left, middle, right = 0.26, 0.46, 0.74
            painter.drawPolyline([
                QPointF(box.left() + box.width() * left,
                        box.top() + box.height() * 0.52),
                QPointF(box.left() + box.width() * middle,
                        box.top() + box.height() * 0.70),
                QPointF(box.left() + box.width() * right,
                        box.top() + box.height() * 0.32)])
        else:
            painter.setPen(QPen(QColor(colours["line"]), 1.0))
            painter.setBrush(QColor(colours["surface"]))
            painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)

        painter.setPen(QColor(colours["text" if self.isEnabled()
                                      else "text_faint"]))
        painter.setFont(self.font())
        painter.drawText(
            QRectF(self.BOX + self.GAP, 0,
                   self.width() - self.BOX - self.GAP, self.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self.text())
        painter.end()


def _card_frame(margins=(14, 12, 14, 12), spacing: int = 2, across=False):
    """The Card chrome: object name, styled background, a padded layout.

    One definition, because the object name and the styled-background flag have
    to agree with the stylesheet and were written out three times.
    """
    card = QWidget()
    card.setObjectName("Card")
    card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QHBoxLayout(card) if across else QVBoxLayout(card)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return card


class Look(NamedTuple):
    """How one state is shown."""

    #: The word for it, resolved when it is drawn so that changing language
    #: redraws rather than restarts.
    key: str
    #: The mark that goes before the step's name. A state is said twice --
    #: the colour and the shape -- because colour alone does not say "done"
    #: to every reader.
    mark: str
    #: The colour both are drawn in. Named here as well as in the stylesheet
    #: because a pixmap has to be painted in something and a stylesheet
    #: cannot be asked what colour it chose.
    ink: str


#: The six states a step can be in, and how each one looks.
#:
#: `needs_plugin` is the second grey: nothing about it is a warning -- it is
#: work this build cannot do, which is a state to read past, not a colour to
#: stop at. It is darker than `not_ready`'s so the two can be told apart.
PILL = {
    W.STATE_DONE: Look("workflow.done", "check", "ok"),
    W.STATE_ONGOING: Look("workflow.ongoing", "running", "crit"),
    W.STATE_ACTIVE: Look("workflow.active", "pencil", "focus"),
    W.STATE_READY: Look("workflow.ready", "play", "accent"),
    W.STATE_NOT_READY: Look("workflow.not_ready", "waiting", "text_faint"),
    W.STATE_NEEDS_PLUGIN: Look("workflow.needs_plugin", "plugin", "text_dim"),
}


def _state_mark(state: str, mark: str | None = None) -> QLabel:
    """The mark for a state, in the state's own colour.

    The one coloured thing about a step. Every step carries one, wherever it
    is drawn: on the strip, on the page, and in whatever a plugin builds
    that shows a step at all.

    *mark* names a glyph to draw instead of the state's own -- the step's
    own icon, on a home page card, where a whole workflow is a row of them
    and eleven copies of one glyph say nothing about what the work is.
    """
    look = PILL[state]
    drawn = _label("", "StateMark")
    drawn.setFixedWidth(icons.SIZE)
    icons.apply(drawn, mark or look.mark, look.ink)
    return drawn

def _icon_button(name: str, mark: str, tip: str,
                 token: str = "text_dim") -> QToolButton:
    """A small flat button that is a mark and nothing else.

    Three of these are built in two modules -- the pin and the cross on a
    card, the cross on a tag -- and each of them was the same five lines
    with one word changed.
    """
    button = QToolButton()
    button.setObjectName(name)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setToolTip(tip)
    icons.apply(button, mark, token)
    return button


def _clear(layout) -> None:
    """Empty a layout, destroying what was in it.

    Qt keeps a widget alive after it is taken out of a layout, so a redraw that
    only takes them out leaks one of everything per refresh.

    Unparented before being deleted, because deleteLater runs at the next turn
    of the event loop: until then the widget is still a child, still has its old
    geometry, and still paints there. A redraw would briefly show the old rows
    underneath the new ones.

    It empties *widgets*. A bare sub-layout put into a layout that is cleared
    is owned by Python and by Qt both, and freed twice -- so a row that needs
    a layout of its own is built as a widget with that layout inside it. See
    `task_card`.

    Hidden before it is unparented, and that order is the whole point: a widget
    with no parent is a window, and the hide that comes with unparenting is
    implicit, which leaves Qt free to show it again. On Wayland it did. Qt asks
    the desktop for an activation token for every window it opens, GNOME reads
    each one as an application starting, and the spinning cursor is what an
    application starting looks like -- so a redraw that buried its old rows a
    millisecond after they were born left the cursor spinning with nothing to
    wait for.
    """
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


def _screen(title: str, subtitle: str):
    """A screen's chrome: title, subtitle, and a body to fill.

    The two labels come back as well, so a screen can be retranslated in place
    rather than rebuilt when the language changes.
    """
    page = QWidget()
    outer = QVBoxLayout(page)
    outer.setContentsMargins(26, 22, 26, 20)
    outer.setSpacing(4)
    # Cut to the window rather than widening it: a podcast with a long
    # name is a page title nobody can make the window narrow enough for.
    heading = _Lines(title, "ScreenTitle")
    sub = _label(subtitle, "ScreenSubtitle", wrap=True)
    outer.addWidget(heading)
    outer.addWidget(sub)
    outer.addSpacing(12)
    return page, outer, (heading, sub)


class ShowsScreen(QWidget):
    """The library: every show, and the three ways to get another one."""

    opened = Signal(str)            # path

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.library = library

        page, outer, self._headings = _screen(t("shows.title"),
                                              t("shows.subtitle"))
        self.listing = QListWidget()
        self.listing.setObjectName("Card")
        self.listing.setSizePolicy(QSizePolicy.Policy.Preferred,
                                   QSizePolicy.Policy.Maximum)
        self.listing.itemActivated.connect(self._open_selected)
        # Connected once. Doing it in refresh() would add a connection per
        # redraw, and the handler would run a dozen times by the afternoon.
        self.listing.currentItemChanged.connect(lambda *_: self._update_buttons())
        outer.addWidget(self.listing)
        outer.addStretch(1)

        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 10, 0, 0)
        row.setSpacing(8)

        self.open_button = QPushButton(t("shows.open"))
        self.open_button.setProperty("variant", "primary")
        self.open_button.clicked.connect(self._open_selected)
        # A microphone for a podcast, a folder for one already on disk: what
        # the button does to a show, rather than the same mark on all four.
        icons.apply(self.open_button, "microphone")

        new = QPushButton(t("shows.new"))
        new.clicked.connect(self.create)
        icons.apply(new, "plus")
        add = QPushButton(t("shows.add"))
        add.clicked.connect(self.add_existing)
        icons.apply(add, "folder")
        self.forget_button = QPushButton(t("shows.remove"))
        self.forget_button.clicked.connect(self._forget_selected)
        self.forget_button.setToolTip(t("shows.remove_hint"))
        icons.apply(self.forget_button, "remove")

        self._named_buttons = ((new, "shows.new"), (add, "shows.add"))
        for widget in (self.open_button, new, add):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(self.forget_button)
        outer.addWidget(buttons)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(page)
        self.refresh()

    # -- drawing -----------------------------------------------------------
    def refresh(self) -> None:
        self.listing.clear()
        entries = self.library.all()
        for n, entry in enumerate(entries):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, entry.path)
            self.listing.addItem(item)

            # One look at the disk per row: `available` is a directory scan,
            # and it was being asked twice for every show on every redraw.
            available = entry.available
            name = _label(entry.name)
            where = _label(entry.path if available
                           else f"{entry.path}  —  {t('shows.not_found')}",
                           "ScreenSubtitle")
            column = QWidget()
            column.setObjectName("RowLast" if n == len(entries) - 1 else "Row")
            column.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            lines = QVBoxLayout(column)
            lines.setContentsMargins(10, 7, 10, 7)
            lines.setSpacing(0)
            lines.addWidget(name)
            lines.addWidget(where)
            item.setSizeHint(QSize(0, ROW_HEIGHT))
            self.listing.setItemWidget(item, column)
            if not available:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)

        if not entries:
            empty = QListWidgetItem(t("shows.empty"))
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            empty.setSizeHint(QSize(0, ROW_HEIGHT))
            self.listing.addItem(empty)

        # As tall as what is in it. A list stretched to the window is mostly
        # empty, and empty space reads as something missing.
        self.listing.setFixedHeight(
            max(1, self.listing.count()) * ROW_HEIGHT + 12)
        self._update_buttons()

    def _update_buttons(self) -> None:
        chosen = self.selected_path()
        for button in (self.open_button, self.forget_button):
            button.setEnabled(bool(chosen))

    def selected_path(self) -> str | None:
        item = self.listing.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def retranslate(self) -> None:
        self._headings[0].setText(t("shows.title"))
        self._headings[1].setText(t("shows.subtitle"))
        self.open_button.setText(t("shows.open"))
        self.forget_button.setText(t("shows.remove"))
        self.forget_button.setToolTip(t("shows.remove_hint"))
        for button, key in self._named_buttons:
            button.setText(t(key))
        self.refresh()

    # -- the three ways in -------------------------------------------------
    def create(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, t("shows.where"), os.path.expanduser("~"))
        if not folder:
            return
        title, said_yes = QInputDialog.getText(
            self, t("shows.new"), t("shows.what_called"))
        if not said_yes:
            return
        try:
            entry = self.library.create(folder, title.strip())
        except Exception as exc:                            # noqa: BLE001
            QMessageBox.warning(self, "That did not work", str(exc))
            return
        self.refresh()
        self.opened.emit(entry.path)

    def add_existing(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, t("shows.which_folder"), os.path.expanduser("~"))
        if not folder:
            return
        try:
            self.library.add(folder)
        except Exception as exc:                            # noqa: BLE001
            QMessageBox.warning(self, t("shows.not_a_show"), str(exc))
            return
        self.refresh()

    def _open_selected(self, *_) -> None:
        path = self.selected_path()
        if path:
            self.opened.emit(path)

    def _forget_selected(self) -> None:
        path = self.selected_path()
        if not path:
            return
        # No confirmation: nothing is destroyed, and a dialog for a reversible
        # act teaches people to dismiss dialogs.
        self.library.remove(path)
        self.refresh()


class ShowScreen(QWidget):
    """One show: what it holds, and the way into each episode.

    A show has files and episodes. An episode has fields and a workflow. The
    interface had a library of shows and an episode's workflow and nothing in
    between, so opening a show had nowhere to land and dropped the user into
    whichever episode happened to be first.

    This is that middle. It is the show's own screen, and the only place that
    talks about the show itself rather than about one episode of it.
    """

    episode_chosen = Signal(int)        # episode id
    episode_wanted = Signal()           # "make a new one"
    folder_wanted = Signal()            # "show me where this lives"

    def __init__(self, parent=None):
        super().__init__(parent)
        page, outer, self._headings = _screen("", "")
        self._title, self._subtitle = self._headings

        self._facts = _label("", "ScreenSubtitle", wrap=True)
        outer.addWidget(self._facts)
        outer.addSpacing(10)

        self._episodes = QListWidget()
        self._episodes.setObjectName("Card")
        self._episodes.itemActivated.connect(self._chose)
        self._episodes.itemDoubleClicked.connect(self._chose)
        outer.addWidget(self._episodes, 1)

        self._empty = _label(t("show.no_episodes"), "ScreenSubtitle", wrap=True)
        outer.addWidget(self._empty)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._open = QPushButton(t("show.open_episode"))
        self._open.setProperty("variant", "primary")
        self._open.clicked.connect(self._chose)
        icons.apply(self._open, "episode")
        self._new = QPushButton(t("show.new_episode"))
        self._new.clicked.connect(self.episode_wanted.emit)
        icons.apply(self._new, "plus")
        self._folder = QPushButton(t("show.folder"))
        self._folder.clicked.connect(self.folder_wanted.emit)
        icons.apply(self._folder, "folder")
        for button in (self._open, self._new, self._folder):
            buttons.addWidget(button)
        buttons.addStretch(1)
        outer.addLayout(buttons)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(page)

    # -- what it shows ----------------------------------------------------
    def show_this(self, name: str, where: str, episodes: list,
                  author: str = "", description: str = "") -> None:
        """*episodes* is what :meth:`Show.episodes` returns, newest last."""
        self._title.setText(name or t("show.untitled"))
        self._subtitle.setText(description or t("show.no_description"))

        facts = [t("show.episode_count", count=len(episodes))]
        if author:
            facts.append(author)
        facts.append(where)
        self._facts.setText("      ·  ".join(facts))

        self._episodes.clear()
        for episode in episodes:
            item = QListWidgetItem(episode.title or t("episode.untitled"))
            item.setData(Qt.ItemDataRole.UserRole, episode.id)
            item.setSizeHint(QSize(0, 30))
            self._episodes.addItem(item)
        if episodes:
            self._episodes.setCurrentRow(0)

        # An empty list and a disabled button say "nothing here"; a sentence
        # says it in words, which is what a first show needs.
        self._episodes.setVisible(bool(episodes))
        self._empty.setVisible(not episodes)
        self._open.setEnabled(bool(episodes))

    def retranslate(self) -> None:
        self._empty.setText(t("show.no_episodes"))
        self._open.setText(t("show.open_episode"))
        self._new.setText(t("show.new_episode"))
        self._folder.setText(t("show.folder"))

    def _chose(self, *_args) -> None:
        item = self._episodes.currentItem()
        if item is not None:
            self.episode_chosen.emit(item.data(Qt.ItemDataRole.UserRole))


def progress_row(task) -> QWidget:
    """A task's progress: the bar, and the percentage in words beside it.

    The number as well as the bar because a bar answers "roughly" and the
    question during a long export is "is this going to be another minute":
    the slim bar the theme draws has no room for text inside it, so the
    percentage sits next to it rather than on it.

    A task whose total nobody knows gets the bar sweeping and no number,
    which is the truth: `Task.percent` is nothing rather than nought.
    """
    row = QWidget()
    line = QHBoxLayout(row)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(8)
    bar = QProgressBar()
    bar.setTextVisible(False)
    percent = task.percent
    if task.total:
        bar.setRange(0, task.total)
        bar.setValue(task.done)
    else:
        bar.setRange(0, 0)
    line.addWidget(bar, 1)
    if percent is not None:
        line.addWidget(_label(t("tasks.percent", percent=percent),
                              "TaskPercent"))
    return row


def _said_when(began: float) -> str:
    """A task's start as a time of day, with the date when it was not today.

    The date of something that started four minutes ago is noise, and a
    session left open overnight makes a bare "08:12" the wrong kind of
    ambiguous.
    """
    started, today = time.localtime(began), time.localtime()
    clock = time.strftime("%H:%M:%S", started)
    if started[:3] == today[:3]:
        return clock
    return f"{time.strftime('%Y-%m-%d', started)} {clock}"


def task_card(task, owner_names=None, on_stop=None) -> QWidget:
    """One task, as a card: what it is, when it started, how far along, and a
    way to stop it.

    When it started and how long it has taken, because "running" with no
    numbers beside it is the same card whether the work began four seconds
    or four minutes ago -- and the question a slow export raises is exactly
    how slow it is being.
    """
    card = _card_frame(margins=(14, 10, 12, 10), spacing=12, across=True)
    layout = card.layout()

    # A widget holding the three lines, rather than a layout inside a layout:
    # a bare sub-layout belongs to Python until something takes it over, and
    # a card rebuilt several times a second -- which is what a task reporting
    # progress does -- is a layout freed by Python and by Qt both. The crash
    # lands in the event loop, long after the redraw that caused it.
    lines = QWidget()
    column = QVBoxLayout(lines)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(3)
    column.addWidget(_label(task.title))
    detail = task.note or task.error or ""
    owner = (owner_names or {}).get(task.owner, task.owner)
    if owner:
        detail = f"{owner}  ·  {detail}" if detail else owner
    column.addWidget(_label(detail, "ScreenSubtitle", wrap=True))
    # "so far" while it runs, "took" once it is over: the same number means
    # two different things, and a duration is read as the second one.
    column.addWidget(_label(
        t("tasks.began", when=_said_when(task.began)) + "  ·  "
        + t("tasks.elapsed" if task.state == RUNNING else "tasks.took",
            duration=F.spoken(task.elapsed)), "CardSubtitle"))
    if task.state == RUNNING:
        column.addWidget(progress_row(task))
    layout.addWidget(lines, 1)

    key, style = {
        RUNNING: ("tasks.running", "PillCurrent"),
        DONE: ("tasks.finished", "PillDone"),
        FAILED: ("tasks.failed", "PillFailed"),
        CANCELLED: ("tasks.stopped", "PillReady"),
    }[task.state]
    layout.addWidget(_label(t(key), style))

    if task.state == RUNNING and on_stop is not None:
        stop = QPushButton(t("tasks.stop"))
        stop.clicked.connect(lambda _=False, i=task.id: on_stop(i))
        icons.apply(stop, "stop")
        layout.addWidget(stop)
    return card


class TasksScreen(QWidget):
    """Everything slow, with a Stop button on each.

    A drawing of the task registry. The registry is written to from the threads
    changed from its threads, so redraws are asked for rather than taken: the
    window calls :meth:`refresh` when something has moved.
    """

    stop_requested = Signal(int)

    def __init__(self, tasks, parent=None):
        super().__init__(parent)
        self.tasks = tasks

        page, outer, self._headings = _screen(t("tasks.title"),
                                              t("tasks.subtitle"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body = QWidget()
        self._rows = QVBoxLayout(self._body)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(8)
        scroll.setWidget(self._body)
        outer.addWidget(scroll, 1)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(page)

        # A plugin importing a back catalogue reports progress hundreds of
        # times. Rebuilding the screen for each would be hundreds of full
        # redraws on the thread that draws, most of them while this screen is
        # not even the one on show.
        self.owner_names: dict[str, str] = {}
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(120)
        self._pending.timeout.connect(self.refresh)
        # And a redraw a second while something is running, for the elapsed
        # time: work that reports no progress reports nothing at all, and a
        # clock that only moves when it does is a stopped clock.
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        self.refresh()

    def something_changed(self) -> None:
        """Ask for a redraw. Several asks in a burst produce one."""
        if self.isVisible() and not self._pending.isActive():
            self._pending.start()

    def _tick(self) -> None:
        """Move the elapsed times on. Nothing running, nothing to move."""
        if self.tasks.running():
            self.refresh()

    def showEvent(self, event):
        """Catch up on whatever happened while this screen was not on show."""
        super().showEvent(event)
        self._clock.start()
        self.refresh()

    def hideEvent(self, event):
        """A clock nobody is looking at is a redraw a second for nothing."""
        super().hideEvent(event)
        self._clock.stop()

    def retranslate(self) -> None:
        self._headings[0].setText(t("tasks.title"))
        self._headings[1].setText(t("tasks.subtitle"))
        self.refresh()

    def refresh(self) -> None:
        self._pending.stop()
        _clear(self._rows)

        every = sorted(self.tasks.all(), key=lambda t: (t.state != RUNNING, -t.id))
        if not every:
            self._rows.addWidget(_label(t("tasks.nothing"), "ScreenSubtitle"))
        for task in every:
            self._rows.addWidget(self._row(task))
        self._rows.addStretch(1)

    def _row(self, task) -> QWidget:
        return task_card(task, self.owner_names, self.stop_requested.emit)


class SettingsScreen(QWidget):
    """Everything about Podlibre itself: how it looks, what language it
    speaks, and what is plugged into it.

    A list of sections down the left and a pane beside it, the way every
    settings screen on every desktop is built -- and the way a browser puts
    its extensions behind the same list. As one scrolling column, the two
    cards of appearance would be a hat on a screenful of plugin cards.

    The list itself is not laid out here: a window has one sidebar, and
    while this page is open the sections are what belongs in it. The screen
    builds the list and leaves it in `sections` for whoever mounts the page
    to put down the left; what is laid out here is the pane beside it.
    """

    def __init__(self, panes, parent=None):
        """*panes* is ``[(translation key, widget), …]``, in order."""
        super().__init__(parent)
        self._panes = list(panes)

        self.sections = QListWidget()
        self.sections.setObjectName("SettingsSections")
        self.sections.setFrameShape(QFrame.Shape.NoFrame)
        self.stack = QStackedWidget()
        for key, pane in self._panes:
            QListWidgetItem(t(key), self.sections)
            self.stack.addWidget(pane)
        self.sections.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.sections.setCurrentRow(0)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.stack, 1)

    def add_pane(self, key: str, pane, first: bool = False) -> None:
        """Another section, from outside. How appearance gets in.

        The window builds this page so that the cog always opens something;
        the launcher is what knows the themes on disk, and adds that pane
        when it has them.
        """
        at = 0 if first else len(self._panes)
        self._panes.insert(at, (key, pane))
        self.sections.insertItem(at, QListWidgetItem(t(key)))
        self.stack.insertWidget(at, pane)
        self.sections.setCurrentRow(0)

    def show_section(self, key: str) -> None:
        """Open the section with that key, if it is one of them."""
        for row, (name, _pane) in enumerate(self._panes):
            if name == key:
                self.sections.setCurrentRow(row)
                return

    def retranslate(self) -> None:
        """The section names, and then each pane's own strings."""
        for row, (key, pane) in enumerate(self._panes):
            self.sections.item(row).setText(t(key))
            said = getattr(pane, "retranslate", None)
            if callable(said):
                said()


class PreferencesScreen(QWidget):
    """Appearance and language, applied as they are chosen.

    Each is small on purpose. A theme is fourteen colours in a file, a
    language is a catalogue, and the text size is one of four; none should
    need a settings tree to reach.
    """

    theme_chosen = Signal(str)
    language_chosen = Signal(str)
    #: Where Podlibre should open: `"home"` or `"last"`.
    start_chosen = Signal(str)
    #: How large the interface is drawn: a name from `theme.TEXT_SIZES`.
    text_chosen = Signal(str)
    #: Throw every preference away. Asked rather than done here: what it
    #: takes with it is the launcher's to know and to spell out.
    reset_asked = Signal()

    def __init__(self, themes: dict, languages: dict, *, theme: str = "light",
                 language: str = "en", start: str = "home",
                 text: str = "normal", parent=None):
        super().__init__(parent)
        page, outer, self._headings = _screen(t("prefs.title"), t("prefs.subtitle"))
        # Kept because this screen redraws itself when the language changes,
        # which is the one screen where that is certain to happen.
        self._themes, self._languages = themes, languages
        self._theme, self._language = theme, language
        self._start = start
        self._text = text
        self._groups = QVBoxLayout()
        self._groups.setContentsMargins(0, 0, 0, 0)
        self._groups.setSpacing(14)
        outer.addLayout(self._groups)
        outer.addStretch(1)
        # The cards are as tall as they are: without this the layout squeezes
        # them into whatever room there is, and in the drawer at the foot of
        # the window that clipped the theme and language buttons to a band of
        # pixels with their words cut in half.
        outer.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self._draw()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(scroll)

    def retranslate(self) -> None:
        """Re-read the strings, including this screen's own.

        Choosing a language from here changes this screen's labels too, so it
        used to be removed from the stack and rebuilt by the caller. Redrawing
        its own two cards does the same thing without the window having to know
        how this screen is put together.
        """
        self._headings[0].setText(t("prefs.title"))
        self._headings[1].setText(t("prefs.subtitle"))
        self._draw()

    def chose(self, *, theme: str | None = None, language: str | None = None,
              start: str | None = None, text: str | None = None):
        """Remember what is now in force, and show it as chosen.

        Shown as well as remembered: a row of these is one choice, and a
        button that is pressed and does not look pressed reads as a setting
        that did not take. The theme and the language got away with it only
        because changing either redraws this screen for its own reasons.
        """
        self._theme = theme or self._theme
        self._language = language or self._language
        self._start = start or self._start
        self._text = text or self._text
        self._mark()

    def _draw(self) -> None:
        _clear(self._groups)
        #: One per card: the buttons, and which attribute above says which
        #: of them is in force. Kept so a choice can be marked without the
        #: cards being built again.
        self._choices: list = []
        self._groups.addWidget(self._group(
            t("prefs.theme"), t("prefs.theme_hint", count=len(_THEME_TOKENS)),
            [(key, value.name) for key, value in sorted(self._themes.items())],
            "_theme", self.theme_chosen))
        self._groups.addWidget(self._group(
            t("prefs.language"), t("prefs.language_hint"),
            sorted(self._languages.items()), "_language",
            self.language_chosen))
        self._groups.addWidget(self._group(
            t("prefs.start"), t("prefs.start_hint"),
            [("home", t("prefs.start_home")), ("last", t("prefs.start_last"))],
            "_start", self.start_chosen))
        # Named sizes rather than a number to type: what the interface is
        # drawn against is 10pt, and the others move every size in the
        # sheet with them.
        self._groups.addWidget(self._group(
            t("prefs.text"), t("prefs.text_hint"),
            [(named, t(f"prefs.text_{named}"))
             for named in sorted(_TEXT_SIZES, key=_TEXT_SIZES.get)],
            "_text", self.text_chosen))
        # Last, and after the choices it undoes.
        self._groups.addWidget(self._reset_card())
        self._mark()

    def _reset_card(self) -> QWidget:
        """Back to a first run. Not a `_group`: there is nothing to choose.

        One button rather than a switch, because this is an act and not a
        setting -- and not a `primary` one: the loudest button on a page of
        preferences should not be the one that throws them away.
        """
        card = _card_frame(margins=(16, 12, 16, 14), spacing=4)
        layout = card.layout()
        layout.addWidget(_label(t("prefs.reset")))
        layout.addWidget(_label(t("prefs.reset_hint"), "ScreenSubtitle",
                                wrap=True))
        row = QHBoxLayout()
        row.setContentsMargins(0, 8, 0, 0)
        button = QPushButton(t("prefs.reset_button"))
        button.clicked.connect(self.reset_asked.emit)
        row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        return card

    def _group(self, title: str, hint: str, options, held: str,
               signal) -> QWidget:
        card = _card_frame(margins=(16, 12, 16, 14), spacing=4)
        layout = card.layout()
        layout.addWidget(_label(title))
        layout.addWidget(_label(hint, "ScreenSubtitle", wrap=True))

        row = QHBoxLayout()
        row.setSpacing(8)
        row.setContentsMargins(0, 8, 0, 0)
        # One choice rather than a row of switches, so the buttons are a
        # group: without one, choosing the other option left both of them
        # looking chosen, and pressing the chosen one left neither.
        group = QButtonGroup(card)
        for key, label in options:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("choice", key)
            group.addButton(button)
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        group.buttonClicked.connect(
            lambda button: signal.emit(button.property("choice")))
        self._choices.append((group, held))
        return card

    def _mark(self) -> None:
        """The option in force looks it, in each of the cards."""
        for group, held in self._choices:
            chosen = getattr(self, held)
            for button in group.buttons():
                its = button.property("choice") == chosen
                button.setChecked(its)
                # None takes the property off, which is what the stylesheet
                # selects on. A property is read when a widget is polished,
                # so setting it is not enough on its own.
                button.setProperty("variant", "primary" if its else None)
                button.style().unpolish(button)
                button.style().polish(button)


def _state_word(state: str) -> str:
    """A plugin's state, translated, or the bare word if nobody translated it."""
    key = f"plugins.state.{state}"
    said = t(key)
    return state if said == key else said


def _wrap(text: str, metrics, width: int, lines: int) -> list[str]:
    """*text* broken into at most *lines* lines of *width*, the last one cut.

    Whole words while they fit, and an ellipsis where the rest would have
    gone -- which is what every wall of titles on every home page does.
    """
    words, rows, at = text.split(), [], 0
    while at < len(words) and len(rows) < lines:
        line = ""
        while at < len(words):
            trial = f"{line} {words[at]}".strip()
            if line and metrics.horizontalAdvance(trial) > width:
                break
            line, at = trial, at + 1
        rows.append(line)
    if at < len(words):
        # No room left: whatever is still in hand joins the last line, and
        # the ellipsis below says that it did.
        rows[-1] = " ".join([rows[-1], *words[at:]])
    return [metrics.elidedText(row, Qt.TextElideMode.ElideRight, width)
            for row in rows]


class _Lines(QLabel):
    """A label that cuts its text to the room it has, over one line or two.

    `QLabel` wraps or it elides; it cannot do both, and a description
    clipped mid-letter reads as a drawing fault rather than as more text.
    The cut is made as it is painted, because the font comes from the
    stylesheet and the width from the layout and neither is settled when
    the label is built. `text()` is still the whole of it, which is what a
    tooltip and a test want to read.
    """

    def __init__(self, text: str = "", name: str = "", lines: int = 1,
                 parent=None):
        super().__init__(text, parent)
        if name:
            self.setObjectName(name)
        self._lines = lines
        #: The last cut, and what it was cut for. A paint happens on every
        #: hover, scroll and expose; the words, the width and the font only
        #: change when something changes them.
        self._cut: tuple = ()
        # Ignored across, because what it says must never set how wide the
        # card is: the text is cut to the card and not the other way about.
        self.setSizePolicy(QSizePolicy.Policy.Ignored,
                           QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(0, self._lines * self.fontMetrics().lineSpacing())

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _rows(self, metrics) -> list:
        """The text cut to the width it has, worked out once."""
        asked = (self.text(), self.width(), metrics.height())
        if not self._cut or self._cut[0] != asked:
            self._cut = (asked, _wrap(self.text(), metrics, self.width(),
                                      self._lines))
        return self._cut[1]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        metrics = self.fontMetrics()
        top = 0
        for line in self._rows(metrics):
            painter.drawText(0, top, self.width(), metrics.lineSpacing(),
                             int(Qt.AlignmentFlag.AlignLeft
                                 | Qt.AlignmentFlag.AlignVCenter), line)
            top += metrics.lineSpacing()


class _Card(QPushButton):
    """A card on the home page, with a few small buttons in its corner.

    They appear under the pointer, the way the sidebar's remove button
    does, and the room for them is held whether they are showing or not: a
    button that takes its width when the pointer arrives moves the words
    beside it.

    A pinned card keeps its pin showing whatever the pointer is doing. The
    whole point of a pin is being able to see which things have one.
    """

    #: How wide one of the buttons is in the corner, counting the space
    #: between it and the next. The corner is as wide as what it holds,
    #: held whether they are showing or not, so the words beside them do
    #: not move.
    TOOL = 26

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pin = None
        self._tools: list = []

    def tools(self, pinned: bool, on_pin, on_forget, on_add=None) -> QWidget:
        """The buttons in the corner, in a slot of their own.

        The pin and the cross on every card. *on_add* as well on a
        podcast's: a new episode is the thing somebody comes to a podcast
        to do, and it was behind opening the podcast first. An episode has
        no episodes of its own, so its card is not given one.
        """
        self._tools = []
        if on_add is not None:
            add = _icon_button("CardTool", "plus", t("command.new_episode"),
                               "text_faint")
            add.clicked.connect(lambda _checked=False: on_add())
            self._tools.append(add)
        self._pin = _icon_button(
            "CardTool", "pin", t("home.unpin" if pinned else "home.pin"),
            "accent" if pinned else "text_faint")
        self._pin.setCheckable(True)
        self._pin.setChecked(pinned)
        self._pin.clicked.connect(on_pin)
        self._tools.append(self._pin)
        drop = _icon_button("CardTool", "remove", t("home.forget"),
                            "text_faint")
        drop.clicked.connect(lambda _checked=False: on_forget())
        self._tools.append(drop)

        corner = QWidget()
        corner.setFixedWidth(self.TOOL * len(self._tools))
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        row.addStretch(1)
        for one in self._tools:
            row.addWidget(one)
        self._settle(False)
        return corner

    def _settle(self, under_pointer: bool) -> None:
        """A pinned card keeps its pin showing; the rest waits for the
        pointer. The pin itself is asked, so there is one answer.
        """
        if self._pin is None:
            return
        for one in self._tools:
            one.setVisible(under_pointer)
        self._pin.setVisible(under_pointer or self._pin.isChecked())

    def enterEvent(self, event):
        super().enterEvent(event)
        self._settle(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._settle(False)


class Step(NamedTuple):
    """One step of a workflow, as a card draws it.

    Four things rather than a tuple of two that grew: how it is going, what
    it is called, the glyph it is drawn with, and which activity it is --
    the last so that pressing its mark can open it.
    """

    state: str
    name: str
    icon: str = ""
    activity: str = ""


@dataclass(frozen=True)
class HomeCard:
    """What the home page says about one podcast.

    Built by whoever can read a show file -- the launcher -- and handed to
    the page, which knows how to draw it and nothing about where it came
    from. Frozen because the page keeps the last set to tell whether
    anything it draws has changed.
    """

    description: str = ""
    #: Where its cover is. Empty for a podcast that has none, and then the
    #: stand-in mark is drawn instead.
    cover: str = ""
    episodes: int = 0
    #: The last episode's title, as the episode list orders them.
    latest: str = ""
    #: ``((state, step name), …)`` for that episode, in the workflow's own
    #: order. Empty when there is no episode to measure, or when the show
    #: file is older than this build and reading it would migrate it.
    steps: tuple = ()
    #: Whether this podcast is pinned to the page.
    pinned: bool = False


@dataclass(frozen=True)
class HomeEpisode:
    """One episode on the home page: which podcast it is in, and how far it
    has got.

    Built by the launcher from several show files at once, newest first.
    The page draws it and knows nothing about where it came from.
    """

    title: str = ""
    #: The podcast it belongs to: its name, its folder, and its cover.
    show: str = ""
    path: str = ""
    cover: str = ""
    episode_id: int = 0
    #: ``((state, step name), …)``, as on a podcast's card.
    steps: tuple = ()
    #: Whether this episode is pinned to the page.
    pinned: bool = False


class HomeScreen(QWidget):
    """The page Podlibre opens on, and what Home goes back to.

    A browser's home page, in the shape that works for one: the mark, the
    podcasts you were last in, and a line of advice. Before there is anything
    in it, the cards are simply absent and what is left is GNOME's status
    page -- a mark and a sentence -- which is the same screen doing the other
    half of its job. Where to start is the strip above it.

    A podcast is a **card**, not a word: its cover, what it says it is, how
    many episodes it has and the last of them, and the state of every step
    of the latest episode's workflow. A home page that lists names tells
    you what you already know -- which podcasts are yours -- and a browser's
    tells you what is new in each of them.

    Neither making a podcast nor importing one is on this page. Both are
    steps of the application's own workflow, on the strip above it, with
    every other step of every other workflow -- and importing had a primary
    button here as well, which made it the one control offered twice.
    """

    #: The two places in Podlibre that are not a podcast.
    settings_requested = Signal()
    plugins_requested = Signal()
    #: A card was pressed. Carries the show's path, as the library's rows do.
    show_chosen = Signal(str)
    #: An episode's card was pressed: the show's path, and which episode.
    episode_chosen = Signal(str, int)
    #: A pin was pressed: what it is on, and whether it is now pinned.
    show_pinned = Signal(str, bool)
    episode_pinned = Signal(str, int, bool)
    #: A cross was pressed: take this off the page until it is opened again.
    show_forgotten = Signal(str)
    episode_forgotten = Signal(str, int)
    #: A plus was pressed on a podcast's card: start an episode in it.
    episode_wanted = Signal(str)
    #: A step's mark was pressed: open that podcast, or that episode, at
    #: that step. The path, the episode where there is one, and the
    #: activity's id.
    show_step_chosen = Signal(str, str)
    episode_step_chosen = Signal(str, int, str)

    #: How many tips there are. They live in the catalogues as `home.tip.1`
    #: and so on, so a translator sees them as sentences rather than as a
    #: list to keep in order.
    TIPS = 4
    #: How many podcasts the cards hold. A handful, not a list: the library
    #: is one click away and says all of them.
    RECENT = 6
    #: How wide the sentences down the middle of the page are set.
    COLUMN = 460
    #: The page's own margin, which is also what `_across` has to take off
    #: the window before it can count cards into it.
    MARGIN = 40
    #: One card, and the cover on it. Wide enough for a cover, four lines
    #: of words and the two buttons in the corner, which is what settles it.
    CARD = 360
    COVER = 88
    GAP = 12
    #: How many cards to a row at most, however wide the window is. More
    #: than three and the eye stops reading them and starts counting them.
    ACROSS = 3
    #: How round the corner of a cover is. The stand-in's own corners are
    #: rounded -- it is drawn that way -- and a square picture beside it
    #: would be the odd one out.
    CORNER = 8
    #: How many lines of what the podcast says about itself a card shows.
    LINES = 2
    #: The tip's box: the padding round it, and the gap after the bulb.
    #: What they come to is what the words have less of than the column,
    #: for the one moment before the label has a width of its own.
    TIP_PAD = (14, 10, 16, 10)
    TIP_GAP = 10
    #: How tall the squid at the top is. Small on purpose: this is the
    #: page somebody lands on every morning, and what it is for is the
    #: podcasts. The mark says which application this is, which takes very
    #: little room to say.
    MARK = 56

    def __init__(self, parent=None):
        super().__init__(parent)
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(*([self.MARGIN] * 4))
        # The page is as tall as it is: without this the scroll area squeezes
        # it into the viewport, and the mark at the top of it was the first
        # thing to be clipped.
        outer.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        # One band across the page rather than a narrow column down the
        # middle of it: as a column this was a logo, four centred sentences
        # and a button stacked above the podcasts, with two thirds of the
        # window empty either side and the cards pushed under the fold.
        # Laid out sideways it says the same things in a quarter of the
        # height. It is as wide as the wall of cards below it, so the page
        # reads as one thing; `_widen` keeps the two in step.
        self._head = QWidget()
        self._head.setFixedWidth(self.COLUMN)
        band = QHBoxLayout(self._head)
        band.setContentsMargins(0, 0, 0, 0)
        band.setSpacing(16)

        # The logo, where a placeholder glyph stood in for it. A label
        # holding a picture clips it when the layout squeezes it, so the
        # room for it is held rather than asked for.
        mark = QLabel()
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(icons.logo(self.MARK, self.devicePixelRatioF()))
        mark.setFixedSize(self.MARK, self.MARK)
        band.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)

        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(2)
        # The name of the thing and which build of it, on one line: the
        # version is an aside to the title and reads as one beside it.
        said = QHBoxLayout()
        said.setContentsMargins(0, 0, 0, 0)
        said.setSpacing(8)
        self._title = _label(t("app.name"), "ScreenTitle")
        said.addWidget(self._title, 0, Qt.AlignmentFlag.AlignBaseline)
        # Which build this is. On the page rather than behind the About
        # window because a build in heavy development is one where the
        # answer to "what are you running?" matters in every conversation.
        self._version = _label(
            t("about.version", version=_the_version()), "WelcomeHint")
        said.addWidget(self._version, 0, Qt.AlignmentFlag.AlignBaseline)
        said.addStretch(1)
        words.addLayout(said)

        # The project's own baseline, the same sentence the About window
        # carries. It was a line written for this screen alone -- "Make a
        # podcast, step by step" -- which is a thing nobody else says about
        # Podlibre and so the wrong thing for the first line of it.
        self._baseline = _label(t("about.blurb"), "ScreenSubtitle", wrap=True)
        words.addWidget(self._baseline)
        band.addLayout(words, 1)

        # What the project has to say to whoever is running this build,
        # fetched from the repository rather than written here. Empty, and
        # so not drawn, until something has been read -- which on a first
        # run with no network is for ever, and that is the right way round:
        # a box saying nothing is worse than no box.
        self._notice, self._notice_word = self._a_notice()

        # The podcasts you were last in: the first thing a browser's home
        # page offers is the places you keep going back to, and the first
        # thing a podcast editor is opened for is a podcast. Empty until
        # there is one, and then it is the whole point of the screen -- the
        # sentence above it is for the first run only.
        #
        # Wider than the column the sentences are set in, because a card
        # says four things about a podcast and needs the room for them.
        self._recent_heading = _label(t("home.recent"), "SectionHeading")
        self._recent_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._recent = QGridLayout()
        self._recent.setSpacing(self.GAP)
        self._recent.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        # And the episodes under them: a podcast is where the work lives,
        # an episode is where it is done, and the page somebody lands on
        # every morning should offer both. Newest first, across every
        # podcast in the library -- which is the one list neither the
        # sidebar nor a show's own page can give.
        self._episodes_heading = _label(t("home.episodes_recent"),
                                        "SectionHeading")
        self._episodes_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._episodes = QGridLayout()
        self._episodes.setSpacing(self.GAP)
        self._episodes.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        wall = QWidget()
        stacked = QVBoxLayout(wall)
        stacked.setContentsMargins(0, 26, 0, 0)
        stacked.setSpacing(8)
        stacked.addWidget(self._recent_heading)
        stacked.addLayout(self._recent)
        stacked.addSpacing(14)
        stacked.addWidget(self._episodes_heading)
        stacked.addLayout(self._episodes)

        self._foot = QWidget()
        self._foot.setFixedWidth(self.COLUMN)
        under = QVBoxLayout(self._foot)
        under.setContentsMargins(0, 26, 0, 0)
        under.setSpacing(10)
        # The two places in the application that are not a podcast. Settings
        # is behind the cog and Plugins is a section inside Settings, so what
        # is plugged in was three clicks from the page somebody lands on --
        # and on a build where a feed importer is the missing piece, that is
        # the page they land on wondering where to get one.
        #
        # Down here rather than beside Create a new show: the row at the top
        # is what to do with a podcast, and these two are about Podlibre.
        elsewhere = QHBoxLayout()
        elsewhere.setSpacing(10)
        elsewhere.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._settings = QPushButton(t("nav.settings"))
        self._settings.clicked.connect(self.settings_requested)
        icons.apply(self._settings, "settings")
        self._plugins = QPushButton(t("nav.plugins"))
        self._plugins.clicked.connect(self.plugins_requested)
        icons.apply(self._plugins, "plugin")
        # And the manual. A link inside the notice is a link somebody has
        # to read the notice to find, and the notice is written by the
        # project and can say anything -- the way to the documentation
        # should not depend on what this week's message happens to mention.
        self._docs = QPushButton(t("nav.docs"))
        self._docs.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(DOCUMENTATION)))
        icons.apply(self._docs, "file")
        elsewhere.addWidget(self._settings)
        elsewhere.addWidget(self._plugins)
        elsewhere.addWidget(self._docs)
        under.addLayout(elsewhere)

        self._hint = _label(t("welcome.palette"), "WelcomeHint")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        under.addWidget(self._hint)
        # One tip, taken at random when the page is opened. Not a tour and
        # not a dialog: a line somebody reads on the way past, about
        # something they would otherwise have to be told.
        #
        # In a box of its own with a bulb beside it, because as a grey line
        # under a grey line it was read by nobody -- the two quietest things
        # on the page were the only two that had something to say.
        self._tip = _label("", "HomeTipWord", wrap=True)
        self._tip.setAlignment(Qt.AlignmentFlag.AlignLeft
                               | Qt.AlignmentFlag.AlignVCenter)
        bulb = _label("", "HomeTipMark")
        bulb.setFixedWidth(icons.SIZE)
        icons.apply(bulb, "tip", "accent")
        box = QFrame()
        box.setObjectName("HomeTip")
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        beside = QHBoxLayout(box)
        beside.setContentsMargins(*self.TIP_PAD)
        beside.setSpacing(self.TIP_GAP)
        beside.addWidget(bulb, 0, Qt.AlignmentFlag.AlignTop)
        beside.addWidget(self._tip, 1)
        under.addWidget(box)
        #: How wide the foot is: the column at first, the wall of cards once
        #: there are cards to be as wide as. Held rather than measured --
        #: a word-wrapped label has to be told how wide it is before it can
        #: say how tall it needs to be, and at that moment the layout has
        #: not happened yet.
        self._foot_width = self.COLUMN

        outer.addWidget(self._head, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addSpacing(12)
        outer.addWidget(self._notice, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addWidget(wall, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addWidget(self._foot, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(2)

        # In a scroll area, because the cards make this page as tall as the
        # library is long and a window is whatever size somebody drags it to.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(scroll)

        #: Set by whoever knows the library: which podcasts to draw.
        self._shows_from = None
        #: Set by whoever can read the show files: given the podcasts this
        #: page is drawing, what to say on each of their cards and which
        #: episodes go under them. One call rather than one per podcast and
        #: another for the episodes, because every one of those opened the
        #: same show files again. Left unset, a card is a name and the
        #: stand-in mark, which is what a window built without the launcher
        #: gets.
        self._contents_from = None
        self._shown: tuple = ((), ())
        #: The covers drawn in this pass, so a podcast's own card and each
        #: of its episodes' cards decode the picture once between them.
        self._covers: dict = {}
        #: The project's own message as it was handed over, before it was
        #: written out as rich text. Kept so a change of theme can write it
        #: out again in the new accent.
        self._notice_said = ""
        #: Whether anything it draws has changed since it last drew. The
        #: page is redrawn when the library moves, which is usually while
        #: somebody is looking at something else entirely.
        self._stale = True
        self._cards: list = []
        self._episode_cards: list = []
        self._columns = 0
        self.freshen()
        # `_widen` does this whenever the band's width changes, and on a
        # narrow window it never does: the baseline would keep the one line
        # a wrapped label claims to need and draw the rest over the cards.
        self._fit_baseline()

    # Both of these are set after the window is built -- the launcher is
    # what knows the library and can read a show file -- and the page has
    # drawn itself from nothing by then. Setting one is a change to what
    # the page says, so it is noted as one.
    @property
    def shows_from(self):
        return self._shows_from

    @shows_from.setter
    def shows_from(self, said) -> None:
        self._shows_from = said
        self.note_change()

    @property
    def contents_from(self):
        return self._contents_from

    @contents_from.setter
    def contents_from(self, said) -> None:
        self._contents_from = said
        self.note_change()

    def retranslate(self) -> None:
        """Re-read this page's own words after the language has changed.

        The window asks every page in the stack for this, and this page had
        none: choosing German left the podcasts, the episodes and the tip in
        German -- those are built again for their own reasons -- and the
        title, the buttons, the two headings and the hint in English, until
        Podlibre was next started.
        """
        self._title.setText(t("app.name"))
        self._baseline.setText(t("about.blurb"))
        self._settings.setText(t("nav.settings"))
        self._plugins.setText(t("nav.plugins"))
        self._docs.setText(t("nav.docs"))
        self._recent_heading.setText(t("home.recent"))
        self._episodes_heading.setText(t("home.episodes_recent"))
        self._hint.setText(t("welcome.palette"))
        # What a card says -- "3 episodes", "Next: Metadata" -- is written
        # when the card is built, and a language says nothing about the data
        # a card is built from. So the page is told to draw rather than
        # asked: `freshen` leaves the cards alone when what they stand for
        # has not changed, and after a language change it has not.
        self._shown = ((), ())
        self.freshen()

    def showEvent(self, event):
        """A new tip every time it is opened, and the cards again if
        anything has happened to them since it was last looked at."""
        super().showEvent(event)
        self._another_tip()
        self.catch_up()

    def note_change(self) -> None:
        """Something in the library moved: draw again before this is next
        read.

        Not now, because now is usually while somebody is looking at
        something else: opening a podcast changes the library, and that
        used to rebuild this page -- six show files read -- on the way to
        a screen that is not this one.
        """
        self._stale = True

    def catch_up(self) -> None:
        """Draw whatever has happened since, if anything has."""
        if self._stale:
            self.freshen()

    def resizeEvent(self, event):
        """As many cards to a row as the window has room for."""
        super().resizeEvent(event)
        self._reflow()

    #: The padding round the notice, the same on all four sides. No icon
    #: beside it: a warning sign on a sentence the project means warmly --
    #: come and write a plugin -- read as an error the user was supposed
    #: to do something about.
    NOTICE_PAD = (14, 12, 14, 12)

    def _a_notice(self) -> tuple:
        """The box the project's own message is drawn in, and its words."""
        word = _label("", "HomeNoticeWord", wrap=True)
        word.setAlignment(Qt.AlignmentFlag.AlignLeft
                          | Qt.AlignmentFlag.AlignVCenter)
        word.setTextFormat(Qt.TextFormat.RichText)
        # Opened in the user's own browser rather than in a widget, as the
        # About window's links are: Podlibre has no business being a web
        # browser, and QtWebEngine is excluded from the build on purpose.
        word.setOpenExternalLinks(True)
        box = QFrame()
        box.setObjectName("HomeNotice")
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        box.setFixedWidth(self.COLUMN)         # `_widen` has the last word
        inside = QVBoxLayout(box)
        inside.setContentsMargins(*self.NOTICE_PAD)
        inside.setSpacing(0)
        inside.addWidget(word)
        box.setVisible(False)
        return box, word

    def show_notice(self, said: str) -> None:
        """What the project has to say, or nothing to say it in.

        Called again whenever a newer message arrives, which is once a run:
        the first draw is what was read last time and the second is what the
        repository says now.
        """
        self._notice_said = (said or "").strip()
        self._draw_notice()

    def _draw_notice(self) -> None:
        """The message as it stands, in the ink the theme is in now.

        Drawn again rather than kept, because the colour a link is written
        in has to be said in the text itself -- Qt draws an anchor in its
        own blue whatever the stylesheet says -- so a change of theme means
        writing the sentence out again.
        """
        said = self._notice_said
        self._notice_word.setText(
            _linked(said, theme_in_force()["accent"]) if said else "")
        if said:
            # The band less the padding and the box's own hairline edge.
            room = (self._foot_width - self.NOTICE_PAD[0]
                    - self.NOTICE_PAD[2] - 2)
            # The same reason the tip is told its height: a word-wrapped
            # label keeps the one it was given, and its minimum height
            # clamps what it answers next time.
            self._notice_word.setMinimumHeight(0)
            self._notice_word.setFixedHeight(_rich_height(self._notice_word,
                                                          room))
        self._notice.setVisible(bool(said))

    def _another_tip(self) -> None:
        """One tip, taken at random, and the room its lines need."""
        self._tip.setText(t(f"home.tip.{random.randint(1, self.TIPS)}"))
        self._fit_tip()

    def _fit_baseline(self) -> None:
        """The sentence under the name, as tall as it needs at the width
        the band leaves it: the mark and the two gaps are what it has less
        of than the band."""
        room = max(120, self._foot_width - self.MARK - 16 * 2)
        self._baseline.setMinimumHeight(0)
        self._baseline.setFixedHeight(self._baseline.heightForWidth(room))

    def _fit_tip(self) -> None:
        """The tip as tall as its words are at the width it has.

        A word-wrapped label is as tall as its text at the width it is
        given, and nothing asks it again once either changes: the tip was
        drawn into one line's worth of room and the second line of it
        landed under the line below.
        """
        room = (self._foot_width - self.TIP_PAD[0] - self.TIP_PAD[2]
                - self.TIP_GAP - icons.SIZE)
        # Asked with the last answer taken off it first: a label's
        # heightForWidth is clamped by its own minimum height, so one that
        # has been told it is three lines tall answers "three lines" at
        # every width it is ever asked about again.
        self._tip.setMinimumHeight(0)
        self._tip.setFixedHeight(self._tip.heightForWidth(room))

    def freshen(self) -> None:
        """Draw the cards, take another tip, and re-ink the notice."""
        self._another_tip()
        self._draw_notice()
        self._stale = False
        shows = []
        if self.shows_from is not None:
            try:
                shows = list(self.shows_from())[:self.RECENT]
            except Exception:                               # noqa: BLE001
                # A home page that will not draw is worse than one with no
                # cards on it.
                shows = []
        # What is on the cards counts as well as which podcasts they are:
        # describing a show or finishing a step changes this page, and the
        # library knows nothing about either.
        cards, episodes = self._contents(shows)
        drawn = tuple(zip([entry.path for entry in shows], cards))
        # Said every time, because the first time is the one where a list
        # has not changed and its heading is still showing over nothing.
        self._recent_heading.setVisible(bool(shows))
        self._episodes_heading.setVisible(bool(episodes))
        if (drawn, episodes) == self._shown:
            return
        self._shown = (drawn, episodes)
        _clear(self._recent)
        _clear(self._episodes)
        self._covers = {}
        self._cards = [self._card(entry, card)
                       for entry, card in zip(shows, cards)]
        self._episode_cards = [self._episode(one) for one in episodes]
        # Nothing is laid out yet, so the next reflow has work to do
        # whatever the window's width is.
        self._columns = 0
        self._reflow()

    def _contents(self, shows) -> tuple:
        """What to put on the cards: one per podcast, and the episodes.

        Nothing but names when nobody can read the show files -- a window
        built without the launcher draws the library and the stand-in mark.
        """
        if self.contents_from is None:
            return [None] * len(shows), ()
        cards, episodes = self.contents_from(shows)
        return list(cards), tuple(episodes)

    def _reflow(self) -> None:
        """Put the cards in the grids, in as many columns as there is room."""
        across = self._across()
        if across == self._columns:
            return
        self._columns = across
        for grid, cards in ((self._recent, self._cards),
                            (self._episodes, self._episode_cards)):
            for at, card in enumerate(cards):
                grid.addWidget(card, at // across, at % across)
        self._widen(across)

    def _widen(self, across: int) -> None:
        """The head, the notice and the tip as wide as the wall of cards.

        Everything on this page is one column as wide as the cards are, so
        the page reads as one thing. They were all set to the width the
        sentences wanted, which under a wall three cards wide left two
        thirds of the window empty either side of them. With no cards there
        is no wall, and then the sentences are the page and that width is
        theirs again.
        """
        wall = across * self.CARD + (across - 1) * self.GAP
        wanted = (max(self.COLUMN, wall)
                  if self._cards or self._episode_cards else self.COLUMN)
        if wanted == self._foot_width:
            return
        self._foot_width = wanted
        for band in (self._head, self._notice, self._foot):
            band.setFixedWidth(wanted)
        self.refit()

    def refit(self) -> None:
        """Measure the three sentences again, at the font now in force.

        Each is given the height its words need at the width it has,
        because a word-wrapped label keeps whatever height it was last
        given. Nothing asks them again when the text size changes under
        them, and a larger size cut the last line off each.
        """
        self._fit_tip()
        self._fit_baseline()
        self._draw_notice()

    def _across(self) -> int:
        room = self.width() - 2 * self.MARGIN
        return max(1, min(self.ACROSS,
                          (room + self.GAP) // (self.CARD + self.GAP)))

    def _card(self, entry, card: HomeCard | None) -> QPushButton:
        """One podcast: its cover, what it is, and where it has got to."""
        said = (card.description if card else "").strip()
        return self._tile(
            cover=card.cover if card else "",
            tooltip=entry.path,
            available=entry.available,
            pinned=bool(card and card.pinned),
            steps=card.steps if card else (),
            lines=[(entry.name, "HomeCardTitle", 1),
                   (said or t("home.no_description"),
                    "HomeCardText" if said else "HomeCardQuiet", self.LINES),
                   (self._count(card), "HomeCardQuiet", 1)],
            open_it=lambda: self.show_chosen.emit(entry.path),
            pin_it=lambda on: self.show_pinned.emit(entry.path, on),
            forget_it=lambda: self.show_forgotten.emit(entry.path),
            add_it=lambda: self.episode_wanted.emit(entry.path),
            step_it=lambda which: self.show_step_chosen.emit(entry.path,
                                                             which))

    def _episode(self, said: HomeEpisode) -> QPushButton:
        """One episode: its podcast's cover, its title, and where it is up to.

        The same shape as a podcast's card, because they sit under each
        other on the same page and two shapes would be two things to learn.
        The podcast's cover rather than the episode's: an episode rarely
        has artwork of its own, and the cover is what says which podcast
        this is at a glance.
        """
        return self._tile(
            cover=said.cover,
            tooltip=said.path,
            available=True,
            pinned=said.pinned,
            steps=said.steps,
            lines=[(said.title or t("episode.untitled"), "HomeCardTitle", 1),
                   (said.show, "HomeCardQuiet", 1)],
            open_it=lambda: self.episode_chosen.emit(said.path,
                                                    said.episode_id),
            pin_it=lambda on: self.episode_pinned.emit(said.path,
                                                       said.episode_id, on),
            forget_it=lambda: self.episode_forgotten.emit(said.path,
                                                          said.episode_id),
            step_it=lambda which: self.episode_step_chosen.emit(
                said.path, said.episode_id, which))

    def _tile(self, *, cover: str, tooltip: str, available: bool,
              pinned: bool, steps, lines, open_it, pin_it,
              forget_it, add_it=None, step_it=None) -> QPushButton:
        """The shape every card on this page has.

        A podcast and an episode differ in what their lines say and in what
        pressing them does; the cover, the marks, the two buttons in the
        corner and the height are the same card, and were the same forty
        lines written out twice.

        A button with a layout in it rather than a button with a word on
        it: what is on a card is a picture and four lines, and a button
        draws one icon and one line. It is still a button -- it takes the
        focus, answers the keyboard and lights under the pointer, which a
        frame that happens to be clickable does none of.
        """
        tile = _Card()
        tile.setObjectName("HomeCard")
        tile.setCursor(Qt.CursorShape.PointingHandCursor)
        tile.setFixedWidth(self.CARD)
        tile.setEnabled(available)
        tile.setToolTip(tooltip)
        tile.clicked.connect(lambda _checked=False: open_it())

        # The marks run under the cover and the words rather than beside
        # them: a whole workflow is eleven of them, and the column next to
        # an 88px cover has room for eight. Across the card they fit with
        # room to spare, and they read as what they are -- the work, in
        # order, from the start of it to the end.
        stack = QVBoxLayout(tile)
        stack.setContentsMargins(12, 12, 12, 12)
        stack.setSpacing(6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(self.GAP)
        picture = QLabel()
        picture.setFixedSize(self.COVER, self.COVER)
        picture.setPixmap(self._cover(cover))
        row.addWidget(picture, 0, Qt.AlignmentFlag.AlignTop)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        for text, name, over in lines:
            column.addWidget(_Lines(text, name, over))
        column.addStretch(1)
        row.addLayout(column, 1)
        row.addWidget(tile.tools(pinned, pin_it, forget_it, add_it), 0,
                      Qt.AlignmentFlag.AlignTop)
        stack.addLayout(row)

        marks = self._steps(steps, step_it)
        if marks is not None:
            stack.addLayout(marks)
        # A push button works out how tall it is from the word on it, and
        # there is no word on this one: without being told, a card was the
        # height of an empty button and everything on it was squeezed into
        # thirty pixels. The cover sets the floor; what is on the card sets
        # the rest.
        tile.setFixedHeight(max(self.COVER + 24, stack.sizeHint().height()))
        return tile

    def _count(self, card: HomeCard | None) -> str:
        """How many episodes, and which one was last."""
        if card is None:
            return ""
        if not card.episodes:
            return t("workflow.no_episodes")
        said = (t("home.one_episode") if card.episodes == 1
                else t("home.episodes", count=card.episodes))
        return f"{said} \u00b7 {card.latest}" if card.latest else said

    def _steps(self, steps, step_it=None):
        """A mark apiece for the steps it is handed, in the workflow's order.

        All of them, and each in its own icon: it was the first seven and
        then "+4", under a line naming whichever one came next. Seven marks
        and a number is a card that says how far the work has got and makes
        you open the podcast to find out what is left, and the step's own
        icon says what the work *is* where the state's glyph said it four
        times over.

        The colour is still the state's, which is what the row is for: the
        done ones, the one being worked on and the ones that cannot start
        yet, read across in the workflow's own order. Which step each mark
        stands for, and how it is going, is on its tooltip.
        """
        if not steps:
            return None
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        for step in steps:
            look = PILL[step.state]
            drawn = _icon_button("CardStep", step.icon or look.mark,
                                 f"{step.name} \u2014 {t(look.key)}", look.ink)
            if step_it is not None and step.activity:
                drawn.clicked.connect(
                    lambda _checked=False, which=step.activity: step_it(which))
            else:
                # Nothing to open: a card built without the launcher draws
                # the marks and they are a drawing, not a control.
                drawn.setEnabled(False)
            row.addWidget(drawn)
        row.addStretch(1)
        return row

    def _cover(self, said: str) -> QPixmap:
        """The picture at *said* at the size a card wants it, or the stand-in.

        Cropped from the middle rather than squashed: artwork is square by
        convention, and the one that is not would otherwise be drawn out of
        shape. A picture that will not load -- a path to a file that has
        been moved, a URL out of a feed -- is a podcast with no artwork as
        far as this page is concerned.
        """
        if said in self._covers:
            # The same picture is on a podcast's card and on every one of
            # its episodes' cards: decoded, scaled and rounded once.
            return self._covers[said]
        ratio = self.devicePixelRatioF()
        picture = QPixmap(said) if said else QPixmap()
        if picture.isNull():
            self._covers[said] = icons.stand_in(self.COVER, ratio)
            return self._covers[said]
        side = int(self.COVER * ratio)
        filled = picture.scaled(side, side,
                                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                Qt.TransformationMode.SmoothTransformation)
        square = filled.copy((filled.width() - side) // 2,
                             (filled.height() - side) // 2, side, side)
        self._covers[said] = self._rounded(square, ratio)
        return self._covers[said]

    def _rounded(self, picture: QPixmap, ratio: float) -> QPixmap:
        """The same picture with its corners taken off."""
        out = QPixmap(picture.size())
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        corner = self.CORNER * ratio
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(out.rect()), corner, corner)
        painter.setClipPath(shape)
        painter.drawPixmap(0, 0, picture)
        painter.end()
        out.setDevicePixelRatio(ratio)
        return out


def _rich_height(label, width: int) -> int:
    """How tall *label* must be to show all of its text at *width*.

    `QLabel.heightForWidth` answers for plain text even when the label is
    drawing rich text, and comes up a line short on anything with a link
    in it -- which is how the notice at the top of the home page lost its
    last line. The document itself is asked instead.
    """
    page = QTextDocument()
    page.setDefaultFont(label.font())
    page.setHtml(label.text())
    page.setTextWidth(width)
    return math.ceil(page.size().height())


#: A web address in a sentence. A whole one, scheme and all, so that what
#: becomes a link is never a guess -- the notice is written by the project
#: and can spell its own addresses out.
_ADDRESS = re.compile(r"https?://[^\s<>\"']+")


def _linked(said: str, colour: str) -> str:
    """*said* as rich text, with the web addresses in it made clickable.

    Every piece is escaped and the anchors are built here, rather than
    letting the words carry their own markup: they come from a file on a
    server, and nothing in that file should get to decide how this label
    is drawn, or write a link that says one address and goes to another.
    What a link here says is what it goes to, always.

    The colour is written into the text because Qt draws an anchor in its
    own blue whatever the stylesheet says, and that blue is close to
    unreadable on the dark theme's ground.
    """
    out, at = [], 0
    for found in _ADDRESS.finditer(said):
        # A sentence ends after its address as often as not, and a full
        # stop is a legal character in one.
        address = found.group(0).rstrip(".,;:)")
        out.append(html.escape(said[at:found.start()]))
        # Escaped before it is written into the attribute as well as into
        # the words, so that what a link says and where it goes are the
        # same string and can be read as one.
        safe = html.escape(address)
        out.append(f'<a href="{safe}" style="color: {colour};'
                   f' text-decoration: none">{safe}</a>')
        at = found.start() + len(address)
    out.append(html.escape(said[at:]))
    return "".join(out)


def _the_version() -> str:
    """Which build this is. Imported here rather than at the top of the
    module, as `report_header` does, because `podlibre/__init__` imports
    nothing and this keeps it that way."""
    from .. import __version__

    return __version__


def report_header() -> str:
    """The few facts an issue needs before the log itself.

    Half of what a maintainer asks for after "what happened?" is which
    build, which Qt and which machine -- and a user who has to go and find
    those out is a user who does not report the problem at all.
    """
    from .. import __version__

    return "\n".join((
        f"Podlibre {__version__}",
        f"Qt {qVersion()} · Python {platform.python_version()}",
        f"{platform.system()} {platform.release()} ({platform.machine()})",
        ""))


def copy_row(outer, what, said) -> QPushButton:
    """A Copy button in a row of its own, under whatever a panel shows.

    Shared because both panels that hold something worth reporting -- what
    is wrong, and everything that was said -- need the same button in the
    same place: the clipboard call written twice is the one that gets fixed
    once, and a margin written twice is a margin that drifts.

    Both panels live as long as the window does, which is just as well:
    the connection keeps this closure alive and the closure keeps the
    panel. A panel that came and went would want a bound method here.
    """
    button = QPushButton(t("panel.copy"))
    button.setProperty("copies", True)
    icons.apply(button, "duplicate")

    def copy() -> None:
        QGuiApplication.clipboard().setText(report_header() + what())
        said.emit(t("panel.copied"))

    button.clicked.connect(copy)
    row = QHBoxLayout()
    row.setContentsMargins(0, 8, 0, 0)
    row.addWidget(button)
    row.addStretch(1)
    outer.addLayout(row)
    return button


class LogPanel(QWidget):
    """Everything Podlibre has said this session, and a button to copy it.

    The status line says one thing at a time and forgets it; the Errors
    panel holds what is wrong now rather than what happened. Neither of
    them is what somebody is asked for when they report a problem, and a
    windowed build has no terminal behind it to go and read.

    Drawn rather than pushed to. The Tasks list is told when something
    moves, because its registry belongs to this window and goes when the
    window goes; the log is one list for the whole process, there is no way
    to stop listening to it, and a line said on a worker thread would reach
    a panel that has been closed. So the view catches up while it is on
    screen, and does nothing at all while it is not.
    """

    #: Something to put in the status line. The panel has no way to reach
    #: it itself, and "Copied" belongs where every other confirmation goes.
    said = Signal(str)

    #: How often it catches up while it is open. A log is read after
    #: something went wrong, so it has to show what just happened without
    #: being closed and opened again.
    TICK = 1000

    def __init__(self, log=None, parent=None):
        super().__init__(parent)
        self.log = log if log is not None else L.LOG
        #: What `log.count` was when this was last drawn. A log that nobody
        #: has written to does not need drawing again.
        self._drawn = -1

        page, outer, self._headings = _screen(t("log.title"),
                                              t("log.explanation"))
        self.view = QPlainTextEdit()
        self.view.setObjectName("LogView")
        self.view.setReadOnly(True)
        # The lines are columns -- clock, level, source -- and a proportional
        # font turns a column into a ragged edge. The machine's own fixed
        # font rather than a family named here, which is a family some
        # machine has not got.
        self.view.setFont(QFontDatabase.systemFont(
            QFontDatabase.SystemFont.FixedFont))
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        outer.addWidget(self.view, 1)

        self.copy = copy_row(outer, self.log.text, self.said)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(page)

        self._clock = QTimer(self)
        self._clock.setInterval(self.TICK)
        self._clock.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._clock.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._clock.stop()

    def refresh(self) -> None:
        """Draw the log, if anything has been said since it was last drawn."""
        if self.log.count == self._drawn:
            return
        self._drawn = self.log.count
        # The same text the Copy button hands over, so what is read and
        # what is pasted cannot drift apart.
        self.view.setPlainText(self.log.text() or t("log.nothing"))
        # At the end, which is where what just happened is.
        self.view.verticalScrollBar().setValue(
            self.view.verticalScrollBar().maximum())

    def retranslate(self) -> None:
        self._headings[0].setText(t("log.title"))
        self._headings[1].setText(t("log.explanation"))
        self.copy.setText(t("panel.copy"))
        # The empty message is the only translated thing in the view, and
        # `showEvent` redraws anyway: a hidden panel can wait.
        self._drawn = -1
        if self.isVisible():
            self.refresh()


class ErrorsPanel(QWidget):
    """What is wrong right now, in the drawer at the foot of the window.

    Three kinds of thing, because they are one question -- *why can I not
    get on?* -- and the answer used to be in three places: the fields a feed
    cannot be published without, the plugins that would not load, and the
    work that failed.

    The missing fields were a window of their own, which is a window the
    file chooser for the artwork hides behind the main one: the user came
    back from picking a cover to a list that had gone. A panel cannot be
    lost behind anything.

    Each missing field is a row that goes to it, and a row leaves the list
    the moment its field has something in it. When the last one goes, there
    is nothing left to say and it says so.

    Each kind under its own heading, and none of them under a heading about
    publishing: this panel was headed *"Before you publish"*, which is a lie
    over a plugin that would not load. Only the fields are about publishing,
    so only the fields are under that heading.
    """

    #: A missing field was clicked. Carries whatever token the caller gave
    #: with it, because going to a field may mean opening an episode first --
    #: which is the caller's business and not a panel's.
    chosen = Signal(object)
    #: Nothing is missing any more.
    satisfied = Signal()
    #: How many things are wrong. The drawer's tab says so, because nothing
    #: but a refused publish ever opens this tab: a plugin that would not
    #: load and a task that failed sat in here unseen.
    changed = Signal(int)
    #: Something for the status line -- "Copied", and nothing else so far.
    said = Signal(str)

    def __init__(self, tasks=None, parent=None):
        super().__init__(parent)
        self.tasks = tasks
        self._missing: list = []
        self._failures: list = []

        page, outer, self._headings = _screen(t("errors.title"),
                                              t("errors.explanation"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body = QWidget()
        self._rows = QVBoxLayout(self._body)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(6)
        scroll.setWidget(self._body)
        outer.addWidget(scroll, 1)

        # What is wrong, as text somebody can put in an issue. A list you
        # can read and cannot hand over is a list that gets retyped by hand
        # and arrives wrong.
        self.copy = copy_row(outer, self.text, self.said)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(page)
        self.refresh()

    def set_missing(self, entries) -> None:
        """The fields a feed cannot be published without, as
        ``[(token, label), …]``.

        Going from something to nothing is the moment the user has finished
        filling them in, and it is said once.
        """
        had = bool(self._missing)
        self._missing = list(entries)
        self.refresh()
        if had and not self._missing:
            self.satisfied.emit()

    def waiting(self) -> bool:
        """Whether it is holding a list of fields somebody has to fill in."""
        return bool(self._missing)

    def set_failures(self, failures) -> None:
        """The plugins that would not load, as ``[(where, why), …]``."""
        self._failures = list(failures)
        self.refresh()

    def failed_tasks(self) -> list:
        """The work that failed, asked of the registry afresh.

        A task can fail at any moment and nothing hands this panel the news,
        so the list is read rather than kept.
        """
        return [task for task in (self.tasks.all() if self.tasks is not None
                                  else [])
                if task.state == FAILED]

    def trouble(self) -> int:
        """How many things are wrong, all three kinds counted."""
        return (len(self._missing) + len(self._failures)
                + len(self.failed_tasks()))

    def text(self) -> str:
        """The same three groups the panel draws, as text to paste.

        Built from the data rather than read off the widgets: a panel that
        copied its own labels would copy whatever was on screen when the
        language last changed.
        """
        groups = ((t("missing.title"),
                   [label for _token, label in self._missing]),
                  (t("errors.plugins"),
                   [f"{where}: {why}" for where, why in self._failures]),
                  (t("errors.tasks"),
                   [f"{task.title}: {task.error}"
                    for task in self.failed_tasks()]))
        blocks = ["\n".join([heading] + [f"- {row}" for row in rows])
                  for heading, rows in groups if rows]
        return "\n\n".join(blocks) or t("errors.nothing")

    def heading(self, key: str) -> None:
        """A heading over a group, with air above it unless it is the first.

        Three kinds of trouble in one column read as one list without it.
        """
        if self._rows.count():
            self._rows.addSpacing(10)
        self._rows.addWidget(_label(t(key), "TroubleHeading"))

    def refresh(self) -> None:
        _clear(self._rows)
        if self._missing:
            self.heading("missing.title")
            self._rows.addWidget(_label(t("missing.explanation"),
                                        "ScreenSubtitle", wrap=True))
        for token, label in self._missing:
            row = QPushButton(label)
            row.setProperty("variant", "flat")
            row.setObjectName("MissingField")
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            # A pencil: the row does not merely say what is empty, it takes
            # you to the field to fill it in.
            icons.apply(row, "pencil")
            row.clicked.connect(
                lambda _checked=False, one=token: self.chosen.emit(one))
            self._rows.addWidget(row)
        if self._failures:
            self.heading("errors.plugins")
        for where, why in self._failures:
            self._rows.addWidget(_label(f"{where}: {why}", "ScreenSubtitle",
                                        wrap=True))
        failed = self.failed_tasks()
        if failed:
            self.heading("errors.tasks")
        for task in failed:
            self._rows.addWidget(
                _label(f"{task.title}  ·  {task.error}", "ScreenSubtitle",
                       wrap=True))
        if not self._rows.count():
            self._rows.addWidget(_label(t("errors.nothing"), "ScreenSubtitle"))
        self._rows.addStretch(1)
        self.changed.emit(self.trouble())

    def retranslate(self) -> None:
        self._headings[0].setText(t("errors.title"))
        self._headings[1].setText(t("errors.explanation"))
        self.copy.setText(t("panel.copy"))
        self.refresh()


class AboutWindow(QDialog):
    """Who made this, under what licence, and paid for by whom.

    The `app.about` command existed and reached nothing: a menu entry that
    does nothing is worse than no entry. For a GPLv3 project funded by a
    public grant this is also the screen that says so, which is part of what
    the funding asks for.
    """

    #: Where to read more. Not translated, because a URL is not a sentence.
    DOCUMENTATION = DOCUMENTATION
    SOURCE = "https://codeberg.org/adaures/Podlibre"

    def __init__(self, version: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AboutWindow")
        self.setWindowTitle(t("menu.about"))
        self.setModal(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 28, 32, 24)
        outer.setSpacing(0)

        # A column of a known width, for the same reason the welcome page has
        # one: a word-wrapped QLabel cannot work out how tall it is until
        # something tells it how wide it is, and until then it claims one line
        # and draws over whatever is beneath it.
        body = QWidget()
        body.setFixedWidth(340)
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        mark = QLabel()
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(icons.logo(132, self.devicePixelRatioF()))
        column.addWidget(mark, alignment=Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(16)

        for said, style, gap in (
                (t("app.name"), "ScreenTitle", 2),
                (t("about.version", version=version), "ScreenSubtitle", 12),
                (t("about.blurb"), "ScreenSubtitle", 10),
                (t("about.credits"), "ScreenSubtitle", 14)):
            label = _label(said, style, wrap=True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(label)
            column.addSpacing(gap)

        # Coloured here rather than in the stylesheet: Qt draws a link in its
        # own blue whatever `#ScreenSubtitle` says, and that blue is close to
        # unreadable on the dark theme's background.
        accent = theme_in_force()["accent"]
        links = QLabel(
            f'<a href="{self.DOCUMENTATION}" style="color: {accent};'
            f' text-decoration: none">docs.podlibre.org</a><br>'
            f'<a href="{self.SOURCE}" style="color: {accent};'
            f' text-decoration: none">codeberg.org/adaures/Podlibre</a>')
        links.setObjectName("ScreenSubtitle")
        links.setAlignment(Qt.AlignmentFlag.AlignCenter)
        links.setWordWrap(True)
        # Opened in the user's own browser rather than in a widget: Podlibre
        # has no business being a web browser, and QtWebEngine is excluded
        # from the build on purpose.
        links.setOpenExternalLinks(True)
        column.addWidget(links)

        outer.addWidget(body, alignment=Qt.AlignmentFlag.AlignHCenter)


class WorkflowEditor(QWidget):
    """Adding and removing steps, which is the whole of editing a workflow.

    A plugin appears in Podlibre as the steps it declares, so adding a step is
    adding a plugin to the way this podcast is made, and removing one is taking
    it out of the way without uninstalling it.

    A shipped workflow is never written over. Changing one offers to save it
    under a name of your own, which the show then uses, so the originals are
    always there to go back to.
    """

    #: ``(workflow id)`` -- use this one for the show.
    workflow_chosen = Signal(str)
    #: ``(workflow id, name, [activity ids])`` -- save this, under this name.
    workflow_saved = Signal(str, str, list)
    #: ``(workflow id)``
    workflow_deleted = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workflows: list = []
        self._known: dict = {}
        self._current = None
        self._shipped: set[str] = set()
        self._offered: set[str] = set()
        self._installed: set[str] = set()

        page, outer, self._headings = _screen(t("editor.title"),
                                              t("editor.subtitle"))

        self._chooser = QListWidget()
        self._chooser.setObjectName("Card")
        self._chooser.setFixedHeight(96)
        self._chooser.itemSelectionChanged.connect(self._chose_workflow)
        outer.addWidget(_label(t("editor.which"), "SectionHeading"))
        outer.addWidget(self._chooser)
        outer.addSpacing(12)

        columns = QHBoxLayout()
        columns.setSpacing(12)

        self._in = QListWidget()
        self._in.setObjectName("Card")
        self._in.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self._out = QListWidget()
        self._out.setObjectName("Card")

        for heading, listing in ((t("editor.in_use"), self._in),
                                 (t("editor.available"), self._out)):
            side = QVBoxLayout()
            side.setSpacing(4)
            side.addWidget(_label(heading, "SectionHeading"))
            side.addWidget(listing, 1)
            columns.addLayout(side, 1)
        outer.addLayout(columns, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._add = QPushButton(t("editor.add"))
        self._add.clicked.connect(self._add_chosen)
        icons.apply(self._add, "plus")
        self._remove = QPushButton(t("editor.remove"))
        self._remove.clicked.connect(self._remove_chosen)
        icons.apply(self._remove, "remove")
        # Each one moves whatever is selected in its own list, so with
        # nothing selected there is nothing to move: enabled, they were two
        # buttons that did nothing and said nothing about why.
        self._in.itemSelectionChanged.connect(self._only_what_can_move)
        self._out.itemSelectionChanged.connect(self._only_what_can_move)
        self._duplicate = QPushButton(t("editor.duplicate"))
        self._duplicate.clicked.connect(self._duplicate_current)
        icons.apply(self._duplicate, "duplicate")
        self._delete = QPushButton(t("editor.delete"))
        self._delete.clicked.connect(self._delete_current)
        # A bin rather than the cross Remove carries: one takes a step out of
        # a workflow, the other destroys the workflow itself.
        icons.apply(self._delete, "delete")
        self._save = QPushButton(t("editor.save"))
        self._save.setProperty("variant", "primary")
        self._save.clicked.connect(self._save_current)
        icons.apply(self._save, "save")
        for button in (self._add, self._remove, self._duplicate, self._delete):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self._save)
        outer.addSpacing(12)
        outer.addLayout(buttons)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(page)

    # -- filling ------------------------------------------------------------
    def set_workflows(self, workflows: list, known: dict, in_use: str,
                      shipped: set, offered: set = frozenset(),
                      installed: set = frozenset()) -> None:
        """Everything it needs: the workflows, every activity that exists, which
        workflow the show uses, which of them are Podlibre's own, which a
        plugin offers, and which plugins are installed.

        Shipped and offered are the ones that are not the user's to delete.
        They are kept apart because they say different things: one is shipped
        and always there to go back to, the other arrived with a plugin and
        leaves with it. *installed* is what decides which steps can be
        added: a step a workflow already names is drawn faded, but offering
        a new one here would invite work this machine cannot do.
        """
        self._workflows = list(workflows)
        self._known = dict(known)
        self._shipped = set(shipped)
        self._offered = set(offered)
        self._installed = set(installed)

        self._chooser.clear()
        for workflow in self._workflows:
            item = QListWidgetItem(workflow.name)
            item.setData(Qt.ItemDataRole.UserRole, workflow.id)
            if workflow.id in self._shipped:
                item.setToolTip(t("editor.shipped"))
            elif workflow.id in self._offered:
                item.setToolTip(t("editor.offered"))
            self._chooser.addItem(item)
            if workflow.id == in_use:
                self._chooser.setCurrentItem(item)
        if self._chooser.currentRow() < 0 and self._chooser.count():
            self._chooser.setCurrentRow(0)

    def _chose_workflow(self) -> None:
        item = self._chooser.currentItem()
        if item is None:
            return
        wanted = item.data(Qt.ItemDataRole.UserRole)
        self._current = next((w for w in self._workflows if w.id == wanted), None)
        self._fill_columns()
        self._delete.setEnabled(self._mine(wanted))
        self.workflow_chosen.emit(wanted)

    def _fill_columns(self) -> None:
        self._in.clear()
        self._out.clear()
        self._only_what_can_move()
        if self._current is None:
            return
        inside = list(self._current.activity_ids)
        for activity_id in inside:
            self._in.addItem(self._row_for(activity_id))
        for activity_id, activity in sorted(self._known.items()):
            # Only steps of this workflow's own level: a show step in an
            # episode workflow would never be reachable. And only the ones
            # something can serve: a step already named by a workflow is
            # drawn faded, but offering a new one here would invite work
            # this machine cannot do.
            if (activity_id in inside
                    or activity.scope != self._current.scope
                    or not activity.is_available(self._installed)):
                continue
            self._out.addItem(self._row_for(activity_id))

    def _row_for(self, activity_id: str) -> QListWidgetItem:
        activity = self._known.get(activity_id)
        label = activity.display_title(t) if activity else activity_id
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, activity_id)
        # The same mark the step carries on the workflow page, so that moving
        # one between these two columns is recognisably the same step. Quiet,
        # for the same reason it is quiet there: the name is what is read.
        icons.mark_item(item, activity.display_icon if activity
                        else W.DEFAULT_ICON, "text_dim")
        return item

    # -- editing ------------------------------------------------------------
    def _only_what_can_move(self) -> None:
        """Add and Remove follow the selection in the list each one reads."""
        self._add.setEnabled(self._out.currentItem() is not None)
        self._remove.setEnabled(self._in.currentItem() is not None)

    def _move(self, source: QListWidget, target: QListWidget) -> None:
        item = source.currentItem()
        if item is None:
            return
        target.addItem(source.takeItem(source.row(item)))

    def _add_chosen(self) -> None:
        self._move(self._out, self._in)

    def _remove_chosen(self) -> None:
        self._move(self._in, self._out)

    def steps(self) -> list[str]:
        """The ids now in the workflow, in the order shown."""
        return [self._in.item(n).data(Qt.ItemDataRole.UserRole)
                for n in range(self._in.count())]

    def _duplicate_current(self) -> None:
        if self._current is None:
            return
        name, chose = QInputDialog.getText(
            self, t("editor.duplicate"), t("editor.new_name"),
            text=t("editor.copy_of", name=self._current.name))
        if chose and name.strip():
            self.workflow_saved.emit(self._free_id(name), name.strip(),
                                     self.steps())

    def _free_id(self, name: str) -> str:
        """An id for a copy that no workflow here answers to already.

        Under a shipped id the copy was stored and never read, and under
        one of the user's own it wrote over that one.
        """
        taken = ({workflow.id for workflow in self._workflows}
                 | self._shipped | self._offered)
        wanted = _slug(name)
        if wanted not in taken:
            return wanted
        number = 2
        while f"{wanted}-{number}" in taken:
            number += 1
        return f"{wanted}-{number}"

    def _mine(self, workflow_id: str) -> bool:
        """Whether this is the user's own, and so theirs to change.

        One question, asked in all three places that ask it: a shipped
        workflow and one a plugin offers are both somebody else's. They are
        kept apart only for what the tooltip says, and the two sets had
        already drifted -- Delete was greyed for a plugin's workflow while
        Save would have written over it.
        """
        return (workflow_id not in self._shipped
                and workflow_id not in self._offered)

    def _delete_current(self) -> None:
        if self._current is not None and self._mine(self._current.id):
            self.workflow_deleted.emit(self._current.id)

    def _save_current(self) -> None:
        """Saving somebody else's workflow makes a copy instead of writing
        over it, so the original is always there to go back to."""
        if self._current is None:
            return
        if not self._mine(self._current.id):
            self._duplicate_current()
            return
        self.workflow_saved.emit(self._current.id, self._current.name,
                                 self.steps())

    def retranslate(self) -> None:
        self._headings[0].setText(t("editor.title"))
        self._headings[1].setText(t("editor.subtitle"))
        self._add.setText(t("editor.add"))
        self._remove.setText(t("editor.remove"))
        self._duplicate.setText(t("editor.duplicate"))
        self._delete.setText(t("editor.delete"))
        self._save.setText(t("editor.save"))
        self._fill_columns()


def _slug(name: str) -> str:
    """A workflow id from a name the user typed."""
    kept = [c.lower() if c.isalnum() else "-" for c in name.strip()]
    return "".join(kept).strip("-") or "workflow"


class PluginsScreen(QWidget):
    """What is loaded, what each one contributes, and what failed.

    The last part is why this screen matters more than it used to. A plugin
    that will not import is reported and skipped so that Podlibre still starts,
    which means it fails quietly: without somewhere to look, the only symptom
    is a step that never appears and a user who thinks they imagined it.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        page, outer, self._headings = _screen(t("plugins.title"),
                                              t("plugins.subtitle"))
        self._heading = _label(t("uses.heading"), "SectionHeading")
        self._caveat = _label(t("uses.caveat"), "ScreenSubtitle", wrap=True)
        outer.addWidget(self._heading)
        outer.addWidget(self._caveat)
        outer.addSpacing(10)
        outer.addWidget(self._adding())
        outer.addSpacing(10)

        self._list = QVBoxLayout()
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(8)
        outer.addLayout(self._list)
        outer.addStretch(1)
        # The cards are as tall as they are: without this the layout squashes
        # every one of them into whatever room there is, drawing twelve
        # wrapped lines on top of one another, and the page stops being
        # taller than the window so there is nothing to scroll at all. One
        # constraint, on the page's own layout, as the Preferences screen
        # does it: the page is what the scroll area resizes, so the minimum
        # has to come from the page's layout. The same call on the list
        # inside it changed nothing.
        outer.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        # The whole page scrolls, heading and caveat and all, rather than the
        # list of cards scrolling inside a fixed frame. A card is twelve
        # lines tall, so in a window with the drawer open the list had a
        # letterbox of a hundred pixels to show six plugins through while a
        # third of the screen stood still above it. The caveat is still the
        # first thing on the page, which is when it is read.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(scroll)

        self._loaded: list = []
        self._failed: list = []
        #: Set by the launcher: how to ask for the rows, when they are wanted.
        self.rows_from = None
        self.refresh()

    #: ``(plugin id, on)`` — the user moved a switch.
    switched = Signal(str, bool)
    #: Somebody wants to install one. Where it comes from is the launcher's
    #: to ask: it owns the dialogs and knows where plugins are kept.
    zip_wanted = Signal()
    folder_wanted = Signal()
    #: Uninstall that one. Only ever a plugin the user installed: what
    #: Podlibre ships is inside the application.
    remove_wanted = Signal(str)

    def _adding(self) -> QWidget:
        """Where a plugin comes from, which until now was a folder the user
        had to find and copy into by hand.

        Two buttons rather than one: a plugin travels as a zip and is written
        as a folder, and no file dialog offers both at once. One click each
        beats one button that asks which before it asks where.
        """
        card = _card_frame(margins=(16, 12, 16, 14), spacing=4)
        column = card.layout()
        self._add_title = _label(t("plugins.add"))
        self._add_hint = _label(t("plugins.add_hint"), "ScreenSubtitle",
                                wrap=True)
        column.addWidget(self._add_title)
        column.addWidget(self._add_hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.setContentsMargins(0, 8, 0, 0)
        self._from_zip = QPushButton(t("plugins.add_zip"))
        self._from_zip.setProperty("variant", "primary")
        self._from_zip.clicked.connect(self.zip_wanted.emit)
        self._from_folder = QPushButton(t("plugins.add_folder"))
        self._from_folder.clicked.connect(self.folder_wanted.emit)
        # Every button the shell draws carries a mark, and these say what
        # they open as well as the words do.
        icons.apply(self._from_zip, "file")
        icons.apply(self._from_folder, "folder")
        row.addWidget(self._from_zip)
        row.addWidget(self._from_folder)
        row.addStretch(1)
        column.addLayout(row)
        return card

    def _removing(self, plugin_id: str):
        """The button that uninstalls one, at the foot of its card."""
        button = QPushButton(t("plugins.remove"))
        button.clicked.connect(
            lambda _checked=False, which=plugin_id:
            self.remove_wanted.emit(which))
        icons.apply(button, "remove")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        row.addWidget(button)
        return row

    def retranslate(self) -> None:
        """Every word on this page.

        It had none of this: its title, its caveat and every card stayed in
        the language Podlibre started in, because the window asks a screen
        for a `retranslate` and this screen had not got one. The cards are
        asked for again rather than redrawn, and only when somebody is
        looking -- describing a plugin that is switched off means importing
        it.
        """
        self._headings[0].setText(t("plugins.title"))
        self._headings[1].setText(t("plugins.subtitle"))
        self._heading.setText(t("uses.heading"))
        self._caveat.setText(t("uses.caveat"))
        self._add_title.setText(t("plugins.add"))
        self._add_hint.setText(t("plugins.add_hint"))
        self._from_zip.setText(t("plugins.add_zip"))
        self._from_folder.setText(t("plugins.add_folder"))
        self.catch_up()

    def showEvent(self, event):
        """Ask for the rows now rather than at startup.

        Describing a plugin that is switched off means importing it, which is
        most of what switching it off was meant to avoid. Asking here means a
        launch pays for it only if this screen is opened.
        """
        super().showEvent(event)
        self._rebuild()

    def catch_up(self) -> None:
        """Ask for the rows again, if anybody is looking.

        What a switch calls. Redrawing the cards alone is not enough: they are
        drawn from the rows, and rows built before the switch still say the
        plugin is on -- so the card comes back unchanged and the switch springs
        back to where it was.

        Hidden, this does nothing, and `showEvent` asks when the screen opens.
        """
        if not self.isHidden():
            self._rebuild()

    def _rebuild(self) -> None:
        if self.rows_from is not None:
            self._loaded = list(self.rows_from())
        self.refresh()

    def set_plugins(self, loaded: list, failed=()) -> None:
        """*loaded* is a list of dicts, one per plugin found -- see
        `__main__._row_for`; *failed* is ``[(where, why), …]``."""
        self._loaded = list(loaded)
        self._failed = list(failed)
        self.refresh()

    def set_failures(self, failed) -> None:
        """What would not load, which is known before the rows are built."""
        self._failed = list(failed)

    def refresh(self) -> None:
        _clear(self._list)

        for where, why in self._failed:
            self._list.addWidget(self._failure(where, why))

        for row in self._loaded:
            self._list.addWidget(self._card(row))

        if not self._loaded and not self._failed:
            self._list.addWidget(_label(t("plugins.none"), "ScreenSubtitle"))

    def _failure(self, where: str, why: str):
        card = _card_frame()
        column = card.layout()
        column.addWidget(self._title_row(
            where, _label(t("plugins.state.failed"), "PillBlocked")))
        column.addWidget(_label(t("plugins.did_not_load"), "CardSubtitle",
                                wrap=True))
        column.addWidget(_label(why, "ScreenSubtitle", wrap=True))
        return card

    def _card(self, row: dict):
        plugin_id = row["id"]
        on = row.get("enabled", True)
        card = _card_frame()
        column = card.layout()

        switch = CheckBox(t("plugins.enabled"))
        switch.setChecked(on)
        switch.toggled.connect(
            lambda checked, which=plugin_id: self.switched.emit(which, checked))
        column.addWidget(self._title_row(row["name"], switch))

        # Who wrote it and which version, which is what somebody deciding
        # whether to keep it switched on actually needs. The identifier is the
        # name that cannot collide; the folder name is only how it is loaded.
        column.addWidget(_label(" · ".join(part for part in (
            row.get("identifier") or plugin_id,
            row.get("author") and t("plugins.by", author=row["author"]),
            row.get("version", ""), row.get("date", "")) if part),
            "CardSubtitle", wrap=True))

        # Built as a list so the order it reads in is visible in one place.
        # Everything here is shown whether the plugin is on or off: switching
        # one off must not hide what you would get back by switching it on.
        steps, fields = row.get("steps", ()), row.get("fields", ())
        lines = [row.get("description", "")]
        if steps:
            lines.append(t("plugins.provides", steps=", ".join(steps)))
        # Which plugin actually serves a step two of them offer. Only ever a
        # line when the step is contested, so an ordinary card is unchanged.
        lines.extend(row.get("contested", ()))
        # What it waits for, and who provides it. A plugin whose steps never
        # start looks broken; usually it is waiting for another plugin.
        if row.get("needs"):
            lines.append(t("plugins.needs", fields=", ".join(row["needs"])))
        if fields:
            lines.append(t("plugins.adds_fields", fields=", ".join(fields)))
        if not steps and not fields:
            lines.append(t("plugins.listens_only"))
        lines.append("")
        # Silence should not look like an omission: a plugin that asks for
        # nothing is saying something.
        lines.extend(f"· {t('uses.' + name)}" for name in row.get("uses", ()))
        if not row.get("uses"):
            lines.append(f"· {t('uses.nothing')}")
        if row.get("problems"):
            lines.append("")
            lines.append(t("plugins.incomplete",
                           problems="; ".join(row["problems"])))

        for line in lines:
            if line:
                column.addWidget(_label(line, "ScreenSubtitle", wrap=True))
            else:
                column.addSpacing(4)

        # Only when the plugin gives one. A link to nowhere is worse than no
        # link, and a plugin somebody wrote for themselves has no page.
        if row.get("homepage"):
            column.addSpacing(4)
            column.addWidget(self._homepage(row["homepage"]))

        # Only for one the user installed. A shipped plugin lives inside the
        # application, where deleting it would take a piece of Podlibre with
        # it -- switching it off is what there is for those.
        if row.get("removable"):
            column.addSpacing(4)
            column.addLayout(self._removing(plugin_id))

        # Always built, and hidden rather than left out when the plugin is on:
        # a note that appears only when it is off is one more line, so the card
        # grew as you switched it off and everything below jumped up the screen
        # -- under the pointer that had just clicked. Hidden with its size kept,
        # the card is the same height either way.
        column.addSpacing(4)
        note = _label(t("plugins.switched_off"), "ScreenSubtitle", wrap=True)
        keep = note.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        note.setSizePolicy(keep)
        note.setVisible(not on)
        column.addWidget(note)
        return card

    @staticmethod
    def _homepage(address: str) -> QWidget:
        """A link out to whatever the plugin says is its page.

        Opened through the desktop, so it lands in the user's own browser.
        """
        link = QPushButton()
        link.setProperty("variant", "flat")
        link.setObjectName("Crumb")
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.setToolTip(address)
        icons.apply(link, "link", text=t("plugins.homepage"))
        link.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(address)))
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(link)
        line.addStretch(1)
        return row

    @staticmethod
    def _title_row(title: str, right) -> QWidget:
        """A card's name, and the one widget that goes opposite it.

        A widget rather than a bare layout, for the reason `task_card` is:
        this screen is cleared and built again, and a sub-layout taken back
        out of a cleared layout is owned by Python and by Qt both.
        """
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(_label(title, "CardTitle"))
        row.addStretch(1)
        row.addWidget(right)
        return holder

    def retranslate(self) -> None:
        self._headings[0].setText(t("plugins.title"))
        self._headings[1].setText(t("plugins.subtitle"))
        self._heading.setText(t("uses.heading"))
        self._caveat.setText(t("uses.caveat"))
        self.refresh()
