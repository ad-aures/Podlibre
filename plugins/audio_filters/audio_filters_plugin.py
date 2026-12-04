"""The audio filters, as one step of an episode's workflow.

One step and one page. Noise, dynamics and level are decided together and
applied in one pass: four separate steps meant four files on disk, four
buttons to press in the right order, and a workflow strip that said
"prepare" four times for one decision.

The page is four filters with a checkbox each and their own numbers, and one
button that runs the ones that are on. What is on, and how hard, is stored
in the show file against the workflow in use -- the way this podcast is made
travels with the folder, and so should the settings that go with it.

Nothing here does any signal processing: that is in :mod:`filters`, which
knows nothing about Podlibre. What this module does is the part that has to
know -- finding the episode's audio, and writing the result beside the
original rather than over it.
"""
import os
import posixpath
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Plugin, Step

#: The one step all four filters are part of. It matches the step Podlibre
#: ships, so this plugin takes it over rather than adding a fifth thing.
STEP = "filter_audio"

#: What each filter writes into a filename, when it is the only one chosen.
#: Several at once write `.filtered`, because a chain of five suffixes names
#: nothing anybody can read.
ALONE = {"reduce_noise": "denoised", "compress": "compressed",
         "normalise_peak": "normalised", "normalise_loudness": "levelled"}
TOGETHER = "filtered"

#: What the filtered copy can be written as. Anything else that can be read
#: -- .m4a, .opus -- is written as a WAV.
WRITABLE = (".wav", ".flac", ".ogg", ".mp3", ".aiff")


def written_as(source: str, suffix: str) -> str:
    """Where the filtered copy of *source* goes: beside it, named for what
    was done."""
    root, extension = os.path.splitext(source)
    if extension.lower() not in WRITABLE:
        extension = ".wav"
    return f"{root}.{suffix}{extension}"


def recording_of(directory: str, source: str) -> str:
    """The recording a clip was filtered from, or *source* if it is one.

    Read from the name this plugin gave the copy: nothing else records which
    file a filtered one came from. Its extension may not be the copy's, so
    the folder is asked, and anything but one answer is no answer.
    """
    stem, _dot, suffix = os.path.splitext(source)[0].rpartition(".")
    if not stem or suffix not in (*ALONE.values(), TOGETHER):
        return source
    folder, wanted = os.path.split(stem)
    try:
        beside = os.listdir(os.path.join(directory, folder))
    except OSError:
        return source
    found = [name for name in beside if os.path.splitext(name)[0] == wanted]
    # Stored paths are spelled with "/" on every system.
    return posixpath.join(folder, found[0]) if len(found) == 1 else source


@dataclass(frozen=True)
class Knob:
    """One number a filter takes, and what it is allowed to be.

    The bounds are the filter's, not the spin box's: a ratio below 1 inverts
    a compressor and a target above -9 LUFS is louder than any host accepts,
    and a number nobody should enter should not be enterable.
    """

    key: str
    default: float
    low: float
    high: float
    step: float
    suffix: str = ""
    decimals: int = 1


@dataclass(frozen=True)
class AFilter:
    """One filter: what to call it, what runs it, and what it takes."""

    id: str
    #: The function in :mod:`filters`.
    runs: str
    knobs: tuple = ()
    #: Whether it is on until somebody says otherwise.
    on: bool = True
    #: The one filter that does not want the sample rate.
    wants_rate: bool = True
    #: The glyph beside it, matching the mark the workflow draws.
    mark: str = "wave"


#: In the order they have to run, which is not a choice. Rumble and hiss come
#: out before anything decides how loud the words are; the level is set last,
#: because compressing after it would undo it.
#:
#: `reduce_noise` is the one that is off to begin with. It is the only filter
#: here that changes what the recording sounds like rather than how loud it
#: is, and on a clean recording it has something to take away and should not.
FILTERS = (
    AFilter("reduce_noise", "reduce_noise",
            (Knob("reduction_db", 14.0, 0.0, 30.0, 1.0, " dB", 0),),
            on=False),
    AFilter("compress", "compress",
            (Knob("threshold_db", -18.0, -60.0, 0.0, 1.0, " dBFS", 0),
             Knob("ratio", 3.0, 1.0, 20.0, 0.5, ":1"))),
    AFilter("normalise_peak", "normalise_peak",
            (Knob("ceiling_dbfs", -1.0, -12.0, 0.0, 0.5, " dBFS"),),
            wants_rate=False),
    AFilter("normalise_loudness", "normalise_loudness",
            (Knob("target_lufs", -16.0, -31.0, -9.0, 0.5, " LUFS"),
             Knob("ceiling_dbfs", -1.0, -12.0, 0.0, 0.5, " dBFS")),
            mark="meter"),
)

#: The most numbers one filter takes, which is how wide the page's grid is:
#: a name, then a label and a box for each.
MOST = max(len(one.knobs) for one in FILTERS)


class AudioFiltersPlugin(Plugin):
    """Noise, dynamics and level, as one step of the workflow."""

    name = "Audio filters"
    identifier = "org.podlibre.audio_filters"
    author = "Podlibre"
    version = "2.0.0"
    date = "2026-11-08"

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
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        self.heading = QLabel(self.t("screen.title"))
        self.heading.setObjectName("ScreenTitle")
        self.explanation = QLabel(self.t("screen.explanation"))
        self.explanation.setObjectName("ScreenSubtitle")
        self.explanation.setWordWrap(True)
        self.measured = QLabel("")
        self.measured.setObjectName("ScreenSubtitle")
        column.addWidget(self.heading)
        column.addWidget(self.explanation)
        column.addWidget(self.measured)
        column.addSpacing(6)

        #: ``filter id -> its checkbox``, and ``(filter id, knob) -> spin box``.
        self.boxes = {}
        self.knobs = {}
        #: The word before each spin box, greyed with it when it is off.
        self.labels = {}
        # A grid rather than a row each: a filter's first number sits under
        # the one above it, so the page reads down its columns as well as
        # across. A row each puts every box at a different place on the page.
        right = (Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for line, one in enumerate(FILTERS):
            box = QCheckBox(self.t(f"filter.{one.id}.title"))
            box.setToolTip(self.t(f"filter.{one.id}.hint"))
            # The mark the workflow draws beside the step, so the row and
            # the strip above it say the same thing.
            self.mark(box, one.mark)
            box.toggled.connect(lambda _on, which=one.id: self._remember(which))
            self.boxes[one.id] = box
            grid.addWidget(box, line, 0)
            for place, knob in enumerate(one.knobs):
                label = self._knob_label(one, knob)
                self.labels[(one.id, knob.key)] = label
                # Against its own box rather than against the column's edge:
                # "Target" and "Ceiling" are not the same length.
                grid.addWidget(label, line, 1 + place * 2, right)
                spin = self._spin(one, knob)
                self.knobs[(one.id, knob.key)] = spin
                grid.addWidget(spin, line, 2 + place * 2)
        # The empty column past the last box takes the leftover width, so the
        # boxes stay beside their names instead of spreading across the page.
        grid.setColumnStretch(1 + MOST * 2, 1)
        column.addLayout(grid)

        column.addSpacing(10)
        self.run_button = QPushButton(self.t("screen.run"))
        self.run_button.setProperty("variant", "primary")
        self.run_button.clicked.connect(lambda: self.start(STEP))
        self.mark(self.run_button, "wave")
        buttons = QHBoxLayout()
        buttons.addWidget(self.run_button)
        buttons.addStretch(1)
        column.addLayout(buttons)
        column.addStretch(1)

        self._fill()
        return page

    def _knob_label(self, one: AFilter, knob: Knob) -> QLabel:
        label = QLabel(self.t(f"knob.{knob.key}"))
        label.setObjectName("FieldLabel")
        label.setToolTip(self.t(f"filter.{one.id}.hint"))
        return label

    def _spin(self, one: AFilter, knob: Knob) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        # The box repeats the label's words: it is where the hand goes.
        spin.setToolTip(self.t(f"filter.{one.id}.hint"))
        spin.setDecimals(knob.decimals)
        spin.setRange(knob.low, knob.high)
        spin.setSingleStep(knob.step)
        spin.setSuffix(knob.suffix)
        spin.setValue(knob.default)
        # On leaving the box rather than on every digit: each change is a
        # write to the show file, and typing "-18" through a spin box passes
        # through "-1" on the way.
        spin.editingFinished.connect(lambda which=one.id: self._remember(which))
        return spin

    def retranslate(self):
        self.heading.setText(self.t("screen.title"))
        self.explanation.setText(self.t("screen.explanation"))
        self.run_button.setText(self.t("screen.run"))
        for one in FILTERS:
            said = self.t(f"filter.{one.id}.hint")
            self.boxes[one.id].setText(self.t(f"filter.{one.id}.title"))
            self.boxes[one.id].setToolTip(said)
            for knob in one.knobs:
                label = self.labels[(one.id, knob.key)]
                label.setText(self.t(f"knob.{knob.key}"))
                label.setToolTip(said)
                self.knobs[(one.id, knob.key)].setToolTip(said)
        self._describe()

    def episode_opened(self, episode_id, values):
        self._describe()

    def episode_closed(self):
        self.measured.setText("")

    def show_changed(self):
        """Another podcast: its own settings, which may be another workflow's."""
        self._fill()
        self._describe()

    # ---- what is on, and how hard ----------------------------------------
    def stored(self) -> dict:
        """What the show has against the workflow in use, defaults filled in.

        Defaults rather than an empty page when nothing is stored: the four
        numbers below are what these filters are for, and a page of blanks
        asks the reader to know what a compressor's ratio should be.
        """
        kept = self.show.plugin_settings(self.id) if self.show else {}
        out = {}
        for one in FILTERS:
            mine = kept.get(one.id) or {}
            out[one.id] = {"on": bool(mine.get("on", one.on))}
            for knob in one.knobs:
                value = mine.get(knob.key, knob.default)
                # Clamped, because a show file written by an older version --
                # or by hand -- can hold a number this filter would refuse.
                out[one.id][knob.key] = min(max(float(value), knob.low),
                                            knob.high)
        return out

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
                spin = self.knobs[(one.id, knob.key)]
                was = spin.blockSignals(True)
                spin.setValue(mine[knob.key])
                spin.blockSignals(was)
            self._enable(one)

    def _enable(self, one: AFilter) -> None:
        """A filter that is off does not take numbers."""
        on = self.boxes[one.id].isChecked()
        for knob in one.knobs:
            self.knobs[(one.id, knob.key)].setEnabled(on)
            self.labels[(one.id, knob.key)].setEnabled(on)

    def _remember(self, filter_id: str) -> None:
        """Store this filter's row. One row changed, the whole mapping written.

        With no podcast open there is nowhere to write: the page still works,
        and what is on it is what the defaults say.
        """
        one = next(f for f in FILTERS if f.id == filter_id)
        self._enable(one)
        if self.show is None:
            return
        values = self.stored()
        values[filter_id] = {"on": self.boxes[filter_id].isChecked()}
        for knob in one.knobs:
            values[filter_id][knob.key] = self.knobs[(filter_id,
                                                      knob.key)].value()
        self.show.set_plugin_settings(self.id, values)

    def chosen(self) -> list:
        """``[(filter, {knob: value}), …]`` for the ones that are on."""
        values = self.stored()
        return [(one, {knob.key: values[one.id][knob.key]
                       for knob in one.knobs})
                for one in FILTERS if values[one.id]["on"]]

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
        wanted = self.chosen()
        if not wanted:
            self.say(self.t("screen.nothing_on"))
            return

        from . import filters            # numpy and pedalboard, when needed

        suffix = (ALONE[wanted[0][0].id] if len(wanted) == 1 else TOGETHER)
        measured = None
        with self.working(self.t(f"activity.{STEP}.title"),
                          total=len(clips)) as work:
            for number, clip in enumerate(clips, start=1):
                if work.stopped:
                    break
                recording = recording_of(show.directory, clip.source)
                samples, rate = filters.read(
                    os.path.join(show.directory, recording))
                for one, numbers in wanted:
                    run = getattr(filters, one.runs)
                    samples = (run(samples, rate, **numbers) if one.wants_rate
                               else run(samples, **numbers))

                written = written_as(recording, suffix)
                filters.write(os.path.join(show.directory, written), samples,
                              rate)
                show.set_clip_source(clip.id, written)
                if clip.source not in (recording, written):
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
            show.set_field(F.EPISODE, self.episode_id, "loudness_lufs",
                           round(measured, 1))
