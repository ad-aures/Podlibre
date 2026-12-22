"""
What a plugin author writes.

The whole of a plugin can be this::

    from podlibre.plugin import Plugin, Step, Field

    class UploadPlugin(Plugin):
        name  = "Upload to my host"
        uses  = ["network"]
        steps = [Step("publish_host", phase="publish",
                      requires=["audio_file"])]

        def run(self, step):
            with self.working(self.t("upload.title"), total=1) as w:
                ...

Everything below exists so that the file above is all there is. The hooks are
still there underneath -- this class implements them from its own attributes --
so a plugin that wants to talk to pluggy directly still can, and this is a
convenience rather than a second architecture.

Three rules remove most of the decisions:

* :meth:`build` is the only method called on the thread that draws. If it
  returns a widget, Podlibre makes it a page.
* :meth:`run` is **always** called on a worker thread, so a plugin cannot
  freeze the window by accident and never writes threading code.
* A plugin never names itself. Its id is its folder name, which this class
  reads from its own module, and it is filled into everything the plugin
  declares.
"""
from __future__ import annotations

import contextlib
import datetime
import os
import re
import sys
import threading

from . import fields as F
from . import i18n
from . import workflow as W
from .hookspecs import USES
from .loader import hookimpl

#: Where a plugin's own translations live, beside its code.
LOCALES = "locales"

#: A plugin's published identity is reverse-DNS, like a bundle identifier:
#: `org.podlibre.rss_import`. The folder name is what Podlibre loads it by and
#: two people may reasonably both call a folder `transcribe`; this is the name
#: that cannot collide, because it is rooted in a domain somebody owns.
IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9][a-z0-9_]*){2,}$")

#: Three numbers. Anything else is a version nobody can compare.
VERSION = re.compile(r"^\d+\.\d+\.\d+$")


class Step:
    """A step this plugin adds to the workflow.

    The same thing as :class:`podlibre.workflow.Activity`, without the two
    fields a plugin should not have to fill in: who serves it (you do) and what
    it is called (your catalogue says, under ``activity.<id>.title``).

    An id matching one Podlibre ships **replaces** that step, which is how a
    plugin takes over transcription rather than appearing beside it.

    :param complete: ``(Context) -> bool``, for a step that can tell whether it
        is done by looking. Leave it out and the step is done when the user
        says so. Deriving it is better where it is possible: a mark is a second
        record of something the show already knows, and the two can disagree.
        A step that `produces` fields is already derived from those, so this is
        for a step whose evidence is something else.
    """

    def __init__(self, id: str, *, scope: str = W.SCOPE_EPISODE,
                 phase: str = W.OTHER_PHASE, requires=(), produces=(),
                 automatic: bool = False, icon: str | None = None,
                 complete=None):
        self.id = id
        self.scope = scope
        self.phase = phase
        self.requires = tuple(requires)
        self.produces = tuple(produces)
        self.automatic = automatic
        self.icon = icon
        self.complete = complete

    def activity(self, plugin_id: str, translate) -> W.Activity:
        """The engine's own type, with this plugin filled in."""
        return W.Activity(
            self.id, self.scope, self.phase,
            provides=(plugin_id,), requires=self.requires,
            produces=self.produces, automatic=self.automatic, icon=self.icon,
            complete=self.complete,
            title=translate(f"activity.{self.id}.title"),
            hint=translate(f"activity.{self.id}.hint"))


class Flow:
    """A workflow this plugin offers: steps in an order, under a name.

    The same thing as :class:`podlibre.workflow.Workflow` without the two
    fields a plugin should not fill in: whether it is Podlibre's own (it is
    not), and the id it is known by, which is prefixed with yours so that
    offering a ``simple`` cannot collide with a shipped workflow or with
    somebody else's.

    A plugin serving several steps could not say how they go together; this is
    how. Name the ids in the order they should be done, your own steps and
    Podlibre's alike -- an id nothing serves yet is still drawn, reading "needs
    a plugin".

    **Offered, not imposed.** It joins the shipped workflows and the user's own
    in the editor, and the user chooses.

    :param name: shown in the editor, as written. Not translated, because the
        shipped workflows are not either -- translating a workflow's name is one
        change for all of them, in one place, rather than a convention a plugin
        has to know about.
    """

    def __init__(self, id: str, name: str, *, scope: str = W.SCOPE_EPISODE,
                 steps=()):
        self.id = id
        self.name = name
        self.scope = scope
        self.steps = tuple(steps)

    def workflow(self, plugin_id: str) -> W.Workflow:
        """The engine's own type, with this plugin filled into the id."""
        return W.Workflow(f"{plugin_id}.{self.id}", self.name,
                          scope=self.scope, activity_ids=self.steps)


class Field:
    """A metadata field this plugin adds.

    The same thing as :class:`podlibre.fields.FieldDef` without ``owner``,
    which is you. It sits beside the iTunes and Podcasting 2.0 fields and is
    read and written through the same calls -- see the data model.
    """

    def __init__(self, key: str, *, on: str = F.EPISODE, type: str = "text",
                 choices=None, rss: str | None = None, id3: str | None = None,
                 shared: bool = True, label_key: str | None = None):
        self.key = key
        self.target = on
        self.type = type
        self.choices = tuple(choices) if choices else None
        self.rss_tag = rss
        self.id3_frame = id3
        self.shared = shared
        self.label_key = label_key

    def definition(self, plugin_id: str) -> F.FieldDef:
        return F.FieldDef(key=self.key, target=self.target, type=self.type,
                          choices=self.choices, rss_tag=self.rss_tag,
                          id3_frame=self.id3_frame, owner=plugin_id,
                          shared=self.shared, label_key=self.label_key)


class Working:
    """The handle a :meth:`Plugin.working` block is given.

    Owns one task in the registry: it appears on the Tasks tab with a Stop
    button, it is finished even if the body raises, and ``stopped`` is how the
    Stop button reaches a loop. A long loop that never reads it is a task the
    user cannot interrupt.
    """

    def __init__(self, tasks, task):
        self._tasks = tasks
        self._task = task

    @property
    def stopped(self) -> bool:
        """Whether the user has pressed Stop.

        Reads `Task.cancelled`, which is the flag the registry actually sets:
        `cancel()` asks, and leaves the state `running` until the worker
        notices and finishes. Comparing the state to CANCELLED instead -- which
        this did -- is a question that cannot be true while the body is still
        running, so Stop never reached the loop.
        """
        if self._task is None:
            return False
        return self._tasks.get(self._task.id).cancelled

    def step(self, done: int, note: str = "") -> None:
        """Say how far along it is."""
        if self._task is None:
            return
        self._tasks.progress(self._task.id, done, note)


def identity_problems(said) -> list:
    """What is wrong with a plugin's identity, in words, or nothing.

    Takes what `loader.describe` read, rather than five loose strings in an
    order the caller has to keep straight: they are five keys of one mapping
    everywhere else, and the list of them was written out in three places.

    Checked rather than assumed, and reported rather than enforced: a plugin
    that will not load teaches an author nothing, and somebody halfway through
    writing one should not be stopped by a missing date. What this does is make
    the gap visible on the screen where a user decides whether to trust it.
    """
    name = said.get("name", "")
    identifier = said.get("identifier", "")
    author = said.get("author", "")
    version = said.get("version", "")
    date = said.get("date", "")

    problems = []
    if not name:
        problems.append("no name")
    if not identifier:
        problems.append("no identifier")
    elif not IDENTIFIER.match(identifier):
        problems.append(f"{identifier!r} is not reverse-DNS, "
                        f"like org.podlibre.rss_import")
    if not author:
        problems.append("no author")
    if not version:
        problems.append("no version")
    elif not VERSION.match(version):
        problems.append(f"{version!r} is not a version like 1.0.0")
    if not date:
        problems.append("no date")
    else:
        try:
            datetime.date.fromisoformat(date)
        except ValueError:
            problems.append(f"{date!r} is not a date like 2026-10-05")
    return problems


class Plugin:
    """What a plugin inherits.

    Subclass it, say who you are, declare what you add, and write the work.
    Nothing here has to be called by the author; it is all either declared as
    an attribute or handed to them.
    """

    #: Shown wherever Podlibre names this plugin. Without one, the folder name
    #: is made readable, which gives "Rss import" -- so set it.
    name: str = ""

    #: Reverse-DNS, rooted in a domain you control: `org.podlibre.rss_import`.
    #: The folder name is what Podlibre loads you by and two plugins may
    #: reasonably share one; this is the name that cannot collide.
    identifier: str = ""

    #: Who wrote it. A plugin runs with the user's own permissions, so who
    #: wrote it is the most useful thing on the screen where they decide
    #: whether to keep it switched on.
    author: str = ""

    #: `major.minor.patch`.
    version: str = ""

    #: When this version was released, as `YYYY-MM-DD`.
    date: str = ""
    #: Where to read more about it: its own page, repository or documentation.
    #: Optional -- a plugin somebody wrote for themselves has nowhere to point.
    homepage: str = ""

    #: What this plugin does, from the vocabulary in hookspecs.USES. A claim,
    #: never a permission: nothing enforces it and the Plugins screen says so.
    uses: list = []

    #: Steps in the workflow, as :class:`Step`.
    steps: list = []

    #: Metadata fields, as :class:`Field`.
    fields: list = []

    #: Workflows this plugin offers, as :class:`Flow`. For a plugin that serves
    #: several steps and knows the order they go in.
    workflows: list = []

    def __init__(self, window):
        self.window = window
        #: What a running step began on, kept per thread: see :meth:`start`.
        self._began_on = threading.local()
        self.episode_id = None
        self._catalogue = None
        self._language = "en"
        self.page = self.build()

    # ---- what a plugin may override --------------------------------------
    def build(self):
        """The widget Podlibre should make a page of, or None.

        Called once, on the thread that draws -- the only method that is.

        A plugin with no page is a complete plugin: opening its step runs it
        instead, which is what an uploader or a converter wants.
        """
        return None

    def run(self, step: str) -> None:
        """Do the work of *step*.

        **Called on a worker thread**, so it may take as long as it takes.
        Touching a widget from here is the one thing that will break; use
        :meth:`say`, or do it in a method the UI calls.
        """

    def episode_opened(self, episode_id: int, values: dict) -> None:
        """An episode was opened. `self.episode_id` is already set."""

    def episode_closed(self) -> None:
        """It was closed. `self.episode_id` is already None."""

    def show_changed(self) -> None:
        """Something wrote to the show and the screen should catch up."""

    def retranslate(self) -> None:
        """The language changed. `self.t` already answers in the new one."""

    # ---- what a plugin is given ------------------------------------------
    @property
    def id(self) -> str:
        """This plugin's id, which is its folder name.

        Read from the module rather than declared, so a plugin cannot get its
        own name wrong and renaming the folder is the whole of renaming it.
        """
        return type(self).__module__.split(".")[0]

    @property
    def directory(self) -> str:
        """Where this plugin's own files are."""
        return os.path.dirname(os.path.abspath(
            sys.modules[type(self).__module__].__file__))

    @property
    def show(self):
        """The open show, or None. Check it: a plugin can be opened without.

        Inside `run()` it is the show the step was started on, whatever the
        window has open by then.
        """
        if hasattr(self._began_on, "show"):
            return self._began_on.show
        return getattr(self.window, "current_show", None)

    @property
    def episode_id(self):
        """The open episode's id, or None. Inside `run()`, the one the step
        was started on."""
        return getattr(self._began_on, "episode_id", self._episode_id)

    @episode_id.setter
    def episode_id(self, episode_id) -> None:
        self._episode_id = episode_id

    @property
    def tasks(self):
        return getattr(self.window, "tasks", None)

    @property
    def settings(self):
        """This plugin's own corner of the settings file, or None.

        Keyed by this plugin's id, so two plugins cannot read or overwrite each
        other's by accident. For what the user chose -- a model, a server, a
        format. Not for secrets: it is a readable file in the user's state
        directory, and an API key belongs in their environment.
        """
        settings = getattr(self.window, "settings", None)
        return settings.plugin(self.id) if settings is not None else None

    def t(self, key: str, **kw) -> str:
        """One of this plugin's own strings.

        Podlibre's catalogue holds no keys for an extension it has never heard
        of, so a plugin keeps its own under `locales/`.
        """
        if self._catalogue is None:
            self._catalogue = i18n.load(os.path.join(self.directory, LOCALES),
                                        self._language)
        return self._catalogue.get(key, **kw)

    @staticmethod
    def mark(button, name: str) -> None:
        """Put one of Podlibre's icons on a button of your own.

        Every button the shell draws carries one, so a plugin's page of bare
        words looks like a page from another application. The names are the
        ones a step names its icon with -- "wave", "upload", "rss", "folder",
        "play" -- and they are drawn from the desktop's theme, from the
        bundled PodcastFont or painted, whichever that machine has.

        The colour is not yours to choose: it follows the theme, and the
        theme can change while your page is on screen.
        """
        from .ui import icons

        icons.apply(button, name)

    def say(self, message: str) -> None:
        """Put a line in the status bar. Safe from a worker thread."""
        if hasattr(self.window, "set_status"):
            self.window.set_status(message)

    @contextlib.contextmanager
    def working(self, title: str, total: int | None = None):
        """Register a task for the length of the block.

        It shows on the Tasks tab with a Stop button, `w.stopped` is how
        that button reaches the loop, and the task is finished even if the body
        raises -- a task left running for ever is worse than the error.
        """
        tasks = self.tasks
        # The task this step is already running as, when Podlibre started it.
        # Opening a second one for the same work would show it twice and give
        # the user two Stop buttons, only one of which this loop reads.
        task = tasks.current() if tasks is not None else None
        mine = task is None
        if tasks is not None:
            if mine:
                task = tasks.start(title, total=total, owner=self.id)
            else:
                tasks.rename(task.id, title, total)

        handle = Working(tasks, task)
        try:
            yield handle
        except Exception as exc:                                # noqa: BLE001
            if mine and tasks is not None and task is not None:
                tasks.finish(task.id, error=str(exc))
            self.say(f"{type(exc).__name__}: {exc}")
            raise
        else:
            if mine and tasks is not None and task is not None:
                tasks.finish(task.id)

    def drawing(self, job) -> None:
        """Run *job* on the thread that draws, as soon as that thread is free.

        How work on a worker thread gets back to the widgets. Without a
        window that knows how -- a plugin driven by hand, or by a test --
        there is only one thread and it is this one.
        """
        hop = getattr(self.window, "when_drawing", None)
        if hop is None:
            job()
        else:
            hop(job)

    def tell_everyone(self) -> None:
        """Say that the show has changed: yourself first, then the others.

        The bus does not tell the plugin that wrote -- otherwise a plugin
        writing inside `show_changed` would wake itself forever -- and the
        result was that the one page certain to be out of date after a step,
        the page of the plugin that ran it, was the one page nobody redrew.
        """
        self.show_changed()
        if hasattr(self.window, "emit_event"):
            self.window.emit_event("show_changed", {"source": self.id})

    def listen(self, clips=None, *, title: str = "",
               at: int | None = None, reveal: bool = True) -> bool:
        """Play the open episode in Podlibre's player, down in the drawer.

        A plugin does not play audio itself: there is one player in the
        window, and a page that streams its own needs a Stop button, a task
        and a progress bar that the drawer already has. Gives back whether
        there was anything to play.

        *clips* is for a page with something else worth hearing -- what a
        step would write, before it writes it: ``[(absolute path, length in
        ms), …]``, played in that order under *title*. Left out, it is the
        open episode, as the show has it now.

        *at* starts that many milliseconds in; left out, the player carries
        on from wherever it already is in those clips. *reveal* opens the
        drawer on the player, which is right unless your own page is where
        the sound is drawn; then it would cover what the listening was for.
        """
        play = getattr(self.window, "play_episode", None)
        if play is None or self.show is None:
            return False
        if clips is None:
            if self.episode_id is None:
                return False
            clips = [(clip.path, clip.duration_ms)
                     for clip in self.show.clips(self.episode_id)]
        clips = list(clips)
        if not clips:
            return False
        if not title and self.episode_id is not None:
            title = self.show.episode(self.episode_id).title
        return bool(play(title, clips, self.show.directory,
                         at=at, reveal=reveal))

    def playhead(self):
        """``(the files, ms into them, whether it is moving)``, or None.

        Where Podlibre's player is, for a page that draws something about
        what is playing: a level, a cursor on a waveform. The files are the
        paths it was handed, in order, so a page can tell its own preview
        from the episode somebody opened since. None when nothing is
        loaded, and with a shell that has no player.
        """
        where = getattr(self.window, "playhead", None)
        return where() if where is not None else None

    def hush(self) -> None:
        """Pause Podlibre's player. Nothing happens if nothing is playing."""
        pause = getattr(self.window, "pause_player", None)
        if pause is not None:
            pause()

    @staticmethod
    def colour(token: str) -> str:
        """One of the theme's colours, as ``#rrggbb``, for a widget of your
        own that paints itself.

        The stylesheet reaches everything Qt draws; it cannot reach a dial
        or a meter drawn with a painter. Ask at the moment of painting
        rather than once when the page is built: the theme can change while
        your page is on screen, and a colour kept is the old theme's.

        The names are a theme's fourteen -- ``window``, ``surface``,
        ``sunk``, ``header``, ``text``, ``text_dim``, ``text_faint``,
        ``line``, ``accent``, ``accent_text``, ``accent_soft``, ``ok``,
        ``warn``, ``crit`` -- and the few worked out from them:
        ``hairline``, ``focus``, and ``ok_soft``, ``warn_soft``,
        ``crit_soft``, ``focus_soft``.
        """
        from .ui import theme

        return theme.palette(theme.in_force())[token]

    def start(self, step: str) -> None:
        """Run *step* on a worker thread. Podlibre calls this; you need not.

        The task registry owns the thread, so the work is on the Tasks tab
        with a Stop button whether or not `run()` opens a `working()` block. A
        step that forgot to was work the user could not see or stop.

        Podlibre may refuse: a step with something still to be filled in
        first does not run, and whoever refused says so. Asked here rather
        than left to each plugin, so a rule about the podcast holds for every
        plugin that publishes it, including the ones nobody has written yet.
        """
        if not getattr(self.window, "may_start", lambda _step: True)(step):
            return

        # A long step outlasts what the window has open, and work read off
        # the window as it finished landed on whatever was open by then.
        show, episode_id = self.show, self.episode_id

        def work():
            self._began_on.show = show
            self._began_on.episode_id = episode_id
            try:
                self.run(step)
            except Exception as exc:                            # noqa: BLE001
                # Said as well as recorded on the task: the status line is how
                # a user finds out now, the task is where they look afterwards.
                self.say(f"{type(exc).__name__}: {exc}")
                raise
            # On the thread that draws, because this wakes every plugin's
            # page and a page is widgets: `show_changed` is where a plugin
            # puts its screen right, and one that did so from here was
            # writing to widgets from a worker thread. That is Qt's one hard
            # rule, and breaking it does not raise -- it corrupts the heap
            # and crashes somewhere else, minutes later.
            self.drawing(self.tell_everyone)

        tasks = self.tasks
        if tasks is None:
            threading.Thread(target=work, daemon=True,
                             name=f"{self.id}:{step}").start()
            return
        tasks.run(self.t(f"activity.{step}.title"), work,
                  owner=self.id, name=f"{self.id}:{step}")

    # ---- the hooks, implemented from the attributes above ----------------
    @hookimpl
    def podlibre_activities(self):
        return [step.activity(self.id, self.t) for step in self.steps]

    @hookimpl
    def podlibre_fields(self):
        return [field.definition(self.id) for field in self.fields]

    @hookimpl
    def podlibre_workflows(self):
        return [flow.workflow(self.id) for flow in self.workflows]

    @hookimpl
    def podlibre_uses(self):
        return [name for name in self.uses if name in USES]

    @hookimpl
    def on_event(self, event_name, event_data):
        """Dispatch to the named methods, so a plugin matches no strings."""
        if event_name == "current_info":
            self.episode_id = event_data.get("id")
            self.episode_opened(self.episode_id, event_data)
        elif event_name == "episode_closed":
            self.episode_id = None
            self.episode_closed()
        elif event_name == "show_changed":
            if event_data.get("source") != self.id:
                self.show_changed()
        elif event_name == "language_changed":
            self._language = event_data.get("language", "en")
            self._catalogue = None
            self.retranslate()
        elif event_name == "start_activity":
            if event_data.get("activity") in {s.id for s in self.steps}:
                self.episode_id = event_data.get("episode_id", self.episode_id)
                self.start(event_data["activity"])
        return event_data
