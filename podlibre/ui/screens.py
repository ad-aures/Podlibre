"""
The screens Podlibre itself provides.

Shows and Tasks. Neither runs a plugin, neither touches the network, and neither
blocks: Shows reads the library and opens show files, which is local and fast,
and Tasks is a drawing of the task registry that redraws when the registry says
something changed.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressBar, QPushButton,
                               QSizePolicy,
                               QScrollArea, QVBoxLayout, QWidget)

from .. import capabilities as C
from ..i18n import t
from .theme import TOKENS as _THEME_TOKENS
from .theme import in_force as theme_in_force
from ..tasks import CANCELLED, DONE, FAILED, RUNNING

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


def _clear(layout) -> None:
    """Empty a layout, destroying what was in it.

    Qt keeps a widget alive after it is taken out of a layout, so a redraw that
    only takes them out leaks one of everything per refresh.

    Unparented before being deleted, because deleteLater runs at the next turn
    of the event loop: until then the widget is still a child, still has its old
    geometry, and still paints there. A redraw would briefly show the old rows
    underneath the new ones.
    """
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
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
    heading = _label(title, "ScreenTitle")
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

        new = QPushButton(t("shows.new"))
        new.clicked.connect(self.create)
        add = QPushButton(t("shows.add"))
        add.clicked.connect(self.add_existing)
        self.forget_button = QPushButton(t("shows.remove"))
        self.forget_button.clicked.connect(self._forget_selected)
        self.forget_button.setToolTip(t("shows.remove_hint"))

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
        self._new = QPushButton(t("show.new_episode"))
        self._new.clicked.connect(self.episode_wanted.emit)
        self._folder = QPushButton(t("show.folder"))
        self._folder.clicked.connect(self.folder_wanted.emit)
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


class TasksScreen(QWidget):
    """Everything slow, with a Stop button on each.

    A drawing of the task registry. The registry lives in the supervisor and is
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
        self.refresh()

    def something_changed(self) -> None:
        """Ask for a redraw. Several asks in a burst produce one."""
        if self.isVisible() and not self._pending.isActive():
            self._pending.start()

    def showEvent(self, event):
        """Catch up on whatever happened while this screen was not on show."""
        super().showEvent(event)
        self.refresh()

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
        card = QWidget()
        card.setObjectName("Card")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(12)

        lines = QVBoxLayout()
        lines.setSpacing(3)
        lines.addWidget(_label(task.title))
        detail = task.note or task.error or ""
        owner = self.owner_names.get(task.owner, task.owner)
        if owner:
            detail = f"{owner}  ·  {detail}" if detail else owner
        lines.addWidget(_label(detail, "ScreenSubtitle", wrap=True))
        if task.state == RUNNING:
            bar = QProgressBar()
            bar.setTextVisible(False)
            if task.total:
                bar.setRange(0, task.total)
                bar.setValue(task.done)
            else:
                bar.setRange(0, 0)
            lines.addWidget(bar)
        layout.addLayout(lines, 1)

        key, style = {
            RUNNING: ("tasks.running", "PillCurrent"),
            DONE: ("tasks.finished", "PillDone"),
            FAILED: ("tasks.failed", "PillFailed"),
            CANCELLED: ("tasks.stopped", "PillReady"),
        }[task.state]
        state = _label(t(key), style)
        layout.addWidget(state)

        if task.state == RUNNING:
            stop = QPushButton(t("tasks.stop"))
            stop.clicked.connect(lambda _=False, i=task.id:
                                 self.stop_requested.emit(i))
            layout.addWidget(stop)
        return card


class PreferencesScreen(QWidget):
    """Appearance and language, applied as they are chosen.

    Both are small on purpose. A theme is thirteen colours in a file and a
    language is a catalogue; neither should need a settings tree to reach.
    """

    theme_chosen = Signal(str)
    language_chosen = Signal(str)

    def __init__(self, themes: dict, languages: dict, *, theme: str = "light",
                 language: str = "en", parent=None):
        super().__init__(parent)
        page, outer, self._headings = _screen(t("prefs.title"), t("prefs.subtitle"))
        # Kept because this screen redraws itself when the language changes,
        # which is the one screen where that is certain to happen.
        self._themes, self._languages = themes, languages
        self._theme, self._language = theme, language
        self._groups = QVBoxLayout()
        self._groups.setContentsMargins(0, 0, 0, 0)
        self._groups.setSpacing(14)
        outer.addLayout(self._groups)
        outer.addStretch(1)
        self._draw()

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(page)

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

    def chose(self, *, theme: str | None = None, language: str | None = None):
        """Remember what is now in force, so the right button looks chosen."""
        self._theme = theme or self._theme
        self._language = language or self._language

    def _draw(self) -> None:
        _clear(self._groups)
        self._groups.addWidget(self._group(
            t("prefs.theme"), t("prefs.theme_hint", count=len(_THEME_TOKENS)),
            [(key, value.name) for key, value in sorted(self._themes.items())],
            self._theme, self.theme_chosen))
        self._groups.addWidget(self._group(
            t("prefs.language"), t("prefs.language_hint"),
            sorted(self._languages.items()), self._language,
            self.language_chosen))

    def _group(self, title: str, hint: str, options, chosen: str,
               signal) -> QWidget:
        card = QWidget()
        card.setObjectName("Card")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(4)
        layout.addWidget(_label(title))
        layout.addWidget(_label(hint, "ScreenSubtitle", wrap=True))

        row = QHBoxLayout()
        row.setSpacing(8)
        row.setContentsMargins(0, 8, 0, 0)
        for key, label in options:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(key == chosen)
            if key == chosen:
                button.setProperty("variant", "primary")
            button.clicked.connect(lambda _=False, k=key: signal.emit(k))
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        return card


def _state_word(state: str) -> str:
    """A plugin's state, translated, or the bare word if nobody translated it."""
    key = f"plugins.state.{state}"
    said = t(key)
    return state if said == key else said


def capability_words(name: str, permissions=None) -> tuple[str, str]:
    """A capability's name and explanation, in words a podcaster can judge.

    Read off the capability table rather than a dictionary in here: the strings
    belong in the catalogue with every other string, and a capability nobody
    has taught this module about still draws something truthful.
    """
    capability = C.BY_NAME.get(name)
    if capability is None:
        return name, ""
    title = t(capability.title_key)
    hint = t(capability.hint_key)
    if capability.detail is not None and permissions is not None:
        key, arguments = capability.detail(permissions)
        hint = t(key, **arguments)
    return title, hint


class PermissionDialog(QDialog):
    """What a plugin is asking for, in words, before it runs.

    One switch per capability, each on by default — the plugin asked for them
    and the user chose to install it — and each refusable. Refusing does not
    stop the plugin installing: it loads and does what it still can.
    """

    def __init__(self, manifest, asking, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("plugins.permission_title"))
        self.setMinimumWidth(460)
        self._switches: dict[str, QCheckBox] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(6)

        layout.addWidget(_label(
            t("plugins.permission_asks", name=manifest.name), "ScreenTitle"))
        if manifest.description:
            layout.addWidget(_label(manifest.description, "ScreenSubtitle",
                                    wrap=True))
        layout.addSpacing(10)

        for capability in asking:
            title, explanation = capability_words(capability,
                                                  manifest.permissions)
            switch = CheckBox(title)
            switch.setChecked(True)
            self._switches[capability] = switch
            layout.addWidget(switch)
            layout.addWidget(_label("      " + explanation, "ScreenSubtitle",
                                    wrap=True))
            layout.addSpacing(4)

        layout.addSpacing(8)
        buttons = QDialogButtonBox()
        allow = buttons.addButton(t("plugins.allow"),
                                  QDialogButtonBox.ButtonRole.AcceptRole)
        allow.setProperty("variant", "primary")
        buttons.addButton(t("plugins.not_now"),
                          QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def allowed(self) -> list[str]:
        return [c for c, switch in self._switches.items() if switch.isChecked()]

    @classmethod
    def ask(cls, manifest, asking, parent=None) -> list[str]:
        """Show it, and return what the user allowed. Empty if they declined."""
        dialog = cls(manifest, asking, parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        return dialog.allowed()


class PluginsScreen(QWidget):
    """Every plugin: what it provides, where it appears, what it may touch."""

    #: A right was given or taken back: plugin id, capability, allowed.
    permission_changed = Signal(str, str, bool)

    def __init__(self, consent, parent=None):
        super().__init__(parent)
        self.consent = consent
        self._plugins: list = []

        page, outer, self._headings = _screen(t("plugins.title"),
                                              t("plugins.subtitle"))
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
        # Drawn now, not only when plugins arrive. Without this the screen is
        # blank for anyone who has none -- no list and no explanation, which
        # reads as broken rather than as empty.
        self.refresh()

    def set_plugins(self, plugins: list) -> None:
        """*plugins* is ``[(manifest, state), …]`` — state being a short word."""
        self._plugins = list(plugins)
        self.refresh()

    def retranslate(self) -> None:
        self._headings[0].setText(t("plugins.title"))
        self._headings[1].setText(t("plugins.subtitle"))
        self.refresh()

    def refresh(self) -> None:
        _clear(self._rows)
        if not self._plugins:
            self._rows.addWidget(_label(t("plugins.none"), "ScreenSubtitle"))
        for manifest, state in self._plugins:
            self._rows.addWidget(self._card(manifest, state))
        self._rows.addStretch(1)

    def _card(self, manifest, state: str) -> QWidget:
        card = QWidget()
        card.setObjectName("Card")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(10)
        name = _label(f"{manifest.name}  ·  {manifest.version}")
        top.addWidget(name)
        top.addStretch(1)
        # A state nobody wrote a string for shows as the word itself rather
        # than as `plugins.state.whatever`. A dotted key on screen is the most
        # common way a missing translation surfaces here.
        top.addWidget(_label(_state_word(state),
                             "PillDone" if state == "running" else
                             "PillFailed" if state == "failed" else "PillReady"))
        layout.addLayout(top)

        if manifest.description:
            layout.addWidget(_label(manifest.description, "ScreenSubtitle",
                                    wrap=True))

        provides = [a.display_title(t) for a in manifest.activities]
        where = [t(f"surface.{s.kind}") for s in manifest.surfaces]
        detail = []
        if provides:
            detail.append(t("plugins.provides", steps=", ".join(provides)))
        if where:
            detail.append(t("plugins.appears", where=", ".join(sorted(set(where)))))
        if manifest.fields:
            detail.append(t("plugins.adds_fields",
                            fields=", ".join(f.key for f in manifest.fields)))
        if detail:
            layout.addWidget(_label("  ·  ".join(detail), "ScreenSubtitle",
                                    wrap=True))

        asked = [c for c in manifest.permissions.names
                 if C.needs_consent(c)]
        granted = self.consent.allowed(manifest.id)
        if asked:
            row = QHBoxLayout()
            row.setContentsMargins(0, 8, 0, 0)
            row.setSpacing(14)
            for capability in asked:
                title, hint = capability_words(capability, manifest.permissions)
                box = CheckBox(title)
                box.setChecked(capability in granted)
                box.setToolTip(hint)
                # A checkbox, because this is a setting with two states rather
                # than an action. The chips it replaces could only be clicked to
                # refuse: once a capability was off there was no way back to it
                # from this screen at all.
                box.toggled.connect(
                    lambda allowed, p=manifest.id, c=capability:
                    self.permission_changed.emit(p, c, allowed))
                row.addWidget(box)
            row.addStretch(1)
            layout.addLayout(row)
        else:
            layout.addWidget(_label(t("plugins.asks_nothing"), "ScreenSubtitle"))
        return card


class WelcomeScreen(QWidget):
    """What Podlibre looks like before there is anything in it.

    GNOME calls this a status page: a mark, a sentence, and the one or two
    things worth doing. An empty list with buttons under it says "something is
    missing"; this says "here is where to start", which is the same screen
    doing a different job.

    Importing a feed is offered first, deliberately. A podcaster with a show
    already published is working inside a minute, and that is the whole argument
    for shipping the RSS importer in the first version.
    """

    import_requested = Signal()
    create_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 40, 40, 40)
        outer.addStretch(1)

        # A column of a known width. A word-wrapped QLabel cannot work out how
        # tall it needs to be until something has told it how wide it is, and
        # without that it reports one line and draws over whatever is under it.
        column = QWidget()
        column.setFixedWidth(460)
        middle = QVBoxLayout(column)
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)

        mark = _label("◉", "WelcomeMark")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(96, 96)
        middle.addWidget(mark, alignment=Qt.AlignmentFlag.AlignHCenter)
        middle.addSpacing(18)

        title = _label(t("welcome.title"), "ScreenTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        middle.addWidget(title)
        middle.addSpacing(6)

        lede = _label(t("welcome.lede"), "ScreenSubtitle", wrap=True)
        lede.setAlignment(Qt.AlignmentFlag.AlignCenter)
        middle.addWidget(lede)
        middle.addSpacing(22)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        importer = QPushButton(t("welcome.import"))
        importer.setProperty("variant", "primary")
        importer.clicked.connect(self.import_requested)
        create = QPushButton(t("welcome.create"))
        create.clicked.connect(self.create_requested)
        buttons.addWidget(importer)
        buttons.addWidget(create)
        middle.addLayout(buttons)
        middle.addSpacing(26)

        hint = _label(t("welcome.palette"), "WelcomeHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        middle.addWidget(hint)

        outer.addWidget(column, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(2)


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
        self._remove = QPushButton(t("editor.remove"))
        self._remove.clicked.connect(self._remove_chosen)
        self._duplicate = QPushButton(t("editor.duplicate"))
        self._duplicate.clicked.connect(self._duplicate_current)
        self._delete = QPushButton(t("editor.delete"))
        self._delete.clicked.connect(self._delete_current)
        self._save = QPushButton(t("editor.save"))
        self._save.setProperty("variant", "primary")
        self._save.clicked.connect(self._save_current)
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
                      shipped: set) -> None:
        """Everything it needs: the workflows, every activity that exists, which
        workflow the show uses, and which of them are Podlibre's own."""
        self._workflows = list(workflows)
        self._known = dict(known)
        self._shipped = set(shipped)

        self._chooser.clear()
        for workflow in self._workflows:
            item = QListWidgetItem(workflow.name)
            item.setData(Qt.ItemDataRole.UserRole, workflow.id)
            if workflow.id in self._shipped:
                item.setToolTip(t("editor.shipped"))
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
        self._delete.setEnabled(wanted not in self._shipped)
        self.workflow_chosen.emit(wanted)

    def _fill_columns(self) -> None:
        self._in.clear()
        self._out.clear()
        if self._current is None:
            return
        inside = list(self._current.activity_ids)
        for activity_id in inside:
            self._in.addItem(self._row_for(activity_id))
        for activity_id, activity in sorted(self._known.items()):
            # Only steps of this workflow's own level: a show step in an
            # episode workflow would never be reachable.
            if activity_id in inside or activity.scope != self._current.scope:
                continue
            self._out.addItem(self._row_for(activity_id))

    def _row_for(self, activity_id: str) -> QListWidgetItem:
        activity = self._known.get(activity_id)
        label = activity.display_title(t) if activity else activity_id
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, activity_id)
        return item

    # -- editing ------------------------------------------------------------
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
            self.workflow_saved.emit(_slug(name), name.strip(), self.steps())

    def _delete_current(self) -> None:
        if self._current is not None and self._current.id not in self._shipped:
            self.workflow_deleted.emit(self._current.id)

    def _save_current(self) -> None:
        """Saving a shipped workflow makes a copy instead of writing over it."""
        if self._current is None:
            return
        if self._current.id in self._shipped:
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
