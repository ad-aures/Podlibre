"""
The four audio steps of an episode's workflow.

One plugin, four activities. They are separate steps because a podcaster does
them separately and may not want all of them, and because the workflow is where
people look for work to do.

Nothing here does any signal processing: that is in :mod:`filters`, which knows
nothing about Podlibre. What this module does is the part that has to know --
finding the episode's audio, doing the work on a thread so the window keeps
drawing, and writing the result beside the original rather than over it.
"""
import os
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from podlibre import fields as F
from podlibre import i18n
from podlibre import workflow as W
from podlibre.loader import hookimpl
from podlibre.tasks import CANCELLED

from . import filters

SOURCE = "audio_filters"

#: ``activity id -> (what it does to the samples, what it adds to a filename)``.
#: Keeping them in one table is what makes the four steps one plugin rather
#: than four copies of the same plumbing.
STEPS = {
    "reduce_noise": (lambda audio, rate: filters.reduce_noise(audio, rate),
                     "denoised"),
    "compress_audio": (lambda audio, rate: filters.compress(audio, rate),
                       "compressed"),
    "normalise_audio": (lambda audio, rate: filters.normalise_peak(audio),
                        "normalised"),
    "normalise_loudness": (lambda audio, rate:
                           filters.normalise_loudness(audio, rate),
                           "levelled"),
}


class _Worker(QObject):
    """Carries results back to the thread that draws."""

    finished = Signal(str, int)
    failed = Signal(str)


class AudioFiltersPlugin:
    """Noise, dynamics and level, as four steps of the workflow."""

    name = "Audio filters"

    def __init__(self, main_window):
        self.window = main_window
        self.episode_id = None
        self.worker = _Worker()
        self.worker.finished.connect(self._done)
        self.worker.failed.connect(self._say)
        self._load_catalogue()
        self._build_page()

    # ---- what this plugin contributes -----------------------------------
    @hookimpl
    def podlibre_activities(self):
        """Four steps Podlibre ships but nothing served until now.

        Each id matches one of the shipped activities, so these replace them
        rather than appearing beside them -- which is what turns four rows
        reading "needs a plugin" into four rows that can be opened.

        Each requires the episode to have audio, so all four read as waiting
        until something has been imported, and say so.
        """
        return [W.Activity(
            step, W.SCOPE_EPISODE,
            "edit" if step == "normalise_loudness" else "prepare",
            provides=(SOURCE,),
            requires=("audio_file",),
            title=self.i18n.get(f"activity.{step}.title"),
            hint=self.i18n.get(f"activity.{step}.hint"))
            for step in STEPS]

    @hookimpl
    def podlibre_fields(self):
        """What the episode's audio measures, so anything else can read it.

        An exporter can check an episode is at the loudness a host wants
        without knowing this plugin exists, and the workflow can tell that
        there is audio to work on at all.
        """
        return [
            F.FieldDef(key="audio_file", target=F.EPISODE, type="text",
                       owner=SOURCE, shared=True),
            F.FieldDef(key="loudness_lufs", target=F.EPISODE, type="number",
                       owner=SOURCE, shared=True),
        ]

    @hookimpl
    def podlibre_uses(self):
        """It reads and writes the show's audio, and nothing else."""
        return ["audio"]

    @hookimpl
    def on_event(self, event_name, event_data):
        if event_name == "current_info":
            self.episode_id = event_data.get("id")
            self._describe()
        elif event_name == "episode_closed":
            self.episode_id = None
        elif event_name == "language_changed":
            self._load_catalogue(event_data.get("language", "en"))
            self._retranslate()
        elif event_name == "start_activity":
            # An automatic step of ours, set off because its audio arrived.
            if event_data.get("activity") in STEPS:
                self.episode_id = event_data.get("episode_id", self.episode_id)
                self.run(event_data["activity"])
        return event_data

    # ---- the page --------------------------------------------------------
    def _load_catalogue(self, language="en"):
        self.i18n = i18n.load(
            os.path.join(os.path.dirname(__file__), "locales"), language)

    def _build_page(self):
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        self.heading = QLabel(self.i18n.get("screen.title"))
        self.heading.setObjectName("ScreenTitle")
        self.explanation = QLabel(self.i18n.get("screen.explanation"))
        self.explanation.setObjectName("ScreenSubtitle")
        self.explanation.setWordWrap(True)
        self.measured = QLabel("")
        self.measured.setObjectName("ScreenSubtitle")
        column.addWidget(self.heading)
        column.addWidget(self.explanation)
        column.addWidget(self.measured)

        self.buttons = {}
        for step in STEPS:
            button = QPushButton(self.i18n.get(f"activity.{step}.title"))
            button.clicked.connect(lambda _checked=False, which=step:
                                   self.run(which))
            row = QHBoxLayout()
            row.addWidget(button)
            row.addStretch(1)
            column.addLayout(row)
            self.buttons[step] = button
        column.addStretch(1)
        self.page = page

    def _retranslate(self):
        self.heading.setText(self.i18n.get("screen.title"))
        self.explanation.setText(self.i18n.get("screen.explanation"))
        for step, button in self.buttons.items():
            button.setText(self.i18n.get(f"activity.{step}.title"))
        self._describe()

    def _describe(self):
        """Say how loud the episode currently is, if anyone has measured it."""
        show = getattr(self.window, "current_show", None)
        if show is None or self.episode_id is None:
            self.measured.setText("")
            return
        value = show.field(F.EPISODE, self.episode_id, "loudness_lufs")
        self.measured.setText("" if value is None else
                              self.i18n.get("screen.measured", lufs=value))

    # ---- doing the work --------------------------------------------------
    def run(self, step: str) -> None:
        """Apply one step to every clip of the open episode.

        Each clip is read, processed and written to a new file beside the
        original; the clip is pointed at the new one. The original stays, so
        the step can be undone by hand and a mistake costs nothing.
        """
        show = getattr(self.window, "current_show", None)
        if show is None or self.episode_id is None or step not in STEPS:
            return
        clips = show.clips(self.episode_id)
        if not clips:
            self._say(self.i18n.get("screen.no_audio"))
            return

        process, suffix = STEPS[step]
        tasks = getattr(self.window, "tasks", None)

        def work():
            task = tasks.start(self.i18n.get(f"activity.{step}.title"),
                               total=len(clips), owner=SOURCE) if tasks else None
            done = 0
            for clip in clips:
                if task is not None and tasks.get(task.id).state == CANCELLED:
                    break
                samples, rate = filters.read(clip.path)
                result = process(samples, rate)

                root, extension = os.path.splitext(clip.source)
                written = f"{root}.{suffix}{extension}"
                filters.write(os.path.join(show.directory, written), result, rate)
                show.set_clip_source(clip.id, written)

                done += 1
                if task is not None:
                    tasks.progress(task.id, done, os.path.basename(written))
            if task is not None:
                tasks.finish(task.id)

            # Measured after the work, so the number on screen is this audio's
            # and not the one it had before.
            self._measure(show)
            self.worker.finished.emit(step, done)

        threading.Thread(target=work, daemon=True, name=f"{SOURCE}:{step}").start()

    def _measure(self, show) -> None:
        from . import loudness

        clips = show.clips(self.episode_id)
        if not clips:
            return
        samples, rate = filters.read(clips[0].path)
        measured = loudness.integrated(samples, rate)
        if measured is not None:
            show.set_field(F.EPISODE, self.episode_id, "loudness_lufs",
                           round(measured, 1))

    def _done(self, step: str, count: int) -> None:
        self._describe()
        self._say(self.i18n.get("screen.applied",
                                step=self.i18n.get(f"activity.{step}.title"),
                                count=count))
        # So the workflow redraws: a step whose work is on disk is done.
        self.window.emit_event("show_changed", {"source": SOURCE})

    def _say(self, message: str) -> None:
        if hasattr(self.window, "set_status"):
            self.window.set_status(message)
