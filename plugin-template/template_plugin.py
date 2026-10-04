"""
My Plugin.

Rename this file, the class, and the folder, and you have your own.

Two rules are the whole of how Podlibre finds you:

* the folder is the plugin's id, and
* a class whose **name ends with** ``Plugin`` is instantiated and registered,
  with the main window passed to it.

There is no manifest. What you contribute, you declare in code through hooks,
so there is nothing to keep in sync.

You share Podlibre's process and its interpreter, which means two things. You
may import anything Podlibre depends on -- see its requirements.txt -- and
nothing else, because there is no per-plugin environment. And anything slow
must go on a thread of its own, or the window stops repainting while you work.
"""
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from podlibre import fields as F
from podlibre import workflow as W
from podlibre.loader import hookimpl

#: Your id. By convention the folder name, and what tags anything you emit.
SOURCE = "my_plugin"


class _Worker(QObject):
    """Carries results from a thread back to the thread that draws.

    Qt signals cross threads safely. Touching a widget from a thread does not,
    and the crash it causes arrives much later than the mistake.
    """

    finished = Signal(object)
    failed = Signal(str)


class MyPlugin:
    """The class name must end with ``Plugin``."""

    #: Shown wherever Podlibre names you.
    name = "My Plugin"

    def __init__(self, main_window):
        self.window = main_window
        self.episode_id = None
        self.worker = _Worker()
        self.worker.finished.connect(self._done)
        self.worker.failed.connect(self._say)
        self._build_page()

    # ---- what you contribute --------------------------------------------
    @hookimpl
    def podlibre_activities(self):
        """Steps you add to the workflow, which is where people look for work.

        Returning an Activity whose id matches one Podlibre ships *replaces*
        that step -- which is how you take over transcription, say, rather than
        appearing beside it.

        `requires` names the fields you need before you can start: Podlibre
        shows your step as waiting until they exist, and says which are
        missing. `produces` names what you leave behind. With `automatic = True`
        you are started as soon as `requires` is satisfied.
        """
        return [W.Activity(
            "my_step", W.SCOPE_EPISODE, "enrich",
            provides=(SOURCE,),
            title="My step", hint="What this plugin does for an episode.")]

    @hookimpl
    def podlibre_fields(self):
        """Fields you add to the model.

        They sit beside the iTunes and Podcasting 2.0 fields and are read and
        written the same way. `shared = True` lets any other plugin read yours:
        an exporter can put it in the feed without ever having heard of you.
        """
        return [F.FieldDef(key="my_note", target=F.EPISODE, type="text",
                           owner=SOURCE, shared=True)]

    @hookimpl
    def on_event(self, event_name, event_data):
        """Everything Podlibre tells you. Ignore what you do not recognise.

        Every plugin receives every event, which is what lets one be added,
        removed or replaced without any other knowing it exists. Returning the
        data, changed, passes the change to the plugins after you.
        """
        if event_name == "current_info":
            self.episode_id = event_data.get("id")
            self._load()
        elif event_name == "episode_closed":
            self.episode_id = None
        elif event_name == "language_changed":
            pass          # reload your own catalogue here
        return event_data

    # ---- your page -------------------------------------------------------
    def _build_page(self):
        """Expose `self.page` and Podlibre makes it a page of its own.

        Reuse its objectNames -- ScreenTitle, ScreenSubtitle, Card -- and the
        `variant` property on buttons, so you look native under every theme. A
        widget that sets its own background needs WA_StyledBackground.
        """
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        title = QLabel("My Plugin")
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
        every.clicked.connect(self.note_every_episode)
        column.addWidget(every)
        column.addStretch(1)

        self.page = page

    # ---- doing the work --------------------------------------------------
    def save(self):
        """Write one field. Fast enough to do on the spot."""
        show = getattr(self.window, "current_show", None)
        if show is None or self.episode_id is None:
            return
        show.set_field(F.EPISODE, self.episode_id, "my_note",
                       self.note.text().strip())
        self._say("Saved.")

    def note_every_episode(self):
        """The same for every episode, which is slow, so it takes a thread.

        Register a task and it appears on Podlibre's Tasks screen with a Stop
        button; check whether it was cancelled inside the loop, or the user
        presses Stop and nothing happens.
        """
        show = getattr(self.window, "current_show", None)
        if show is None:
            return
        note = self.note.text().strip()

        def work():
            episodes = show.episodes()
            tasks = getattr(self.window, "tasks", None)
            task = tasks.start("Noting every episode", total=len(episodes),
                               owner=SOURCE) if tasks else None
            for number, episode in enumerate(episodes, start=1):
                if task is not None and tasks.get(task.id).state == "cancelled":
                    break
                # Writing several fields? Send them together with set_fields:
                # each call is a transaction in the show file.
                show.set_field(F.EPISODE, episode.id, "my_note", note)
                if task is not None:
                    tasks.progress(task.id, number, episode.title)
            if task is not None:
                tasks.finish(task.id)
            self.worker.finished.emit(len(episodes))

        self._in_a_thread(work)

    def _load(self):
        show = getattr(self.window, "current_show", None)
        if show is None or self.episode_id is None:
            return
        self.note.setText(show.field(F.EPISODE, self.episode_id, "my_note") or "")

    def _done(self, count):
        self._say(f"Noted {count} episodes.")

    def _in_a_thread(self, work):
        def run():
            try:
                work()
            except Exception as exc:                            # noqa: BLE001
                self.worker.failed.emit(f"{type(exc).__name__}: {exc}")

        threading.Thread(target=run, daemon=True, name=SOURCE).start()

    def _say(self, message):
        if hasattr(self.window, "set_status"):
            self.window.set_status(message)
