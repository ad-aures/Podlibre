"""
My Plugin.

Rename this file, the class, and the folder, and you have your own.

Two rules are the whole of how Podlibre finds you: the folder name is your
plugin's id, and a class whose **name ends with** ``Plugin`` is the plugin.
Inherit from :class:`podlibre.plugin.Plugin` and everything below is yours.

You never write threading code. ``build()`` is the only method called on the
thread that draws; ``run()`` is always called on a worker thread, so it may
take as long as it takes.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Plugin, Step


class MyPlugin(Plugin):
    """One sentence about what this does. It is shown in the plugin list."""

    #: Shown wherever Podlibre names you.
    name = "My Plugin"

    #: Reverse-DNS, rooted in a domain you control. The folder name is how
    #: Podlibre loads you and two plugins may reasonably share one; this is
    #: the name that cannot collide. Change it before you publish.
    identifier = "com.example.my_plugin"

    #: Who wrote it. A plugin runs with the user's own permissions, so this is
    #: the most useful thing on the screen where they decide to trust it.
    author = "Your name"

    #: major.minor.patch, and the day this version was released.
    version = "0.1.0"
    date = "2026-10-05"

    #: Where to read more about it. Shown on the Plugins screen.
    homepage = "https://example.com/my-plugin"

    #: What you do, from the fixed vocabulary: network, files, audio, models,
    #: processes. A claim, not a permission -- nothing enforces it, and the
    #: Plugins screen says so. Leave it out if you only read and write the show.
    uses = []

    #: Steps you add to the workflow, which is where people look for work to
    #: do. An id matching one Podlibre ships *replaces* that step -- that is
    #: how you take over transcription with your own engine.
    steps = [Step("my_step", phase="enrich",
                  # Fields you need before you can start. Until they exist your
                  # step reads "waiting", and Podlibre says which is missing.
                  requires=[],
                  # Fields you leave behind, so a later step can wait for them.
                  produces=["my_note"])]

    #: Metadata you add. It sits beside the iTunes and Podcasting 2.0 fields
    #: and is read and written the same way. Shared means any other plugin may
    #: read it -- an exporter can put it in the feed without knowing about you.
    fields = [Field("my_note", on="episode", type="text", shared=True)]

    # ---- your page -------------------------------------------------------
    def build(self):
        """Return a widget and Podlibre makes it a page. Or return nothing:
        a plugin with no page runs its step when the step is opened, which is
        what an uploader wants to be."""
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        # Reuse Podlibre's own objectNames and the `variant` property and you
        # follow every theme, including ones written after your plugin.
        title = QLabel(self.name)
        title.setObjectName("ScreenTitle")
        column.addWidget(title)

        self.note = QLineEdit()
        self.note.setPlaceholderText("A note about this episode")
        save = QPushButton("Save")
        save.setProperty("variant", "primary")
        save.clicked.connect(self.save)

        row = QHBoxLayout()
        row.addWidget(self.note, 1)
        row.addWidget(save)
        column.addLayout(row)

        every = QPushButton("Note every episode")
        every.clicked.connect(lambda: self.start("my_step"))
        column.addWidget(every)
        column.addStretch(1)
        return page

    # ---- the work --------------------------------------------------------
    def save(self):
        """Fast enough to do on the spot, so it stays on this thread."""
        if self.show is None or self.episode_id is None:
            return
        self.show.set_field(F.EPISODE, self.episode_id, "my_note",
                            self.note.text().strip())
        self.say("Saved.")

    def run(self, step):
        """Called on a worker thread, so this can take as long as it needs.

        `working` registers a task: it appears on the Tasks screen with a Stop
        button, `w.stopped` is how that button reaches this loop, and the task
        is finished even if something in here raises.
        """
        if self.show is None:
            return
        note = self.note.text().strip()
        episodes = self.show.episodes()

        with self.working("Noting every episode", total=len(episodes)) as w:
            for number, episode in enumerate(episodes, start=1):
                if w.stopped:
                    break
                self.show.set_field(F.EPISODE, episode.id, "my_note", note)
                w.step(number, episode.title)
        self.say(f"Noted {len(episodes)} episodes.")

    # ---- what Podlibre tells you ----------------------------------------
    def episode_opened(self, episode_id, values):
        """`self.episode_id` is already set. Named methods rather than event
        strings: you never match on a name."""
        if self.show is not None:
            self.note.setText(
                self.show.field(F.EPISODE, episode_id, "my_note") or "")

    def episode_closed(self):
        self.note.clear()
