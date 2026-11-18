"""
The workflow: the shape of making a podcast.

Podlibre is organised around the sequence of things a podcaster does, not around
a drawer of tools. An :class:`Activity` is one of those things; a
:class:`Workflow` is an ordered list of them with a name. Podlibre ships a few
workflows, the user edits them, and each show remembers which it uses.

Two properties are worth stating because they cost something.

**Completion is derived, not stored.** Asking "has this been done?" means asking
the data — are there tracks, is there a transcript, does the export exist — and
not reading a flag. A flag can lie: a file is deleted, an edit is undone, a show
is copied from another machine. Deriving is slower and always true. Activities
that leave no trace in the data (reducing noise, correcting a transcript) have no
test, and the user marks them by hand; those marks live in the show file.

**An activity with no plugin behind it is still shown.** A workflow that hides
what you cannot do yet stops being a map of the work, and the map is the point:
podcasting has a shape, and a first-time podcaster deserves to see it.

Nothing here imports a widget toolkit or touches the network. The engine is pure
logic over a :class:`Context`, so it is tested without a window.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Iterable

from . import fields as F

# -- where an activity belongs -----------------------------------------------
#: The application: things you do before any show is open.
SCOPE_APP = "application"
#: One show: describing it, listing its episodes.
SCOPE_SHOW = "show"
#: One episode: producing it.
SCOPE_EPISODE = "episode"
SCOPES = (SCOPE_APP, SCOPE_SHOW, SCOPE_EPISODE)

#: The columns of the workflow diagram in the project description. Phases are how
#: a long workflow stays readable: the bar shows the phases and expands the one
#: you are in. The first three belong to the shorter scopes, which have no need
#: of grouping and are shown whole.
#:
#: `show` and `episodes` are separate because the strip draws one chip per
#: phase: with both steps under `show`, the podcast's three-step workflow
#: appeared as two chips and its episodes were not reachable from the strip at
#: all. A phase holding two unrelated kinds of work is a phase too few.
PHASES = ("start", "show", "episodes", "prepare", "transcribe", "edit",
          "enrich", "export", "publish")

#: Where an activity goes when it names no phase — a plugin's own, usually.
#: Rendered after the known phases rather than dropped.
OTHER_PHASE = "other"

def phase_title_key(phase_id: str) -> str:
    """The translation key for a phase's name."""
    return f"phase.{phase_id}.title"


# -- what the navigation shows -----------------------------------------------
# Decided in this order, and the order is the whole definition. A step nothing
# can serve is not worth asking anything else about; a step whose data says it
# is finished is finished whatever else is true; a step being worked on now
# outranks one merely waiting.
#
# There is still no "where was I": work on a podcast is not a queue, and
# several steps are commonly under way or waiting on different things at once.
# `active` is not that. It says "this is the one open in front of you, and it
# is not finished", which no amount of reading the show file can answer --
# which is why it is the one state handed in from outside rather than worked
# out here.
STATE_DONE = "done"                   # the data says so, or the user did
STATE_ONGOING = "ongoing"             # a task is running for it right now
STATE_ACTIVE = "active"               # open in front of the user, unfinished
STATE_NOT_READY = "not_ready"         # something it needs does not exist yet
STATE_READY = "ready"                 # it can be started
STATE_NEEDS_PLUGIN = "needs_plugin"   # nothing installed can serve it

# `needs_plugin` is drawn, not hidden. Leaving those rows out made the strip
# lie about the work: transcription with no engine installed is still part of
# making a podcast, and a map with the unreachable parts rubbed out is not a
# map. The row is drawn faded, says which plugin it wants, and opens a box
# saying why, with a way to the Plugins screen.
STATES = (STATE_NEEDS_PLUGIN, STATE_DONE, STATE_ONGOING, STATE_ACTIVE,
          STATE_NOT_READY, STATE_READY)


class Context:
    """What a completion test is allowed to look at.

    Wraps an open :class:`podlibre.show.Show` and, when there is one, the episode
    in hand. Every question a predicate can ask is a method here, so predicates
    stay one line and the queries stay in one place.
    """

    def __init__(self, show=None, episode_id: int | None = None,
                 running=None):
        self.show = show
        self.episode_id = episode_id
        #: ``() -> set of plugin ids with a task running``. Passed in rather
        #: than imported, so this module keeps knowing nothing about the task
        #: registry, the window, or Qt.
        self._running = running
        # One traversal asks the same questions of the same episode a dozen
        # times, so the answers are cached for the length of one. The cache is
        # emptied at the start of every traversal rather than held for the
        # context's life: a context outlives the data often enough -- it is
        # perfectly reasonable to keep one and ask again after an edit -- and a
        # cache that survives that would report work as done after it was undone.
        self._cached_counts: dict | None = None
        self._cached_marks: dict[str, set[str]] = {}
        self._cached_fields: dict[tuple[str, str], bool] = {}
        self._cached_running: set[str] | None = None

    def invalidate(self) -> None:
        """Forget what was asked. Called when a traversal begins."""
        self._cached_counts = None
        self._cached_marks.clear()
        self._cached_fields.clear()
        self._cached_running = None

    # -- the application ---------------------------------------------------
    @property
    def has_show(self) -> bool:
        return self.show is not None

    # -- one show ----------------------------------------------------------
    @property
    def has_episodes(self) -> bool:
        return bool(self.show and self.show.episodes())

    def show_field(self, key: str):
        return self.show.show_field(key) if self.show else None

    # -- one episode -------------------------------------------------------
    @property
    def has_episode(self) -> bool:
        return self.show is not None and self.episode_id is not None

    def episode_field(self, key: str):
        if not self.has_episode:
            return None
        return self.show.field(F.EPISODE, self.episode_id, key)

    def has_field(self, scope: str, key: str) -> bool:
        """Whether the field *key* has a value at *scope*.

        What "not ready" is decided from. A field that was never defined counts
        as missing rather than raising: a step requiring something no installed
        plugin provides is exactly a step that cannot start.

        Cached for the traversal, like the counts and the marks: four steps
        that all require `audio_file` asked the show file the same question four
        times, and the tooltips asked again afterwards.
        """
        if (scope, key) in self._cached_fields:
            return self._cached_fields[(scope, key)]
        self._cached_fields[(scope, key)] = answer = self._read_field(scope, key)
        return answer

    def _read_field(self, scope: str, key: str) -> bool:
        try:
            if scope == SCOPE_EPISODE:
                value = self.episode_field(key) if self.has_episode else None
            elif scope == SCOPE_SHOW:
                value = self.show_field(key) if self.has_show else None
            else:
                return False
        except Exception:                                   # noqa: BLE001
            return False
        return value not in (None, "", [], ())

    def is_running(self, activity) -> bool:
        """Whether a task is running for *activity* right now."""
        if self._running is None or not activity.provides:
            return False
        try:
            return bool(set(activity.provides) & set(self._running()))
        except Exception:                                   # noqa: BLE001
            # A registry that cannot be read is not a reason to stop drawing
            # the workflow.
            return False

    def _counts(self) -> dict:
        """What the episode contains, asked once however many predicates ask."""
        if self._cached_counts is None:
            self._cached_counts = (
                self.show.counts(self.episode_id) if self.has_episode
                else {"tracks": 0, "clips": 0, "chapters": 0,
                      "segments": 0, "speakers": 0})
        return self._cached_counts

    @property
    def has_audio(self) -> bool:
        """At least one clip on at least one track: something was imported."""
        return self._counts()["clips"] > 0

    @property
    def has_transcript(self) -> bool:
        return self._counts()["segments"] > 0

    @property
    def has_chapters(self) -> bool:
        return self._counts()["chapters"] > 0

    @property
    def has_export(self) -> bool:
        return self.has_episode and self.show.has_export(self.episode_id)

    # -- marks -------------------------------------------------------------
    def _target(self, scope: str) -> int | None:
        if scope == SCOPE_SHOW:
            return 1
        if scope == SCOPE_EPISODE:
            return self.episode_id
        return None

    def marks(self, scope: str) -> set[str]:
        """Activities the user marked done by hand, at this scope.

        Every activity in a workflow shares one scope, so without the cache this
        is one query per step drawn.
        """
        if scope not in self._cached_marks:
            target = self._target(scope)
            self._cached_marks[scope] = (
                set() if self.show is None or target is None
                else self.show.marks(scope, target))
        return self._cached_marks[scope]

    def mark(self, scope: str, activity: str, done: bool = True) -> None:
        target = self._target(scope)
        if self.show is None or target is None:
            raise ValueError(f"nothing to mark at scope {scope!r}")
        self.show.mark(scope, target, activity, done)
        self._cached_marks.pop(scope, None)


def readable(identifier: str) -> str:
    """``import_show`` as ``Import show``. A last resort, not a translation."""
    return identifier.replace("_", " ").replace("-", " ").strip().capitalize()


def _said(translate, key: str, fallback: str) -> str:
    """What *translate* says, unless it only gives the key back.

    A catalogue that has not heard of a key returns the key, which is a string
    and therefore passes every "did we get something?" test. Showing
    `activity.import_show.title` to a podcaster is worse than showing a
    flattened id, and a plugin written without translations is a normal thing
    for someone writing their first one.
    """
    said = translate(key) if translate else key
    return fallback if said == key else said


#: What a step is marked with when it names nothing better. Every step on
#: screen carries a mark, so that a column of them is recognised at a glance
#: rather than read word by word -- and a blank where one mark should be is
#: read as a step that is somehow lesser. A plugin inventing a step should
#: not have to learn the name of a glyph to be drawn like everything around
#: it, so the generic one is the application's answer rather than the
#: plugin's problem. The same mark the drawer's tabs fall back to.
DEFAULT_ICON = "file"


@dataclass(frozen=True)
class Activity:
    """One thing a podcaster does.

    :param id: stable. It keys this activity's strings and its marks, so it must
        not change once released. A plugin declaring an id Podlibre ships
        *replaces* that activity, which is how a third party takes over a step.
    :param scope: one of :data:`SCOPES`.
    :param phase: one of :data:`PHASES`, or left out.
    :param provides: plugin ids that serve it. Where several are installed,
        the window's registry decides which one the user is sent to: the one
        switched on most recently. A plugin declaring an activity is always its own
        provider; the shipped ones name nobody, because an engine that knows a
        plugin's name is an engine with a favourite.
    :param shell: whether Podlibre itself serves this, with no plugin at all --
        making a show, making an episode. Everything else is a step somebody
        has to provide, and says so until somebody does.
    :param complete: ``(Context) -> bool``, or ``None`` for an activity that
        is done when what it `produces` is there, or when marked by hand.
    :param requires: field keys that must have a value before this can start.
        A step whose inputs are missing is *not ready*, and saying which fields
        those are is what turns "you cannot do this yet" into something the
        application can work out rather than something the user must guess.
    :param produces: field keys this leaves behind. What makes a later step
        ready, what an automatic one waits for, and -- for a step with no
        `complete` of its own -- what says this one is done.
    :param automatic: whether it starts itself the moment its requirements are
        met. Transcription after an import is the case this exists for: the
        user marks the audio imported, and the machine gets on with it.
    :param title: already translated, for an activity a *plugin* declares. The
        shipped ones leave it unset and are named through :attr:`title_key`,
        because Podlibre's own catalogue cannot hold keys for extensions it has
        never heard of.
    """

    id: str
    scope: str = SCOPE_EPISODE
    phase: str = OTHER_PHASE
    provides: tuple[str, ...] = ()
    complete: Callable[[Context], bool] | None = None
    icon: str | None = None
    title: str | None = None
    hint: str | None = None
    requires: tuple[str, ...] = ()
    produces: tuple[str, ...] = ()
    automatic: bool = False
    shell: bool = False

    def __post_init__(self):
        if not self.id:
            raise ValueError("an activity needs an id")
        if self.scope not in SCOPES:
            raise ValueError(f"unknown scope {self.scope!r}")

    @property
    def title_key(self) -> str:
        return f"activity.{self.id}.title"

    @property
    def hint_key(self) -> str:
        return f"activity.{self.id}.hint"

    def display_title(self, translate) -> str:
        """Its own name if it brought one, else its translated key."""
        return self.title or _said(translate, self.title_key, readable(self.id))

    def display_hint(self, translate) -> str:
        return self.hint or _said(translate, self.hint_key, "")

    @property
    def display_icon(self) -> str:
        """The glyph to draw it with: its own, or the generic one."""
        return self.icon or DEFAULT_ICON

    def is_marked(self, context: Context) -> bool:
        return self.id in context.marks(self.scope)

    def is_complete(self, context: Context) -> bool:
        """Whether the data shows this is done, or the user said so.

        A damaged or unreadable artifact reads as "not done" rather than
        propagating an error into the navigation: the plugin that owns the file
        reports the damage properly when it is opened.
        """
        if self.is_marked(context):
            return True
        if self.complete is None:
            # No test of its own: what it says it leaves behind is the test.
            return bool(self.produces) and all(
                context.has_field(self.scope, key) for key in self.produces)
        try:
            return bool(self.complete(context))
        except Exception:
            return False

    def is_available(self, installed: Iterable[str]) -> bool:
        """Whether anything can serve it: the shell, or an installed plugin.

        A shipped step that nothing provides reads as *needs a plugin*, which
        is the truth and was previously unreachable -- every shipped activity
        claimed to be servable, so the workflow showed thirteen steps as ready
        and then refused to open any of them.
        """
        return self.shell or bool(set(self.provides) & set(installed))

    def missing(self, context: Context) -> tuple[str, ...]:
        """The fields it needs that do not have a value yet.

        Returned rather than a bare boolean because the interface should be
        able to say *what* is missing. "Not ready" with no reason is only a
        slower way of saying no.
        """
        return tuple(key for key in self.requires
                     if not context.has_field(self.scope, key))

    def is_running(self, context: Context) -> bool:
        """Whether a task is running for it now.

        Asked of the task registry rather than stored: a task that is gone is
        not running, so this cannot be left behind by a crash the way a flag
        would be.
        """
        return context.is_running(self)


# -- the activities Podlibre ships -------------------------------------------
# Transcribed from the workflow diagram on page 7 of the project description.
# Several have no completion test: reducing noise and correcting a transcript
# change the audio and the text without leaving anything the model can point at,
# so the user marks them. Pretending otherwise would mean a tick that lies.

BUILTIN_ACTIVITIES: tuple[Activity, ...] = (
    Activity("create_show", SCOPE_APP, "start",
             shell=True, complete=lambda c: c.has_show, icon="plus"),
    # A show is a folder, so one already on this machine is opened by
    # pointing at it. The library records where it is; nothing is imported.
    Activity("add_show", SCOPE_APP, "start",
             shell=True, complete=lambda c: c.has_show, icon="folder"),
    # Named by whichever plugin declares it -- `Step.activity` sets
    # provides=(plugin id,) -- so the shipped table does not name one.
    Activity("import_show", SCOPE_APP, "start", icon="download"),

    Activity("create_episode", SCOPE_SHOW, "episodes",
             shell=True, complete=lambda c: c.has_episodes, icon="plus"),
    Activity("episodes", SCOPE_SHOW, "episodes",
             shell=True, complete=lambda c: c.has_episodes, icon="episode"),
    Activity("show_metadata", SCOPE_SHOW, "show",
             shell=True, complete=lambda c: bool(c.show_field("description")), icon="tag"),
    # Publishing the podcast, as against one episode of it: one feed covers
    # every episode, so this is work on the show. Laying the episodes out as
    # files is part of it rather than a step before it -- the files are what
    # the feed points at, nothing else reads them, and a step that wrote them
    # and stopped left the user looking at a folder of audio and a podcast
    # that was still not published. Named here with nobody to serve it, like
    # every other step a plugin provides -- the bundled folder publisher
    # replaces it, and so could a plugin for a host.
    Activity("publish_show", SCOPE_SHOW, "publish", icon="rss"),
    # To a host rather than to a folder, and so the podcast's work too: a host
    # is handed the whole feed. Shipped but outside the default workflow, like
    # `create_episode` -- it is Milestone 6's, and a podcast with no host has
    # no use for the step.
    Activity("publish_host", SCOPE_SHOW, "publish", icon="rss"),

    Activity("import_audio", SCOPE_EPISODE, "prepare",
             complete=lambda c: c.has_audio, icon="upload"),
    # One step, not one per filter. Noise, dynamics and level are decided
    # together and applied in one pass over the audio: four steps meant four
    # files on disk, four buttons to press in the right order, and a strip
    # that said "prepare" four times. Which filters run, and how hard, is
    # read on the step's own page.
    Activity("filter_audio", SCOPE_EPISODE, "prepare", icon="wave"),

    Activity("transcribe", SCOPE_EPISODE, "transcribe",
             complete=lambda c: c.has_transcript, icon="text"),
    Activity("correct_transcript", SCOPE_EPISODE, "transcribe", icon="pencil"),

    Activity("edit_audio", SCOPE_EPISODE, "edit", icon="scissors"),
    Activity("insert_music", SCOPE_EPISODE, "edit", icon="music"),

    Activity("chapters", SCOPE_EPISODE, "enrich",
             complete=lambda c: c.has_chapters, icon="chapters"),
    Activity("metadata", SCOPE_EPISODE, "enrich", shell=True,
             complete=lambda c: bool(c.episode_field("description")), icon="tag"),

    # An episode's own work ends here, with its metadata. Neither exporting
    # nor publishing is an episode's: both are the podcast's, and both are
    # above.
)


def builtin_registry() -> dict[str, Activity]:
    return {a.id: a for a in BUILTIN_ACTIVITIES}


def registry(declared: Iterable[Activity] = ()) -> dict[str, Activity]:
    """Every known activity, keyed by id.

    Starts from the built-ins and lets plugins contribute. An activity whose id
    matches a built-in replaces it — the documented way for a third party to
    serve a step with its own implementation.

    A replacement that names no icon keeps the one the shipped step has: what
    a step looks like in the workflow is Podlibre's business rather than the
    plugin's, and a plugin serving `transcribe` should not have to know the
    name of a glyph to be drawn like everything around it.
    """
    known = builtin_registry()
    for activity in declared:
        shipped = known.get(activity.id)
        if activity.icon is None and shipped is not None:
            activity = replace(activity, icon=shipped.icon)
        known[activity.id] = activity
    return known


@dataclass(frozen=True)
class Workflow:
    """A named, ordered list of activity ids.

    Workflows are data: this class only knows how to resolve its ids against a
    registry. Which ones exist, and in what order, is the user's business.
    """

    id: str
    name: str
    scope: str = SCOPE_EPISODE
    activity_ids: tuple[str, ...] = ()
    builtin: bool = False

    def resolve(self, known: dict[str, Activity]) -> tuple[Activity, ...]:
        """Its activities, skipping ids nothing defines any more.

        An id can go missing when a plugin that declared it is uninstalled. The
        workflow keeps the id — reinstalling brings the step back where it was —
        but it is not shown while nothing defines it.
        """
        return tuple(known[i] for i in self.activity_ids if i in known)

    def with_activities(self, ids: Iterable[str]) -> "Workflow":
        return replace(self, activity_ids=tuple(ids))


#: The workflow from the project description, whole.
FULL_EPISODE = Workflow(
    "full", "Full", SCOPE_EPISODE, builtin=True,
    activity_ids=("import_audio", "filter_audio", "transcribe",
                  "correct_transcript", "edit_audio", "insert_music",
                  "chapters", "metadata"))

#: For a podcaster who records clean and publishes fast.
QUICK_EPISODE = Workflow(
    "quick", "Quick", SCOPE_EPISODE, builtin=True,
    activity_ids=("import_audio", "transcribe", "edit_audio", "metadata"))

START = Workflow("start", "Start", SCOPE_APP, builtin=True,
                 activity_ids=("create_show", "add_show", "import_show"))

#: Making a podcast, as against making one episode of it: describe it, work
#: through its episodes, publish it. `create_episode` is left out of the
#: default on purpose -- `episodes` opens the list, which is where the button
#: to make one is, so the shorter workflow does not lose it.
SHOW_WORKFLOW = Workflow("show", "Show", SCOPE_SHOW, builtin=True,
                         activity_ids=("show_metadata", "episodes",
                                       "publish_show"))

BUILTIN_WORKFLOWS: tuple[Workflow, ...] = (
    START, SHOW_WORKFLOW, FULL_EPISODE, QUICK_EPISODE)


def builtin_workflows(scope: str | None = None) -> tuple[Workflow, ...]:
    if scope is None:
        return BUILTIN_WORKFLOWS
    return tuple(w for w in BUILTIN_WORKFLOWS if w.scope == scope)


# -- what the navigation draws -----------------------------------------------
def workable(workflows: Iterable[Workflow], known: dict[str, Activity],
             installed: Iterable[str] = ()) -> list[Workflow]:
    """The workflows with at least one step something can serve.

    A workflow whose every step needs a plugin nobody has installed draws
    as an empty strip and cannot be worked through, so it is not offered.
    """
    installed = set(installed)
    return [one for one in workflows
            if any(activity.is_available(installed)
                   for activity in one.resolve(known))]


def progress(workflow: Workflow, known: dict[str, Activity], context: Context,
             installed: Iterable[str] = (), active: str = ""
             ) -> list[tuple[Activity, str]]:
    """``[(activity, state), …]`` in the workflow's own order.

    Each state is decided on its own, in the order :data:`STATES` lists. There
    is no "where was I" step: work on a podcast is not a queue, and several
    steps are commonly under way or waiting on different things at once.

    *active* is the step whose page is open, which the window knows and the
    show file cannot: the data says what is finished and what is running, and
    only the shell can say what somebody is sitting in front of. A step that
    runs itself is never marked that way -- nobody is filling it in, and the
    mark would stop it starting, since starting is what `ready` triggers.

    A step nothing can serve gets `needs_plugin` rather than being left out.
    It cannot be started or finished, but it can be drawn and it can be
    clicked: the click says why, and offers the Plugins screen.
    """
    installed = set(installed)
    context.invalidate()
    rows = []
    for activity in workflow.resolve(known):
        if not activity.is_available(installed):
            rows.append((activity, STATE_NEEDS_PLUGIN))
        elif activity.is_complete(context):
            rows.append((activity, STATE_DONE))
        elif activity.is_running(context):
            rows.append((activity, STATE_ONGOING))
        elif activity.id == active and not activity.automatic:
            rows.append((activity, STATE_ACTIVE))
        elif activity.missing(context):
            rows.append((activity, STATE_NOT_READY))
        else:
            rows.append((activity, STATE_READY))
    return rows


def waiting_to_start(rows) -> list:
    """Automatic activities whose moment has come.

    An automatic step runs when everything it needs exists, nothing is running
    for it, and it is not already done -- which is exactly `ready`, so this
    takes the rows a traversal already produced rather than traversing again.
    Walking twice meant invalidating the context between, and re-reading every
    count and mark from the show file for an answer already in hand.
    """
    return [activity for activity, state in rows
            if activity.automatic and state == STATE_READY]


def phase_progress(workflow: Workflow, known: dict[str, Activity],
                   context: Context, installed: Iterable[str] = (),
                   active: str = ""
                   ) -> list[tuple[str, str, list[tuple[Activity, str]]]]:
    """The same, grouped: ``[(phase, phase_state, rows), …]``.

    Phases appear in the order :data:`PHASES` declares, with anything unphased
    last, and only the phases this workflow actually uses are returned.

    A phase takes the state of the most interesting thing in it: ongoing if
    anything in it is running, the one being filled in next, done only if all
    of it is, ready if anything can be started, and waiting otherwise. A
    phase whose every step needs a plugin takes that state, so a whole phase
    of work nobody can do reads as such instead of as waiting.
    """
    rows = progress(workflow, known, context, installed, active)
    by_phase: dict[str, list[tuple[Activity, str]]] = {}
    for activity, state in rows:
        by_phase.setdefault(activity.phase, []).append((activity, state))

    order = [p for p in PHASES if p in by_phase]
    if OTHER_PHASE in by_phase:
        order.append(OTHER_PHASE)
    order += [p for p in by_phase if p not in order]

    out = []
    for phase in order:
        entries = by_phase[phase]
        states = {s for _, s in entries}
        if STATE_ONGOING in states:
            phase_state = STATE_ONGOING
        elif STATE_ACTIVE in states:
            phase_state = STATE_ACTIVE
        elif states == {STATE_DONE}:
            phase_state = STATE_DONE
        elif STATE_READY in states:
            phase_state = STATE_READY
        elif states == {STATE_NEEDS_PLUGIN}:
            phase_state = STATE_NEEDS_PLUGIN
        else:
            phase_state = STATE_NOT_READY
        out.append((phase, phase_state, entries))
    return out


def completion(workflow: Workflow, known: dict[str, Activity], context: Context,
               installed: Iterable[str] = ()) -> tuple[int, int]:
    """``(done, total)`` over the steps that can actually be served.

    `needs_plugin` rows are drawn but not counted: a step nobody can serve is
    not work outstanding, and counting it means a workflow that can never
    reach the end of its own progress bar.
    """
    rows = progress(workflow, known, context, installed)
    servable = [state for _, state in rows if state != STATE_NEEDS_PLUGIN]
    return sum(1 for state in servable if state == STATE_DONE), len(servable)
