"""
Episode notes: a small plugin to install by hand.

It does one of everything a plugin can do, so installing it exercises the
whole plugin path: a step in the workflow, a workflow of its own, a field, a
page, a task that can be stopped, and strings in two languages.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Flow, Plugin, Step

STEP = "write_notes"
NOTE = "production_note"


class EpisodeNotesPlugin(Plugin):
    """Keeps one production note per episode, as a step of the workflow."""

    name = "Episode notes"
    identifier = "org.podlibre.samples.episode_notes"
    author = "Podlibre"
    version = "0.1.0"
    date = "2026-12-11"
    homepage = "https://codeberg.org/adaures/Podlibre"

    #: Nothing: it only reads and writes the show.
    uses = []

    #: Done when the note exists, so the tick is read from the show rather
    #: than set by hand.
    steps = [Step(STEP, phase="enrich", icon="pencil", produces=[NOTE],
                  complete=lambda c: bool(c.episode_field(NOTE)))]

    fields = [Field(NOTE, on="episode", type="text", shared=True)]

    #: No shipped workflow holds this step, so the plugin offers one that
    #: does. The user chooses it from the menu on the strip.
    workflows = [Flow("with_notes", "With notes", scope="episode",
                      steps=["import_audio", "filter_audio", STEP,
                             "metadata"])]

    # ---- the page --------------------------------------------------------
    def build(self):
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        title = QLabel(self.name)
        title.setObjectName("ScreenTitle")
        column.addWidget(title)
        explanation = QLabel(self.t("screen.explanation"))
        explanation.setObjectName("ScreenSubtitle")
        explanation.setWordWrap(True)
        column.addWidget(explanation)

        self.note = QLineEdit()
        self.note.setPlaceholderText(self.t("screen.placeholder"))
        save = QPushButton(self.t("screen.save"))
        save.setProperty("variant", "primary")
        save.clicked.connect(self.save)
        row = QHBoxLayout()
        row.addWidget(self.note, 1)
        row.addWidget(save)
        column.addLayout(row)

        #: What `run()` works from: read out of the widget on the thread that
        #: draws, because `run()` must not touch a widget.
        self.asked = ""
        every = QPushButton(self.t("screen.save_all"))
        every.clicked.connect(self.note_every_episode)
        column.addWidget(every)
        column.addStretch(1)
        return page

    # ---- the work --------------------------------------------------------
    def save(self):
        if self.show is None or self.episode_id is None:
            return
        self.show.set_field(F.EPISODE, self.episode_id, NOTE,
                            self.note.text().strip())
        self.say(self.t("saved"))

    def note_every_episode(self):
        self.asked = self.note.text().strip()
        self.start(STEP)

    def run(self, step):
        """On a worker thread: one episode at a time, and stoppable."""
        if self.show is None:
            return
        episodes = self.show.episodes()
        with self.working(self.t("task.noting"), total=len(episodes)) as work:
            for noted, episode in enumerate(episodes):
                if work.stopped:
                    self.say(self.t("stopped", count=noted))
                    return
                self.show.set_field(F.EPISODE, episode.id, NOTE, self.asked)
                work.step(noted + 1, episode.title)
        self.say(self.t("noted", count=len(episodes)))

    # ---- what Podlibre tells it ------------------------------------------
    def episode_opened(self, episode_id, values):
        if self.show is not None:
            self.note.setText(
                self.show.field(F.EPISODE, episode_id, NOTE) or "")

    def episode_closed(self):
        self.note.clear()
