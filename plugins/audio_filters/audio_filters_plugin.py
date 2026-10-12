"""
The four audio steps of an episode's workflow.

One plugin, four activities. They are separate steps because a podcaster does
them separately and may not want all of them, and because the workflow is where
people look for work to do.

Nothing here does any signal processing: that is in :mod:`filters`, which knows
nothing about Podlibre. What this module does is the part that has to know --
finding the episode's audio and writing the result beside the original rather
than over it.
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Plugin, Step

#: ``activity id -> (the filter that does it, what it adds to a filename)``.
#: Keeping them in one table is what makes the four steps one plugin rather
#: than four copies of the same plumbing.
#:
#: Named rather than referenced, so that this module can be imported -- which
#: is what listing a plugin on the Plugins screen does -- without pulling in
#: numpy and pedalboard. They are loaded when a step is actually run.
STEPS = {
    "reduce_noise": ("reduce_noise", "denoised"),
    "compress_audio": ("compress", "compressed"),
    "normalise_audio": ("normalise_peak", "normalised"),
    "normalise_loudness": ("normalise_loudness", "levelled"),
}

#: The one filter that does not want the sample rate.
WITHOUT_RATE = {"normalise_peak"}


class AudioFiltersPlugin(Plugin):
    """Noise, dynamics and level, as four steps of the workflow."""

    name = "Audio filters"
    identifier = "org.podlibre.audio_filters"
    author = "Podlibre"
    version = "1.0.0"
    date = "2026-10-05"

    #: Where to read more about it. Shown on the Plugins screen.
    homepage = "https://codeberg.org/adaures/Podlibre"
    uses = ["audio"]

    #: Each id matches one Podlibre ships, so these replace those steps rather
    #: than appearing beside them -- which is what turns four rows reading
    #: "needs a plugin" into four rows that can be opened. All four need audio
    #: before they can start, so they read as waiting until some arrives.
    steps = [Step(step,
                  phase="edit" if step == "normalise_loudness" else "prepare",
                  requires=["audio_file"])
             for step in STEPS]

    #: How loud it turned out. Shared, so an exporter can check an episode is
    #: at the level a host wants without knowing this plugin exists.
    #:
    #: `audio_file`, which these steps require, is declared by whatever
    #: imports audio -- the plugin that sets a field is the one that should
    #: define it. Without such a plugin the field does not exist, and a step
    #: requiring a field nothing defines reads as "not ready", which is true.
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

        self.buttons = {}
        for step in STEPS:
            button = QPushButton(self.t(f"activity.{step}.title"))
            button.clicked.connect(lambda _checked=False, which=step:
                                   self.start(which))
            # The mark the workflow draws beside the step, so the button and
            # the row that led to it are the same thing.
            self.mark(button, "meter" if step == "normalise_loudness"
                      else "wave")
            row = QHBoxLayout()
            row.addWidget(button)
            row.addStretch(1)
            column.addLayout(row)
            self.buttons[step] = button
        column.addStretch(1)
        return page

    def retranslate(self):
        self.heading.setText(self.t("screen.title"))
        self.explanation.setText(self.t("screen.explanation"))
        for step, button in self.buttons.items():
            button.setText(self.t(f"activity.{step}.title"))
        self._describe()

    def episode_opened(self, episode_id, values):
        self._describe()

    def episode_closed(self):
        self.measured.setText("")

    def _describe(self):
        """Say how loud the episode currently is, if anyone has measured it."""
        if self.show is None or self.episode_id is None:
            self.measured.setText("")
            return
        value = self.show.field(F.EPISODE, self.episode_id, "loudness_lufs")
        self.measured.setText("" if value is None else
                              self.t("screen.measured", lufs=value))

    # ---- the work --------------------------------------------------------
    def run(self, step):
        """Apply one step to every clip of the open episode.

        Each clip is read, processed and written to a new file beside the
        original; the clip is pointed at the new one. The original stays, so
        the step can be undone by hand and a mistake costs nothing.
        """
        show = self.show
        if show is None or self.episode_id is None or step not in STEPS:
            return
        clips = show.clips(self.episode_id)
        if not clips:
            self.say(self.t("screen.no_audio"))
            return

        from . import filters            # numpy and pedalboard, when needed

        name, suffix = STEPS[step]
        work_on = getattr(filters, name)
        process = ((lambda audio, _rate: work_on(audio))
                   if name in WITHOUT_RATE else work_on)
        measured = None
        with self.working(self.t(f"activity.{step}.title"),
                          total=len(clips)) as work:
            for number, clip in enumerate(clips, start=1):
                if work.stopped:
                    break
                samples, rate = filters.read(clip.path)
                result = process(samples, rate)

                root, extension = os.path.splitext(clip.source)
                written = f"{root}.{suffix}{extension}"
                filters.write(os.path.join(show.directory, written), result, rate)
                show.set_clip_source(clip.id, written)

                measured = result, rate      # the last clip's, for the label
                work.step(number, os.path.basename(written))

        # Measured from what is already in memory. Reading the file back to
        # measure it decoded the whole episode a second time, and for
        # normalise_loudness it was the third full pass over the same audio.
        if measured is not None:
            self._record_loudness(show, *measured)
            self.say(self.t("screen.applied",
                            step=self.t(f"activity.{step}.title"),
                            count=len(clips)))

    def _record_loudness(self, show, samples, rate: int) -> None:
        """Write down how loud the audio now is, so anything else can read it."""
        from . import loudness

        measured = loudness.integrated(samples, rate)
        if measured is not None:
            show.set_field(F.EPISODE, self.episode_id, "loudness_lufs",
                           round(measured, 1))
