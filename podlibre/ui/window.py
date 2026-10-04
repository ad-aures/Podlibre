"""
The shell: header bar, sidebar, content, status bar.

What this file may and may not do is the whole architecture in one rule. It
draws, and it reads. It never runs plugin code, never makes a network request,
and never writes to the show file — a plugin lives in a process the supervisor
owns, and so does everything slow.

Shape borrowed from GNOME: a header bar instead of a menu bar, a sidebar that
holds places rather than actions, boxed lists, and one accent used sparingly.
"""
from __future__ import annotations

from PySide6.QtCore import (QEasingCurve, QPropertyAnimation, QSettings,
                           QSize, Qt, Signal)
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit,
                              QListWidget, QListWidgetItem, QMainWindow,
                              QMenu, QPushButton, QScrollArea, QSizePolicy,
                              QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from .. import workflow as W
from ..i18n import t
from . import icons
from ..commands import ANYWHERE, Registry
from ..tasks import RUNNING
from .screens import (PluginsScreen, PreferencesScreen, ShowScreen,
                      ShowsScreen,
                      TasksScreen, WelcomeScreen, _clear, _label)
from .views import PluginScreen

#: One row of the workflow. Fixed, because a list of steps that jitters as its
#: labels change length is harder to read than one that does not.
ROW_HEIGHT = 42

#: ``state -> (translation key, style)``. The key is resolved when the row is
#: drawn, so changing language redraws rather than restarts.
PILL = {W.STATE_DONE: ("workflow.done", "PillDone"),
        W.STATE_ONGOING: ("workflow.ongoing", "PillOngoing"),
        W.STATE_READY: ("workflow.ready", "PillReady"),
        W.STATE_NOT_READY: ("workflow.not_ready", "PillWaiting"),
        W.STATE_NEEDS_PLUGIN: ("workflow.needs_plugin", "PillBlocked")}


def _row(*widgets, spacing: int = 8, margins=(0, 0, 0, 0)) -> QWidget:
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    for widget in widgets:
        if widget is None:
            layout.addStretch(1)
        else:
            layout.addWidget(widget)
    return holder


class HeaderBar(QWidget):
    """Title, subtitle, and the two buttons GNOME would put there."""

    palette_requested = Signal()
    menu_requested = Signal()
    sidebar_toggled = Signal()
    back_requested = Signal()
    bookmark_requested = Signal()
    about_requested = Signal()
    #: Carries the page key, so a screen can fill itself when it is reached
    #: rather than being kept up to date whether anyone is looking or not.
    page_opened = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HeaderBar")
        # Without this a plain QWidget paints nothing of its own, and the
        # stylesheet's background is silently ignored.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(48)

        self.sidebar_button = QPushButton()
        self.sidebar_button.setProperty("variant", "flat")
        self.sidebar_button.setFixedWidth(32)
        self.sidebar_button.setCheckable(True)
        self.sidebar_button.setChecked(True)
        self.sidebar_button.setToolTip(f"{t('header.sidebar')}  (Ctrl+B)")
        self.sidebar_button.clicked.connect(self.sidebar_toggled)

        self.back_button = QPushButton()
        self.back_button.setProperty("variant", "flat")
        self.back_button.setFixedWidth(32)
        self.back_button.setToolTip(t("header.back"))
        self.back_button.clicked.connect(self.back_requested)
        # Disabled rather than hidden: a button that comes and goes moves the
        # ones beside it, and the title with them.
        self.back_button.setEnabled(False)

        self.bookmark_button = QPushButton()
        self.bookmark_button.setProperty("variant", "flat")
        self.bookmark_button.setFixedWidth(32)
        self.bookmark_button.setToolTip(f"{t('header.bookmark')}  (Ctrl+D)")
        self.bookmark_button.clicked.connect(self.bookmark_requested)
        self.bookmark_button.setEnabled(False)

        self.title = _label(t("app.name"), "HeaderTitle")
        self.subtitle = _label("", "HeaderSubtitle")
        titles = QWidget()
        column = QVBoxLayout(titles)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for widget in (self.title, self.subtitle):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(widget)

        search = QPushButton()
        search.setProperty("variant", "flat")
        search.setFixedWidth(32)
        search.setToolTip(f"{t('header.find')}  (Ctrl+K)")
        search.clicked.connect(self.palette_requested)

        # Kept as an attribute: the menu it opens has to be placed under it.
        self.menu_button = menu = QPushButton()
        menu.setProperty("variant", "flat")
        menu.setFixedWidth(32)
        menu.setToolTip(t("header.menu"))
        menu.clicked.connect(self.menu_requested)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)
        layout.addWidget(self.sidebar_button)
        layout.addWidget(self.back_button)
        layout.addWidget(self.bookmark_button)
        layout.addWidget(titles, 1)
        layout.addWidget(search)
        layout.addWidget(menu)
        self._buttons = ((self.sidebar_button, "sidebar"),
                         (self.back_button, "back"),
                         (self.bookmark_button, "bookmark"),
                         (search, "search"), (menu, "menu"))
        self.repaint_icons()

    def repaint_icons(self) -> None:
        """Redraw the icons in the current text colour, after a theme change."""
        colour = self.palette().color(self.foregroundRole()).name()
        for button, name in self._buttons:
            icons.apply(button, name, colour)

    def set_titles(self, title: str, subtitle: str = "") -> None:
        self.title.setText(title)
        self.subtitle.setText(subtitle)


class _SidebarButton(QPushButton):
    """A sidebar entry whose label shortens with an ellipsis when it must.

    QPushButton clips: a show called "Ondes Courtes" in a squeezed sidebar
    reads "Ondes Co", which looks like a bug rather than a shortening. The
    elision is painted, so text() still returns the whole name -- the tooltip,
    the tests and anything else asking still get what the show is called.
    """

    #: Matches `padding: 7px 10px` on #Sidebar QPushButton in the stylesheet.
    PAD = 10

    def paintEvent(self, event):
        from PySide6.QtWidgets import QStyle, QStyleOptionButton, QStylePainter

        from .theme import in_force

        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        # The background through the style, so the stylesheet still decides
        # what a hovered or selected row looks like -- then the text by hand.
        # Handing pre-elided text to drawControl does not work: the style
        # insets by its own padding and elides again, so "Ondes Courtes"
        # came out as "On..." in a sidebar with room for twice that.
        option.text = ""
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)

        room = self.rect().adjusted(self.PAD, 0, -self.PAD, 0)
        colours = in_force().colours
        if not self.isEnabled():
            colour = colours["text_faint"]
        elif self.isChecked():
            colour = colours["accent_text"]
        else:
            colour = colours["text"]
        painter.setPen(QColor(colour))
        painter.drawText(
            room,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self.fontMetrics().elidedText(
                self.text(), Qt.TextElideMode.ElideRight, room.width()))


class _SidebarRow(QWidget):
    """One sidebar entry, with a remove button that appears under the pointer.

    The button's space is held whether or not it is showing. Hiding a widget
    takes its width out of the layout, so the sidebar's size hint changed by
    the button's width every time the pointer entered a row -- the list
    twitched, and with a long name the sidebar fought the window for space.
    The slot is a fixed width that is always there; only its contents appear.
    """

    SLOT = 26

    def __init__(self, button: QPushButton, remove: QPushButton, parent=None):
        super().__init__(parent)
        self.remove = remove

        slot = QWidget()
        slot.setFixedWidth(self.SLOT)
        inside = QHBoxLayout(slot)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(0)
        inside.addWidget(remove)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(button, 1)
        layout.addWidget(slot)
        remove.hide()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.remove.show()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.remove.hide()


class Sidebar(QWidget):
    """Shows at the top, bookmarks under them, Podlibre's own pages at the foot.

    Episodes are deliberately absent: a show can have hundreds, and the command
    palette finds one faster than a tree ever will.
    """

    #: The sidebar is this wide, always. It is declared rather than derived so
    #: that nothing inside it can change it: a long show name, or a remove
    #: button appearing under the pointer, would otherwise move the edge.
    WIDTH = 210

    chosen = Signal(str, object)
    #: Something was removed from the sidebar: the kind, and what identifies
    #: it. A show carries its path, a bookmark its id.
    remove_requested = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # Maximum rather than fixed, because a fixed width cannot be animated
        # shut. The minimum is zero so it can go away entirely.
        self.setMinimumWidth(0)
        self.setMaximumWidth(self.WIDTH)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(8, 8, 8, 8)
        self._layout.setSpacing(2)
        self._buttons: list[QPushButton] = []
        #: The remove cross is painted, so it needs a colour rather than a
        #: stylesheet rule. Set from the theme by whoever applies one.
        self._remove_colour = "#8a8a8a"

    def sizeHint(self) -> QSize:
        """The width it declares, not the width its contents would like.

        The collapse animates maximumWidth between this and zero, so the
        minimum stays at zero and this is what keeps it open at one size.
        """
        return QSize(self.WIDTH, super().sizeHint().height())

    def _heading(self, text: str, into) -> None:
        into.addWidget(_label(text.upper(), "SidebarHeading"))

    def _entry(self, text: str, kind: str, payload, into,
               removable: bool = False) -> QPushButton:
        button = _SidebarButton(text)
        button.setCheckable(True)
        # Which page this entry stands for, so the highlight can be put back
        # after a rebuild and set when the page is reached some other way.
        button.setProperty("page_key", kind if payload is None else None)
        button.clicked.connect(lambda: self._choose(button, kind, payload))
        # A long show name must not decide how wide the sidebar is. Ignored
        # means the button takes what it is given and clips, rather than
        # demanding room the sidebar does not have.
        button.setSizePolicy(QSizePolicy.Policy.Ignored,
                             QSizePolicy.Policy.Fixed)
        self._buttons.append(button)

        if not removable or payload is None:
            into.addWidget(button)
            return button

        remove = QPushButton()
        remove.setObjectName("SidebarRemove")
        remove.setFlat(True)
        remove.setFixedWidth(_SidebarRow.SLOT)
        icons.apply(remove, "remove", self._remove_colour)
        remove.setToolTip(t("sidebar.remove_hint"))
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.clicked.connect(
            lambda: self.remove_requested.emit(kind, payload))
        into.addWidget(_SidebarRow(button, remove))
        return button

    def use_colour(self, colour: str) -> None:
        """The painted cross follows the theme, which a stylesheet cannot do.

        Icons here are drawn rather than typed, so their colour arrives as a
        value instead of a CSS rule; the rows are redrawn so existing ones pick
        it up.
        """
        self._remove_colour = colour

    def _offer_removal(self, button: QPushButton, kind: str, payload) -> None:
        """The same thing as the hover button, reachable from the keyboard.

        A control that only exists under a pointer cannot be reached by someone
        who does not use one, and this application is meant to be driveable
        without a mouse.
        """
        menu = QMenu(button)
        menu.addAction(t("bookmark.remove" if kind == "bookmark"
                         else "shows.remove"),
                       lambda: self.remove_requested.emit(kind, payload))
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def _choose(self, button: QPushButton, kind: str, payload) -> None:
        for other in self._buttons:
            other.setChecked(other is button)
        self.chosen.emit(kind, payload)

    def mark_current(self, key: str) -> None:
        """Highlight the entry for *key*, whatever route got us there.

        Every rebuild clears the highlight, and it was only ever set by a click
        here, so the sidebar usually showed nothing or the wrong thing.
        """
        self._current = key
        for button in self._buttons:
            button.setChecked(button.property("page_key") == key)

    def rebuild(self, shows: list[str], bookmarks: list[str]) -> None:
        _clear(self._layout)
        self._buttons.clear()

        # The heading was a label, so nothing in the sidebar ever reached the
        # library -- the one screen listing every show.
        self._entry(t("nav.all_shows"), "shows", None, self._layout)
        self._heading(t("nav.shows"), self._layout)
        for entry_or_none in shows or [None]:
            if entry_or_none is None:
                placeholder = self._entry(t("nav.no_shows"), "show", None,
                                          self._layout)
                placeholder.setEnabled(False)
                continue
            # The path, not the name: several shows can share a name, and the
            # name alone was never enough to open one.
            button = self._entry(entry_or_none.name, "show",
                                 entry_or_none.path, self._layout,
                                 removable=True)
            button.setToolTip(entry_or_none.path)
            button.setEnabled(entry_or_none.available)
            button.setContextMenuPolicy(
                Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(
                lambda _p, w=button, path=entry_or_none.path:
                    self._offer_removal(w, "show", path))

        self._heading(t("nav.bookmarks"), self._layout)
        for bookmark in bookmarks or [None]:
            if bookmark is None:
                entry = self._entry(t("nav.no_bookmarks"), "bookmark", None,
                                    self._layout)
                entry.setEnabled(False)
                continue
            entry = self._entry(bookmark.label, "bookmark", bookmark.id,
                                self._layout, removable=True)
            # Reachable with the menu key as well as the right button, because
            # a bookmark you cannot delete is a bookmark you stop making.
            entry.setContextMenuPolicy(
                Qt.ContextMenuPolicy.CustomContextMenu)
            entry.customContextMenuRequested.connect(
                lambda _point, b=bookmark.id, w=entry:
                    self._offer_removal(w, "bookmark", b))
            # The episode it points into, and the moment if it has one: a list
            # of labels alone stops meaning anything after a dozen of them.
            where = bookmark.episode_title
            if bookmark.at_ms is not None:
                where = f"{where} · {_timecode(bookmark.at_ms)}"
            entry.setToolTip(where)

        # Podlibre's own pages sit at the foot, pinned there by the stretch.
        # No heading over them: the window's header already says Podlibre, and
        # the same word twice on one screen reads as a mistake. What these three
        # are is plain from their names.
        self._layout.addStretch(1)
        for text, kind in ((t("nav.plugins"), "plugins"), (t("nav.tasks"), "tasks"),
                           (t("nav.preferences"), "preferences")):
            self._entry(text, kind, None, self._layout)
        # Rebuilding wipes the highlight, so put it back where it was.
        self.mark_current(getattr(self, "_current", ""))


class WorkflowPage(QWidget):
    """An episode's home: the work, grouped by phase, with each step's state."""

    activity_chosen = Signal(str)
    #: The empty state's button. A show with no episodes in it is where a new
    #: show begins, and it used to be a dead end.
    episode_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 22, 26, 18)
        outer.setSpacing(4)

        self.title = _label("", "ScreenTitle")
        self.subtitle = _label("", "ScreenSubtitle", wrap=True)
        outer.addWidget(self.title)
        outer.addWidget(self.subtitle)
        outer.addSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body = QWidget()
        self._phases = QVBoxLayout(self._body)
        self._phases.setContentsMargins(0, 0, 0, 0)
        self._phases.setSpacing(8)
        scroll.setWidget(self._body)
        outer.addWidget(scroll, 1)

    def show_nothing_yet(self, show_name: str) -> None:
        """A show with no episodes: say so, and offer the way out.

        The workflow is the centre of Podlibre, and it is reached through an
        episode. A new show has none, so without this the first thing a new
        user sees after making one is an empty page and no suggestion.
        """
        self.title.setText(show_name)
        self.subtitle.setText(t("workflow.no_episodes"))
        _clear(self._phases)

        button = QPushButton(t("workflow.first_episode"))
        button.setProperty("variant", "primary")
        button.setSizePolicy(QSizePolicy.Policy.Maximum,
                             QSizePolicy.Policy.Fixed)
        button.clicked.connect(self.episode_requested.emit)
        self._phases.addWidget(button)
        self._phases.addStretch(1)

    def show_workflow(self, title: str, subtitle: str, rows,
                      missing=None) -> None:
        """*rows* is what :func:`podlibre.workflow.phase_progress` returns."""
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        _clear(self._phases)

        missing = dict(missing or {})
        for phase, _phase_state, entries in rows:
            self._phases.addWidget(
                _label(t(W.phase_title_key(phase)).upper(), "PhaseHeading"))
            listing = QListWidget()
            listing.setObjectName("Card")
            listing.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
            listing.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            last = len(entries) - 1
            for n, (activity, state) in enumerate(entries):
                key, pill_style = PILL[state]
                text = t(key)
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, activity.id)
                if state == W.STATE_NEEDS_PLUGIN:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                    item.setToolTip(t("workflow.needs_plugin_hint"))
                elif state == W.STATE_NOT_READY:
                    # Saying what is missing, rather than only that something
                    # is: "not ready" with no reason is a slower way of no.
                    item.setToolTip(t("workflow.waiting_for",
                                      fields=", ".join(missing[activity.id])))
                listing.addItem(item)
                name = _label(activity.display_title(t))
                pill = _label(text, pill_style)
                widget = _row(name, None, pill, margins=(12, 0, 10, 0))
                widget.setObjectName("RowLast" if n == last else "Row")
                widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
                widget.setFixedHeight(ROW_HEIGHT)
                # A known height, set before the widget is laid out. Asking it
                # for a sizeHint this early returns nothing and the row collapses.
                item.setSizeHint(QSize(0, ROW_HEIGHT))
                listing.setItemWidget(item, widget)
            # Tall enough for all of it: a phase must never scroll inside itself.
            listing.setFixedHeight(len(entries) * ROW_HEIGHT + 8)
            # Clicked as well as activated: a row that needs a double-click to
            # open, with nothing saying so, reads as a row that does nothing.
            for signal in (listing.itemActivated, listing.itemClicked):
                signal.connect(
                    lambda item: self.activity_chosen.emit(
                        item.data(Qt.ItemDataRole.UserRole)))
            self._phases.addWidget(listing)
        self._phases.addStretch(1)


class WorkflowBar(QWidget):
    """The workflow across the top, collapsed to its phases.

    The page below is where work is chosen; this is for knowing where you are
    without leaving what you are doing. Collapsed it is seven phases with their
    state; expanded it is every step, and a step can be clicked to open it.
    Nothing here edits the workflow -- that is the editor's job, and a strip
    you might click through by accident is the wrong place for it.
    """

    step_chosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WorkflowBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rows = []
        self._expanded = False

        self._toggle = QToolButton()
        self._toggle.setObjectName("BarToggle")
        self._toggle.setAutoRaise(True)
        self._toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle.clicked.connect(self.toggle)

        # Expanded, this is every step of the workflow -- thirteen of them in
        # the shipped one, more with plugins. Laid out directly they squeeze
        # past their own minimum and overlap, so the strip scrolls sideways
        # instead and each chip keeps the width of its words.
        self._inner = QWidget()
        self._strip = QHBoxLayout(self._inner)
        self._strip.setContentsMargins(0, 0, 0, 0)
        self._strip.setSpacing(6)

        self._scroll = QScrollArea()
        self._scroll.setWidget(self._inner)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # Room for the row and for the scrollbar underneath it, which would
        # otherwise sit on top of the chips.
        self._scroll.setFixedHeight(42)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 6, 12, 6)
        outer.setSpacing(8)
        outer.addWidget(self._toggle)
        outer.addWidget(self._scroll, 1)
        self.retranslate()
        self.hide()

    def retranslate(self) -> None:
        self._toggle.setText("⌄" if self._expanded else "›")
        self._toggle.setToolTip(t("workflow.bar.collapse" if self._expanded
                                  else "workflow.bar.expand"))
        self._toggle.setAccessibleName(self._toggle.toolTip())

    def toggle(self) -> None:
        self._expanded = not self._expanded
        self.retranslate()
        self._draw()

    def show_phases(self, rows) -> None:
        """Take the same rows the page below is drawn from."""
        self._rows = list(rows)
        self.setVisible(bool(self._rows))
        self._draw()

    def _draw(self) -> None:
        while self._strip.count():
            widget = self._strip.takeAt(0).widget()
            if widget is not None:
                # Unparented first: deleteLater only schedules the deletion, so
                # a widget merely taken out of the layout goes on being drawn
                # until the event loop gets round to it -- which showed the old
                # chips through the new ones on every toggle.
                widget.setParent(None)
                widget.deleteLater()

        for phase, phase_state, entries in self._rows:
            if self._expanded:
                for activity, state in entries:
                    self._strip.addWidget(
                        self._chip(activity.display_title(t), state,
                                   activity.id))
            else:
                self._strip.addWidget(
                    self._chip(t(W.phase_title_key(phase)), phase_state, None))
        self._strip.addStretch(1)
        # A resizable scroll area sizes its widget to the viewport, which would
        # squeeze thirteen chips past their own minimum until they overlapped.
        # Holding the row to the width its contents want makes the area scroll
        # sideways instead, which is the behaviour that was wanted.
        self._strip.activate()
        # sizeHint, not minimumSize: a label's minimum is smaller than its
        # words, so holding the row to the minimum still clipped the first chips.
        self._inner.setMinimumWidth(self._strip.sizeHint().width())

    def _chip(self, text: str, state: str, activity_id: str | None):
        _key, style = PILL[state]
        chip = QLabel(text)
        chip.setObjectName(style)
        chip.setToolTip(t(PILL[state][0]))
        # Its own width, never less: a chip squeezed below its text overlaps
        # the one beside it.
        chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if activity_id is not None and state != W.STATE_NEEDS_PLUGIN:
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.mousePressEvent = (
                lambda _event, which=activity_id: self.step_chosen.emit(which))
        return chip


class PlaceholderPage(QWidget):
    """A screen that exists in the shell but whose plugin has not arrived.

    Shown rather than hidden, and saying what is missing, for the same reason the
    workflow shows a step with no plugin: the shape of the application should be
    legible before all of it is built.
    """

    def __init__(self, title: str, explanation: str, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(6)
        layout.addWidget(_label(title, "ScreenTitle"))
        layout.addWidget(_label(explanation, "ScreenSubtitle", wrap=True))
        layout.addStretch(1)


def _timecode(at_ms: int) -> str:
    """``92000`` as ``1:32``. Hours only when there are any."""
    hours, rest = divmod(max(at_ms, 0) // 1000, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def _section_font(base: QFont) -> QFont:
    """The font for a heading inside the results list.

    Only the font: a heading row carries no item flags, so Qt already draws it
    in the disabled text colour, which is the muted grey it wants and which
    follows whichever theme is in force without this knowing about themes.
    """
    font = QFont(base)
    font.setBold(True)
    font.setPointSizeF(max(base.pointSizeF() - 1.0, 7.0))
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
    return font


class CommandPalette(QFrame):
    """Ctrl+K. The primary way to reach anything.

    Searches commands, then episodes by title. It is drawn over the content
    rather than as a dialog so it feels like part of the window.

    It knows nothing about shows: episodes arrive through ``find_episodes``, a
    callable the launcher sets when a show is open and leaves unset when one is
    not. That is what keeps a palette out of the business of opening files.
    """

    episode_chosen = Signal(int)

    #: Carried on each row beside its payload, so navigation can tell a section
    #: heading from something that can actually be chosen.
    PAYLOAD = Qt.ItemDataRole.UserRole
    KIND = Qt.ItemDataRole.UserRole + 1

    #: Row heights, set on the items rather than assumed. The list used to be
    #: sized by multiplying the number of rows by a guess, which left a third of
    #: the palette as empty white box once there were two sections in it.
    ENTRY_HEIGHT = 28
    HEADING_HEIGHT = 24

    #: How many entries are shown before the list starts scrolling.
    VISIBLE_ENTRIES = 9
    #: Of those, at most this many episodes, and never fewer than this many
    #: commands. Without a share each, a shell with eight commands in it pushes
    #: every episode below the fold, and the feature may as well not be there.
    MAX_EPISODES = 4
    MIN_COMMANDS = 3

    def __init__(self, registry: Registry, parent=None):
        super().__init__(parent)
        self.setObjectName("Palette")
        self.registry = registry
        self._scope = ANYWHERE
        #: Set by whoever opens a show. Takes the query, returns episodes.
        self.find_episodes = None
        self.setFixedWidth(520)

        self.input = QLineEdit()
        self.input.setObjectName("PaletteInput")
        self.input.setPlaceholderText(t("palette.placeholder"))
        self.input.textChanged.connect(self.refresh)
        self.input.returnPressed.connect(self.accept)

        self.results = QListWidget()
        self.results.setFrameShape(QFrame.Shape.NoFrame)
        self.results.itemActivated.connect(lambda _: self.accept())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        layout.addWidget(self.input)
        layout.addWidget(self.results)
        self.hide()

    def open(self, scope: str = ANYWHERE) -> None:
        self._scope = scope
        self.input.clear()
        self.refresh("")
        self.show()
        self.raise_()
        self.input.setFocus()

    def refresh(self, query: str = "") -> None:
        self.results.clear()

        # Episodes first, because what is left is what the commands may have.
        episodes = self._episodes(query)[:self.MAX_EPISODES]
        headings = 2 if episodes else 0
        room = self.VISIBLE_ENTRIES - len(episodes) - headings
        commands = self.registry.search(query, self._scope,
                                        limit=max(room, self.MIN_COMMANDS))
        # Both headings only when both have something: a single heading over a
        # single group is noise, and an empty group should not reserve a line.
        label_them = bool(commands) and bool(episodes)

        if commands:
            if label_them:
                self._heading(t("palette.commands"))
            for command in commands:
                where = f"      ·  {command.where}" if command.where else ""
                # The keystroke, where there is one. A shortcut nobody is told
                # about is a shortcut nobody uses, and the palette is where
                # people look: this is how they learn to stop needing it.
                key = f"      {command.shortcut}" if command.shortcut else ""
                self._row(command.title + where + key, command.id, "command")

        if episodes:
            if label_them:
                self._heading(t("palette.episodes"))
            for episode in episodes:
                self._row(episode.title, episode.id, "episode")

        self._select_first()
        self._fit()
        self.adjustSize()

    def _fit(self) -> None:
        """Make the list exactly as tall as what is in it.

        Added up from the heights actually set on the items, and capped so a
        long list scrolls rather than growing past the window. An empty palette
        keeps one row's worth so it does not collapse to a sliver.
        """
        heights = [self.results.item(n).sizeHint().height()
                   for n in range(self.results.count())]
        if not heights:
            heights = [self.ENTRY_HEIGHT]
        elif len(heights) > self.VISIBLE_ENTRIES:
            heights = heights[:self.VISIBLE_ENTRIES]
        frame = 2 * self.results.frameWidth()
        self.results.setFixedHeight(sum(heights) + frame + 4)

    def _episodes(self, query: str) -> list:
        if self.find_episodes is None:
            return []
        try:
            return list(self.find_episodes(query))
        except Exception:                                   # noqa: BLE001
            # A palette that will not open because the show file is busy is
            # worse than a palette with no episodes in it.
            return []

    def _heading(self, text: str) -> None:
        item = QListWidgetItem(text.upper())
        item.setData(self.PAYLOAD, None)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setFont(_section_font(self.results.font()))
        item.setSizeHint(QSize(0, self.HEADING_HEIGHT))
        self.results.addItem(item)

    def _row(self, text: str, payload, kind: str) -> None:
        item = QListWidgetItem(text)
        item.setData(self.PAYLOAD, payload)
        item.setData(self.KIND, kind)
        item.setSizeHint(QSize(0, self.ENTRY_HEIGHT))
        self.results.addItem(item)

    def _choosable(self, row: int) -> bool:
        item = self.results.item(row)
        return item is not None and item.data(self.PAYLOAD) is not None

    def _select_first(self) -> None:
        for row in range(self.results.count()):
            if self._choosable(row):
                self.results.setCurrentRow(row)
                return

    def _step(self, delta: int) -> None:
        """Move to the next row that can be chosen, stepping over headings."""
        row = self.results.currentRow() + delta
        while 0 <= row < self.results.count() and not self._choosable(row):
            row += delta
        if 0 <= row < self.results.count():
            self.results.setCurrentRow(row)

    def accept(self) -> None:
        item = self.results.currentItem()
        if item is None or item.data(self.PAYLOAD) is None:
            self.hide()
            return
        self.hide()
        if item.data(self.KIND) == "episode":
            self.episode_chosen.emit(item.data(self.PAYLOAD))
        else:
            self.registry.run(item.data(self.PAYLOAD))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self._step(1 if event.key() == Qt.Key.Key_Down else -1)
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    """Podlibre's window.

    Holds a registry of commands and a stack of screens. Everything it shows is
    read from the model; everything it starts is handed to the supervisor.
    """

    #: A bookmark in the sidebar was clicked. Carries its id; whoever opened the
    #: show decides what that means, because this does not know what a show is.
    bookmark_chosen = Signal(int)
    #: Ctrl+D, or the palette. "Bookmark whatever is on screen."
    bookmark_requested = Signal()
    about_requested = Signal()
    #: Carries the page key, so a screen can fill itself when it is reached
    #: rather than being kept up to date whether anyone is looking or not.
    page_opened = Signal(str)
    #: "Make a new episode in the open show", from the palette or the empty
    #: state. Whoever opened the show decides what that means.
    episode_requested = Signal()
    #: A show in the sidebar was clicked. Carries its path.
    show_requested = Signal(str)
    #: An episode was chosen on the show's screen. Carries its id.
    episode_opened = Signal(int)
    #: "Open this show's folder in the file manager."
    folder_requested = Signal()
    #: A show was removed from the sidebar. Carries its path. It leaves the
    #: library; the folder on disk is never touched.
    show_forgotten = Signal(str)
    #: A bookmark's own menu. Carries its id.
    bookmark_removed = Signal(int)

    def __init__(self, registry: Registry | None = None, *, library=None,
                 tasks=None, consent=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Podlibre")
        self.resize(1100, 720)
        self.registry = registry or Registry()
        self._serving: dict[str, str] = {}
        #: Set by the launcher: how to build the shell's commands again after
        #: the language changes.
        self.rebuild_commands = None
        #: Activities declared by the loaded plugins, for the registry.
        self._activities: list = []
        #: ``{plugin id: runner}``, for starting an automatic step.
        self._runners: dict = {}
        #: Which language the window is in, for the plugins that are told.
        self.language = "en"
        #: The pluggy manager, set by the launcher once plugins are loaded.
        #: Plugins do not import one another; this is how they hear each other.
        self.plugin_manager = None
        #: The open show, set by the launcher. A workflow belongs to a podcast,
        #: so the editor needs to know which one is in hand.
        self.current_show = None
        #: What the header says for each page. Filled for the shell's own
        #: pages at the end of __init__, and by mount_plugin_screen for others.
        self._page_titles: dict[str, str] = {}
        #: Set by whoever opens a show; returns its bookmarks. Left unset when
        #: no show is open, which is why the sidebar can draw before one is.
        self.find_bookmarks = None
        #: The episode on screen, or ``None``. Set by :meth:`show_episode`.
        self.current_episode: int | None = None
        #: Page keys, oldest first. What the back button walks.
        self._history: list[str] = []
        self.library = library
        self.tasks = tasks
        self.consent = consent

        self.header = HeaderBar()
        self.sidebar = Sidebar()
        self.stack = QStackedWidget()
        self.stack.setObjectName("Content")
        self.stack.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.palette = CommandPalette(self.registry, self)

        self.workflow_page = WorkflowPage()
        self.top_bar = WorkflowBar()
        self.pages = {"workflow": self.stack.addWidget(self.workflow_page)}

        self.welcome_page = WelcomeScreen()
        self.pages["welcome"] = self.stack.addWidget(self.welcome_page)
        # One show: its episodes and what it holds. Between the library of
        # shows and an episode's workflow, which is where it was missing.
        self.show_page_view = ShowScreen()
        self.pages["show"] = self.stack.addWidget(self.show_page_view)
        self.shows_page = ShowsScreen(library) if library is not None else None
        if self.shows_page is not None:
            self.pages["shows"] = self.stack.addWidget(self.shows_page)
        self.tasks_page = TasksScreen(tasks) if tasks is not None else None
        if self.tasks_page is not None:
            self.pages["tasks"] = self.stack.addWidget(self.tasks_page)
        self.plugins_page = PluginsScreen(consent) if consent is not None else None
        if self.plugins_page is not None:
            self.pages["plugins"] = self.stack.addWidget(self.plugins_page)

        for key, title, explanation in (
                ("shows", "Shows", "Your podcasts live here."),
                ("plugins", "nav.plugins", "placeholder.plugins"),
                ("tasks", "nav.tasks", "placeholder.tasks"),
                ("preferences", "nav.preferences", "placeholder.preferences")):
            if key not in self.pages:
                self.mount_page(key, PlaceholderPage(t(title), t(explanation)))

        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.sidebar)
        row.addWidget(self.stack, 1)

        self.status = _label(t("status.nothing"), "StatusBar")
        self.status.setContentsMargins(12, 5, 12, 5)

        centre = QWidget()
        column = QVBoxLayout(centre)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.header)
        column.addWidget(self.top_bar)
        column.addWidget(body, 1)
        column.addWidget(self.status)
        self.setCentralWidget(centre)

        self.header.sidebar_toggled.connect(self.toggle_sidebar)
        self.header.palette_requested.connect(self.open_palette)
        self.header.menu_requested.connect(self.open_main_menu)
        self.top_bar.step_chosen.connect(self._open_activity)
        self.sidebar.chosen.connect(self._sidebar_chosen)
        self.header.back_requested.connect(self.go_back)
        self.header.bookmark_requested.connect(self.bookmark_requested.emit)
        self.show_page_view.episode_chosen.connect(self.episode_opened.emit)
        self.show_page_view.episode_wanted.connect(self.episode_requested.emit)
        self.show_page_view.folder_wanted.connect(self.folder_requested.emit)
        self.workflow_page.episode_requested.connect(self.episode_requested.emit)
        self.sidebar.remove_requested.connect(self._sidebar_remove)
        self.workflow_page.activity_chosen.connect(self._open_activity)
        QShortcut(QKeySequence("Ctrl+B"), self, self.toggle_sidebar)
        # Keyboard first: the brief asks that everything be reachable without a
        # mouse, and a bookmark is worth making in the second it occurs to you.
        QShortcut(QKeySequence("Ctrl+D"), self, self.bookmark_requested.emit)
        # Standard on every desktop Podlibre runs on, and the command for it
        # already existed with no way to reach it from the keyboard.
        QShortcut(QKeySequence("Ctrl+Q"), self, QApplication.quit)
        QShortcut(QKeySequence("Ctrl+K"), self, self.open_palette)
        QShortcut(QKeySequence("Ctrl+Shift+P"), self, self.open_palette)

        if self.tasks_page is not None:
            self.tasks_page.stop_requested.connect(self._stop_task)
        # What the header says on each page. The welcome page gets nothing:
        # it carries its own heading, and the window's title bar is right above.
        self._page_titles.update({
            "welcome": "",
            "show": "",            # set to the show's own name when one opens
            "shows": t("nav.shows"),
            "tasks": t("nav.tasks"),
            "plugins": t("nav.plugins"),
            "preferences": t("nav.preferences"),
        })

        self._restore_sidebar()
        self.refresh_sidebar()
        # An empty library has nothing to list, and a list of nothing is a worse
        # first impression than a sentence saying where to start.
        # Where the window opens is not somewhere you came from, so it is not
        # a step to go back from.
        self.show_page("shows" if (library and library.all()) else "welcome",
                       remember=False)

    def retranslate(self) -> None:
        """Re-read every string after the language has changed.

        Cheaper and less startling than rebuilding the window, which would lose
        where the user was.
        """
        self.header.title.setText(t("app.name"))
        self.palette.input.setPlaceholderText(t("palette.placeholder"))
        self.status.setText(t("status.nothing"))
        self.refresh_sidebar()
        self.top_bar.retranslate()
        # The palette's own entries. Without this the one list that is nothing
        # but words stayed in the language the application started in.
        if self.rebuild_commands is not None:
            self.rebuild_commands()
        # Plugins keep their own catalogues, so they are told rather than
        # asked: Podlibre does not publish which language it is in.
        self.emit_event("language_changed", {"language": self.language})
        # Everything in the stack, rather than a list written here: the list
        # was missing Preferences and every plugin screen, and a page added
        # later would have been missed too, silently and only in translation.
        for index in range(self.stack.count()):
            retranslate = getattr(self.stack.widget(index), "retranslate", None)
            if callable(retranslate):
                retranslate()

    # -- the library -------------------------------------------------------
    def refresh_sidebar(self) -> None:
        shows = list(self.library.all()) if self.library else []
        self.sidebar.rebuild(shows, self._bookmarks())

    def _bookmarks(self) -> list:
        """Whatever the open show has, or nothing when none is open."""
        if self.find_bookmarks is None:
            return []
        try:
            return list(self.find_bookmarks())
        except Exception:                                   # noqa: BLE001
            # A sidebar that will not draw is worse than one without bookmarks.
            return []

    def emit_event(self, event_name: str, event_data: dict | None = None) -> dict:
        """Tell every plugin something happened.

        The whole of the plugin bus. One stringly-typed event is weakly checked,
        and in exchange a plugin can be added, removed or replaced without any
        other plugin knowing it exists -- which is the property the architecture
        rests on. A plugin begins by checking whether the name is one it knows.

        A plugin that raises is reported and the others still hear the event:
        one broken listener must not swallow the traffic for everybody.
        """
        data = dict(event_data or {})
        if self.plugin_manager is None:
            return data
        # Each implementation called separately, rather than through the hook
        # in one go: a single hook call stops at the first exception, so one
        # broken listener would swallow the event for everybody after it.
        # Order is pluggy's own -- last registered, first heard.
        # Reversed: get_hookimpls() lists them in registration order, while
        # pluggy itself runs the last registered first. Iterating the list as
        # given would quietly reverse the order plugins expect.
        for implementation in reversed(
                self.plugin_manager.hook.on_event.get_hookimpls()):
            try:
                returned = implementation.function(event_name=event_name,
                                                   event_data=data)
            except Exception as exc:                            # noqa: BLE001
                self.set_status(f"{implementation.plugin_name}: {exc}")
                continue
            if isinstance(returned, dict):
                data = returned
        return data

    def plugin_activities(self) -> list:
        """Every activity the loaded plugins declare.

        Merged into the registry, where one may replace a shipped step of the
        same id -- which is how a third party takes a step over.
        """
        return list(self._activities)

    def running_plugins(self) -> set[str]:
        """Plugin ids with a task running, for the ongoing state."""
        if self.tasks is None:
            return set()
        return {task.owner for task in self.tasks.all()
                if task.state == RUNNING and task.owner}

    def installed_plugins(self) -> set[str]:
        """Which plugins are loaded, for the workflow to resolve steps against.

        Taken from what was actually started rather than written down anywhere:
        a generic layer naming a plugin is how `rss_import` ends up hard-coded
        in an engine that should not know it exists.
        """
        return set(self._serving.values())

    def open_activity(self, activity_id: str, fallback=None) -> None:
        """Go to whichever plugin serves *activity_id*, or do *fallback*."""
        plugin = self._serving.get(activity_id)
        if plugin and plugin in self.pages:
            self.show_page(plugin)
        elif fallback is not None:
            fallback()
        else:
            self.set_status(t("workflow.needs_plugin"))

    def _open_activity(self, activity_id: str) -> None:
        """Go to whichever plugin serves this step, if one does.

        The workflow is a map; a step is a door. A step nothing serves says so
        in the status line rather than doing nothing, which reads as a bug.
        """
        self.open_activity(activity_id)

    def remember_activities(self, serving: dict, activities=(),
                            runners=None) -> None:
        """What the plugins contribute: which door each step opens, the steps
        themselves, and how to call each plugin."""
        self._serving = dict(serving)
        self._activities = list(activities)
        self._runners = dict(runners or {})

    def plugin_for(self, activity_id: str) -> str | None:
        """Which plugin serves a step, if any is installed."""
        return self._serving.get(activity_id)

    def runner_for(self, plugin_id: str | None):
        """How to call a plugin, if it is loaded."""
        return self._runners.get(plugin_id) if plugin_id else None

    def _stop_task(self, task_id: int) -> None:
        if self.tasks is not None:
            self.tasks.cancel(task_id)
            self.tasks_page.refresh()

    # -- the sidebar -------------------------------------------------------
    #: Its width when open. Narrow enough to leave the work the room.
    SIDEBAR_WIDTH = Sidebar.WIDTH

    def toggle_sidebar(self, *, remember: bool = True) -> None:
        """Slide the sidebar out of the way, or back.

        Animating the width rather than hiding the widget means the content
        settles into the space instead of jumping into it, and the sidebar keeps
        its scroll position and selection while it is away.
        """
        opening = self.sidebar.maximumWidth() == 0
        self._slide_sidebar(self.SIDEBAR_WIDTH if opening else 0)
        self.header.sidebar_button.setChecked(opening)
        if remember:
            QSettings().setValue("ui/sidebar", "open" if opening else "closed")

    def _slide_sidebar(self, target: int) -> None:
        self._sidebar_animation = QPropertyAnimation(self.sidebar, b"maximumWidth")
        self._sidebar_animation.setDuration(160)
        self._sidebar_animation.setStartValue(self.sidebar.maximumWidth())
        self._sidebar_animation.setEndValue(target)
        self._sidebar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._sidebar_animation.start()

    def _restore_sidebar(self) -> None:
        """However it was left last time. Closed stays closed across restarts."""
        closed = QSettings().value("ui/sidebar", "open") == "closed"
        self.sidebar.setMaximumWidth(0 if closed else self.SIDEBAR_WIDTH)
        self.header.sidebar_button.setChecked(not closed)

    # -- navigation --------------------------------------------------------
    def mount_page(self, key: str, widget: QWidget) -> None:
        """Put *widget* on the stack as *key*, replacing whatever was there.

        Replacing by assigning into `pages` alone left the old widget in the
        stack for the life of the window -- which is what happened to every
        placeholder the real screen later took over.
        """
        existing = self.pages.get(key)
        if existing is not None:
            old = self.stack.widget(existing)
            if old is not None:
                self.stack.removeWidget(old)
                old.deleteLater()
        self.pages[key] = self.stack.addWidget(widget)

    def show_page(self, key: str, remember: bool = True) -> None:
        """Go to a page. *remember* is false when going back, so back is not
        itself a step to go back from."""
        current = self.current_page()
        if remember and current is not None and current != key:
            self._history.append(current)
            # A session's worth of navigation, not a lifetime's. The limit is
            # about not holding keys for pages that no longer exist.
            del self._history[:-30]
        self.stack.setCurrentIndex(self.pages[key])
        self.header.back_button.setEnabled(bool(self._history))
        # The window's own title bar already says Podlibre. Repeating it in the
        # header, directly underneath, reads as a mistake -- so the header says
        # which page you are on instead. The workflow page sets its own, to the
        # show and episode, and is left alone here.
        if key != "workflow":
            self.header.set_titles(self._page_titles.get(key, ""), "")
        # The sidebar should say where you are however you got there -- through
        # it, through the palette, through a step in the workflow, or back.
        # Highlighting only on a click meant it was usually wrong.
        self.sidebar.mark_current(key)
        # The workflow strip belongs to the workflow; it should not hang over
        # Preferences.
        self.top_bar.setVisible(key == "workflow" and bool(self.top_bar._rows))
        self.page_opened.emit(key)

    def current_page(self) -> str | None:
        """Which page is on show, by key."""
        index = self.stack.currentIndex()
        for key, at in self.pages.items():
            if at == index:
                return key
        return None

    def go_back(self) -> None:
        """Return to the last page that is still there.

        A page can disappear -- a plugin screen when its plugin is stopped --
        so anything that has gone is dropped rather than raising on the way
        back.
        """
        while self._history:
            key = self._history.pop()
            if key in self.pages:
                self.show_page(key, remember=False)
                return
        self.header.back_button.setEnabled(False)

    def _sidebar_remove(self, kind: str, payload) -> None:
        if kind == "bookmark":
            self.bookmark_removed.emit(payload)
        elif kind == "show":
            self.show_forgotten.emit(payload)

    def _sidebar_chosen(self, kind: str, payload) -> None:
        if kind == "bookmark" and payload is not None:
            self.bookmark_chosen.emit(payload)
            return
        if kind == "show" and payload is not None:
            self.show_requested.emit(payload)
            return
        # `show` is both a kind of entry and a page key, so an entry of that
        # kind carrying no payload -- the disabled "no show yet" row -- would
        # otherwise navigate to an empty show page.
        if kind == "show":
            return
        if kind in self.pages:
            self.show_page(kind)

    def build_main_menu(self) -> QMenu:
        """The application menu, under the button that has always said "Main
        menu" and until now went quietly to Preferences.

        Built fresh each time so it is in the current language and reflects
        what is actually available -- there is no workflow to edit when no
        episode is open.
        """
        menu = QMenu(self)
        for page, key, shortcut in (
                ("preferences", "menu.preferences", "Ctrl+,"),
                ("plugins", "menu.plugins", None),
                ("tasks", "menu.tasks", None)):
            action = menu.addAction(t(key))
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            action.setEnabled(page in self.pages)
            action.triggered.connect(lambda _checked=False, which=page:
                                     self.show_page(which))

        menu.addSeparator()
        editor = menu.addAction(t("menu.edit_workflow"))
        editor.setEnabled("workflow_editor" in self.pages
                          and self.current_episode is not None)
        editor.triggered.connect(
            lambda: self.show_page("workflow_editor"))

        menu.addSeparator()
        about = menu.addAction(t("menu.about"))
        about.triggered.connect(self.about_requested.emit)
        quit_action = menu.addAction(t("menu.quit"))
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(QApplication.instance().quit)

        return menu

    def open_main_menu(self) -> None:
        """Show it under the button that opens it."""
        menu = self.build_main_menu()
        menu.exec(self.header.menu_button.mapToGlobal(
            self.header.menu_button.rect().bottomLeft()))

    def open_palette(self) -> None:
        self.palette.open()
        self._centre_palette()

    def _centre_palette(self) -> None:
        self.palette.move(max(0, (self.width() - self.palette.width()) // 2), 70)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.palette.isVisible():
            self._centre_palette()

    # -- plugins -----------------------------------------------------------
    def mount_plugin_screen(self, key: str, title: str, widgets: list,
                            runner, translate=None) -> PluginScreen:
        """Give a plugin its screen and wire it to its process.

        The window builds the widgets and hands the user's input to the runner;
        the runner waits on a thread of its own, so pressing a button here never
        blocks a repaint. Nothing of the plugin runs in this process.
        """
        screen = PluginScreen(title, widgets, translate=translate)
        self.mount_page(key, screen)
        self._page_titles[key] = title

        screen.command_requested.connect(
            lambda command, values: self._run_plugin(runner, screen, command, values))
        runner.finished.connect(
            lambda command, result: self._plugin_answered(screen, command, result))
        runner.failed.connect(
            lambda command, message: screen.say(f"{command}: {message}"))
        runner.said.connect(screen.say)
        runner.progressed.connect(
            lambda done, total, _id, note: self._plugin_progress(
                screen, done, total, note))
        return screen

    @staticmethod
    def _run_plugin(runner, screen: PluginScreen, command: str, values: dict) -> None:
        screen.say(t("plugins.working"))
        # Only what the command's own signature wants: a screen's values carry
        # every field on it, and a plugin should not have to ignore the rest.
        runner.call(command, **{k: v for k, v in values.items() if v not in ("", None)})

    @staticmethod
    def _plugin_answered(screen: PluginScreen, command: str, result) -> None:
        """Show what came back. What it says is the plugin's to decide.

        A result key called `message` is written on the screen; everything else
        fills the widget of the same name. The window inventing a sentence out
        of the plugin's field names would be untranslatable and would mean the
        window knowing one plugin's payload.
        """
        screen.apply(result)
        if isinstance(result, dict) and result.get("message"):
            screen.say(str(result["message"]))
        else:
            screen.say("")

    def _plugin_progress(self, screen: PluginScreen, done: int, total: int,
                         note: str) -> None:
        for widget_id in screen._bars:                      # noqa: SLF001
            screen.set_progress(widget_id, done, total, note)
        self.set_status(f"{note}  —  {done}/{total}" if total else note)

    # -- what the window is told -------------------------------------------
    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def refresh_status(self) -> None:
        """Say what is running, because a bar claiming otherwise is a lie.

        It was written once at startup and never again, so it read "Nothing
        running" while two tasks were visibly running on the Tasks screen.
        """
        running = ([task for task in self.tasks.all() if task.state == RUNNING]
                   if self.tasks is not None else [])
        if not running:
            self.status.setText(t("status.nothing"))
        elif len(running) == 1:
            self.status.setText(running[0].note or running[0].title)
        else:
            self.status.setText(t("status.running", count=len(running)))

    def show_the_show(self, name: str, where: str, episodes: list,
                      author: str = "", description: str = "") -> None:
        """Land on the show itself, which is what opening a show should do."""
        self.current_episode = None
        self.header.bookmark_button.setEnabled(False)
        self._page_titles["show"] = name
        self.show_page_view.show_this(name, where, episodes, author, description)
        self.show_page("show")

    def show_no_episodes(self, show_name: str) -> None:
        """A show is open and has nothing in it yet."""
        self.current_episode = None
        self.header.bookmark_button.setEnabled(False)
        self.header.set_titles(show_name, t("workflow.no_episodes"))
        self.workflow_page.show_nothing_yet(show_name)
        self.show_page("workflow")

    def show_episode(self, title: str, subtitle: str, rows,
                     show_name: str = "", episode_id: int | None = None,
                     missing=None) -> None:
        # Remembered so that anything acting on "this episode" -- bookmarking
        # it, in the first instance -- knows which one is meant without being
        # told again.
        self.current_episode = episode_id
        self.header.bookmark_button.setEnabled(episode_id is not None)
        # The header says where you are; the page says what this is. Printing
        # the episode's name twice, one above the other, reads as a mistake.
        self.header.set_titles(show_name or "Podlibre", title)
        self.workflow_page.show_workflow(title, subtitle, rows, missing)
        self.top_bar.show_phases(rows)
        self.show_page("workflow")
