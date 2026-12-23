"""
The shell: header bar, sidebar, content, status bar.

What this file may and may not do is the whole architecture in one rule. It
draws, and it reads. It never runs plugin code, never makes a network request,
and never writes to the show file — the show store is the only writer, and the
owns, and so does everything slow.

Shape borrowed from GNOME: a header bar instead of a menu bar, a sidebar that
holds places rather than actions, boxed lists, and one accent used sparingly.
"""
from __future__ import annotations

from PySide6.QtCore import (QByteArray, QEasingCurve, QEvent, QPoint, QPointF,
                           QPropertyAnimation, QRectF, QSettings, QSize, Qt,
                           QTimer, Signal)
from PySide6.QtGui import (QColor, QFont, QIcon, QImageReader, QKeySequence,
                           QPainter, QPainterPath, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit,
                              QListWidget, QListWidgetItem, QMainWindow,
                              QMenu, QMessageBox, QProgressBar, QPushButton,
                              QScrollArea, QSizeGrip, QSizePolicy,
                              QSpacerItem,
                              QStackedWidget, QToolButton, QVBoxLayout,
                              QWidget)

from .. import workflow as W
from ..i18n import t
from . import icons
from ..commands import ANYWHERE, SUBSEQUENCE, Registry, score
from ..tasks import RUNNING
from .. import fields as F
from .. import log as L
from .fields_editor import FieldsEditor
from .player import COVER as PLAYER_COVER
from .player import Player
from .recents import GEOMETRY, LAST_PAGE
from .screens import (ErrorsPanel, HomeScreen, LogPanel, PILL,
                      PluginsScreen, SettingsScreen, ShowScreen, ShowsScreen,
                      TasksScreen, _clear, _label, _Lines, _state_mark)

#: One row of the workflow. Fixed, because a list of steps that jitters as its
#: labels change length is harder to read than one that does not.
ROW_HEIGHT = 42


def _menu(parent=None) -> QMenu:
    """A menu, drawn the way the rest of Podlibre is.

    The stylesheet gives it a card's rounded corners, and a window that
    paints its own ground fills those corners straight back in -- so the
    ground has to stop where the border does. That is the pair the window
    itself uses for its own corners, and it carries the same bargain: a
    desktop with nothing to composite with draws them black.

    Every menu Podlibre drops is made here. One left to Qt is a white box
    in a dark window, which is where this started.
    """
    menu = QMenu(parent)
    menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    # A square shadow under a rounded menu is worse than no shadow at all.
    menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
    return menu


class Chip(QWidget):
    """A step on the strip: its state's mark, and its name.

    A widget holding two labels rather than one label, because the mark is a
    pixmap and the name is words. A widget rather than a button for the
    reason it always was -- a button brings a frame, a focus ring and a
    press state nobody asked for, and these are clicked in one place and
    read in another.

    The cursor is the caller's business, set where `clicked` is connected: a
    chip that looks pressable and is not is the worst of both, which is what
    these were before they went anywhere.
    """

    clicked = Signal()

    def __init__(self, text: str, state: str, parent=None):
        super().__init__(parent)
        self.setObjectName("Chip")
        # Without this a plain QWidget paints nothing of its own, and the
        # stylesheet's ground is silently ignored.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # For the stylesheet: a step nothing can serve is drawn faded,
        # and the fading cannot live in the mark, which is a pixmap.
        self.setProperty("state", state)
        self._mark = _state_mark(state)
        self._mark.setObjectName("ChipMark")
        self._word = _label(text, "ChipWord")
        row = QHBoxLayout(self)
        # In the layout rather than as stylesheet padding: a plain widget's
        # children are laid out inside its contents rect, which padding on a
        # bare QWidget does not reliably move.
        row.setContentsMargins(9, 3, 11, 3)
        row.setSpacing(5)
        row.addWidget(self._mark)
        row.addWidget(self._word)

    def text(self) -> str:
        """What it says. The word, not the mark."""
        return self._word.text()

    def mouseReleaseEvent(self, event):
        """On release, not press: a press that leaves the widget is not a
        click anywhere else, and should not be one here."""
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
                event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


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


class Prompt(QLineEdit):
    """The one field: where you are, and what you want next.

    A browser's address bar does both of those jobs with one control, and
    the shape is worth borrowing whole. It says where you are until you type
    in it; what you type is a command, an episode, or -- once something can
    answer -- a question.

    It keeps what it was saying so that leaving it puts that back. A field
    left empty after an idle click would have thrown away the one thing the
    middle of the header is for.
    """

    #: Escape, or anything else that means "never mind".
    gave_up = Signal()
    #: An arrow key, for walking the list under it: +1 down, -1 up.
    stepped = Signal(int)
    #: Return.
    accepted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Prompt")
        self.setPlaceholderText(t("prompt.placeholder"))
        self.setClearButtonEnabled(False)
        #: What it says when nobody is typing: the trail, as one line.
        self._where = ""

    def say_where(self, where: str) -> None:
        """Where you are. Shown unless somebody is typing over it."""
        self._where = where
        self.setToolTip(where)
        if not self.hasFocus():
            self.setText(where)

    def restore(self) -> None:
        """Put back what it was saying, wherever the focus is."""
        self.setText(self._where)

    def focusInEvent(self, event):
        """Emptied: a field you have just clicked into is a field you are
        about to type in, and what it was saying is where you already are.

        The placeholder comes up in its place -- "Type a command, or ask"
        -- which is the offer, and the trail comes back by itself when the
        focus leaves. It selected the trail instead, and a selected line of
        text is something to read around rather than an invitation.
        """
        super().focusInEvent(event)
        self.clear()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.restore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.gave_up.emit()
            return
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.stepped.emit(1 if event.key() == Qt.Key.Key_Down else -1)
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accepted.emit()
            return
        super().keyPressEvent(event)


class WindowControls(QWidget):
    """Minimise, maximise and close, for a window that has no title bar.

    Podlibre draws one bar, not two: the system's title bar said the name
    of the application and nothing else, above a header that says where you
    are. Taking it away means drawing the three buttons it carried.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WindowControls")
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 0, 0, 0)
        # Far enough apart to read as three buttons now that each has a
        # ground of its own; two pixels was a gap between rounded squares.
        row.setSpacing(6)
        self.minimise = self._button("minimise", t("window.minimise"))
        self.maximise = self._button("maximise", t("window.maximise"))
        self.close = self._button("close", t("window.close"))
        for button in (self.minimise, self.maximise, self.close):
            row.addWidget(button)
        self.minimise.clicked.connect(lambda: self.window().showMinimized())
        self.maximise.clicked.connect(self.toggle_maximised)
        self.close.clicked.connect(lambda: self.window().close())

    def _button(self, name: str, tip: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName("WindowButton")
        button.setFixedSize(28, 28)
        button.setToolTip(tip)
        icons.apply(button, name, "text_dim")
        return button

    def toggle_maximised(self) -> None:
        """Out to the whole screen, or back to the size it was."""
        said = self.window()
        if said.isMaximized():
            said.showNormal()
        else:
            said.showMaximized()
        self.repaint_icons()

    def repaint_icons(self) -> None:
        """The middle button says what the next press does."""
        icons.apply(self.maximise,
                    "restore" if self.window().isMaximized() else "maximise",
                    "text_dim")
        icons.apply(self.minimise, "minimise", "text_dim")
        icons.apply(self.close, "close", "text_dim")


class HeaderBar(QWidget):
    """Where you are, how you got here, and what the window itself offers.

    A browser's shape, because it is the one every reader of this screen
    already knows: the ways through the work on the left -- the sidebar,
    back, forward, home, the pages you have been on -- what you are looking
    at in the middle, and what belongs to the application rather than to any
    podcast on the right.
    """

    sidebar_toggled = Signal()
    #: The strip of steps under the header: there, or put away.
    workflow_toggled = Signal()
    back_requested = Signal()
    forward_requested = Signal()
    home_requested = Signal()
    #: The button beside Back: "show me the pages I have been on." The window
    #: holds the history, so it is the one that makes the menu.
    history_requested = Signal()
    bookmark_requested = Signal()
    #: The list of them, which is a different question from making one.
    bookmarks_requested = Signal()
    settings_requested = Signal()
    #: The hamburger: what has no button of its own. The window makes the
    #: menu, because what is in it is what the window can do.
    menu_requested = Signal()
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
        #: Every button here, with the mark it carries, for `repaint_icons`.
        self._buttons: list = []
        #: And with the key its tip is read from, for `retranslate`.
        self._tips: list = []

        self.sidebar_button = self._tool(
            "sidebar", "header.sidebar", self.sidebar_toggled,
            keystroke="Ctrl+B", checkable=True)
        self.sidebar_button.setChecked(True)
        # Beside the sidebar's and built the same way: one says whether
        # the column is there and this says whether the strip is. The
        # strip used to carry its own handle, which said nothing about
        # what it would fold and disagreed with itself about which way
        # it went.
        self.workflow_button = self._tool(
            "ribbon", "header.workflow", self.workflow_toggled,
            keystroke="Ctrl+Shift+B", checkable=True)
        self.workflow_button.setChecked(True)
        # Disabled rather than hidden: a button that comes and goes moves the
        # ones beside it, and the title with them.
        self.back_button = self._tool("back", "header.back",
                                      self.back_requested, enabled=False)
        self.forward_button = self._tool("forward", "header.forward",
                                         self.forward_requested,
                                         enabled=False)
        self.home_button = self._tool("home", "header.home",
                                      self.home_requested)
        self.history_button = self._tool("history", "header.history",
                                         self.history_requested,
                                         enabled=False)

        #: The trail, as it was last set, so `trail()` can answer with it.
        self._parts: list = []
        self.prompt = Prompt()
        # The star inside the field, where both browsers put it: it acts on
        # what the field is showing, which is the page you are on.
        self.bookmark_action = self.prompt.addAction(
            QIcon(), QLineEdit.ActionPosition.TrailingPosition)
        self.bookmark_action.setToolTip(f"{t('header.bookmark')}  (Ctrl+D)")
        self.bookmark_action.setEnabled(False)
        self.bookmark_action.triggered.connect(self.bookmark_requested)

        self.bookmarks_button = self._tool("bookmarks", "nav.bookmarks",
                                           self.bookmarks_requested)
        self.settings_button = self._tool(
            "settings", "nav.settings", self.settings_requested,
            keystroke="Ctrl+,")
        self.menu_button = self._tool("menu", "header.menu",
                                      self.menu_requested)
        # The window's own, because there is no title bar to carry them.
        self.controls = WindowControls()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)
        for button in (self.sidebar_button, self.workflow_button,
                       self.back_button, self.forward_button,
                       self.home_button, self.history_button):
            layout.addWidget(button)
        layout.addWidget(self.prompt, 1)
        for button in (self.bookmarks_button, self.settings_button,
                       self.menu_button):
            layout.addWidget(button)
        layout.addWidget(self.controls)
        self.retranslate()
        self.repaint_icons()

    def mousePressEvent(self, event):
        """Press the bar where nothing else is, and the window moves.

        What a title bar did. `startSystemMove` hands the drag to the
        window manager, which is what makes snapping to an edge and the
        shadow under the window work -- a hand-rolled move does neither.
        A build where the handle is not there yet falls back to moving the
        window itself, so the one way to move it is never no way at all.
        """
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        handle = self.window().windowHandle()
        if handle is not None and handle.startSystemMove():
            return
        self._dragged_from = (event.globalPosition().toPoint()
                              - self.window().frameGeometry().topLeft())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """The fallback drag, for a platform that would not take the move."""
        if getattr(self, "_dragged_from", None) is not None:
            self.window().move(event.globalPosition().toPoint()
                               - self._dragged_from)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._dragged_from = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """What a double-click on a title bar does everywhere."""
        self.controls.toggle_maximised()

    def _tool(self, name: str, key: str, clicked, *, keystroke: str = "",
              checkable: bool = False,
              enabled: bool = True) -> QPushButton:
        """One of the small flat buttons this bar is made of.

        There are ten, which was ten copies of the same five lines. The
        mark and the key of the tip are remembered here rather than listed
        again further down, so a button added without either cannot be
        drawn blank or left in the language the window started in.
        """
        button = QPushButton()
        button.setProperty("variant", "flat")
        button.setFixedWidth(32)
        button.setCheckable(checkable)
        button.setEnabled(enabled)
        button.clicked.connect(clicked)
        self._buttons.append((button, name))
        self._tips.append((button, key, keystroke))
        return button

    def _say_what_they_do(self) -> None:
        """The tip on every button, and the keystroke where there is one.

        A tooltip set once at construction stays in the language the
        window started in; this is called again when that changes.
        """
        for button, key, keystroke in self._tips:
            said = t(key)
            button.setToolTip(f"{said}  ({keystroke})" if keystroke
                              else said)
            # What a screen reader says, which was the icon's name.
            button.setAccessibleName(said)

    def retranslate(self) -> None:
        """Every word this bar has: the tips, the star, the field."""
        self._say_what_they_do()
        self.bookmark_action.setToolTip(f"{t('header.bookmark')}  (Ctrl+D)")
        self.prompt.setPlaceholderText(t("prompt.placeholder"))

    def repaint_icons(self) -> None:
        """Redraw the icons, after a theme change or an enabling.

        Which ink is `icons.ink`'s business: a button that is off is drawn in
        the faint one, and Qt greys a disabled icon itself only when the icon
        offers a pixmap for that state -- these are built from a single one,
        so Forward with nowhere to go was drawn at full strength and looked
        merely unresponsive rather than unavailable.
        """
        for button, name in self._buttons:
            icons.apply(button, name)
        # The star is an action inside the field rather than a button beside
        # it, so it is drawn here by hand rather than by `apply`.
        self.bookmark_action.setIcon(icons.icon("bookmark", icons.ink()))
        self.controls.repaint_icons()

    def _switch(self, yes: bool, *buttons: QPushButton) -> None:
        """Switch buttons on or off.

        The ink follows by itself: every icon carries a faint pixmap for the
        disabled state, so a button that goes off is drawn as unavailable
        rather than merely unresponsive.
        """
        for button in buttons:
            button.setEnabled(yes)

    def allow_back(self, yes: bool) -> None:
        """Both ways back at once: one page, or the list of them."""
        self._switch(yes, self.back_button, self.history_button)

    def allow_forward(self, yes: bool) -> None:
        """Whether there is anywhere to go back to after going back."""
        self._switch(yes, self.forward_button)

    def allow_bookmark(self, yes: bool) -> None:
        """There is something to bookmark, or there is not."""
        self.bookmark_action.setEnabled(yes)

    def set_titles(self, title: str, subtitle: str = "") -> None:
        """One name, for a page that is not inside a show."""
        self.set_trail([title] if title else [], subtitle)

    def set_trail(self, parts, subtitle: str = "") -> None:
        """*parts* is the labels of the trail, outermost first.

        The whole path, in the field: *Ondes Courtes › Episodes › Le son du
        silence › Metadata*. It was a row of buttons, each one a way back up
        -- but back, up and the sidebar are all within reach of the same
        hand, and the field has one job to do here, which is to say where
        you are until you ask for something else.

        *subtitle* is what the page is in the middle of -- "1 of 13 steps
        done" -- which the page itself says under its own title. It is taken
        and dropped rather than refused, so that callers do not have to know
        which of the two places says it.
        """
        self._parts = list(parts)
        self.prompt.say_where(" \u203a ".join(self._parts))

    def trail(self) -> list:
        """What the field is saying, as the labels it was built from."""
        return list(self._parts)


def _cover(path: str, size: int, ratio: float) -> QPixmap:
    """A podcast's own cover, square, at *size* logical pixels.

    Read at the size it is drawn at rather than loaded whole and shrunk: a
    cover is a 3000-pixel JPEG and the sidebar draws it fifteen pixels
    across. A null pixmap when there is no readable image there, which is
    what tells the row to fall back to its mark.
    """
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    if not reader.canRead():
        return QPixmap()
    # The short edge to the box, then the middle of the long one: a cover
    # is square already, and one that is not is cropped rather than
    # squashed.
    whole = reader.size()
    if not whole.isValid() or whole.isEmpty():
        return QPixmap()
    box = int(size * ratio)
    scale = box / min(whole.width(), whole.height())
    reader.setScaledSize(QSize(max(1, round(whole.width() * scale)),
                               max(1, round(whole.height() * scale))))
    image = reader.read()
    if image.isNull():
        return QPixmap()

    drawn = QPixmap(box, box)
    drawn.setDevicePixelRatio(ratio)
    drawn.fill(Qt.GlobalColor.transparent)
    painter = QPainter(drawn)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    # A painter on a pixmap that has a device pixel ratio works in logical
    # pixels, and the image was read in device ones. Telling the image its
    # ratio is what makes the two agree: without it, on any screen worth
    # the name, every cover in Podlibre was its own top-left quarter blown
    # up to fill the square.
    image.setDevicePixelRatio(ratio)
    # The corners off, as a cover is drawn in every other listing, and by
    # the same proportion: the home page takes eight off an eighty-eight
    # pixel cover. Never less than two, which is what fifteen pixels in the
    # sidebar wants -- a proportional radius there does not show at all.
    corner = max(2.0, size * 8.0 / 88.0)
    rounded = QPainterPath()
    rounded.addRoundedRect(QRectF(0, 0, size, size), corner, corner)
    painter.setClipPath(rounded)
    # The short edge filled the box, so the long one hangs over: half of
    # the overhang each side is the middle of the picture.
    painter.drawImage(QPointF(-(image.width() / ratio - size) / 2,
                              -(image.height() / ratio - size) / 2), image)
    painter.end()
    return drawn


class _SidebarButton(QPushButton):
    """A sidebar entry: an icon, then a label that shortens when it must.

    QPushButton clips: a show called "Ondes Courtes" in a squeezed sidebar
    reads "Ondes Co", which looks like a bug rather than a shortening. The
    elision is painted, so text() still returns the whole name -- the tooltip,
    the tests and anything else asking still get what the show is called.

    The icon is painted here too, from the name in the `mark` property, rather
    than set with `setIcon`: the style draws an icon where it likes once the
    text is taken away from it, and an icon painted at the moment the row is
    drawn is in the row's own ink -- the accent's text colour on the row you
    are on, faint on a show whose folder has gone, and the right one again
    after a theme change, with nobody having to ask for a repaint.
    """

    #: Matches `padding: 7px 10px` on #Sidebar QPushButton in the stylesheet.
    PAD = 10

    #: Between the icon and the word.
    GAP = 8

    #: The podcast's own cover, drawn where the mark would be. ``None``
    #: for everything else in the sidebar, and for a podcast without one.
    #: Not a QPixmap here: one built at import time needs a QGuiApplication
    #: that does not exist yet, and asking for this module is how the tests
    #: and the packaging check start.
    _cover = None

    def set_cover(self, path: str) -> None:
        """Draw this entry with the podcast's cover, if there is one there.

        Scaled here rather than in `paintEvent`: the row is repainted on
        every hover, and decoding a JPEG per repaint is a stutter in the
        one column that is always on screen.
        """
        drawn = (_cover(path, icons.SIZE, self.devicePixelRatioF() or 2.0)
                 if path else None)
        # One spelling of "no cover", so that a path to a file that is not
        # an image and no path at all are the same case for the painting.
        self._cover = None if drawn is None or drawn.isNull() else drawn

    def minimumSizeHint(self) -> QSize:
        """The mark and the padding, never the name.

        QPushButton asks for room for the whole of its text, and the
        name of a podcast is as long as somebody made it: the sidebar is
        a column of a set width, and the name is painted elided to fit
        it. Asking for the words would set how narrow the window can be
        from inside a column that is never that wide.
        """
        return QSize(2 * self.PAD + icons.SIZE + self.GAP,
                     super().minimumSizeHint().height())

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
        mark = self.property("mark")
        if self._cover is not None:
            # The podcast itself, which is what its cover is for. No tint:
            # it is a picture rather than a glyph, and the row's ink has
            # nothing to say about it.
            painter.drawPixmap(
                room.left(),
                room.top() + (room.height() - icons.SIZE) // 2, self._cover)
            room.setLeft(room.left() + icons.SIZE + self.GAP)
        elif mark:
            drawn = icons.pixmap(mark, colour,
                                 ratio=self.devicePixelRatioF() or 2.0)
            painter.drawPixmap(
                room.left(),
                room.top() + (room.height() - icons.SIZE) // 2, drawn)
            room.setLeft(room.left() + icons.SIZE + self.GAP)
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
    """The podcasts, and nothing else.

    Episodes are deliberately absent: a show can have hundreds, and the
    command palette finds one faster than a tree ever will. So are Tasks, the
    Log and whatever is wrong: those are tabs on the drawer along the foot of
    the window, glanced at without leaving the work, and a sidebar entry for
    a drawer that is already on screen is the same button twice. Bookmarks
    have gone to the top corner, where a browser keeps them: down here they
    competed for height with the podcasts themselves.

    Plugins is not like any of those. It is a page, read rather than glanced
    at, and the foot of the sidebar is where somebody looks for it.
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

    def sizeHint(self) -> QSize:
        """The width it declares, not the width its contents would like.

        The collapse animates maximumWidth between this and zero, so the
        minimum stays at zero and this is what keeps it open at one size.
        """
        return QSize(self.WIDTH, super().sizeHint().height())

    def _heading(self, text: str, into) -> None:
        into.addWidget(_label(text.upper(), "SidebarHeading"))

    #: What each kind of entry is marked with. The library is a list, a show
    #: is a podcast, a bookmark is a bookmark: a mark per kind of row, so a
    #: sidebar of names is readable at a glance rather than read.
    MARKS = {"shows": "listing", "show": "microphone"}

    def _entry(self, text: str, kind: str, payload, into,
               removable: bool = False) -> QPushButton:
        button = _SidebarButton(text)
        button.setProperty("mark", self.MARKS.get(kind, ""))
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
        icons.apply(remove, "remove", "text_faint")
        remove.setToolTip(t("sidebar.remove_hint"))
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.clicked.connect(
            lambda: self.remove_requested.emit(kind, payload))
        into.addWidget(_SidebarRow(button, remove))
        return button

    def _offer_removal(self, button: QPushButton, kind: str, payload) -> None:
        """The same thing as the hover button, reachable from the keyboard.

        A control that only exists under a pointer cannot be reached by someone
        who does not use one, and this application is meant to be driveable
        without a mouse.
        """
        menu = _menu(button)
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

    def rebuild(self, shows: list, covers: dict | None = None) -> None:
        """*covers* is ``{path: where its cover is}``, for the rows to draw."""
        covers = covers or {}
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
            button.set_cover(covers.get(entry_or_none.path, ""))
            button.setContextMenuPolicy(
                Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(
                lambda _p, w=button, path=entry_or_none.path:
                    self._offer_removal(w, "show", path))

        # Without it the shows spread down the whole height, which reads as
        # a list that goes on rather than one that has ended.
        self._layout.addStretch(1)
        # Rebuilding wipes the highlight, so put it back where it was.
        self.mark_current(getattr(self, "_current", ""))


def _step_mark(name: str) -> QLabel:
    """A step's own glyph, for the row that offers it.

    Every activity names one and nothing drew them, so the workflow -- the
    screen Podlibre is built around -- was a wall of words. Quiet rather than
    black: the step's name and its state are what the row is saying, and the
    glyph is there to be recognised rather than read.

    Always a mark: a step that names no glyph of its own is drawn with the
    generic one, because a single blank in a column of marks reads as a step
    with something wrong with it. :attr:`podlibre.workflow.Activity.display_icon`
    is where that choice is made.
    """
    mark = _label("", "StepIcon")
    mark.setFixedWidth(icons.SIZE)
    icons.apply(mark, name, "text_dim")
    return mark


def _why_blocked(explain, step: str) -> str:
    """What to say about a step nothing installed can serve.

    *explain* is set by whoever loaded the plugins, because naming the
    plugin a step is waiting for means reading what is installed and what
    is switched off -- which is the launcher's business, not a widget's.
    Without it the state's own words are all there is to say.
    """
    if explain is None:
        return t("workflow.needs_plugin")
    return explain(step)


def _blocked_tip(explain, step: str) -> str:
    """The same reason, with what a click will do about it.

    On a tooltip and not in the box the click opens: there the two buttons
    say it, and a dialog that tells you to click is one you have clicked.
    """
    return f"{_why_blocked(explain, step)} {t('workflow.plugin_tip')}"


class WorkflowPage(QWidget):
    """An episode's home: the work, grouped by phase, with each step's state."""

    #: Takes a step id and says why nothing can serve it. Set by
    #: whoever loaded the plugins -- see `_why_blocked`.
    explain_block = None

    activity_chosen = Signal(str)
    #: The empty state's button. A show with no episodes in it is where a new
    #: show begins, and it used to be a dead end.
    episode_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 22, 26, 18)
        outer.setSpacing(4)

        self.title = _Lines("", "ScreenTitle")
        self.subtitle = _label("", "ScreenSubtitle", wrap=True)
        outer.addWidget(self.title)
        outer.addWidget(self.subtitle)
        outer.addSpacing(12)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body = QWidget()
        self._phases = QVBoxLayout(self._body)
        self._phases.setContentsMargins(0, 0, 0, 0)
        self._phases.setSpacing(8)
        self._scroll.setWidget(self._body)
        outer.addWidget(self._scroll, 1)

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
        icons.apply(button, "plus")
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
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, activity.id)
                if state == W.STATE_NEEDS_PLUGIN:
                    item.setToolTip(_blocked_tip(self.explain_block,
                                                 activity.id))
                elif state == W.STATE_NOT_READY:
                    # Saying what is missing, rather than only that something
                    # is: "not ready" with no reason is a slower way of no.
                    item.setToolTip(t("workflow.waiting_for",
                                      fields=", ".join(missing[activity.id])))
                listing.addItem(item)
                # Named, because the row now leads with the step's glyph and
                # "the first label in it" stopped being the step's name.
                name = _label(activity.display_title(t), "StepName")
                # The state first, the step's own glyph after it: the column
                # is read down the left edge, and how a step is going is what
                # is being read for. The word at the far end says the same
                # thing for anyone who does not know the marks yet.
                widget = _row(_state_mark(state),
                              _step_mark(activity.display_icon), name, None,
                              _label(t(PILL[state].key), "StateWord"),
                              margins=(12, 0, 10, 0))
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


class _Row(QWidget):
    """The strip's row of steps: as wide as its contents want, always.

    A scroll area that resizes its widget squeezes it to the viewport unless
    the widget says it has a minimum, so without this the eleven chips of a
    full workflow were cut to *Describe th* and *Publish loca* instead of the
    row scrolling sideways.

    Read on every layout rather than written once when the row is built: a
    chip's width is not settled until the stylesheet has reached it, and the
    size asked for before that is a few pixels short of the words.
    """

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        if layout is None:
            return super().minimumSizeHint()
        return QSize(layout.sizeHint().width(),
                     super().minimumSizeHint().height())


class _Seam(QWidget):
    """The join between a podcast's steps and the open episode's.

    Two hairlines the height of the row, rather than a mark among the
    words. It was a `\u00bb` set half again as large as the names around
    it, which is a lot of ink for a join -- and the tallest thing on the
    strip, so the strip was as tall as the punctuation.

    Two rather than one because one is a divider like any other, and this
    is the one place the row stops being about the same thing.

    Painted rather than built from two one-pixel frames. A frame is a
    whole number of *logical* pixels, and on a screen at 1.25x or 1.5x the
    two landed on different fractions of a device pixel and were rounded
    to different widths: one bar came out twice the other.
    """

    #: The air each side of the pair, and half of it between the two. A
    #: join wants room around it more than it wants weight: with the row's
    #: own spacing either side, the steps do not crowd it.
    SIDE = 8

    def __init__(self):
        super().__init__()
        self.setObjectName("BarLevel")
        self.setFixedWidth(2 * self.SIDE + self.SIDE // 2 + 2)
        self.setSizePolicy(QSizePolicy.Policy.Fixed,
                           QSizePolicy.Policy.Expanding)

    @classmethod
    def bars(cls, wide: int, tall: int, ratio: float) -> tuple:
        """Where the two bars go, in whole device pixels.

        Worked out apart from the painting so it can be checked at the
        ratios no test machine has a screen for.
        """
        hair = max(1, round(ratio))
        gap = max(hair, round(cls.SIDE / 2 * ratio))
        across, down = round(wide * ratio), round(tall * ratio)
        left = (across - 2 * hair - gap) // 2
        return ((left, 0, hair, down),
                (left + hair + gap, 0, hair, down))

    def paintEvent(self, event):
        from .theme import in_force

        painter = QPainter(self)
        ratio = self.devicePixelRatioF()
        # Into device pixels, where a bar can be a whole one.
        painter.scale(1 / ratio, 1 / ratio)
        # The faint text colour rather than the line colour: a join that
        # has to be looked for is not doing its job, and the lines a window
        # is divided up with are quieter than anything carrying a meaning.
        ink = QColor(in_force().colours["text_faint"])
        for bar in self.bars(self.width(), self.height(), ratio):
            painter.fillRect(*bar, ink)


class _Strip(QScrollArea):
    """The strip's window onto its row: it scrolls sideways, with no bar.

    The bar drew a line the width of the window under the chips, and with a
    row only a little wider than the window its handle was nearly that whole
    width -- a rule across the header, heavier than the steps above it.

    What it did is done two other ways instead: the wheel, forwarded here,
    and `WorkflowBar._reveal`, which brings the step you opened into view.
    """

    def wheelEvent(self, event):
        """A wheel over the strip moves it sideways, whichever way it turns.

        Qt sends a vertical wheel to the vertical scrollbar, which here has
        nothing to scroll, so without this the wheel did nothing at all.
        """
        moved = event.pixelDelta()
        by = moved.x() or moved.y()
        if not by:
            turned = event.angleDelta()
            by = turned.x() or turned.y()
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - by)
        event.accept()


class WorkflowBar(QWidget):
    """The workflow across the top: a chip for every step.

    Shaped like a browser's bookmark bar, which is the control it does the
    same job as -- the things you go to over and over, one line of marks and
    names, always there and never in the way. Each step carries its state's
    mark, so the whole of the work is readable without leaving the page you
    are on, and clicking one goes there.

    Phases are the headings between them rather than chips of their own.
    They group the steps and that is all they ever did: a chip for a phase
    was one click for "whichever step in here can be opened", which is a
    guess on the user's behalf that the steps themselves make unnecessary.

    The button in the header puts the whole strip away. The workflow's own
    menu stays here, because what it acts on is this workflow.

    Neither a title nor a way out: the strip is a row of steps you are in
    the middle of, which is what it looks like, and both levels are on it
    now -- so the arrow that went up out of one of them had nowhere left
    to go that the steps themselves did not.
    """

    #: Takes a step id and says why nothing can serve it. Set by
    #: whoever loaded the plugins -- see `_why_blocked`.
    explain_block = None

    #: The pencil: change the workflow itself.
    edit_requested = Signal()
    #: A step was clicked. Carries the activity id.
    step_chosen = Signal(str)
    #: A workflow was chosen from the strip's menu: the scope it was chosen
    #: at, and which workflow.
    workflow_chosen = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WorkflowBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rows = []
        #: The level inside the one above, when there is one: the open
        #: episode's steps, after the podcast's.
        self._inside = []
        #: The step of the upper level the lower one hangs off, drawn in
        #: brackets so the strip says which way it goes.
        self._through = ""
        #: Whether the user has put the strip away. Kept here because
        #: the strip also hides itself when it has no steps: without
        #: both answers in one place, a strip folded away came back by
        #: itself with the next podcast opened.
        self._folded = False
        #: The step whose page is on screen, emphasised on the strip.
        self._current = None
        #: The chip drawn for each step, by activity id, so the mark can move
        #: without the row being built again.
        self._chips: dict = {}

        # At the far end, away from the steps: it does not go anywhere in
        # this workflow, it says which workflow this is and opens the menu
        # of the others.
        #
        # The name with a chevron after it, which is what a drop-down looks
        # like everywhere -- and the name is worth saying: which workflow a
        # podcast is being made with was written nowhere on this screen.
        self._edit = QToolButton()
        self._edit.setObjectName("BarToggle")
        self._edit.setCursor(Qt.CursorShape.PointingHandCursor)
        self._edit.setMinimumHeight(22)
        self._edit.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        # Qt puts a button's icon before its text; right to left puts the
        # chevron after the name, where a drop-down's belongs.
        self._edit.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._edit.clicked.connect(self.open_workflow_menu)
        #: ``[(id, name), …]`` to choose from, and which is in use.
        self._choices: list = []
        self._chosen = ""
        self._scope = W.SCOPE_EPISODE

        # Expanded, this is every step of the workflow -- thirteen of them in
        # the shipped one, more with plugins. Laid out directly they squeeze
        # past their own minimum and overlap, so the strip scrolls sideways
        # instead and each chip keeps the width of its words.
        self._inner = _Row()
        self._strip = QHBoxLayout(self._inner)
        self._strip.setContentsMargins(0, 0, 0, 0)
        self._strip.setSpacing(6)

        self._scroll = _Strip()
        self._scroll.setWidget(self._inner)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        for policy in (self._scroll.setVerticalScrollBarPolicy,
                       self._scroll.setHorizontalScrollBarPolicy):
            policy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # The row and nothing else: with no bar under the chips there is no
        # bar to leave room for, and the header is that much shorter.
        self._scroll.setFixedHeight(self.ROW)

        # For the mouse with no wheel, and for the hand that cannot tell the
        # strip scrolls at all: an arrow at each end of the row, each there
        # only while there is something that way to reach.
        self._back = self._stepper("back", -1, "workflow.bar.back")
        self._ahead = self._stepper("forward", 1, "workflow.bar.ahead")
        moving = self._scroll.horizontalScrollBar()
        moving.valueChanged.connect(self._steppers)
        moving.rangeChanged.connect(self._steppers)

        self._outer = QHBoxLayout(self)
        self._outer.setContentsMargins(12, 6, 12, 6)
        self._outer.setSpacing(8)
        # Each at the end it moves towards: an arrow pointing back, at the
        # right-hand end, points off the strip at the workflow's name.
        self._outer.addWidget(self._back)
        self._outer.addWidget(self._scroll, 1)
        self._outer.addWidget(self._ahead)
        self._outer.addWidget(self._edit)
        self.retranslate()
        self._steppers()

    def _stepper(self, mark: str, way: int, said: str) -> QToolButton:
        """One of the two arrows. *way* is -1 back along the row, 1 on."""
        button = QToolButton()
        # The workflow's own button is drawn this way too: both are the
        # strip's furniture rather than anything to do with a step.
        button.setObjectName("BarToggle")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setProperty("mark", mark)
        button.setProperty("said", said)
        button.clicked.connect(lambda _checked=False: self._slide(way))
        return button

    def _stops(self) -> list:
        """Where each thing on the row begins, from the row's left edge.

        The same numbers the scrollbar counts in: its value is the part of
        the row left of the window, so setting it to one of these puts that
        step flush against the left-hand edge.
        """
        found = []
        for n in range(self._strip.count()):
            widget = self._strip.itemAt(n).widget()
            if widget is not None:
                found.append(widget.x())
        return sorted(found)

    def _slide(self, way: int) -> None:
        """Move on by exactly one step, not by a windowful.

        So that the row always begins with a whole step: a strip that opens
        on half a word reads as a strip that is broken, and a windowful at
        a time left a different word cut off at each end on every press.

        The far end is the exception, where the row is as far along as it
        goes and what is flush is its right-hand edge.
        """
        bar = self._scroll.horizontalScrollBar()
        at = bar.value()
        ahead = [x for x in self._stops()
                 if (x > at if way > 0 else x < at)]
        if not ahead:
            bar.setValue(bar.maximum() if way > 0 else bar.minimum())
            return
        bar.setValue(min(ahead) if way > 0 else max(ahead))

    def _steppers(self) -> None:
        """Each arrow is there while there is something that way, and gone
        when there is not: at the left-hand end there is no going back.

        Gone, but holding its place, while the strip scrolls at all. An
        arrow that gave its space back would widen the row, which lowers
        how far the row can be scrolled, which drags it back from the end
        it has just reached -- and then there is somewhere to go that way
        again, so the arrow returns. Pressing *on* at the last step would
        leave the strip short of the end, every time. The space an arrow
        holds reads as the margin the strip would want anyway; a row that
        shifts under the pointer does not.

        Both leave for good when the whole workflow fits, which is the one
        case where neither can be wanted again without the window moving.
        """
        bar = self._scroll.horizontalScrollBar()
        scrolls = bar.maximum() > bar.minimum()
        for button, further in ((self._back, bar.value() > bar.minimum()),
                                (self._ahead, bar.value() < bar.maximum())):
            policy = button.sizePolicy()
            if policy.retainSizeWhenHidden() != scrolls:
                policy.setRetainSizeWhenHidden(scrolls)
                button.setSizePolicy(policy)
            button.setVisible(scrolls and further)

    def fold(self, away: bool) -> None:
        """Put the strip away, or bring it back."""
        self._folded = away
        self._settle()

    def folded(self) -> bool:
        """Whether the user has put it away."""
        return self._folded

    def _settle(self) -> None:
        """There when it has steps and nobody has folded it away."""
        self.setVisible(self.has_steps() and not self._folded)

    #: How much of a workflow's name the button carries. A plugin may call
    #: its own anything at all, and the strip is not the place to find out.
    NAME = 110

    #: How tall the row of chips is. Fixed, because a scroll area asked to
    #: resize its widget takes whatever height it is given.
    ROW = 28

    def offer_workflows(self, choices, chosen: str, scope: str) -> None:
        """What this podcast could be made with, and what it is being made
        with now. *choices* is ``[(id, name), …]``."""
        self._choices = list(choices)
        self._chosen = chosen
        self._scope = scope
        # The application's own workflow is builtin and the same for
        # everybody: nothing to choose and nothing to edit.
        self._edit.setVisible(scope != W.SCOPE_APP)
        self.retranslate()

    def workflow_menu(self) -> QMenu:
        """Edit this workflow, then every workflow there is to use instead.

        Made rather than kept, like the window's own menu, so it says what
        is true now -- and so a test can read it without a menu opening on
        screen and waiting for a click that never comes.
        """
        menu = _menu(self)
        menu.addAction(t("menu.edit_workflow"), self.edit_requested.emit)
        if self._choices:
            menu.addSeparator()
            for workflow_id, name in self._choices:
                action = menu.addAction(name)
                action.setCheckable(True)
                action.setChecked(workflow_id == self._chosen)
                action.triggered.connect(
                    lambda _checked=False, which=workflow_id:
                        self.workflow_chosen.emit(self._scope, which))
        return menu

    def open_workflow_menu(self) -> None:
        """Drop that menu under the button that asked for it."""
        menu = self.workflow_menu()
        menu.exec(self._edit.mapToGlobal(QPoint(0, self._edit.height())))
        menu.deleteLater()

    def retranslate(self) -> None:
        for button in (self._back, self._ahead):
            icons.apply(button, button.property("mark"), "text_dim")
            moving = t(button.property("said"))
            button.setToolTip(moving)
            button.setAccessibleName(moving)
        said = t("workflow.bar.choose")
        icons.apply(self._edit, "down", "text_dim")
        name = dict(self._choices).get(self._chosen, "")
        self._edit.setText(self._edit.fontMetrics().elidedText(
            name, Qt.TextElideMode.ElideRight, self.NAME))
        self._edit.setToolTip(said)
        self._edit.setAccessibleName(said)

    def steps(self) -> list:
        """``[(phase, activity), …]``: everything the strip stands for.

        Both levels, in the order they are drawn. The one way of walking
        it: the nested shape `phase_progress` returns was taken apart by
        five loops in two classes, four of them with the same two lines
        of preamble.
        """
        return [(phase, activity)
                for rows in (self._rows, self._inside)
                for phase, _state, entries in rows
                for activity, _entry_state in entries]

    def innermost(self) -> list:
        """The steps of the deepest level drawn.

        What "the first step" means: with an episode open the strip also
        carries the podcast's steps, and the first of those is describing
        the podcast -- which is not what opening an episode asks for.
        """
        rows = self._inside or self._rows
        return [(phase, activity)
                for phase, _state, entries in rows
                for activity, _entry_state in entries]

    #: Whether the strip has anything to show. A strip with no steps in
    #: it is a band of empty space across the page people land on.
    def has_steps(self) -> bool:
        return bool(self._rows or self._inside)

    def show_phases(self, rows, inside=(), through: str = "") -> None:
        """Take the same rows the page below is drawn from.

        *inside* is the level inside this one -- the open episode's steps,
        when *rows* holds the podcast's -- drawn after a separator, so the
        whole of the work is on one strip. Making a podcast is working
        through its episodes, so where you are in one episode is half the
        picture and the strip used to show only ever one half.

        *through* names the step of this level that the one inside hangs
        off. It is drawn in brackets, because it is not a step you are in
        so much as the way you came.
        """
        self._rows = list(rows)
        self._inside = list(inside)
        self._through = through
        self._settle()
        self._draw()

    def mark_current(self, step: str | None) -> None:
        """Emphasise the step whose page the window is showing.

        The strip said how every step was going and nothing at all about
        which one you were in, so after opening one there was no way to read
        where you were from the one control whose job that is.
        """
        if step == self._current:
            return
        self._current = step
        # The two chips that changed, rather than all of them: the mark moves
        # on every page change, and rebuilding the row to move it destroys and
        # rebuilds every chip -- ten times the work of repolishing two.
        for name, chip in self._chips.items():
            wanted = name == step
            if chip.property("current") != wanted:
                chip.setProperty("current", wanted)
                chip.style().unpolish(chip)
                chip.style().polish(chip)
        self._reveal()

    #: How much of the strip to keep beyond the step brought into view, so
    #: it does not land against the edge looking like the last one there is.
    #: The arrows do not use it: they move from step to step.
    BESIDE = 40

    def _reveal(self) -> None:
        """Scroll the step the window is showing into view.

        Without a scrollbar this is the strip's own way of following the
        work: open a step from anywhere -- the sidebar, the strip's menu,
        the step before it -- and the row moves to it.
        """
        chip = self._chips.get(self._current)
        if chip is not None:
            self._scroll.ensureWidgetVisible(chip, self.BESIDE, 0)

    def _draw(self) -> None:
        _clear(self._strip)
        self._chips = {}

        for rows in (self._rows, self._inside):
            if rows is self._inside and rows:
                # Between the levels rather than around them: one strip
                # reads as one piece of work, and the seam says where the
                # podcast stops and the episode begins.
                self._strip.addWidget(_Seam())
            for _phase, _phase_state, entries in rows:
                for activity, state in entries:
                    chip = self._chip(activity, state)
                    self._chips[activity.id] = chip
                    self._strip.addWidget(chip)
        self._strip.addStretch(1)
        # Shown as they are added. A widget just reparented into a layout is
        # hidden until its parent is shown, and a layout skips hidden widgets
        # when it is asked how wide it would like to be -- so the row asked
        # for nothing at all, and the line below held it to nothing. Showing
        # a child of a hidden parent puts nothing on screen; it only stops
        # the row being measured as empty.
        for n in range(self._strip.count()):
            widget = self._strip.itemAt(n).widget()
            if widget is not None:
                widget.show()
        self._strip.activate()
        # Built from scratch, so the row is back at its left-hand end and
        # there may be more or less of it to reach than there was.
        self._reveal()
        self._steppers()

    def _chip(self, activity, state: str):
        said = activity.display_title(t)
        if activity.id == self._through and self._inside:
            said = f"({said})"
        chip = Chip(said, state)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        # A property rather than another object name: the chip keeps its
        # state's mark and the stylesheet adds the emphasis on top, so
        # "where I am" and "how it is going" stay two separate signals.
        chip.setProperty("current", activity.id == self._current)
        if state == W.STATE_NEEDS_PLUGIN:
            # What is in the way and what to do about it, rather than
            # "needs a plugin" and no way to find out which.
            chip.setToolTip(_blocked_tip(self.explain_block, activity.id))
        else:
            chip.setToolTip(f"{t(PILL[state].key)} — {t('workflow.bar.go')}")
        chip.clicked.connect(
            lambda step=activity.id: self.step_chosen.emit(step))
        # Its own width, never less: a chip squeezed below its text overlaps
        # the one beside it.
        chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return chip


class BottomPanel(QWidget):
    """The drawer along the foot of the window.

    What is running, what is wrong and what has been said are not places you
    go, they are things you glance at while you are somewhere else -- and as
    full screens they took the work away to show you a list. They live down
    here instead, under the work, opened and closed without leaving it.

    Plugins and Preferences are not among them. They are read and changed
    rather than glanced at, a third of a window is not enough for either,
    and a sidebar entry is where somebody looks for a settings screen: both
    are pages of their own.

    Its handle is the status line: the words along the bottom, the progress
    of whatever is running, and a button per tab. That is why the progress
    of a task has one home and not three -- the strip under a plugin's page
    and the bar at the foot of the window were the same number drawn twice,
    and the one on the Tasks list is the one with a Stop button beside it.
    """

    #: A tab was opened, or the drawer was closed. Carries the tab's key, or
    #: the empty string.
    opened = Signal(str)

    #: How tall the drawer is when it is open. A third of the window: enough
    #: for a list of tasks or a page of the log, not so much that the work
    #: disappears behind it.
    HEIGHT = 300

    #: The mark on each tab. A tab is a word in a row of words along the foot
    #: of the window, and words in the same type are found by reading; the
    #: mark is what is recognised. Anything else -- the Log, or a tab put
    #: there from outside -- gets the plain one.
    MARKS = {"tasks": "running", "errors": "warning", "player": "play"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("BottomPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._tabs: dict[str, QPushButton] = {}
        self._open = ""
        #: The tab it was last open on, so the keystroke that opens the
        #: drawer puts it back where it was rather than on the first tab.
        self._last = ""

        self.stack = QStackedWidget()
        self.stack.setFixedHeight(self.HEIGHT)
        self.stack.hide()

        # Cut to the room it has. A status line is whatever anybody put
        # in it -- a path, a message from a plugin -- and a label as wide
        # as its words made the window as wide as its words.
        self.status = _Lines(t("status.nothing"), "StatusBar")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(120)
        self.percent = _label("", "StatusBar")
        self.bar.hide()
        self.percent.hide()

        # The cross that shuts the drawer, shown only while there is a
        # drawer to shut. A tab is what opens one -- the row of them says
        # what is in there -- so a sign that opened "whichever was last"
        # was a second way in with nothing to say for itself.
        self._close = QToolButton()
        self._close.setObjectName("PanelTab")
        self._close.setAutoRaise(True)
        self._close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close.clicked.connect(self.close_panel)
        icons.apply(self._close, "close", "text_dim")

        self.handle = QWidget()
        self.handle.setObjectName("StatusStrip")
        self.handle.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._along = QHBoxLayout(self.handle)
        self._along.setContentsMargins(12, 5, 12, 5)
        self._along.setSpacing(8)
        self._along.addWidget(self.status, 1)
        self._along.addWidget(self.bar)
        self._along.addWidget(self.percent)
        # A window with no frame has no corner to pull, so it is given one.
        # The edges answer to a press as well, but a grip is the one that
        # can be seen.
        #
        # Pinned to the handle's corner rather than carried at the end of
        # its row: the row is inset twelve pixels from the window's edge and
        # five from its foot, which left the dots floating inside the corner
        # rather than sitting in it. The row is given the room anyway, so
        # the words never run under them.
        self._grip = _Grip(self.handle)
        self._room = QSpacerItem(self._grip.width(), 0,
                                 QSizePolicy.Policy.Fixed,
                                 QSizePolicy.Policy.Minimum)
        self.handle.installEventFilter(self)
        self._sign()

        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(0)
        self._column.addWidget(self.stack)
        self._arrange()

    def _arrange(self) -> None:
        """Put the handle where it belongs: on top of the drawer when it is
        open, at the foot of the window when it is shut.

        A tab belongs above what it opens. Shut, the handle is the bottom of
        the window and the tabs are a row along it; open, the same row left
        underneath the panel it had opened, so the eye went down past a page
        of tasks to find the word Tasks below it.

        The line the strip carries moves with it: above when the strip is
        the foot of the window, below when it is the lid of the drawer.
        """
        # `insertWidget` takes the handle out of whichever slot it is in,
        # so moving it is the whole of the rearrangement.
        self._column.insertWidget(0 if self._open else 1, self.handle)
        self.handle.setProperty("above", bool(self._open))
        self.handle.style().unpolish(self.handle)
        self.handle.style().polish(self.handle)

    def pull(self) -> None:
        """Open the drawer where it was last, or shut it.

        What the keystroke does. There is no button for it: a tab is what
        opens the drawer with the mouse, and each of them says what is
        behind it, which "whichever was last" cannot.
        """
        if self._open:
            self.close_panel()
        elif self._tabs:
            self.open_tab(self._last or next(iter(self._tabs)))

    def _sign(self) -> None:
        """Put the strip's own two controls back at the end of the row.

        Last whatever arrives after them: tabs are added as plugins turn
        up, and each of them would otherwise land to the right of the
        cross -- which is how the grip for resizing the window came to sit
        in the middle of the strip, with the tabs to the right of it.

        The cross is there while there is a drawer to shut. The grip is
        there while the strip is the foot of the window: with the drawer
        open the strip is its lid, and a corner to pull that is not in the
        corner is a corner to pull by mistake.
        """
        self._close.setVisible(bool(self._open))
        self._close.setToolTip(t("panel.hide"))
        self._grip.setVisible(not self._open)
        self._along.removeWidget(self._close)
        self._along.addWidget(self._close, 0, Qt.AlignmentFlag.AlignBottom)
        # The grip is not in the row, so the row is given its width back as
        # empty space -- and only while the grip is there to fill it.
        self._along.removeItem(self._room)
        if not self._open:
            self._along.addItem(self._room)
        self._place_grip()

    #: How far the grip sits from the window's two edges. The same both
    #: ways: a corner ornament nearer one edge than the other reads as a
    #: mistake rather than as a corner.
    GRIP_EDGE = 5

    def _place_grip(self) -> None:
        """In the window's own corner, which is the handle's corner while
        the handle is the foot of the window."""
        self._grip.move(
            self.handle.width() - self._grip.width() - self.GRIP_EDGE,
            self.handle.height() - self._grip.height() - self.GRIP_EDGE)
        self._grip.raise_()

    def eventFilter(self, watched, event):
        """The handle changed size, so the corner moved."""
        if watched is self.handle and event.type() == QEvent.Type.Resize:
            self._place_grip()
        return super().eventFilter(watched, event)

    def add_tab(self, key: str, title: str, widget: QWidget) -> None:
        """Put *widget* in the drawer, with a button on the handle."""
        if key in self._tabs:
            self.stack.removeWidget(self.stack.widget(
                self.stack.indexOf(self._page(key))))
        button = QPushButton(title)
        button.setObjectName("PanelTab")
        button.setProperty("variant", "flat")
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        icons.apply(button, self.MARKS.get(key, "file"), "text_dim")
        # Clicking the tab you are on closes the drawer: the same button
        # going both ways, like every other drawer handle.
        button.clicked.connect(
            lambda _checked=False, name=key:
                self.close_panel() if self._open == name else self.open_tab(name))
        self._along.addWidget(button)
        self._tabs[key] = button
        # The sign stays at the end of the row however many tabs arrive.
        self._sign()
        self.stack.addWidget(widget)
        widget.setProperty("panel_tab", key)

    def _page(self, key: str) -> QWidget | None:
        for at in range(self.stack.count()):
            if self.stack.widget(at).property("panel_tab") == key:
                return self.stack.widget(at)
        return None

    def open_tab(self, key: str) -> None:
        """Open the drawer on one tab."""
        page = self._page(key)
        if page is None:
            return
        self._open = self._last = key
        self.stack.setCurrentWidget(page)
        self.stack.show()
        self._arrange()
        for name, button in self._tabs.items():
            button.setChecked(name == key)
        self._sign()
        self.show_progress(self._running)
        self.opened.emit(key)

    def close_panel(self) -> None:
        """Shut the drawer, leaving the handle and its line."""
        self._open = ""
        self.stack.hide()
        self._arrange()
        for button in self._tabs.values():
            button.setChecked(False)
        self._sign()
        self.show_progress(self._running)
        self.opened.emit("")

    def current(self) -> str:
        """Which tab is open, or the empty string."""
        return self._open

    def tabs(self) -> tuple:
        """Every tab's key, in the order they were added."""
        return tuple(self._tabs)

    def set_title(self, key: str, title: str) -> None:
        """What one tab says. Not only the language: the Errors tab counts."""
        if key in self._tabs:
            self._tabs[key].setText(title)

    def retranslate(self, titles: dict) -> None:
        for key, title in titles.items():
            self.set_title(key, title)
        self._sign()

    #: What was running when the progress was last drawn. Kept so that
    #: opening and closing the drawer can redraw it without being told again.
    _running: list = []

    def show_progress(self, running) -> None:
        """How far the work has got: a bar and a number on the handle.

        Not while the tasks themselves are on show -- each of them carries
        its own bar there, and the same number twice on one screen is the
        thing this panel exists to stop.
        """
        self._running = list(running or [])
        percents = [task.percent for task in self._running]
        # Every one of them measured, or none of the numbers mean anything:
        # the mean of the two that can be counted is not how far three tasks
        # have got.
        sure = bool(percents) and all(p is not None for p in percents)
        percent = round(sum(percents) / len(percents)) if sure else 0
        here = bool(self._running) and self._open != "tasks"
        self.bar.setVisible(here)
        self.percent.setVisible(here and sure)
        self.percent.setText(t("tasks.percent", percent=percent) if sure else "")
        if not here:
            return
        if sure:
            self.bar.setRange(0, 100)
            self.bar.setValue(percent)
        else:
            # Sweeping, which is what Qt draws for a range of nought to nought.
            self.bar.setRange(0, 0)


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
    """``92000`` as ``1:32``: a bookmark's moment, in milliseconds."""
    return F.spoken(max(at_ms, 0) // 1000)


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


class BookmarkList(QFrame):
    """The bookmarks, in a list under the button that opens them.

    They were pinned down the sidebar, where they competed for height with
    the podcasts and pushed the one page-level control -- Plugins -- out of
    sight on a short window. A browser keeps them in the top corner, out of
    the way until they are wanted, and so does this.

    A list rather than a menu: a bookmark is a name, the episode it points
    into and the moment inside it, which is more than a menu row can carry
    -- and removing one needs somewhere to put the control, which a menu of
    actions has not got.
    """

    chosen = Signal(int)
    remove_requested = Signal(int)

    #: Carried on each row, so the buttons know which bookmark is which.
    PAYLOAD = Qt.ItemDataRole.UserRole

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("BookmarkList")
        self.setFixedWidth(320)

        self._list = QListWidget()
        self._list.setObjectName("BookmarkRows")
        self._list.setFrameShape(QFrame.Shape.NoFrame)
        self._list.itemActivated.connect(self._open)
        self._list.itemClicked.connect(self._open)
        self._list.currentItemChanged.connect(
            lambda current, _was: self._forget.setEnabled(
                current is not None
                and current.data(self.PAYLOAD) is not None))

        self._forget = QPushButton(t("bookmark.remove"))
        self._forget.setEnabled(False)
        icons.apply(self._forget, "remove")
        self._forget.clicked.connect(self._remove)

        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        column.setSpacing(6)
        column.addWidget(self._list)
        column.addWidget(self._forget)

    def fill(self, bookmarks) -> None:
        """Draw the list. An empty one says so rather than being an empty box."""
        self._list.clear()
        self._forget.setEnabled(False)
        for bookmark in bookmarks:
            # The episode it points into, and the moment if it has one: a
            # list of labels alone stops meaning anything after a dozen.
            where = bookmark.episode_title
            if bookmark.at_ms is not None:
                where = f"{where} \u00b7 {_timecode(bookmark.at_ms)}"
            item = QListWidgetItem(bookmark.label)
            item.setData(self.PAYLOAD, bookmark.id)
            item.setToolTip(f"{bookmark.label}\n{where}")
            icons.mark_item(item, "bookmark", "text_dim")
            self._list.addItem(item)
        if not bookmarks:
            empty = QListWidgetItem(t("nav.no_bookmarks"))
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self._list.addItem(empty)
        rows = max(1, min(self._list.count(), 8))
        self._list.setFixedHeight(rows * 26 + 8)

    def open_under(self, button) -> None:
        """Drop it from the button that asked for it, right edge aligned.

        From the right, because the button is in the right corner and a
        popup hung from its left edge would run off the window.
        """
        corner = button.mapToGlobal(button.rect().bottomRight())
        self.move(corner.x() - self.width(), corner.y() + 4)
        self.show()
        self._list.setFocus()

    def _open(self, item) -> None:
        payload = item.data(self.PAYLOAD)
        if payload is not None:
            self.hide()
            self.chosen.emit(payload)

    def _remove(self) -> None:
        item = self._list.currentItem()
        payload = item.data(self.PAYLOAD) if item is not None else None
        if payload is not None:
            self.hide()
            self.remove_requested.emit(payload)


class CommandPalette(QFrame):
    """What the Prompt finds: commands, then episodes, under the field.

    It had a field of its own and opened over the middle of the window. The
    header has one field now, which is where somebody types, so this is the
    list alone -- shown under the Prompt, filled from what is typed there,
    and walked with the arrow keys from the same place.

    It knows nothing about shows: episodes arrive through ``find_episodes``, a
    callable the launcher sets when a show is open and leaves unset when one is
    not. That is what keeps a palette out of the business of opening files.
    """

    episode_chosen = Signal(int)
    #: A podcast in the library was chosen. Carries its folder.
    show_chosen = Signal(str)
    #: It has gone: nothing was chosen, or something was and is being done.
    closed = Signal()
    #: What was typed is a question. Carries it.
    asked = Signal(str)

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
    #: Room for an answer, which is sentences rather than a line.
    ANSWER_HEIGHT = 90
    #: Of those, at most this many episodes and this many podcasts, and never
    #: fewer than this many commands. Without a share each, a shell with eight
    #: commands in it pushes every episode below the fold, and the feature may
    #: as well not be there.
    MAX_EPISODES = 4
    MAX_SHOWS = 4
    MIN_COMMANDS = 3

    def __init__(self, registry: Registry, parent=None):
        super().__init__(parent)
        self.setObjectName("Palette")
        self.registry = registry
        self._scope = ANYWHERE
        #: Set by whoever opens a show. Takes the query, returns episodes.
        self.find_episodes = None
        #: Set by the launcher, which has the library. Takes the query,
        #: returns `[(name, folder), …]`. The field is where somebody with
        #: twenty podcasts opens one by typing its name.
        self.find_shows = None
        #: Whether anything can answer a question. Set by the window, which
        #: is told by whoever loaded the plugins.
        self.can_ask = False
        self.setFixedWidth(520)

        self.results = QListWidget()
        self.results.setFrameShape(QFrame.Shape.NoFrame)
        self.results.itemActivated.connect(lambda _: self.accept())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        layout.addWidget(self.results)
        self.hide()

    def open(self, scope: str = ANYWHERE) -> None:
        """Show the list, with everything in it. The field has the focus."""
        self._scope = scope
        self.refresh("")
        self.show()
        self.raise_()

    def step(self, delta: int) -> None:
        """Walk it from outside, which is where the keystrokes arrive."""
        self._step(delta)

    def close_up(self) -> None:
        """Put it away. Said once here so every way out does the same."""
        self.hide()
        self.closed.emit()

    def refresh(self, query: str = "") -> None:
        self.results.clear()

        # What the library and the open podcast hold first, because what is
        # left of the list is what the commands may have.
        episodes = self._episodes(query)[:self.MAX_EPISODES]
        shows = self._shows(query)[:self.MAX_SHOWS]
        found = [group for group in (shows, episodes) if group]
        room = (self.VISIBLE_ENTRIES - len(episodes) - len(shows)
                - 2 * len(found))
        commands = self.registry.search(query, self._scope,
                                        limit=max(room, self.MIN_COMMANDS))

        def draw_commands() -> None:
            for command in commands:
                where = f"      ·  {command.where}" if command.where else ""
                # The keystroke, where there is one. A shortcut nobody is told
                # about is a shortcut nobody uses, and the palette is where
                # people look: this is how they learn to stop needing it.
                key = f"      {command.shortcut}" if command.shortcut else ""
                self._row(command.title + where + key, command.id, "command")

        def draw_shows() -> None:
            for name, folder in shows:
                self._row(name, folder, "show")

        def draw_episodes() -> None:
            for episode in episodes:
                self._row(episode.title, episode.id, "episode")

        # Best answer first, group by group. Drawn in a fixed order, the
        # podcast called *Les Pieds sur Terre* sat under five commands
        # with those letters scattered through them.
        groups = [(self._best(query, [c.title for c in commands]),
                   t("palette.commands"), draw_commands, commands),
                  (self._best(query, [name for name, _f in shows]),
                   t("palette.shows"), draw_shows, shows),
                  (self._best(query, [e.title for e in episodes]),
                   t("palette.episodes"), draw_episodes, episodes)]
        best = min((rank for rank, _h, _d, held in groups if held),
                   default=SUBSEQUENCE * 2)
        # A group whose letters are merely scattered through it goes, when
        # another holds them as they were typed: the same rule the commands
        # are filtered by, applied across the groups as well.
        drawing = [group for group in sorted(groups, key=lambda g: g[0])
                   if group[3] and not group[0] >= SUBSEQUENCE > best]
        # Headings only once there is more than one kind of thing in the
        # list: a single heading over a single group is noise.
        for _rank, heading, draw, _held in drawing:
            if len(drawing) > 1:
                self._heading(heading)
            draw()

        # Last, under whatever matched: the question is what to do with a
        # line that is none of the things above it. Offered even when
        # something did match -- "chapters" is a command and a fair
        # question -- but never for an empty field, which is nothing to ask.
        if query.strip():
            self._offer_to_ask(query)
        self._select_first()
        self._fit()
        self.adjustSize()

    def _offer_to_ask(self, query: str) -> None:
        """A row for asking, or a word about what would make it work.

        A feature nobody can find is a feature nobody enables: saying that
        a plugin would answer this is how somebody learns there is one to
        install. It cannot be chosen, so it is never in the way.
        """
        if self.can_ask:
            self._row(t("prompt.ask", question=query), query, "question")
            return
        item = QListWidgetItem(t("prompt.nothing_answers"))
        item.setData(self.PAYLOAD, None)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setSizeHint(QSize(0, self.ENTRY_HEIGHT))
        self.results.addItem(item)

    def show_answer(self, said: str) -> None:
        """Put an answer where the list was.

        In the list rather than in a window of its own: it is the answer to
        what is in the field, and the field is where it was asked.
        """
        self.results.clear()
        item = QListWidgetItem(said)
        item.setData(self.PAYLOAD, None)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setSizeHint(QSize(0, max(self.ENTRY_HEIGHT,
                                      self.ANSWER_HEIGHT)))
        self.results.addItem(item)
        self.show()
        self.raise_()
        self._fit()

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

    @staticmethod
    def _best(query: str, said) -> int:
        """How well the best of *said* answers *query*. Lower is better.

        The matcher the commands are ranked by, so a podcast's name and a
        command are compared on the same scale rather than by which group
        happens to be drawn first.
        """
        ranks = [rank for rank in (score(one, query) for one in said)
                 if rank is not None]
        return min(ranks) if ranks else SUBSEQUENCE * 2

    def _episodes(self, query: str) -> list:
        if self.find_episodes is None:
            return []
        try:
            return list(self.find_episodes(query))
        except Exception:                                   # noqa: BLE001
            # A palette that will not open because the show file is busy is
            # worse than a palette with no episodes in it.
            return []

    def _shows(self, query: str) -> list:
        """The podcasts whose names answer *query*, best first."""
        if self.find_shows is None:
            return []
        try:
            return list(self.find_shows(query))
        except Exception:                                   # noqa: BLE001
            # The same reason as above: a library file somebody has edited
            # by hand should not be a field that will not open.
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
            self.close_up()
            return
        if item.data(self.KIND) == "question":
            # Left open: the answer goes where this list is.
            self.asked.emit(item.data(self.PAYLOAD))
            return
        self.close_up()
        kind = item.data(self.KIND)
        if kind == "episode":
            self.episode_chosen.emit(item.data(self.PAYLOAD))
        elif kind == "show":
            self.show_chosen.emit(item.data(self.PAYLOAD))
        else:
            self.registry.run(item.data(self.PAYLOAD))

    def keyPressEvent(self, event):
        """Only for a click that put the focus in the list itself: the
        keystrokes that matter arrive at the field and are sent here."""
        if event.key() == Qt.Key.Key_Escape:
            self.close_up()
            return
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self._step(1 if event.key() == Qt.Key.Key_Down else -1)
            return
        super().keyPressEvent(event)


class _Grip(QSizeGrip):
    """The corner to pull the window bigger by.

    Qt's own is three diagonal scratches drawn by the style: ink the theme
    never chose, in a corner the window has just cut round. These are six
    dots in the faint text colour, lit a shade brighter while the pointer is
    on them, and painted rather than clipped so they keep their edges on a
    screen at any scale.

    A `QSizeGrip` still, because the resizing underneath it is the window
    manager's and worth nothing of ours.
    """

    #: A triangle three deep, the gap between the centres, and how big a dot
    #: is. Three along the bottom, then two, then one: the shape every grip
    #: has had since the first one, without the scratches.
    DEEP = 3
    STEP = 5
    DOT = 1.6
    #: Clear of the widget's own edge, so no dot is half a dot.
    INSET = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        side = self.INSET + self.DEEP * self.STEP
        self.setFixedSize(side, side)
        self._lit = False

    def enterEvent(self, event):
        super().enterEvent(event)
        self._lit = True
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._lit = False
        self.update()

    def ink(self) -> QColor:
        """The quietest mark the theme has, and a step up under the pointer.

        The line colour rather than the faint text colour: this is a handle
        and not a thing to read, and text ink in the corner of every window
        was a smudge the eye kept going back to. It still shows in both
        themes -- the line is darker than the strip in the light one and
        lighter in the dark one.
        """
        from .theme import in_force

        colours = in_force().colours
        return QColor(colours["text_faint" if self._lit else "line"])

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.ink())
        right = self.width() - self.INSET - self.DOT
        bottom = self.height() - self.INSET - self.DOT
        for row in range(self.DEEP):
            for column in range(self.DEEP - row):
                painter.drawEllipse(
                    QPointF(right - column * self.STEP,
                            bottom - row * self.STEP), self.DOT, self.DOT)


class _Corners(QWidget):
    """The window's rounded corners, rubbed out rather than masked, and the
    thin line that runs round its edge.

    A widget mask is one bit per pixel, so a cut corner is a staircase. This
    sits over everything and erases what falls outside the rounded rectangle
    with antialiasing on, so the edge keeps the half-covered pixels that
    make it look like a curve -- and the window is translucent underneath,
    so what is erased shows the desktop.

    Qt repaints every widget touching a dirty region from the bottom up, so
    this one is painted after whatever was redrawn beneath it and the
    corners survive a hover, a theme change or a page.
    """

    def __init__(self, radius: int, parent=None):
        super().__init__(parent)
        self._radius = radius
        # It lies over the whole window: it must take no click, and it must
        # not fill itself before erasing, or it would erase its own paint.
        for attribute in (Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                          Qt.WidgetAttribute.WA_NoSystemBackground,
                          Qt.WidgetAttribute.WA_TranslucentBackground):
            self.setAttribute(attribute, True)

    def wedges(self) -> QPainterPath:
        """What is outside the rounded rectangle: the four corner wedges."""
        whole = QPainterPath()
        whole.addRect(QRectF(self.rect()))
        rounded = QPainterPath()
        rounded.addRoundedRect(QRectF(self.rect()), self._radius,
                               self._radius)
        return whole.subtracted(rounded)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Erasing, not painting: the colour is thrown away and the coverage
        # is kept, which is what takes the alpha of a half-covered pixel
        # half way down rather than all the way.
        painter.setCompositionMode(
            QPainter.CompositionMode.CompositionMode_DestinationOut)
        painter.fillPath(self.wedges(), Qt.GlobalColor.black)
        # And the edge itself: a frameless window on a ground of its own
        # colour is otherwise a window nobody can see the end of. Half a
        # pixel in, so the line fills one row of pixels instead of two.
        painter.setCompositionMode(
            QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setPen(QColor(icons.ink(token="line")))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(
            QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
            self._radius, self._radius)


class MainWindow(QMainWindow):
    """Podlibre's window.

    Holds a registry of commands and a stack of screens. Everything it shows is
    read from the model; everything slow it starts becomes a task.
    """

    #: Takes a step id and says why nothing can serve it. Set by whoever
    #: loaded the plugins -- see `_why_blocked`. The strip and the workflow
    #: page have their own, for their tooltips; this one is for the box
    #: that opens when such a step is clicked.
    explain_block = None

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
    #: "Leave the episode for the podcast it belongs to." The window can go to
    #: the podcast's page by itself; working out the podcast's own workflow is
    #: read from the show, so whoever opened the show draws the strip again.
    up_requested = Signal()
    #: "Open this show's folder in the file manager."
    folder_requested = Signal()
    #: A show was removed from the sidebar. Carries its path. It leaves the
    #: library; the folder on disk is never touched.
    show_forgotten = Signal(str)
    #: A bookmark's own menu. Carries its id.
    bookmark_removed = Signal(int)
    #: A task started, reported progress or finished. Emitted rather than
    #: called, because the task registry tells its listeners on whichever
    #: thread moved the task: the queue behind a signal is what gets the
    #: redraw back onto the thread that draws.
    task_moved = Signal()
    #: Work handed over from another thread, to run on this one. Carries the
    #: callable. A signal rather than a call because that is what crosses a
    #: thread in Qt: emitted from a worker it is queued, emitted from here it
    #: runs at once.
    _hand_over = Signal(object)
    #: A line for the status bar. A plugin says things from the thread its
    #: work runs on, so the words travel by signal rather than by writing the
    #: label where they are said: the writing happens on the thread that
    #: draws, and in the order the work said them.
    status_said = Signal(str)

    #: What a first run opens at, before the screen has its say.
    WANTED = (1100, 720)

    def __init__(self, registry: Registry | None = None, *, library=None,
                 tasks=None, find_cover=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Podlibre")
        #: Kept rather than made each time: `QSettings()` reads the file
        #: when it is built, and where you are is written on every move.
        self._settings = QSettings()
        # One bar, not two. The system's title bar said the name of the
        # application above a header that says where you are, which is a
        # row of pixels spent on something already written in the task
        # switcher. The header carries the window's own buttons instead,
        # and `startSystemMove` hands dragging back to the window manager.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        # So that the corners cut away by `round_the_corners` show the
        # desktop rather than a square of the window's own colour.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._open_at_remembered()
        self.registry = registry or Registry()
        self._serving: dict[str, str] = {}
        #: Set by the launcher: how to build the shell's commands again after
        #: the language changes.
        self.rebuild_commands = None
        #: Activities declared by the loaded plugins, for the registry.
        self._activities: list = []
        #: Workflows the loaded plugins offer, for the show to choose from.
        self._workflows: list = []
        #: Which language the window is in, for the plugins that are told.
        self.language = "en"
        #: Set by the launcher: what the project has to say about
        #: this build, and the thread that goes and asks. Held here
        #: so it outlives the call that made it.
        self.notice = None
        #: The pluggy manager, set by the launcher once plugins are loaded.
        #: Plugins do not import one another; this is how they hear each other.
        self.plugin_manager = None
        #: The open show, set by the launcher. A workflow belongs to a podcast,
        #: so the editor needs to know which one is in hand.
        self.current_show = None
        #: The widget that rubs the corners out, made with the central widget.
        self._corners = None
        #: Whether the settings have been forgotten in this session, after
        #: which this window writes nothing of its own back.
        self._forgotten = False
        #: A size asked for that the window manager has yet to agree to.
        self._insisting = None
        #: What the header says for each page. Filled for the shell's own
        #: pages at the end of __init__, and by mount_plugin_screen for others.
        self._page_titles: dict[str, str] = {}
        #: Set by whoever opens a show: given a step's id, says whether it
        #: may run now, and tells the user why not when it may not. Left
        #: unset, every step may run.
        self.may_run = None
        #: Set by whoever opens a show; returns its bookmarks. Left unset when
        #: no show is open, which is why the sidebar can draw before one is.
        self.find_bookmarks = None
        #: Where a podcast's cover is, by its folder. Reading a show file
        #: is not the window's work, so the launcher passes this in -- at
        #: construction, because the sidebar is first drawn from in here.
        self.find_cover = find_cover
        #: Set by the launcher: what the home page has been asked to keep,
        #: in what order, and what has been taken off it. `None` in a window
        #: built without one, and then the home page is the library's own
        #: order.
        self.recents = None
        #: Set by whoever loads the plugins: takes a question, gives an
        #: answer, and may take its time. ``None`` when nothing can answer,
        #: which is what the Prompt says rather than hiding the offer.
        self.ask_the_assistant = None
        #: The episode on screen, or ``None``. Set by :meth:`show_episode`.
        self._current_episode: int | None = None
        #: The open podcast's name, and the open episode's: the first two
        #: crumbs of every trail inside a podcast. Written by
        #: :meth:`name_the_show` and :meth:`set_open_episode`.
        self._show_name = ""
        self._episode_title = ""
        #: How the episode is getting on, under the trail. The page itself
        #: says what the episode is, so this says something else.
        self._episode_note = ""
        #: Page keys, oldest first. What the back button walks.
        #: Where you have been: ``(page key, what the trail said)``. The
        #: words are kept rather than worked out again, because the trail of
        #: a page depends on which episode was open at the time and that is
        #: not recoverable afterwards.
        self._history: list[tuple[str, str]] = []
        #: Where you were before going back, in the order you left them. A
        #: new move from anywhere abandons it, the way a browser does: the
        #: pages ahead of you are only the ones you walked back through.
        self._forward: list[tuple[str, str]] = []
        #: The step whose page is open, if a step opened it.
        self._step_here = ""
        self.library = library
        self.tasks = tasks

        self.header = HeaderBar()
        self.sidebar = Sidebar()
        self.stack = QStackedWidget()
        self.stack.setObjectName("Content")
        self.stack.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.palette = CommandPalette(self.registry, self)

        self.workflow_page = WorkflowPage()
        self.top_bar = WorkflowBar()
        # The widget, not its index on the stack: removing one page shifts
        # every index after it, and keeping indices meant remapping the whole
        # dict on every removal and getting it wrong when that was forgotten.
        self.pages: dict[str, QWidget] = {}
        self._add_page("workflow", self.workflow_page)

        self.home_page = HomeScreen()
        # The window knows the library -- the sidebar is drawn from it -- so
        # the tiles are drawn from the same place rather than from whoever
        # happens to build the window.
        if library is not None:
            self.home_page.shows_from = library.all
        self._add_page("home", self.home_page)
        # One show: its episodes and what it holds. Between the library of
        # shows and an episode's workflow, which is where it was missing.
        self.show_page_view = ShowScreen()
        self._add_page("show", self.show_page_view)
        self.shows_page = ShowsScreen(library) if library is not None else None
        #: The shell's own steps that open a dialog rather than a page.
        #: `SHELL_PAGES` answers which door a step opens when the door is a
        #: page; a step with neither needs a plugin. Making a podcast is on
        #: the strip like every other step, and what it opens is a dialog.
        self._shell_doors = ({"create_show": self.shows_page.create,
                              "add_show": self.shows_page.add_existing}
                             if self.shows_page is not None else {})
        if self.shows_page is not None:
            self._add_page("shows", self.shows_page)
        self.panel = BottomPanel()
        self.tasks_page = TasksScreen(tasks) if tasks is not None else None
        if self.tasks_page is not None:
            self.panel.add_tab("tasks", t("nav.tasks"), self.tasks_page)
        # Built here because the launcher fills it, shown as a section of
        # Settings: a card per plugin, each with what it provides, what it
        # waits for and what it may touch, is a screen to read -- and what
        # is plugged in is a setting, not a place in the podcast.
        self.plugins_page = PluginsScreen()
        self.settings_page = SettingsScreen([("nav.plugins", self.plugins_page)])
        self._add_page("settings", self.settings_page)
        # What is wrong right now, in one place: the fields a feed cannot be
        # published without, the plugins that would not load, the work that
        # failed. It was a window of its own, which the file chooser for the
        # artwork hid behind the main window and left the user looking at a
        # list that had gone.
        self.errors_page = ErrorsPanel(tasks)
        self.panel.add_tab("errors", t("nav.errors"), self.errors_page)
        self.errors_page.changed.connect(self._count_trouble)
        # Everything the application has said, which is what somebody
        # reporting a problem is asked for and had no way to give.
        self.log_page = LogPanel()
        self.panel.add_tab("log", t("nav.log"), self.log_page)
        # Where an episode plays. In the drawer because listening is done
        # while you are somewhere else -- reading the transcript, filling in
        # the metadata -- and a page of its own would take the work away.
        self.player = Player()
        self.panel.add_tab("player", t("nav.player"), self.player)
        for panel in (self.errors_page, self.log_page, self.player):
            panel.said.connect(self.set_status)
        # The metadata editors. Podlibre serves `show_metadata` and `metadata`
        # itself -- both are marked `shell=True` -- and before these existed it
        # served neither, so a step the workflow promised could never be done.
        self.show_details_page = FieldsEditor(
            "show_details.title", "show_details.subtitle")
        self._add_page("show_details", self.show_details_page)
        self.episode_details_page = FieldsEditor(
            "episode_details.title", "episode_details.subtitle")
        self._add_page("episode_details", self.episode_details_page)

        if "shows" not in self.pages:
            self.mount_page("shows", PlaceholderPage(
                t("nav.shows"), t("shows.subtitle")))

        # One sidebar. The settings sections are a list down the left like
        # the podcasts are, and two of those side by side is one column of
        # choices too many: the page that has its own list puts it in the
        # sidebar, and the podcasts step aside while it is open.
        self.sidebars = QStackedWidget()
        self.sidebars.setMinimumWidth(0)
        self.sidebars.setMaximumWidth(self.SIDEBAR_WIDTH)
        self.sidebars.addWidget(self.sidebar)
        self.sidebars.addWidget(self.settings_page.sections)

        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.sidebars)
        row.addWidget(self.stack, 1)

        # The drawer's handle is the status line: the words along the
        # bottom, and the progress of whatever is running at the end of them.
        self.status = self.panel.status
        self.status_bar = self.panel.bar
        self.status_percent = self.panel.percent

        centre = QWidget()
        column = QVBoxLayout(centre)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.header)
        column.addWidget(self.top_bar)
        column.addWidget(body, 1)
        column.addWidget(self.panel)
        self.setCentralWidget(centre)

        self.header.sidebar_toggled.connect(self.toggle_sidebar)
        prompt = self.header.prompt
        # Edited, not changed: putting the trail back into the field is not
        # somebody asking for anything.
        prompt.textEdited.connect(self._asked_for)
        prompt.stepped.connect(self.palette.step)
        prompt.accepted.connect(self.palette.accept)
        self.palette.asked.connect(self.ask)
        prompt.gave_up.connect(self.close_palette)
        self.palette.closed.connect(prompt.clearFocus)
        self.header.workflow_toggled.connect(self.toggle_workflow_bar)
        self.top_bar.edit_requested.connect(self.open_workflow_editor)
        self.top_bar.step_chosen.connect(self._open_activity)
        self.header.history_requested.connect(self.open_history)
        # Nothing is open yet, so there is no workflow to draw.
        self.top_bar.setVisible(False)
        self.sidebar.chosen.connect(self._sidebar_chosen)
        self.header.back_requested.connect(self.go_back)
        self.header.forward_requested.connect(self.go_forward)
        self.header.home_requested.connect(self.go_home)
        self.header.settings_requested.connect(
            lambda: self.open_settings())
        # The home page's two shortcuts. Each lands on the section it is
        # named after, rather than on whichever one was left open: two
        # buttons with different words that open the same thing read as a
        # mistake.
        self.home_page.settings_requested.connect(
            lambda: self.open_settings("prefs.title"))
        self.home_page.plugins_requested.connect(
            lambda: self.open_settings("nav.plugins"))
        self.header.menu_requested.connect(self.open_menu)
        self.header.bookmarks_requested.connect(self.open_bookmarks)
        self.bookmarks = BookmarkList(self)
        self.bookmarks.chosen.connect(self.bookmark_chosen)
        self.bookmarks.remove_requested.connect(self.bookmark_removed)
        self.header.bookmark_requested.connect(self.bookmark_requested.emit)
        self.show_page_view.episode_chosen.connect(self.episode_opened.emit)
        self.show_page_view.episode_wanted.connect(self.episode_requested.emit)
        self.show_page_view.folder_wanted.connect(self.folder_requested.emit)
        self.workflow_page.episode_requested.connect(self.episode_requested.emit)
        self.sidebar.remove_requested.connect(self._sidebar_remove)
        self.workflow_page.activity_chosen.connect(self._open_activity)
        QShortcut(QKeySequence("Ctrl+B"), self, self.toggle_sidebar)
        # Beside the sidebar's, for the control beside the sidebar's.
        QShortcut(QKeySequence("Ctrl+Shift+B"), self,
                  self.toggle_workflow_bar)
        # Keyboard first: the brief asks that everything be reachable without a
        # mouse, and a bookmark is worth making in the second it occurs to you.
        QShortcut(QKeySequence("Ctrl+D"), self, self.bookmark_requested.emit)
        # Standard on every desktop Podlibre runs on, and the command for it
        # already existed with no way to reach it from the keyboard.
        QShortcut(QKeySequence("Ctrl+Q"), self, self.quit)
        QShortcut(QKeySequence("Ctrl+K"), self, self.open_palette)
        QShortcut(QKeySequence("Ctrl+Shift+P"), self, self.open_palette)
        # Shown on the cog and beside Settings in the Prompt.
        QShortcut(QKeySequence("Ctrl+,"), self, self.open_settings)
        # The two function keys every application on this desktop answers
        # to: the whole screen, and the panel along the foot of it.
        QShortcut(QKeySequence("F11"), self, self.toggle_fullscreen)
        QShortcut(QKeySequence("F12"), self, self.toggle_panel)

        if self.tasks_page is not None:
            self.tasks_page.stop_requested.connect(self._stop_task)
        self.status_said.connect(self.status.setText)
        self._hand_over.connect(lambda job: job())
        if self.tasks is not None:
            # Nothing watched the registry, so the status bar went on saying
            # "Nothing running" through a step that took half a minute, and
            # the Tasks screen only caught up when it was opened again. Both
            # already knew how to redraw; neither was ever told.
            self.task_moved.connect(self._task_moved)
            self.tasks.listen(lambda _task: self.task_moved.emit())
        # What the header says on each page. Home gets nothing: it carries
        # its own heading, and its name is on the button that opens it.
        self._page_titles.update({
            "home": "",
            "show": "",            # set to the show's own name when one opens
            "shows": t("nav.shows"),
            "settings": t("nav.settings"),
        })

        self.restore_layout()
        self.refresh_sidebar()
        # An empty library has nothing to list, and a list of nothing is a worse
        # first impression than a sentence saying where to start.
        # Where the window opens is not somewhere you came from, so it is not
        # a step to go back from.
        # Home, whatever is in the library: it is the podcasts you were last
        # in when there are any, and where to start when there are none.
        self.show_page("home", remember=False)
        # Cut now rather than at the first resize, so a window that is
        # never shown -- a test's -- has the shape of one that is.
        self.round_the_corners()

    def retranslate(self) -> None:
        """Re-read every string after the language has changed.

        Cheaper and less startling than rebuilding the window, which would lose
        where the user was.
        """
        self.header.retranslate()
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
        # Everything in the stack and everything in the drawer, rather than a
        # list written here: the list was missing Preferences and every plugin
        # screen, and a page added later would have been missed too, silently
        # and only in translation.
        for stack in (self.stack, self.panel.stack):
            for index in range(stack.count()):
                retranslate = getattr(stack.widget(index), "retranslate", None)
                if callable(retranslate):
                    retranslate()
        self.panel.retranslate({"tasks": t("nav.tasks"),
                                "errors": t("nav.errors"),
                                "log": t("nav.log"),
                                "player": t("nav.player")})
        # The project's own message is a sentence like any other: the file
        # it is read from carries a copy per language. Said here rather
        # than by the home page, which is handed the words and does not
        # know where they came from.
        if self.notice is not None:
            self.notice.language = self.language
            self.home_page.show_notice(self.notice.now())
        # The language just took the count off the Errors tab.
        self._count_trouble(self.errors_page.trouble())

    # -- the library -------------------------------------------------------
    def refresh_sidebar(self) -> None:
        shows = list(self.library.all()) if self.library else []
        self.sidebar.rebuild(shows, self._covers(shows))
        # The home page lists them too, and a podcast made or forgotten is
        # exactly when both are wrong.
        self.note_library_change()

    def cover_for(self, folder: str, size: int = PLAYER_COVER) -> QPixmap:
        """One podcast's artwork, drawn at *size*. Null when there is none.

        Where `_covers` answers for a whole list, this answers for the one
        podcast that is open -- which is what the player draws beside the
        episode it is playing.
        """
        if self.find_cover is None:
            return QPixmap()
        return self.cover_at(self.find_cover(folder), size)

    def cover_at(self, path: str, size: int = PLAYER_COVER) -> QPixmap:
        """The picture at *path*, drawn at *size*. Null when there is none.

        A path rather than a podcast's folder: an episode's own artwork is
        a field of the episode, and there is nowhere to glance for it.
        """
        return (_cover(path, size, self.devicePixelRatioF() or 2.0)
                if path else QPixmap())

    def _covers(self, shows) -> dict:
        """Where each podcast's cover is, for the sidebar to draw it.

        A podcast is recognised by its cover everywhere else it is listed,
        and the column that is always on screen drew every one of them with
        the same microphone.
        """
        if self.find_cover is None:
            return {}
        return {entry.path: self.find_cover(entry.path) for entry in shows}

    def note_library_change(self) -> None:
        """What the home page draws has changed under it.

        Said on its own as well as by `refresh_sidebar`, because not every
        change to what that page says is a change to the sidebar: making an
        episode or opening one moves the second wall of cards and leaves the
        list of podcasts exactly as it was.

        Told rather than drawn: this is nearly always called on the way to
        another page -- opening an episode is the clearest case -- so the
        page catches up when it is opened, or now if it is the one on screen.
        """
        self.home_page.note_change()
        if self.current_page() == "home":
            self.home_page.catch_up()

    def _bookmarks(self) -> list:
        """Whatever the open show has, or nothing when none is open."""
        if self.find_bookmarks is None:
            return []
        try:
            return list(self.find_bookmarks())
        except Exception:                                   # noqa: BLE001
            # A sidebar that will not draw is worse than one without bookmarks.
            return []

    def emit_event(self, event_name: str, event_data: dict | None = None,
                   only=None) -> dict:
        """Tell every plugin something happened.

        *only* narrows it to one plugin's instances, for the case where a
        plugin has just been switched on and has to be told what it missed
        while the others already know.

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
        wanted = None if only is None else {id(one) for one in only}
        for implementation in reversed(
                self.plugin_manager.hook.on_event.get_hookimpls()):
            if wanted is not None and id(implementation.plugin) not in wanted:
                continue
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

    def plugin_workflows(self) -> list:
        """Every workflow the loaded plugins offer.

        Handed to the show, which merges them with the shipped ones and the
        user's own. Offered, never imposed: the user still chooses which
        workflow a show uses.
        """
        return list(self._workflows)

    def running_plugins(self) -> set[str]:
        """Plugin ids with a task running, for the ongoing state.

        A plugin registers a task when it starts something slow, so this is
        what makes a workflow step read as ongoing.
        """
        if self.tasks is None:
            return set()
        return {task.owner for task in self.tasks.all()
                if task.state == RUNNING and task.owner}

    def open_workflow_editor(self) -> None:
        """The pencil on the strip, and the command of the same name."""
        if "workflow_editor" in self.pages:
            self.show_page("workflow_editor")
        else:
            self.set_status(t("workflow.no_episode"))

    def installed_plugins(self) -> set[str]:
        """Which plugins are loaded, for the workflow to resolve steps against.

        Taken from what was actually started rather than written down anywhere:
        a generic layer naming a plugin is how `rss_import` ends up hard-coded
        in an engine that should not know it exists.
        """
        return set(self._serving.values())

    def open_activity(self, activity_id: str, fallback=None) -> None:
        """Go to whichever plugin serves *activity_id*, or do *fallback*."""
        plugin = self.page_for(activity_id)
        if plugin and plugin in self.pages:
            # The step opened rather than the page it opened: the page can be
            # several steps, and the strip and the trail both need to know
            # which of them the user went to.
            self.show_page(plugin, step=activity_id)
        elif fallback is not None:
            fallback()
        elif self.plugin_for(activity_id):
            # Served by a plugin with no page: opening the step runs it.
            # Only that plugin is told, since two may declare one step.
            self.emit_event(
                "start_activity",
                {"activity": activity_id, "episode_id": self.current_episode},
                only=[one.plugin for one in
                      self.plugin_manager.hook.on_event.get_hookimpls()
                      if one.plugin_name.split(".")[0] == plugin])
        else:
            # The step is a door to the work that would make it open, and
            # somebody who has just clicked one is not reading a tooltip.
            # Say why, and offer the screen where it can be put right --
            # rather than going there unasked, which is the application
            # answering a question with a page nobody wanted.
            self.set_status(t("workflow.needs_plugin"))
            self.plugin_box(activity_id).open()

    def plugin_box(self, activity_id: str) -> QMessageBox:
        """Why a step cannot be opened, and the one place to put it right.

        Built rather than shown, the way the strip's menu is, so that a
        test can read it without a dialog standing on screen waiting for a
        click that never comes. `open` rather than `exec` when it is shown:
        a modal loop inside a click handler stops everything else in the
        window, including the task that may be about to finish.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(t("workflow.needs_plugin"))
        box.setText(_why_blocked(self.explain_block, activity_id))
        box.addButton(t("window.close"), QMessageBox.ButtonRole.RejectRole)
        plugins = box.addButton(t("nav.plugins"),
                                QMessageBox.ButtonRole.AcceptRole)
        plugins.clicked.connect(lambda: self.open_settings("nav.plugins"))
        box.setDefaultButton(plugins)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        return box

    def _activity(self, activity_id: str | None):
        """What is known about a step: what a plugin declared, what Podlibre
        ships, or nothing at all."""
        if activity_id is None:
            return None
        for activity in self._activities:
            if activity.id == activity_id:
                return activity
        # `_activities` holds what the plugins declared, so a step Podlibre
        # serves itself is not in it -- and a caller reading only that fell
        # through to the id with its underscores taken out: the trail read
        # "Show metadata" for the step the page beside it calls "Describe the
        # show".
        return W.builtin_registry().get(activity_id)

    def _activity_title(self, activity_id: str) -> str:
        """What a step is called on screen."""
        activity = self._activity(activity_id)
        return (activity.display_title(t) if activity is not None
                else W.readable(activity_id))

    def _open_activity(self, activity_id: str) -> None:
        """Go to whichever plugin serves this step, if one does.

        The workflow is a map; a step is a door. A step nothing serves says so
        in the status line rather than doing nothing, which reads as a bug.

        A step of the podcast's own level closes the open episode on the way
        -- see `leave_episode` -- so that going back up the strip takes the
        level below it off.
        """
        activity = self._activity(activity_id)
        if (self.current_episode is not None and activity is not None
                and activity.scope == W.SCOPE_SHOW):
            self.leave_episode()
        self.open_activity(activity_id, self._shell_doors.get(activity_id))

    #: The steps Podlibre serves itself, and the page each one opens. A plugin
    #: declaring the same step replaces the shipped one, so these are defaults
    #: rather than reservations.
    SHELL_PAGES = {"show_metadata": "show_details",
                   "metadata": "episode_details",
                   # The list of episodes is the show's own page, which is
                   # also where the button to make another one is.
                   "episodes": "show"}

    def remember_activities(self, serving: dict, activities=()) -> None:
        """What the plugins contribute: which door each step opens, and the
        steps themselves."""
        self._serving = dict(serving)
        self._activities = list(activities)

    def page_for(self, activity_id: str) -> str | None:
        """Which page a step opens: its plugin's, or one of Podlibre's own.

        Kept apart from `_serving`, which holds plugin ids and nothing else.
        Folding the shell's own pages into it made `installed_plugins()`
        answer `episode_details` as though it were a plugin -- in the method
        whose docstring says a generic layer must not name one.
        """
        return self._serving.get(activity_id) or self.SHELL_PAGES.get(activity_id)

    def remember_workflows(self, workflows=()) -> None:
        """The workflows the loaded plugins offer."""
        self._workflows = list(workflows)

    def plugin_for(self, activity_id: str) -> str | None:
        """Which plugin serves a step, if any is installed."""
        return self._serving.get(activity_id)

    def _count_trouble(self, count: int) -> None:
        """Put the number of things wrong on the drawer's Errors tab.

        A refused publish opens that tab and says why in the status line. A
        plugin that would not load and a task that failed say nothing and
        open nothing: they sat in a tab nobody had a reason to look in. The
        handle is on screen whatever you are doing, so a number on it is the
        whole of the telling.
        """
        title = t("nav.errors")
        self.panel.set_title("errors",
                             f"{title} ({count})" if count else title)

    def _task_moved(self) -> None:
        """Work moved: say so where it shows.

        Reached through `task_moved`, so this runs on the thread that draws
        however far away the work is.

        Only while something is running: the last word about work that has
        finished belongs to whoever did it -- "Published 3 episodes to ..."
        or the error it raised, both said just before the task is marked
        finished -- and "Nothing running" over the top of that is a bar that
        tells you nothing about the only thing you were watching.
        """
        if self.tasks.running():
            self.refresh_status()
        else:
            # The words stay, the bar goes: a bar left at 100% beside a
            # sentence about work that finished a minute ago reads as work
            # still going on.
            self.panel.show_progress(None)
        if self.tasks_page is not None:
            self.tasks_page.something_changed()
        # Work that failed is one of the things the Errors tab is for.
        self.errors_page.refresh()

    def _stop_task(self, task_id: int) -> None:
        if self.tasks is not None:
            self.tasks.cancel(task_id)
            self.tasks_page.refresh()

    # -- the sidebar -------------------------------------------------------
    #: Its width when open. Narrow enough to leave the work the room.
    SIDEBAR_WIDTH = Sidebar.WIDTH

    def toggle_workflow_bar(self, *, remember: bool = True) -> None:
        """Show the workflow strip or take it away entirely.

        Away means away: no strip, no thin remainder. The button that
        brings it back is in the header beside the sidebar's, which is
        why this one can go completely -- a control on the strip would go
        with it and leave no way back.
        """
        showing = self.top_bar.folded()
        self.top_bar.fold(not showing)
        self.header.workflow_button.setChecked(showing)
        if remember:
            self._settings.setValue("ui/workflow",
                                    "open" if showing else "closed")

    def toggle_sidebar(self, *, remember: bool = True) -> None:
        """Slide the sidebar out of the way, or back.

        Animating the width rather than hiding the widget means the content
        settles into the space instead of jumping into it, and the sidebar keeps
        its scroll position and selection while it is away.
        """
        opening = self.sidebars.maximumWidth() == 0
        self._slide_sidebar(self.SIDEBAR_WIDTH if opening else 0)
        self.header.sidebar_button.setChecked(opening)
        if remember:
            self._settings.setValue("ui/sidebar",
                                    "open" if opening else "closed")

    def _slide_sidebar(self, target: int) -> None:
        self._sidebar_animation = QPropertyAnimation(self.sidebars,
                                                     b"maximumWidth")
        self._sidebar_animation.setDuration(160)
        self._sidebar_animation.setStartValue(self.sidebars.maximumWidth())
        self._sidebar_animation.setEndValue(target)
        self._sidebar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._sidebar_animation.start()

    def restore_layout(self) -> None:
        """The sidebar and the strip as the settings now say.

        At startup, and again when the settings are forgotten: both are the
        same question -- how was this left? -- asked of a file that has just
        changed under the window.
        """
        self._restore_sidebar()
        self._restore_workflow_bar()

    def _restore_workflow_bar(self) -> None:
        """However it was left last time, like the sidebar beside it."""
        folded = self._settings.value("ui/workflow", "open") == "closed"
        self.top_bar.fold(folded)
        self.header.workflow_button.setChecked(not folded)

    def _restore_sidebar(self) -> None:
        """However it was left last time. Closed stays closed across restarts."""
        closed = self._settings.value("ui/sidebar", "open") == "closed"
        self.sidebars.setMaximumWidth(0 if closed else self.SIDEBAR_WIDTH)
        self.header.sidebar_button.setChecked(not closed)

    # -- navigation --------------------------------------------------------
    def _add_page(self, key: str, widget: QWidget) -> None:
        """Put a page on the stack and remember it by name."""
        self.stack.addWidget(widget)
        self.pages[key] = widget

    def mount_page(self, key: str, widget: QWidget) -> None:
        """Put *widget* on the stack as *key*, replacing whatever was there.

        Replacing by assigning into `pages` alone left the old widget in the
        stack for the life of the window -- which is what happened to every
        placeholder the real screen later took over.
        """
        self._take_page(key)
        self._add_page(key, widget)

    def drop_page(self, key: str) -> None:
        """Forget a page, taking its widget off the stack.

        Used when a plugin is switched off. If it was the page on screen, go
        somewhere that still exists rather than leaving an empty frame.
        """
        if key not in self.pages:
            return
        showing = self.current_page() == key
        self._take_page(key)
        self._page_titles.pop(key, None)
        self._history = [been for been in self._history if been[0] != key]
        if showing:
            self.show_page("shows" if "shows" in self.pages else "welcome")

    def _take_page(self, key: str) -> None:
        """Remove a page's widget from the stack, if it has one."""
        going = self.pages.pop(key, None)
        if going is not None:
            self.stack.removeWidget(going)
            going.deleteLater()

    def show_page(self, key: str, remember: bool = True,
                  step: str | None = None) -> None:
        """Go to a page. *remember* is false when going back, so back is not
        itself a step to go back from.

        *step* is passed by whoever opened a step: one plugin page serves
        several steps -- the filters are in Prepare and in Edit -- and the
        page alone cannot say which of them you went to, so the mark on the
        strip stayed on the first and the trail named the wrong step. Left
        out, it is worked out from the page, which is right for every page
        serving one step.
        """
        current = self.current_page()
        if remember and current is not None and current != key:
            # Named now, while the trail above still describes it.
            self._history.append((current, self._where_said()))
            # A session's worth of navigation, not a lifetime's. The limit is
            # about not holding keys for pages that no longer exist.
            del self._history[:-30]
            # Going somewhere new abandons the way forward, as it does in
            # every browser: the pages ahead are the ones you walked back
            # through, and this is not one of them any more.
            self._forward.clear()
        self.stack.setCurrentWidget(self.pages[key])
        if key == "home":
            # Whatever happened to the library while something else was on
            # screen. Nothing at all, most times it is asked.
            self.home_page.catch_up()
        # Where you were, for the next time Podlibre is started -- which it
        # offers to open on. Written on every move because there is no
        # moment to write it at: a window can be closed by the system, and
        # a setting is a line in a file. Unless the settings have just been
        # forgotten, which includes the page a reset lands on: that one is
        # not somewhere anybody chose to be.
        if not self._forgotten:
            self._settings.setValue(LAST_PAGE, key)
        self._say_where_you_can_go()
        step = step or self._step_on(key)
        # Kept, because the workflow is drawn from the show file and the show
        # file cannot know which page somebody has open. See `current_step`.
        self._step_here = step or ""
        self._draw_trail(key, step)
        # The sidebar should say where you are however you got there -- through
        # it, through the palette, through a step in the workflow, or back.
        # Highlighting only on a click meant it was usually wrong.
        self.sidebar.mark_current(key)
        # Settings brings its own list down the left; every other page
        # leaves the podcasts there.
        self.sidebars.setCurrentWidget(
            self.settings_page.sections if key == "settings" else self.sidebar)
        self.top_bar.mark_current(step)
        # The trail a report is read backwards from. A log of failures alone
        # cannot say what was being done when one happened, and "I clicked
        # about and it broke" is the reporter doing this by memory. The step
        # as well as the page, because one page serves several steps and
        # which of them was opened is the thing in question.
        L.say(f"page: {key}" + (f" (step: {step})" if step else ""),
              source="window")
        self.page_opened.emit(key)

    #: Pages that are a level of the podcast rather than a step inside one:
    #: the podcast's own page, and the map of whichever workflow is open.
    #: They end a trail rather than being added to one.
    LEVEL_PAGES = ("show", "workflow")

    def _step_on(self, page_key: str) -> str | None:
        """Which step opens *page_key*, if any does.

        Asked of what serves what rather than of the strip, so the answer
        does not change with the workflow on screen: the history lists pages
        from both levels of a podcast, and a page named from the strip was
        "Describe the show" at the podcast's level and "Show details" -- the
        page key made readable -- from inside an episode.

        Read from the page rather than from the click, so the strip and the
        trail are right however the page was reached: a chip, the workflow
        page, the palette, the sidebar or the back button. A page serving two
        steps answers with the first of them, which is why `show_page` takes
        the step from whoever knows which was opened.
        """
        return next((step for step in (*self._serving, *self.SHELL_PAGES)
                     if self.page_for(step) == page_key), None)

    #: The step of the podcast's own workflow that an episode is reached
    #: through. Its page is the podcast's own page, which is why that crumb
    #: and the podcast's name lead to the same place.
    THE_EPISODES = "episodes"

    def _crumbs(self, page_key: str, step: str | None) -> list:
        """The trail, as the labels it is made of, outermost first.

        The whole path down to the page, which is the podcast, the step of
        the podcast's workflow you are in, the episode when that step is its
        episodes, and the step inside the episode:

            Ondes Courtes › Episodes › Episode 3 › Import audio

        A step of the podcast's own ends the trail where it sits, because it
        is not inside an episode:

            Ondes Courtes › Describe the show

        What it is **not** is the walk: it used to be added to on every step
        opened, so after a morning's work it read "Ondes › Episode 3 › Import
        audio › Chapters › Metadata" -- five crumbs in a hierarchy two deep.
        Where you have been is the history button's, next door.
        """
        activity = self._activity(step)
        parts = [self._show_name]
        if activity is not None and activity.scope == W.SCOPE_SHOW:
            parts.append(self._activity_title(step))
            return parts

        if self._episode_title:
            # The way into an episode is the podcast's `episodes` step.
            parts.append(self._activity_title(self.THE_EPISODES))
            parts.append(self._episode_title)
        if step is not None:
            parts.append(self._activity_title(step))
        return parts

    def _draw_trail(self, page_key: str, step: str | None) -> None:
        """Say where this page is, in the field.

        The window's own title bar already says Podlibre, so a page that is
        not inside a podcast -- the library, the plugins, the preferences --
        is named by itself and nothing else; repeating "Podlibre" directly
        underneath reads as a mistake.
        """
        if not ((step is not None or page_key in self.LEVEL_PAGES)
                and self._show_name):
            self.header.set_titles(self._page_titles.get(page_key, ""), "")
            return
        parts = self._crumbs(page_key, step)
        # The progress line belongs to the episode, so it travels with the
        # episode's crumb: under a step of the podcast's own it would be
        # reporting an episode's work beneath the podcast's.
        note = self._episode_note if self._episode_title in parts else ""
        self.header.set_trail(parts, note)

    def where_you_are(self, episode: str = "") -> str:
        """Where the window is, as one line. What a bookmark is called.

        The trail, with " / " between the crumbs instead of chevrons: a
        bookmark is read in a list of bookmarks, where the episode's title on
        its own said neither which podcast it belonged to nor what you were
        doing when you marked it.

        *episode* is what to call the episode, for a caller that numbers them
        rather than naming them: the window knows the title, and only the show
        knows the numbering.

        A bookmark made on a step of the podcast's own is still a bookmark on
        the open episode -- that is all a bookmark can point at -- so the
        episode is named even where the trail above has no room for it.
        """
        page = self.current_page()
        parts = [episode if label and label == self._episode_title and episode
                 else label
                 for label in self._crumbs(page, self._step_on(page)
                                                if page else None)]
        named = episode or self._episode_title
        if named and named not in parts:
            parts = [self._show_name,
                     self._activity_title(self.THE_EPISODES), named]
        return " / ".join(part for part in parts if part)

    def focus_field(self, target: str, key: str) -> bool:
        """Open the form *target* is edited in and put the cursor in *key*.

        How a list of what is missing is clicked through: saying "the
        category is empty" and leaving the user to find the category is half
        an answer. The episode a field belongs to is the caller's business --
        this goes to whichever one is open.
        """
        page, form = (("show_details", self.show_details_page)
                      if target == F.SHOW
                      else ("episode_details", self.episode_details_page))
        self.show_page(page)
        # Filled here rather than waiting to be shown: a form fills itself on
        # its `showEvent`, and the row the cursor is going into has to exist
        # by the time this returns.
        form.refresh()
        # Brought to the front first: the list of what is missing is a window
        # of its own, so clicking a row leaves the keyboard with the list.
        # Focusing a field the keystrokes do not reach is worse than not
        # moving at all -- the user types and nothing happens.
        self.raise_()
        self.activateWindow()
        return form.focus_field(key)

    def when_drawing(self, job) -> None:
        """Run *job* on the thread that draws, wherever it is handed in from.

        A plugin's work runs on a worker thread and finishes by putting its
        page right, which means touching widgets. Qt's rule is that only the
        thread that made a widget may touch it, and breaking it does not
        raise: it corrupts the heap and crashes somewhere else entirely.
        """
        self._hand_over.emit(job)

    def play_episode(self, title: str, clips, folder: str = "", *,
                     at: int | None = None, reveal: bool = True) -> bool:
        """Play an episode in the drawer's player, and open the drawer on it.

        What a plugin reaches through `Plugin.listen`. The clips are handed
        in rather than read here: what an episode is made of is in the show
        file, and the window does not read show files.

        One player, in one place. A page that played its own audio had to
        grow a Stop button, a task and a progress bar of its own, and two
        of them playing at once is two recordings at once.

        *at* is where to start, in milliseconds: a page that swaps one
        rendering of a passage for another wants to carry on from the same
        word. Left out, it carries on from wherever the player already is
        in those clips, which for clips it has not seen is the start.
        *reveal* is whether the drawer opens. It does unless the page
        asking draws the sound itself -- three hundred pixels of drawer
        over a page of meters hides the thing the listening was for.
        """
        if not clips:
            return False
        self.player.set_episode(title, clips,
                                self.cover_for(folder) if folder else None)
        if at is not None:
            self.player.seek(at)
        if reveal:
            self.open_panel("player")
        return self.player.play()

    def playhead(self):
        """Where the drawer's player is: see :meth:`Player.where`."""
        return self.player.where()

    def pause_player(self) -> None:
        """Stop the drawer's player where it is."""
        self.player.pause()

    def open_panel(self, key: str) -> None:
        """Open the drawer at the foot of the window on one of its tabs.

        The sidebar's highlight is left where it is: the drawer is not
        somewhere you go, and taking the highlight off the page you are still
        looking at said you had left it.
        """
        self.panel.open_tab(key)

    def close_panel(self) -> None:
        """Shut it, leaving the status line."""
        self.panel.close_panel()

    def may_start(self, step: str) -> bool:
        """Whether *step* may run now.

        Always, unless somebody has set :attr:`may_run` -- which is whoever
        opened the show, because the answer is read from the show: a podcast
        missing the fields a directory demands is a podcast that cannot be
        published, and finding that out from a feed somebody else rejected is
        finding out too late. Saying why is the checker's job.
        """
        return True if self.may_run is None else bool(self.may_run(step))

    @property
    def current_step(self) -> str:
        """The step whose page is open, or "" when none did.

        What makes a step *active*: the workflow is read from the show file,
        and the show file knows what is finished and what is running but not
        what somebody has in front of them. Whoever draws the workflow hands
        this to :func:`podlibre.workflow.progress`.
        """
        return self._step_here

    def current_page(self) -> str | None:
        """Which page is on show, by key."""
        showing = self.stack.currentWidget()
        for key, widget in self.pages.items():
            if widget is showing:
                return key
        return None

    def go_back(self) -> None:
        """Return to the last page that is still there.

        A page can disappear -- a plugin screen when its plugin is stopped --
        so anything that has gone is dropped rather than raising on the way
        back.
        """
        while self._history:
            key, _said = self._history.pop()
            if key in self.pages:
                here = self.current_page()
                if here is not None:
                    self._forward.append((here, self._where_said()))
                self.show_page(key, remember=False)
                return
        self._say_where_you_can_go()

    def go_forward(self) -> None:
        """The way back out of going back, one page at a time."""
        while self._forward:
            key, _said = self._forward.pop()
            if key in self.pages:
                here = self.current_page()
                if here is not None:
                    self._history.append((here, self._where_said()))
                self.show_page(key, remember=False)
                return
        self._say_where_you_can_go()

    #: How close to an edge a press has to be to pull the window's size
    #: about rather than land on what is under it. Wider than it looks: the
    #: grip in the corner is the one that can be seen, and this is for the
    #: hand that goes to an edge out of habit.
    EDGE = 5

    def _edge_at(self, point) -> Qt.Edge:
        """Which edges a point is within reach of, as Qt names them."""
        edges = Qt.Edge(0)
        if point.x() <= self.EDGE:
            edges |= Qt.Edge.LeftEdge
        elif point.x() >= self.width() - self.EDGE:
            edges |= Qt.Edge.RightEdge
        if point.y() <= self.EDGE:
            edges |= Qt.Edge.TopEdge
        elif point.y() >= self.height() - self.EDGE:
            edges |= Qt.Edge.BottomEdge
        return edges

    def mousePressEvent(self, event):
        """A press at the edge of a window with no frame resizes it.

        Handed to the window manager, which is what makes it feel like
        every other window: the alternative is following the pointer by
        hand, which lags and fights tiling. A press that reaches here at
        all is one no widget wanted, so nothing is taken from anything.
        """
        edges = self._edge_at(event.position().toPoint())
        handle = self.windowHandle()
        if (event.button() == Qt.MouseButton.LeftButton and edges
                and handle is not None and handle.startSystemResize(edges)):
            return
        super().mousePressEvent(event)

    #: How round the corners are. Twelve pixels is what GNOME cuts its own
    #: windows by -- measured off a screenshot of Web rather than guessed.
    CORNER = 12

    #: How long a size asked for is worth asking for twice. Long enough to
    #: cover the window manager's answer, short enough that the hand on the
    #: window's edge a moment later is never argued with.
    INSIST_FOR = 1000

    def _open_at(self, width: int, height: int) -> None:
        """As large as asked, or as large as the screen has room for.

        A window born wider than the screen puts one of its edges out of
        reach, and this one has no title bar to drag it back by.

        Asked for twice if it has to be. A compositor answers a resize with
        a geometry of its own, and the one Mutter sends after a modal
        dialog closes carries the size the window had *before* -- so the
        reset's new size was applied and undone a frame later, with Qt
        reporting all along that it had taken. Asked again after that
        answer, it is kept.
        """
        screen = QApplication.primaryScreen()
        if screen is not None:
            room = screen.availableGeometry()
            width = min(width, room.width())
            height = min(height, room.height())
        self._insisting = QSize(width, height)
        QTimer.singleShot(self.INSIST_FOR, self._stop_insisting)
        self.resize(width, height)

    def _stop_insisting(self) -> None:
        """The window is the user's again."""
        self._insisting = None

    def _keep_the_size_asked_for(self) -> None:
        """Ask once more, if what came back is not what was asked for.

        Once: a second disagreement is somebody dragging an edge, and a
        window that argues with the hand on it is worse than one that opens
        at the wrong size.
        """
        wanted = self._insisting
        if wanted is None or self.size() == wanted:
            return
        self._insisting = None
        self.resize(wanted)

    def _open_at_remembered(self) -> None:
        """However large the window was left, or the size a first run opens
        at.

        Qt's own blob rather than a width and a height: it carries where the
        window was and which screen it was on as well, and somebody who
        works on a second monitor is owed the whole answer.

        A blob Qt will not read -- a settings file edited by hand, or one
        written by a Qt that stored it differently -- is no reason to refuse
        to open: it falls back to the size a first run has.
        """
        self._open_at(*self.WANTED)
        kept = self._settings.value(GEOMETRY)
        if isinstance(kept, (QByteArray, bytes)) and len(kept):
            self.restoreGeometry(QByteArray(kept))

    def remember_geometry(self) -> None:
        """Keep the size and the place for the next launch.

        Unless the settings have just been forgotten: the window is then on
        its way out of a reset, and writing down how large it happens to be
        at that moment is the one thing that would survive it.
        """
        if self._forgotten:
            return
        self._settings.setValue(GEOMETRY, self.saveGeometry())

    def forget_what_it_remembers(self) -> None:
        """Empty Qt's own settings, through the instance this window holds.

        Not through a fresh `QSettings()`: each instance keeps its own copy
        of the file, and one cleared on the side leaves this one to write
        its copy back when the application exits -- which is how the
        window's size came back from the dead after a reset. Written now
        rather than at exit for the same reason.

        Nothing of this window's is written again until it is asked for:
        quitting after a reset still sends this window a close event, and
        the size it happened to be at that moment was the one thing that
        survived being forgotten.
        """
        self._forgotten = True
        self._settings.clear()
        self._settings.sync()

    def remember_what_happens_next(self) -> None:
        """Keep this window's own state again, after a reset that stayed.

        A reset leaves the file empty and this window silent, so that
        leaving straight afterwards leaves it empty. One that goes on being
        used is one whose next size is worth keeping: the user who drags it
        wider after a reset means it.
        """
        self._forgotten = False

    def default_size(self) -> None:
        """Back to the size a first run opens at, and nothing remembered.

        What the Settings page's reset calls: forgetting how large the
        window was while leaving it that large is a file that disagrees
        with what is on screen.

        The size is set **before** the window is let go, never after. A
        window the window manager is holding -- maximised, full screen,
        tiled against an edge -- keeps a normal geometry to go back to, and
        that is what letting go restores it to. Setting the size afterwards
        is a race the window manager wins: on Wayland the change of state
        arrives first and the geometry it chose arrives second, so the
        window went straight back to the size it had before, which looked
        like a reset that did nothing.

        Every state is cleared rather than only the two with a method of
        their own, because `isMaximized()` is false for a window snapped
        against an edge and `resize()` on one of those is refused.
        """
        held = self.windowState()
        self._open_at(*self.WANTED)
        if held != Qt.WindowState.WindowNoState:
            self.setWindowState(Qt.WindowState.WindowNoState)
        L.say(f"window: {self.width()}x{self.height()}, was held as {held}",
              source="window")

    def closeEvent(self, event):
        """On the way out, write down how the window was left."""
        self.remember_geometry()
        super().closeEvent(event)

    def quit(self) -> None:
        """Leave, having written down how the window was left.

        Every way out goes through here. `QApplication.quit` sends no close
        event, so Ctrl+Q, the Prompt and the menu -- which is to say every
        way out but the window manager's -- would each have thrown the size
        away on the way past.
        """
        self.remember_geometry()
        QApplication.quit()

    def round_the_corners(self) -> None:
        """Cut the corners off, the way the desktop cuts every other window.

        A window with no frame is a bare rectangle, and a bare rectangle
        among rounded ones reads as a window whose decorations have gone
        missing.

        The cut is an erasure rather than a mask. A mask is one bit per
        pixel -- in or out -- so the corner came out as a visible staircase;
        `_Corners` rubs the four wedges out with an antialiased brush
        instead, which leaves a smooth edge. It covers the whole window
        because anything at all can be in a corner -- the header, the status
        strip, a plugin's panel in the open drawer -- and rubbing out
        whatever is there asks nothing of any of them.

        Square again when the window is maximised: there is no desktop in
        the corner for the cut to show, and the desktop squares its own
        windows for the same reason.
        """
        inside = self.centralWidget()
        if inside is None:
            return
        if self._corners is None:
            self._corners = _Corners(self.CORNER, inside)
        self._corners.setGeometry(inside.rect())
        self._corners.raise_()
        self._corners.setVisible(not (self.isMaximized()
                                      or self.isFullScreen()))

    def changeEvent(self, event):
        """Maximised or restored: the corners follow the window's state."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.round_the_corners()

    def toggle_fullscreen(self) -> None:
        """F11: the whole screen, or back to the size it was.

        The window draws its own frame either way; what changes is what the
        window manager gives it. The corners square themselves, because a
        full-screen window has no desktop in its corner to show.
        """
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def toggle_panel(self) -> None:
        """F12: the drawer at the foot of the window, open or shut."""
        self.panel.pull()

    def go_home(self) -> None:
        """The house: back to the front of the application."""
        self.show_page("home")

    def open_bookmarks(self) -> None:
        """The list, filled when it is opened rather than kept in step.

        Nothing tells the window a bookmark was made -- the show does the
        making -- so a list kept up to date would be one more thing to
        remember to refresh. Reading them takes a query.
        """
        self.bookmarks.fill(self._bookmarks())
        self.bookmarks.open_under(self.header.bookmarks_button)

    def open_settings(self, section: str = "") -> None:
        """The cog, and the command. *section* is one of the page's own keys.

        The window builds the page, with the plugins in it; whoever knows
        the themes and the catalogues adds the appearance pane to it. That
        way the cog always opens something.

        Pressing it again while Settings is open goes back where you were.
        The cog is the way in, so it should be the way out: changing a
        theme and then having to find the episode you were halfway through
        is the kind of small thing that makes a window feel like somewhere
        you can be lost.
        """
        if self.current_page() == "settings":
            self.leave_settings()
            return
        if section:
            self.settings_page.show_section(section)
        self.show_page("settings")

    def leave_settings(self) -> None:
        """Back where you were before Settings, or home.

        Home when there is nowhere to go back to, which is what Settings
        opened straight from a fresh window looks like: a cog that does
        nothing on the second press reads as a cog that is broken.
        """
        if any(key in self.pages for key, _said in self._history):
            self.go_back()
        else:
            self.show_page("home")

    def menu(self) -> QMenu:
        """The hamburger's menu: what the application can do that has no
        button of its own.

        Made rather than kept, like the history's, so it says what is true
        now -- and so a test can read it without a menu opening on screen
        and waiting for a click that never comes.
        """
        menu = _menu(self)
        menu.addAction(t("menu.edit_workflow"), self.open_workflow_editor)
        menu.addAction(t("nav.log"), lambda: self.open_panel("log"))
        menu.addSeparator()
        menu.addAction(t("menu.about"), self.about_requested.emit)
        menu.addAction(t("command.quit"), self.quit)
        return menu

    def open_menu(self) -> None:
        """Drop that menu under the button that asked for it."""
        button = self.header.menu_button
        menu = self.menu()
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))
        # Built fresh each time, so it is not left parented to the window for
        # the rest of the session.
        menu.deleteLater()

    def _say_where_you_can_go(self) -> None:
        """Switch the two arrows to match what is left of the trail."""
        self.header.allow_back(bool(self._history))
        self.header.allow_forward(bool(self._forward))

    def go_back_to(self, index: int) -> None:
        """Return to the page at *index* in the history, dropping what came
        after it.

        Going back three pages leaves a history of the pages before those
        three, which is what the back button then walks. Keeping the rest
        would make the list a record of everywhere you had been rather than
        the way back.
        """
        key, _said = self._history[index]
        del self._history[index:]
        # The trail is being rewritten, so what was ahead of you is no
        # longer anywhere you walked back from.
        self._forward.clear()
        self.show_page(key, remember=False)

    def history_menu(self) -> QMenu:
        """The pages you have been on, most recent first.

        The trail says where you are and the back button goes one page; this
        is the rest of it. The breadcrumb used to do this job by being added
        to on every step opened, and a breadcrumb that is also a history is
        neither.

        One row per place, the most recent of each. Working on an episode
        means going between its steps and its form a dozen times, which filled
        this list with the same two lines over and over; the older of two
        identical rows goes nowhere the newer one does not. The list itself is
        left whole, because the back button walks the way you actually came.
        """
        menu = _menu(self)
        shown = set()
        for index in reversed(range(len(self._history))):
            said = self._history[index][1]
            if said in shown:
                continue
            shown.add(said)
            action = menu.addAction(said)
            action.triggered.connect(
                lambda _checked=False, n=index: self.go_back_to(n))
        return menu

    def open_history(self) -> None:
        """Drop the list of pages under the button that asked for it."""
        button = self.header.history_button
        menu = self.history_menu()
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))
        # Built fresh each time, so it is not left parented to the window for
        # the rest of the session.
        menu.deleteLater()

    def _where_said(self) -> str:
        """What the trail says now, as one line.

        The history lists where you have been, and "Metadata" six times over
        is a list of six identical rows: which podcast, which episode and
        which step is what tells them apart.
        """
        said = self.header.trail()
        if said:
            return " › ".join(said)
        page = self.current_page()
        return self._page_name(page) if page else ""

    def _page_name(self, page_key: str) -> str:
        """What to call a page in a list of them.

        The shell's pages carry their own name. A plugin's page has none, and
        is named by the step it serves -- which is the name the user clicked
        to get there.

        Home is the exception on purpose: the field says nothing while you
        are on it, because an empty field with "Type a command, or ask" in
        it is the invitation that page is for. A list of places still needs
        a name for it, and it is the name on the button.
        """
        if page_key == "home":
            return t("header.home")
        named = self._page_titles.get(page_key)
        if named:
            return named
        step = self._step_on(page_key)
        return self._activity_title(step) if step else W.readable(page_key)

    def leave_episode(self) -> None:
        """Close the open episode and draw the podcast's level again.

        What choosing one of the podcast's own steps means: the strip
        carries both levels, so those steps are reachable from inside an
        episode -- and an episode's steps under a podcast step you have
        gone back to is the strip saying you are somewhere you have left.

        What the window cannot do for itself is work out the podcast's
        workflow, which is read from the show. So it says so -- whoever
        opened the show draws the strip and the page again -- and then
        does the half that needs nothing, which is what makes it work
        with no show attached at all.
        """
        self.up_requested.emit()
        self.set_open_episode(None)

    def _sidebar_remove(self, kind: str, payload) -> None:
        if kind == "show":
            self.show_forgotten.emit(payload)

    def _sidebar_chosen(self, kind: str, payload) -> None:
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

    def open_palette(self) -> None:
        """Ctrl+K, and the click that lands in the field.

        The list opens with it, because a field that answers only once you
        have typed something gives no sign that it answers at all.
        """
        self.header.prompt.setFocus()
        self.palette.open()
        self._place_palette()

    def close_palette(self) -> None:
        """Escape: the list goes, and the field says where you are again.

        Said here rather than left to the focus leaving the field, because
        Escape is also how somebody says "I have changed my mind" without
        going anywhere else.
        """
        self.palette.close_up()
        self.header.prompt.restore()

    def _asked_for(self, query: str) -> None:
        """Somebody typed. Show what there is, and keep it under the field."""
        if not self.palette.isVisible():
            self.palette.show()
            self.palette.raise_()
        self.palette.can_ask = self.ask_the_assistant is not None
        self.palette.refresh(query)
        self._place_palette()

    def ask(self, question: str) -> None:
        """Put the question to whatever can answer it, off this thread.

        As a task, because a model on this machine takes seconds and a
        window that stops for them is a window that looks broken. The
        answer comes back on the worker thread and is handed to the one
        that draws -- Qt's rule, and breaking it does not raise, it
        corrupts the heap.
        """
        if self.ask_the_assistant is None or self.tasks is None:
            return
        self.palette.show_answer(t("prompt.asking"))

        def work():
            said = self.ask_the_assistant(question)
            self.when_drawing(
                lambda: self.palette.show_answer(said or t("prompt.no_answer")))

        self.tasks.run(t("prompt.asking"), work, owner="assistant")

    def _place_palette(self) -> None:
        """Under the field, lined up with its left edge.

        It used to open in the middle of the window, which is where a
        dialog goes. This is a list of what the field has found, so it
        hangs from the field.
        """
        field = self.header.prompt
        corner = field.mapTo(self, QPoint(0, field.height() + 4))
        self.palette.setFixedWidth(max(field.width(), 320))
        self.palette.move(corner)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The mask is the window's own size, so it is cut again at every
        # size the window takes.
        self.round_the_corners()
        self._keep_the_size_asked_for()
        if self.palette.isVisible():
            self._place_palette()

    def set_status(self, text: str) -> None:
        # Kept as well as shown. The status line says one thing at a time
        # and forgets it, so what the user saw two minutes ago -- which is
        # usually what they are trying to report -- was gone. Named, because
        # a line with no source reads as something the application knows
        # rather than as what it put on screen.
        L.say(text, source="status")
        self.status_said.emit(text)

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
        self.panel.show_progress(running)

    @property
    def current_episode(self) -> int | None:
        """Which episode is open. Read-only -- see :meth:`set_open_episode`."""
        return self._current_episode

    def set_open_episode(self, episode_id: int | None,
                         title: str = "") -> None:
        """Say which episode is open, and everything that follows from it.

        The one writer, so that everything derived from "which episode is
        open" is here rather than repeated beside each caller: the plugins are
        told when one is left, the bookmark button follows, the trail names it
        and the strip offers the way up out of it. The first two used to be
        the caller's job, and `episode_closed` was declared, routed by the base
        class, documented and listened for while being sent by nobody -- so a
        plugin kept showing the episode it was last told about, and could start
        work against an id the user had already left.

        *title* comes with the id because they are one fact. Kept apart, the
        trail could go on naming an episode the user had left.

        `current_episode` is read-only for the same reason: assigning it
        directly would skip all of this, and now cannot.

        Silent when the same episode is set again: the workflow is redrawn
        whenever a plugin is switched, and nothing was left.
        """
        was = self._current_episode
        if episode_id is not None and episode_id != was:
            L.say(f"episode {episode_id}: {title}", source="window")
        self._current_episode = episode_id
        self._episode_title = title
        self.header.allow_bookmark(episode_id is not None)
        if was is not None and was != episode_id:
            # No payload: the contract is `episode_closed()` with no arguments,
            # so anything put here would be unreachable from a plugin.
            self.emit_event("episode_closed")
        if episode_id is None:
            # Here rather than beside each caller, for the reason everything
            # else derived from "which episode is open" is here: a player
            # going on playing an episode the user has left is the drawer
            # saying they are somewhere they are not.
            self.player.clear()

    def name_the_show(self, name: str) -> None:
        """Which podcast is open, by name.

        The first crumb of every trail inside it, and what the podcast's own
        page is called. One writer, because they are one fact.
        """
        self._show_name = name
        self._page_titles["show"] = name

    def show_the_show(self, name: str, where: str, episodes: list,
                      author: str = "", description: str = "") -> None:
        """Draw the podcast's own page: what it holds, and the way in.

        The trail and the strip follow from the page, so there is nothing to
        set here beyond saying which podcast this is.
        """
        self.name_the_show(name)
        self.set_open_episode(None)
        self.show_page_view.show_this(name, where, episodes, author, description)
        self.show_page("show")

    def open_first_step(self) -> None:
        """Open the first step on the strip that has a page.

        What opening a podcast or an episode does. Both used to land on the
        workflow page -- every step of the workflow with its state beside it
        -- which answers a question nobody opening an episode is asking.
        The list is a map; the user wanted the work. The map is still one
        click away, on the strip's tab and on the breadcrumb.

        The strip holds the rows already, so they are not passed in: they
        were travelling out of the launcher and back for an object that had
        them. The page is the fallback for a workflow nothing can serve yet,
        where it is the only thing there is to show.
        """
        for _phase, activity in self.top_bar.innermost():
            if self.page_for(activity.id) in self.pages:
                self.open_activity(activity.id)
                return
        self.show_page("workflow")

    def show_no_episodes(self, show_name: str) -> None:
        """A show is open and has nothing in it yet."""
        self.name_the_show(show_name)
        self.set_open_episode(None)
        self.workflow_page.show_nothing_yet(show_name)
        self.show_page("workflow")

    def show_episode(self, title: str, subtitle: str, rows,
                     show_name: str = "", episode_id: int | None = None,
                     missing=None, show_rows=()) -> None:
        """An episode's workflow, landed on the work. What opening one does."""
        self.draw_episode(title, subtitle, rows, show_name, episode_id,
                          missing, show_rows)
        self.open_first_step()

    def draw_episode(self, title: str, subtitle: str, rows,
                     show_name: str = "", episode_id: int | None = None,
                     missing=None, show_rows=()) -> None:
        """The same, without moving the page. What a redraw needs.

        A step's state is read from the data, so writing a field means
        drawing the workflow again -- and drawing it by opening the episode
        again landed the user on its first step: editing a field in the
        metadata form and pressing Tab threw you onto the Import audio page.
        """
        self.name_the_show(show_name or t("app.name"))
        # The page itself says what the episode is, so the line under the
        # trail carries the progress rather than repeating the name
        # underneath itself.
        self._episode_note = subtitle
        self.set_open_episode(episode_id, title)
        self.workflow_page.show_workflow(title, subtitle, rows, missing)
        # The strip keeps its own mark across a rebuild -- it remembers the
        # phase and sets it on each chip it makes -- so a redraw needs nothing
        # put back.
        #
        # Both levels when the caller has the podcast's: its steps, then
        # this episode's after them.
        if show_rows:
            self.top_bar.show_phases(show_rows, inside=rows,
                                     through=self.THE_EPISODES)
        else:
            self.top_bar.show_phases(rows)
