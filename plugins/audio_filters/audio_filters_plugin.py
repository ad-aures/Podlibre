"""The audio filters, as one step of an episode's workflow.

One step and one page. Noise, dynamics and level are decided together and
applied in one pass: four separate steps meant four files on disk, four
buttons to press in the right order, and a workflow strip that said
"prepare" four times for one decision.

The page is a rack: four filters, each with a switch and its own dials, in
the order the sound goes through them. Above the rack are the instruments
-- a spectrum, meters, the passage as a wave -- and a Play button that
renders half a minute through the chain and plays it in Podlibre's player,
so that what a dial does is heard and seen before anything is written.
What is on, and how hard, is stored in the show file against the workflow
in use -- the way this podcast is made travels with the folder, and so
should the settings that go with it.

Nothing here does any signal processing or any measuring: that is in
:mod:`filters`, :mod:`loudness` and :mod:`metering`, which know nothing
about Podlibre. Nothing here paints, either: that is :mod:`dials` and
:mod:`scopes`. What this module does is the part that has to know about
the application -- finding the episode's audio, keeping the settings, and
writing the result beside the original rather than over it.
"""
import os
import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QVBoxLayout,
                               QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Plugin, Step

from . import chain, presets
from .chain import ALONE, FILTERS, TOGETHER, AFilter, Knob     # noqa: F401
from .dials import Control, Lamp, Module, Power, Rewind, Transport, ink
from .scopes import Bridge, Curve, Figures, Spectrum, Wave

#: The one step all four filters are part of. It matches the step Podlibre
#: ships, so this plugin takes it over rather than adding a fifth thing.
STEP = "filter_audio"

#: What the filtered copy can be written as. Anything else that can be read
#: -- .m4a, .opus -- is written as a WAV.
WRITABLE = (".wav", ".flac", ".ogg", ".mp3", ".aiff")

#: The dials drawn smaller. A compressor's timing is set once and left; its
#: threshold and ratio are what a hand goes back to.
MINOR = ("attack_ms", "release_ms")

#: The entry in the list of presets that is the user's own saved default,
#: and the key it is kept under in this plugin's settings.
MINE = "mine"
DEFAULT_KEY = "default"

#: How long the dials have to be left alone before a passage being listened
#: to is rendered again, in milliseconds. Long enough that turning a dial
#: through ten values renders once, short enough to feel like the dial did
#: it.
PATIENCE_MS = 350

#: How often the instruments are redrawn while something plays.
FRAME_MS = 33

#: How long the player may say it is not playing before the page believes
#: it, in seconds. Handed another file -- the passage as recorded for the
#: passage as filtered, or one rendered again -- a player is stopped for
#: the moment it takes to open it, and a page that took that for somebody
#: pressing Stop stopped listening every time a dial was turned.
GRACE = 0.6
#: How long before the end of the passage a part that runs up to it goes
#: round again, in milliseconds: at the very end the player has stopped,
#: and starting it again is a click where there should be a loop.
LOOP_EARLY_MS = 120


def written_as(source: str, suffix: str) -> str:
    """Where the filtered copy of *source* goes: beside it, named for what
    was done."""
    root, extension = os.path.splitext(source)
    if extension.lower() not in WRITABLE:
        extension = ".wav"
    return f"{root}.{suffix}{extension}"


def clock(ms: int) -> str:
    """``m:ss``, for saying where in the episode a passage is."""
    seconds = max(0, int(ms)) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


class _Page(QWidget):
    """The page, which says when it comes on screen and when it leaves.

    The instruments are redrawn by a clock, and a clock that goes on
    ticking under a page nobody is looking at is thirty wake-ups a second
    for the life of the window.
    """

    def __init__(self, shown, hidden):
        super().__init__()
        self._shown, self._hidden = shown, hidden

    def showEvent(self, event):
        super().showEvent(event)
        self._shown()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._hidden()


class Rack(QWidget):
    """The four filters, left to right in the order the sound takes.

    In one row where there is room for it, with an arrow drawn between
    each and the next. In two rows of two where there is not: a window at
    its narrowest still has to show every dial, and a row that scrolls
    sideways hides the last filter in the chain, which is the one that
    sets the level.
    """

    GAP = 16

    def __init__(self, modules, parent=None):
        super().__init__(parent)
        self.modules = list(modules)
        self._across = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(self.GAP)
        self._grid.setVerticalSpacing(12)
        self._arrange(len(self.modules))

    def _needed(self) -> int:
        return (sum(one.minimumSizeHint().width() for one in self.modules)
                + self.GAP * (len(self.modules) - 1))

    def _arrange(self, across: int) -> None:
        if across == self._across:
            return
        self._across = across
        for one in self.modules:
            self._grid.removeWidget(one)
        for index, one in enumerate(self.modules):
            self._grid.addWidget(one, index // across, index % across)
        for column in range(len(self.modules)):
            self._grid.setColumnStretch(column, 0)
        # The compressor has the most on it, so it takes what is left over.
        self._grid.setColumnStretch(1, 1)
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(len(self.modules) if self.width() >= self._needed()
                      else 2)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        # Never wider than two of them: the row is given up before the
        # page is made to scroll sideways.
        widths = sorted(one.minimumSizeHint().width() for one in self.modules)
        hint.setWidth(widths[-1] + widths[-2] + self.GAP)
        return hint

    def paintEvent(self, _event):
        """The arrows: one in each gap between two filters side by side."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(ink("text_faint"), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        for here, there in zip(self.modules, self.modules[1:]):
            a, b = QRectF(here.geometry()), QRectF(there.geometry())
            if abs(a.center().y() - b.center().y()) > 4:
                continue
            x, y = (a.right() + b.left()) / 2, a.center().y()
            painter.drawPolyline([QPointF(x - 2.5, y - 5), QPointF(x + 2.5, y),
                                  QPointF(x - 2.5, y + 5)])


class AudioFiltersPlugin(Plugin):
    """Noise, dynamics and level, as one step of the workflow."""

    name = "Audio filters"
    identifier = "org.podlibre.audio_filters"
    author = "Podlibre"
    version = "3.0.0"
    date = "2026-12-22"

    #: Where to read more about it. Shown on the Plugins screen.
    homepage = "https://codeberg.org/adaures/Podlibre"
    uses = ["audio"]

    #: The id matches the one Podlibre ships, so this replaces that step
    #: rather than appearing beside it. It needs audio before it can start,
    #: so it reads as waiting until some arrives.
    steps = [Step(STEP, phase="prepare", requires=["audio_file"],
                  produces=["loudness_lufs"])]

    #: How loud it turned out. Shared, so an exporter can check an episode is
    #: at the level a host wants without knowing this plugin exists.
    #:
    #: `audio_file`, which the step requires, is declared by whatever imports
    #: audio -- the plugin that sets a field is the one that should define it.
    #: Without such a plugin the field does not exist, and a step requiring a
    #: field nothing defines reads as "not ready", which is true.
    fields = [Field("loudness_lufs", on="episode", type="number")]

    # ---- the page --------------------------------------------------------
    def build(self):
        #: The passage last rendered, or None; and a number that goes up
        #: every time one is asked for, so a rendering that arrives after
        #: a newer one was asked for is known to be old.
        self._rendering = None
        self._asked = 0
        self._busy = False
        #: Whether somebody is listening: pressed Play, and has not stopped
        #: it. It is what decides whether turning a dial renders again.
        self._listening = False
        #: Where the player said it was, and when it said so.
        self._heard = (0, 0.0)
        self._was_playing = False
        #: When the player was last known to be moving on this passage.
        self._moved_at = 0.0
        #: Which passage is being rendered and with what settings, to
        #: tell a rendering under way from the one Play would ask for.
        self._wanted = None
        #: Where Play starts from next, in milliseconds into the passage,
        #: when that is not where the player stopped: sent back to the
        #: start, or to the start of the part just chosen. Podlibre's
        #: player is moved by playing, so until Play is pressed the place
        #: is kept here and drawn from here.
        self._cue = None
        #: What the page holds with no podcast open, when there is nowhere
        #: to keep it.
        self._loose = None

        page = _Page(self._came_on_screen, self._left_the_screen)
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        # Inside something that scrolls: with the drawer open there is half
        # a window to draw in, and a rack cut off at the dials is worse
        # than one that has to be scrolled to.
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.Shape.NoFrame)
        scroller.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        inside.setObjectName("EditorPage")
        scroller.setWidget(inside)
        outer.addWidget(scroller)
        column = QVBoxLayout(inside)
        column.setContentsMargins(26, 20, 26, 20)
        column.setSpacing(12)

        column.addLayout(self._build_heading())
        column.addLayout(self._build_instruments(), 1)
        column.addLayout(self._build_transport())
        column.addWidget(self._build_rack())
        column.addLayout(self._build_foot())

        self._clock = QTimer(page)
        self._clock.setInterval(FRAME_MS)
        self._clock.timeout.connect(self._tick)
        self._patience = QTimer(page)
        self._patience.setSingleShot(True)
        self._patience.setInterval(PATIENCE_MS)
        self._patience.timeout.connect(self._render_again)

        # Escape lets go of the part chosen on the wave, from anywhere on
        # the page. Only while there is one: a shortcut that is always on
        # would take the key from whatever else Escape closes.
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), page)
        self._escape.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(lambda: self.wave.select(None))
        self._escape.setEnabled(False)

        # The space bar is Play and Stop, as it is on every machine that
        # plays sound. A shortcut of the window's and not the button's
        # own key: a button takes Space only while it is the last thing
        # clicked, so Space after Bypass was Bypass again, and Space after
        # a click on the wave was nothing at all. Qt keeps a shortcut
        # whose widget is hidden quiet, so this is Play only while this
        # page is the one showing.
        self._space = QShortcut(QKeySequence(Qt.Key.Key_Space), page)
        self._space.setContext(Qt.ShortcutContext.WindowShortcut)
        self._space.setAutoRepeat(False)    # held down, it is pressed once
        self._space.activated.connect(self.toggle_preview)
        # Which leaves the buttons here without a key, so Return is theirs.
        for button in page.findChildren(QAbstractButton):
            if button.focusPolicy() != Qt.FocusPolicy.NoFocus:
                self._on_return(button)

        self.retranslate()
        self._fill()
        self._new_episode()
        return page

    def _build_heading(self):
        """The title, and beside it the settings somebody already chose."""
        self.heading = QLabel()
        self.heading.setObjectName("ScreenTitle")
        self.explanation = QLabel()
        self.explanation.setObjectName("ScreenSubtitle")
        self.explanation.setWordWrap(True)

        self.preset_label = QLabel()
        self.preset_label.setObjectName("FieldLabel")
        self.preset_list = QComboBox()
        self.preset_list.setMinimumWidth(210)
        self.preset_list.activated.connect(self._preset_chosen)
        self.preset_label.setBuddy(self.preset_list)
        self.save_default = QPushButton()
        self.save_default.clicked.connect(self._save_as_mine)
        self.mark(self.save_default, "save")

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.heading, 1)
        row.addWidget(self.preset_label)
        row.addWidget(self.preset_list)
        row.addWidget(self.save_default)
        # The sentence under the whole row rather than under the title:
        # beside the presets it is squeezed into a column five lines tall
        # as soon as the window narrows.
        column = QVBoxLayout()
        column.setSpacing(4)
        column.addLayout(row)
        column.addWidget(self.explanation)
        return column

    def _build_instruments(self):
        """The spectrum and the wave on the left, the meters on the right."""
        self.spectrum = Spectrum()
        self.wave = Wave()
        self.wave.sought.connect(self._seek_in_passage)
        self.wave.chosen.connect(self._part_chosen)
        self.bridge = Bridge()
        self.figures = Figures()

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(self.spectrum, 1)
        left.addWidget(self.wave)
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.bridge, 1)
        right.addWidget(self.figures)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addLayout(left, 1)
        row.addLayout(right)
        return row

    def _build_transport(self):
        """Back to the start, play, bypass, and which half minute of the
        episode."""
        self.rewind = Rewind()
        self.rewind.clicked.connect(self.back_to_start)
        self.play_button = Transport()
        self.play_button.clicked.connect(self.toggle_preview)
        self.bypass = Lamp()
        self.bypass.toggled.connect(self._bypass_toggled)

        self.passage_label = QLabel()
        self.passage_label.setObjectName("FieldLabel")
        self.passage = QSlider(Qt.Orientation.Horizontal)
        self.passage.setSingleStep(1000)
        self.passage.setPageStep(10_000)
        self.passage.setMinimumWidth(140)
        self.passage.valueChanged.connect(self._passage_moved)
        self.passage_label.setBuddy(self.passage)
        self.passage_span = QLabel()
        self.passage_span.setObjectName("PlayerTime")
        self.status = QLabel()
        self.status.setObjectName("ScreenSubtitle")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored,
                                  QSizePolicy.Policy.Preferred)
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight
                                 | Qt.AlignmentFlag.AlignVCenter)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.rewind)
        row.addWidget(self.play_button)
        row.addWidget(self.bypass)
        row.addSpacing(8)
        row.addWidget(self.passage_label)
        row.addWidget(self.passage, 2)
        row.addWidget(self.passage_span)
        row.addWidget(self.status, 3)
        return row

    def _build_rack(self):
        """One panel per filter: its switch, then its dials."""
        #: ``filter id -> its switch``; ``(filter id, knob) -> its dial and
        #: figure``, and the same for the figure alone and for the word
        #: above it.
        self.boxes = {}
        self.controls = {}
        self.knobs = {}
        self.labels = {}
        self.modules = {}
        self.curve = Curve()

        for one in FILTERS:
            module = Module()
            inside = QVBoxLayout(module)
            inside.setContentsMargins(12, 12, 12, 10)
            inside.setSpacing(6)
            switch = Power()
            switch.toggled.connect(lambda _on, which=one.id:
                                   self._remember(which))
            self.boxes[one.id] = switch
            inside.addWidget(switch)

            dials = QHBoxLayout()
            dials.setSpacing(4)
            dials.addStretch(1)
            if one.id == "compress":
                dials.addWidget(self.curve, 0, Qt.AlignmentFlag.AlignVCenter)
                dials.addSpacing(6)
            for knob in one.knobs:
                control = Control(knob, 42 if knob.key in MINOR else 52,
                                  tall=52)
                control.moved.connect(lambda _value: self._followed())
                control.settled.connect(lambda which=one.id:
                                        self._remember(which))
                self.controls[(one.id, knob.key)] = control
                self.knobs[(one.id, knob.key)] = control.box
                self.labels[(one.id, knob.key)] = control.caption
                dials.addWidget(control, 0, Qt.AlignmentFlag.AlignBottom)
            dials.addStretch(1)
            inside.addLayout(dials, 1)
            self.modules[one.id] = module

        self.rack = Rack(self.modules[one.id] for one in FILTERS)
        return self.rack

    def _build_foot(self):
        """Apply, and how loud the episode is now."""
        self.run_button = QPushButton()
        self.run_button.setProperty("variant", "primary")
        self.run_button.clicked.connect(lambda: self.start(STEP))
        self.mark(self.run_button, "wave")
        self.measured = QLabel("")
        self.measured.setObjectName("ScreenSubtitle")
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.run_button)
        row.addWidget(self.measured)
        row.addStretch(1)
        return row

    def retranslate(self):
        self.heading.setText(self.t("screen.title"))
        self.explanation.setText(self.t("screen.explanation"))
        self.run_button.setText(self.t("screen.run"))
        self.run_button.setToolTip(self.t("screen.run.hint"))
        self.preset_label.setText(self.t("preset.label"))
        self.save_default.setText(self.t("preset.save"))
        self.save_default.setToolTip(self.t("preset.save.hint"))
        self.bypass.setText(self.t("preview.bypass"))
        self.bypass.setToolTip(self.t("preview.bypass.hint"))
        self.bypass.updateGeometry()
        self.play_button.setToolTip(self.t("preview.play.hint"))
        self.play_button.setAccessibleName(self.t("preview.play"))
        self.rewind.setToolTip(self.t("preview.rewind.hint"))
        self.rewind.setAccessibleName(self.t("preview.rewind"))
        self.wave.setToolTip(self.t("preview.wave.hint"))
        self.passage_label.setText(self.t("preview.passage"))
        self.passage.setToolTip(self.t("preview.passage.hint"))
        for one in FILTERS:
            said = self.t(f"filter.{one.id}.hint")
            # The short name on the panel, the whole one for whoever
            # cannot see the panel: four filters side by side have room
            # for a noun each and not for a sentence.
            self.boxes[one.id].setText(self.t(f"filter.{one.id}.short"))
            self.boxes[one.id].set_words(self.t("switch.on"),
                                         self.t("switch.off"))
            self.boxes[one.id].setAccessibleName(
                self.t(f"filter.{one.id}.title"))
            self.boxes[one.id].setToolTip(said)
            self.boxes[one.id].updateGeometry()
            for knob in one.knobs:
                control = self.controls[(one.id, knob.key)]
                name = self.t(f"knob.{knob.key}")
                control.caption.setText(name)
                control.dial.setAccessibleName(
                    f"{self.t(f'filter.{one.id}.title')}: {name}")
                for part in (control.caption, control.dial, control.box):
                    part.setToolTip(said)
        self.curve.setToolTip(self.t("scope.curve.hint"))
        self.spectrum.words = {"before": self.t("scope.before"),
                               "after": self.t("scope.after"),
                               "empty": self.t("preview.none")}
        self.bridge.words = {"in": self.t("scope.in"),
                             "out": self.t("scope.out"),
                             "reduction": self.t("scope.reduction"),
                             "loudness": self.t("scope.loudness")}
        self.figures.words = {"before": self.t("scope.before"),
                              "after": self.t("scope.after"),
                              "loudness": self.t("figure.loudness"),
                              "peak": self.t("figure.peak"),
                              "floor": self.t("figure.floor")}
        for scope in (self.spectrum, self.bridge, self.figures):
            scope.update()
        self._list_presets()
        self._say_where()
        self._describe()

    def episode_opened(self, episode_id, values):
        self._new_episode()
        self._describe()

    def episode_closed(self):
        self._new_episode()
        self.measured.setText("")

    def show_changed(self):
        """Another podcast: its own settings, which may be another
        workflow's. Or this one, with its audio changed under the page."""
        self._fill()
        self._describe()
        if self._rendering is not None and not self._still_there():
            self._new_episode()
        else:
            self._measure_the_slider()

    # ---- what is on, and how hard ----------------------------------------
    def _mine(self) -> dict:
        """The default this user saved, or nothing."""
        settings = self.settings
        kept = settings.get(DEFAULT_KEY) if settings is not None else None
        return kept if isinstance(kept, dict) else {}

    def stored(self) -> dict:
        """What the show has against the workflow in use, defaults filled in.

        Defaults rather than an empty page when nothing is stored: the
        numbers below are what these filters are for, and a page of blanks
        asks the reader to know what a compressor's ratio should be. The
        defaults are the user's own where they have saved some, and the
        filters' where they have not.

        What a show did store wins whole. A show made before these filters
        had as many dials holds fewer numbers than there are now, and the
        ones it lacks are the filters' own -- what that show was in fact
        being processed with -- not whatever this user has since made
        their default.
        """
        if self.show is None:
            return chain.clamped(self._loose if self._loose is not None
                                 else self._mine())
        kept = self.show.plugin_settings(self.id)
        return chain.clamped(kept) if kept else chain.clamped(self._mine())

    def _store(self, values: dict) -> None:
        """Keep them: in the show, or on the page when there is no show."""
        if self.show is None:
            self._loose = values
        else:
            self.show.set_plugin_settings(self.id, values)

    def _fill(self) -> None:
        """Put what is stored on the page, without writing it back."""
        values = self.stored()
        for one in FILTERS:
            mine = values[one.id]
            box = self.boxes[one.id]
            was = box.blockSignals(True)
            box.setChecked(mine["on"])
            box.blockSignals(was)
            for knob in one.knobs:
                self.controls[(one.id, knob.key)].setValue(mine[knob.key])
            self._enable(one)
        self._followed()
        self._name_the_preset(values)

    @staticmethod
    def _on_return(button) -> None:
        """Return and Enter press *button* while the keyboard is on it."""
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            pressed = QShortcut(QKeySequence(key), button)
            pressed.setContext(Qt.ShortcutContext.WidgetShortcut)
            pressed.activated.connect(button.click)

    def _enable(self, one: AFilter) -> None:
        """A filter that is off does not take numbers."""
        on = self.boxes[one.id].isChecked()
        self.modules[one.id].set_lit(on)
        for knob in one.knobs:
            self.controls[(one.id, knob.key)].setEnabled(on)

    def _on_the_page(self) -> dict:
        """What the dials say now, stored or not yet."""
        return {one.id: {"on": self.boxes[one.id].isChecked(),
                         **{knob.key: self.controls[(one.id, knob.key)].value()
                            for knob in one.knobs}}
                for one in FILTERS}

    def _followed(self) -> None:
        """A dial is being turned: redraw what costs nothing to redraw.

        The compressor's curve and the line the loudness is aiming at are
        drawn from the numbers alone, so they follow the hand. Everything
        drawn from audio waits for the hand to let go.
        """
        values = self._on_the_page()
        squeeze = values["compress"]
        self.curve.show_as(squeeze["threshold_db"], squeeze["ratio"],
                           squeeze["makeup_db"], squeeze["on"])
        level = values["normalise_loudness"]
        peak = values["normalise_peak"]
        target = level["target_lufs"] if level["on"] else None
        ceiling = (level["ceiling_dbfs"] if level["on"] else
                   peak["ceiling_dbfs"] if peak["on"] else None)
        self.bridge.target = target
        self.bridge.update()
        self.figures.target, self.figures.ceiling = target, ceiling
        self.figures.update()

    def _remember(self, filter_id: str) -> None:
        """Store this filter's row. One row changed, the whole mapping
        written.

        On letting go of a dial rather than at every value it passes
        through: each change is a write to the show file, and turning from
        -18 to -24 passes through five numbers nobody chose.
        """
        self._enable(chain.BY_ID[filter_id])
        values = self._on_the_page()
        self._store(values)
        self._followed()
        self._name_the_preset(values)
        self._settings_moved()

    # ---- presets ---------------------------------------------------------
    def _list_presets(self) -> None:
        """Fill the list: the user's own default first, then the shipped
        ones."""
        was = self.preset_list.blockSignals(True)
        self.preset_list.clear()
        if self._mine():
            self.preset_list.addItem(self.t("preset.mine"), MINE)
        for preset_id in presets.PRESETS:
            self.preset_list.addItem(self.t(f"preset.{preset_id}.title"),
                                     preset_id)
            self.preset_list.setItemData(
                self.preset_list.count() - 1,
                self.t(f"preset.{preset_id}.hint"),
                Qt.ItemDataRole.ToolTipRole)
        self.preset_list.setPlaceholderText(self.t("preset.custom"))
        self.preset_list.blockSignals(was)
        self.save_default.setEnabled(self.settings is not None)
        self._name_the_preset(self.stored())

    def _preset_values(self, preset_id: str) -> dict:
        if preset_id == MINE:
            return chain.clamped(self._mine())
        return presets.values(preset_id)

    def _name_the_preset(self, values: dict) -> None:
        """Show which preset the dials are at, or that they are at none.

        Worked out from the numbers rather than remembered: a preset
        chosen and then nudged is not that preset any more, and one
        arrived at by hand is.
        """
        found = -1
        for index in range(self.preset_list.count()):
            if self._preset_values(self.preset_list.itemData(index)) == values:
                found = index
                break
        was = self.preset_list.blockSignals(True)
        self.preset_list.setCurrentIndex(found)
        self.preset_list.blockSignals(was)

    def _preset_chosen(self, index: int) -> None:
        """Turn every dial to where the preset has it, and keep that."""
        preset_id = self.preset_list.itemData(index)
        if preset_id is None:
            return
        self._store(self._preset_values(preset_id))
        self._fill()
        self._settings_moved()

    def _save_as_mine(self) -> None:
        """Make what is on the page what a new podcast starts with.

        Kept in the application's settings, not the show's: it is this
        person's habit rather than this podcast's sound, and the next show
        they create should begin there.
        """
        settings = self.settings
        if settings is None:
            return
        settings.set(DEFAULT_KEY, self.stored())
        self._list_presets()
        self.say(self.t("preset.saved"))

    # ---- the passage, and listening to it --------------------------------
    def _clips(self) -> list:
        if self.show is None or self.episode_id is None:
            return []
        return self.show.clips(self.episode_id)

    def _still_there(self) -> bool:
        """Whether the recording the passage was read from is still the
        episode's."""
        return bool(self._clips())

    def _measure_the_slider(self) -> None:
        """Give the slider the episode's length to travel."""
        from . import preview

        total = sum(clip.duration_ms for clip in self._clips())
        was = self.passage.blockSignals(True)
        self.passage.setRange(0, max(0, total - preview.LENGTH_MS))
        self.passage.blockSignals(was)
        there = total > 0
        for widget in (self.rewind, self.play_button, self.bypass,
                       self.passage):
            widget.setEnabled(there)
        self._say_where()

    def _new_episode(self) -> None:
        """Another episode, or none: nothing rendered is about it."""
        from . import preview

        self._forget_the_passage()
        self._measure_the_slider()
        total = sum(clip.duration_ms for clip in self._clips())
        # A fifth of the way in. The first half minute of an episode is
        # its jingle, and the filters are for the talking.
        was = self.passage.blockSignals(True)
        self.passage.setValue(max(0, min(total // 5,
                                         total - preview.LENGTH_MS)))
        self.passage.blockSignals(was)
        self._say_where()

    def _forget_the_passage(self) -> None:
        self._asked += 1
        self._busy = False
        self._listening = False
        self._cue = None
        heard = self._where()
        if heard is not None and heard[1]:
            self.hush()
        if self._rendering is not None:
            self._rendering.forget()
            self._rendering = None
        for scope in (self.spectrum, self.wave, self.bridge):
            scope.clear()
        self.bridge.peaks, self.bridge.integrated = (None, None), None
        self.figures.rows = [(None, None)] * 3
        self.figures.update()
        self.curve.dot(None)

    def _say_where(self) -> None:
        """Which half minute, in the episode's own time, and whether what
        is drawn is still what the dials say."""
        from . import preview

        total = sum(clip.duration_ms for clip in self._clips())
        start = self.passage.value()
        end = min(total, start + preview.LENGTH_MS)
        span = f"{clock(start)} – {clock(end)}" if total else ""
        part = self._part()
        if span and part is not None:
            # In the episode's own time, like the passage beside it: the
            # part is somewhere to come back to in the editor.
            span += "   ·   " + self.t(
                "preview.part", start=clock(start + part[0]),
                end=clock(start + part[1]))
        self.passage_span.setText(span)
        if not total:
            said = self.t("screen.no_audio") if self.episode_id else ""
        elif self._busy:
            said = self.t("preview.rendering")
        elif self._rendering is None:
            said = ""
        elif self._stale():
            said = self.t("preview.stale")
        else:
            said = ""
        self.status.setText(said)
        self.status.setToolTip(said)

    def _stale(self) -> bool:
        """Whether the dials have moved since the passage was rendered."""
        rendering = self._rendering
        return (rendering is not None
                and (rendering.values != self.stored()
                     or rendering.start_ms != self.passage.value()))

    def _passage_moved(self, _value: int) -> None:
        self._say_where()
        self._settings_moved()

    def _settings_moved(self) -> None:
        """Something the passage depends on has changed.

        Rendered again only while somebody is listening. A render is a
        task -- it is on the Tasks tab, as everything slow is -- and one
        per turn of a dial with nobody listening would be twenty tasks
        that nobody asked for pushing the ones that matter off the list.
        Not listening, the page says the passage is out of date, and Play
        brings it up to date.
        """
        self._say_where()
        if self._listening and self._stale():
            self._patience.start()

    def _render_again(self) -> None:
        if self._listening and self._stale():
            self._render()

    def toggle_preview(self) -> None:
        """Play, or stop: what the round button and the space bar do.

        Which of the two is decided by what the button is showing, not by
        whether sound is coming out this instant: while a passage is being
        rendered for somebody who pressed Play, and in the moment the
        player takes to open a file, nothing is moving and a second press
        still means Stop.
        """
        heard = self._where()
        if self._going(heard):
            self._listening = False
            self.hush()
            return
        self._listening = True
        if self._busy and self._wanted == (self.passage.value(),
                                           self.stored()):
            return      # what is being rendered is what would be asked for
        if self._rendering is None or self._stale():
            self._render()
        else:
            # From where it was sent, or from where it stopped; `_play`
            # goes back to the start if that has run out.
            self._play(self._cue if self._cue is not None
                       else heard[0] if heard is not None else 0)

    def _going(self, heard, now: float | None = None) -> bool:
        """Whether, as far as anybody at the page can tell, it is playing.

        Moving; or about to, because the passage is being rendered for
        whoever pressed Play; or between two files, said to be stopped and
        about to go on -- only while the player still has this page's
        passage, because handed anything else it has not paused, it has
        left.
        """
        if heard is not None and heard[1]:
            return True
        if not self._listening:
            return False
        if self._busy:
            return True
        now = time.monotonic() if now is None else now
        return heard is not None and now - self._moved_at < GRACE

    # ---- one part of the passage ------------------------------------------
    def _part(self):
        """``(from, to)`` in milliseconds into the passage for the part
        chosen on the wave, or None when all of it plays."""
        rendering, chosen = self._rendering, self.wave.selection
        if rendering is None or chosen is None:
            return None
        return (int(chosen[0] * rendering.length_ms),
                int(chosen[1] * rendering.length_ms))

    def _bounds(self) -> tuple:
        """Where playing starts and where it stops: the part, or all of
        the passage."""
        part = self._part()
        if part is not None:
            return part
        return 0, self._rendering.length_ms if self._rendering else 0

    def _part_chosen(self, part) -> None:
        """A part was dragged out on the wave, or let go of."""
        self._escape.setEnabled(part is not None)
        self._say_where()
        if part is None or self._rendering is None:
            return
        # Chosen to be heard: from its start, now if something is
        # playing and at the next Play if not.
        first = self._bounds()[0]
        heard = self._where()
        if heard is not None and heard[1]:
            self._play(first)
        else:
            self._cue = first

    def back_to_start(self) -> None:
        """To the start of what plays: the part, or the passage."""
        if self._rendering is None:
            return
        first = self._bounds()[0]
        heard = self._where()
        if (heard is not None and heard[1]) or self._listening:
            self._play(first)
        else:
            self._cue = first

    def _render(self) -> None:
        """Render the passage on a worker thread, as a task.

        Everything the thread needs is read here, on the thread that
        draws: the show is a database connection and the dials are
        widgets, and neither may be touched from anywhere else.
        """
        from . import preview

        clips = self._clips()
        if not clips:
            self._listening = False
            self.say(self.t("screen.no_audio"))
            return
        start = self.passage.value()
        clip, offset = preview.locate(clips, start)
        # The recording, not the copy the clip may now point at: the step
        # always starts from the original, so the preview has to.
        path, values = clip.original_path, self.stored()
        self._asked += 1
        asked = self._asked
        self._busy = True
        self._wanted = (start, values)
        self._say_where()
        tasks = self.tasks

        def work():
            task = tasks.current() if tasks is not None else None

            def stopped() -> bool:
                return asked != self._asked or bool(
                    task is not None and tasks.get(task.id).cancelled)

            try:
                rendering = preview.render(path, offset, values,
                                           start_ms=start, stopped=stopped)
            except Exception as exc:                        # noqa: BLE001
                # Said on the page as well as recorded on the task: the
                # button is still turning, and has to be told to stop.
                # Under a name of its own, because `exc` is gone by the
                # time the drawing thread gets round to the job.
                error = exc
                self.drawing(lambda: self._rendered(asked, None, error))
                raise
            self.drawing(lambda: self._rendered(asked, rendering, None))

        title = self.t("preview.task")
        if tasks is None:
            threading.Thread(target=work, daemon=True,
                             name=f"{self.id}:preview").start()
        else:
            tasks.run(title, work, owner=self.id, name=f"{self.id}:preview")

    def _rendered(self, asked: int, rendering, error) -> None:
        """A rendering has arrived, on the thread that draws."""
        if asked != self._asked:
            # A newer one was asked for while this was being made.
            if rendering is not None:
                rendering.forget()
            return
        self._busy = False
        if error is not None:
            self._listening = False
            self.say(f"{type(error).__name__}: {error}")
            self._say_where()
            return
        if rendering is None:
            self._listening = False
            self._say_where()
            return

        # Where the passage being replaced had got to, so that the new one
        # carries on from the same word -- unless it is another passage.
        heard = self._where()
        last = self._rendering
        same = last is not None and last.start_ms == rendering.start_ms
        carry_on = heard is not None and same
        if not same:
            # Another half minute: a part of the last one is a part of
            # nothing now.
            self.wave.select(None)
            self._cue = None
        self._rendering = rendering
        self._show_the_passage()
        if self._listening:
            self._play(self._cue if self._cue is not None
                       else heard[0] if carry_on else 0)
        if last is not None:
            last.forget()
        self._say_where()

    def _show_the_passage(self) -> None:
        """Put the passage's measurements on the instruments, at rest."""
        analysis = self._rendering.analysis
        before, after = analysis.before, analysis.after
        self.spectrum.rest(analysis.centres, before.mean_spectrum,
                           after.mean_spectrum)
        self.wave.rest((before.low.tolist(), before.high.tolist()),
                       (after.low.tolist(), after.high.tolist()))
        self.bridge.peaks = (float(before.peak.max()),
                             float(after.peak.max()))
        self.bridge.integrated = after.lufs
        self.bridge.update()
        self.figures.rows = [(before.lufs, after.lufs),
                             (before.true_peak, after.true_peak),
                             (before.floor, after.floor)]
        self._followed()

    def _play(self, at: int = 0) -> None:
        """Hand the passage to Podlibre's player: filtered, or as it was."""
        rendering = self._rendering
        if rendering is None:
            return
        first, last = self._bounds()
        if not first <= at < last - min(250, (last - first) // 2):
            at = first          # outside what plays, or run out: its start
        self._cue = None
        path = (rendering.original if self.bypass.isChecked()
                else rendering.filtered)
        title = ""
        if self.show is not None and self.episode_id is not None:
            title = self.show.episode(self.episode_id).title
        # The drawer stays shut: the sound is drawn on this page, and the
        # drawer would open over the dials being turned to hear it.
        self._listening = self.listen(
            [(path, rendering.length_ms)],
            title=self.t("preview.title", title=title),
            at=int(at), reveal=False)
        self._heard = (int(at), time.monotonic())
        self._moved_at = time.monotonic()

    def _where(self):
        """``(ms into the passage, whether it is moving)`` when Podlibre's
        player is on this page's passage; None when it is on anything
        else, the episode included."""
        rendering = self._rendering
        heard = self.playhead()
        if rendering is None or heard is None:
            return None
        files, position, playing = heard
        if tuple(files) not in ((rendering.original,), (rendering.filtered,)):
            return None
        return int(position), bool(playing)

    def _bypass_toggled(self, _on: bool) -> None:
        """Swap what is being heard for the other rendering of it, at the
        same word."""
        heard = self._where()
        if heard is not None and (heard[1] or self._listening):
            self._play(heard[0])

    def _seek_in_passage(self, share: float) -> None:
        """Somebody clicked the wave: hear it from there."""
        if self._rendering is None:
            return
        self._listening = True
        self._play(int(share * self._rendering.length_ms))

    # ---- the clock -------------------------------------------------------
    def _came_on_screen(self) -> None:
        self._clock.start()

    def _left_the_screen(self) -> None:
        self._clock.stop()

    def _tick(self) -> None:
        """Thirty times a second while the page is showing: draw the
        instant the player has reached."""
        heard = self._where()
        now = time.monotonic()
        playing = heard is not None and heard[1]
        if playing:
            self._moved_at = now
        # Between two files: said to be stopped, and about to go on.
        between = (heard is not None and not playing and self._listening
                   and now - self._moved_at < GRACE)
        if self._busy:
            self.play_button.turn = (now * 320.0) % 360.0
            self.play_button.update()
        # The square whenever a press would stop it: `toggle_preview` asks
        # the same question, so the button never shows one thing and does
        # the other.
        self.play_button.show_as(self._going(heard, now), self._busy)
        part = self._part()
        if (part is not None and not playing and self._was_playing
                and self._listening and heard is not None
                and heard[0] >= part[1] - 150):
            # The part runs to the end of the passage and the player got
            # there first: round again all the same, and at once -- asked
            # before the wait below, which would be a silence in the loop.
            self._play(part[0])
            return
        if between:
            return                      # hold the frame that is drawn

        if not playing:
            if self._was_playing:
                # It stopped: back to the passage as a whole.
                self._was_playing = False
                if not self._busy and not self._patience.isActive():
                    self._listening = False
                if self._rendering is not None:
                    analysis = self._rendering.analysis
                    self.spectrum.rest(analysis.centres,
                                       analysis.before.mean_spectrum,
                                       analysis.after.mean_spectrum)
                self.curve.dot(None)
            at = self._cue if self._cue is not None and self._rendering \
                else None if heard is None else heard[0]
            self.wave.head(None if at is None
                           else at / max(1, self._rendering.length_ms))
            self.bridge.settle()
            return

        self._was_playing = True
        analysis = self._rendering.analysis
        ms = self._smoothly(heard[0])
        if part is not None and ms >= min(
                part[1], self._rendering.length_ms - LOOP_EARLY_MS):
            # The end of the part: round again, until somebody stops it.
            # A part is chosen to hear the same words while a dial is
            # turned, and that takes more than one hearing.
            self._play(part[0])
            return
        at = analysis.reading_at(ms)
        before, after = analysis.before, analysis.after
        taken = None if analysis.reduction is None else analysis.reduction[at]
        self.bridge.feed(before.peak[at], before.rms[at],
                         after.peak[at], after.rms[at], taken,
                         after.momentary[analysis.loudness_at(ms)])
        self.spectrum.feed(before.spectrum[at], after.spectrum[at])
        self.wave.head(min(1.0, ms / max(1, self._rendering.length_ms)))
        self.curve.dot(None if analysis.fed is None else analysis.fed[at])

    def _smoothly(self, reported: int) -> float:
        """Where the sound is now, between the player's own reports.

        A player says where it is a handful of times a second, and
        instruments drawn from those alone move in steps. Between two
        reports the sound has gone on at one second a second, so that is
        what is added.
        """
        now = time.monotonic()
        last, when = self._heard
        if reported != last:
            self._heard = (reported, now)
            return float(reported)
        return reported + min(250.0, (now - when) * 1000.0)

    # ---- how loud it is now ----------------------------------------------
    def _describe(self) -> None:
        """Say how loud the episode currently is, if anyone has measured it."""
        if self.show is None or self.episode_id is None:
            self.measured.setText("")
            return
        value = self.show.field(F.EPISODE, self.episode_id, "loudness_lufs")
        self.measured.setText("" if value is None else
                              self.t("screen.measured", lufs=value))

    # ---- the work --------------------------------------------------------
    def run(self, step):
        """Apply the chosen filters to every clip of the open episode.

        One pass and one new file per clip, whatever is on: four passes meant
        four whole copies of the episode on disk, each one read back from the
        last. The clip is pointed at the new file and the original stays, so
        the step can be undone by hand and a mistake costs nothing.

        Always from the recording: run again, it replaces the copy it made
        last time and does not filter it a second time.
        """
        show = self.show
        if show is None or self.episode_id is None or step != STEP:
            return
        clips = show.clips(self.episode_id)
        if not clips:
            self.say(self.t("screen.no_audio"))
            return
        values = self.stored()
        if not chain.chosen(values):
            self.say(self.t("screen.nothing_on"))
            return

        from . import filters            # numpy and pedalboard, when needed

        suffix = chain.suffix(values)
        measured = None
        with self.working(self.t(f"activity.{STEP}.title"),
                          total=len(clips)) as work:
            for number, clip in enumerate(clips, start=1):
                if work.stopped:
                    break
                samples, rate = filters.read(clip.original_path)
                samples = chain.process(samples, rate, values)

                written = written_as(clip.original, suffix)
                filters.write(os.path.join(show.directory, written), samples,
                              rate)
                show.set_clip_source(clip.id, written)
                if clip.source not in (clip.original, written):
                    os.remove(clip.path)        # last time's copy

                measured = samples, rate      # the last clip's, for the label
                work.step(number, os.path.basename(written))

        # Measured from what is already in memory. Reading the file back to
        # measure it decoded the whole episode a second time.
        if measured is not None:
            self._record_loudness(show, *measured)
            self.say(self.t("screen.applied", count=len(clips)))

    def _record_loudness(self, show, samples, rate: int) -> None:
        """Write down how loud the audio now is, so anything else can read it."""
        from . import loudness

        measured = loudness.integrated(samples, rate)
        if measured is not None:
            # To the nearest whole number here, because a number field
            # keeps whole numbers and gets there by cutting: handed -17.7
            # it kept -17, and the page said an episode was a unit louder
            # than it was.
            show.set_field(F.EPISODE, self.episode_id, "loudness_lufs",
                           round(measured))
