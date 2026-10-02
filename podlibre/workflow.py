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
#: you are in. The first two belong to the shorter scopes, which have no need of
#: grouping and are shown whole.
PHASES = ("start", "show", "prepare", "transcribe", "edit", "enrich", "publish")

#: Where an activity goes when it names no phase — a plugin's own, usually.
#: Rendered after the known phases rather than dropped.
OTHER_PHASE = "other"

def phase_title_key(phase_id: str) -> str:
    """The translation key for a phase's name."""
    return f"phase.{phase_id}.title"


# -- what the navigation shows -----------------------------------------------
STATE_DONE = "done"
STATE_CURRENT = "current"
STATE_READY = "ready"
STATE_NEEDS_PLUGIN = "needs_plugin"


class Context:
    """What a completion test is allowed to look at.

    Wraps an open :class:`podlibre.show.Show` and, when there is one, the episode
    in hand. Every question a predicate can ask is a method here, so predicates
    stay one line and the queries stay in one place.
    """

    def __init__(self, show=None, episode_id: int | None = None):
        self.show = show
        self.episode_id = episode_id
        # One traversal asks the same questions of the same episode a dozen
        # times, so the answers are cached for the length of one. The cache is
        # emptied at the start of every traversal rather than held for the
        # context's life: a context outlives the data often enough -- it is
        # perfectly reasonable to keep one and ask again after an edit -- and a
        # cache that survives that would report work as done after it was undone.
        self._cached_counts: dict | None = None
        self._cached_marks: dict[str, set[str]] = {}

    def invalidate(self) -> None:
        """Forget what was asked. Called when a traversal begins."""
        self._cached_counts = None
        self._cached_marks.clear()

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

    def _counts(self) -> dict:
        """What the episode contains, asked once however many predicates ask."""
        if self._cached_counts is None:
            self._cached_counts = (
                self.show.counts(self.episode_id) if self.has_episode
                else {"tracks": 0, "clips": 0, "chapters": 0,
                      "segments": 0, "speakers": 0})
        return self._cached_counts

    @property
    def track_count(self) -> int:
        return self._counts()["tracks"]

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


@dataclass(frozen=True)
class Activity:
    """One thing a podcaster does.

    :param id: stable. It keys this activity's strings and its marks, so it must
        not change once released. A plugin declaring an id Podlibre ships
        *replaces* that activity, which is how a third party takes over a step.
    :param scope: one of :data:`SCOPES`.
    :param phase: one of :data:`PHASES`, or left out.
    :param provides: plugin ids that serve it. The first installed one is where
        the user is sent. Empty means the shell serves it, or nothing does yet.
    :param complete: ``(Context) -> bool``, or ``None`` when the activity leaves
        no trace and can only be marked by hand.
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
            return False
        try:
            return bool(self.complete(context))
        except Exception:
            return False

    def is_available(self, installed: Iterable[str]) -> bool:
        """Whether anything installed can serve it."""
        return not self.provides or bool(set(self.provides) & set(installed))


# -- the activities Podlibre ships -------------------------------------------
# Transcribed from the workflow diagram on page 7 of the project description.
# Several have no completion test: reducing noise and correcting a transcript
# change the audio and the text without leaving anything the model can point at,
# so the user marks them. Pretending otherwise would mean a tick that lies.

BUILTIN_ACTIVITIES: tuple[Activity, ...] = (
    Activity("create_show", SCOPE_APP, "start",
             complete=lambda c: c.has_show, icon="plus"),
    # Named by whichever plugin declares it -- manifest.activities sets
    # provides=(plugin id,) -- so the shipped table does not name one.
    Activity("import_show", SCOPE_APP, "start", icon="download"),

    Activity("create_episode", SCOPE_SHOW, "show",
             complete=lambda c: c.has_episodes, icon="episode"),
    Activity("show_metadata", SCOPE_SHOW, "show",
             complete=lambda c: bool(c.show_field("description")), icon="tag"),

    Activity("import_audio", SCOPE_EPISODE, "prepare",
             complete=lambda c: c.has_audio, icon="upload"),
    Activity("reduce_noise", SCOPE_EPISODE, "prepare", icon="wave"),
    Activity("compress_audio", SCOPE_EPISODE, "prepare", icon="wave"),
    Activity("normalise_audio", SCOPE_EPISODE, "prepare", icon="wave"),

    Activity("transcribe", SCOPE_EPISODE, "transcribe",
             complete=lambda c: c.has_transcript, icon="text"),
    Activity("correct_transcript", SCOPE_EPISODE, "transcribe", icon="pencil"),

    Activity("edit_audio", SCOPE_EPISODE, "edit", icon="scissors"),
    Activity("insert_music", SCOPE_EPISODE, "edit", icon="music"),
    Activity("normalise_loudness", SCOPE_EPISODE, "edit", icon="meter"),

    Activity("chapters", SCOPE_EPISODE, "enrich",
             complete=lambda c: c.has_chapters, icon="list"),
    Activity("metadata", SCOPE_EPISODE, "enrich",
             complete=lambda c: bool(c.episode_field("description")), icon="tag"),

    Activity("export_local", SCOPE_EPISODE, "publish",
             complete=lambda c: c.has_export, icon="save"),
    Activity("publish_host", SCOPE_EPISODE, "publish",
             complete=lambda c: bool(c.episode_field("guid")), icon="rss"),
)


def builtin_registry() -> dict[str, Activity]:
    return {a.id: a for a in BUILTIN_ACTIVITIES}


def registry(declared: Iterable[Activity] = ()) -> dict[str, Activity]:
    """Every known activity, keyed by id.

    Starts from the built-ins and lets plugins contribute. An activity whose id
    matches a built-in replaces it — the documented way for a third party to
    serve a step with its own implementation.
    """
    known = builtin_registry()
    for activity in declared:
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
    activity_ids=("import_audio", "reduce_noise", "compress_audio",
                  "normalise_audio", "transcribe", "correct_transcript",
                  "edit_audio", "insert_music", "normalise_loudness",
                  "chapters", "metadata", "export_local", "publish_host"))

#: For a podcaster who records clean and publishes fast.
QUICK_EPISODE = Workflow(
    "quick", "Quick", SCOPE_EPISODE, builtin=True,
    activity_ids=("import_audio", "transcribe", "edit_audio", "metadata",
                  "export_local", "publish_host"))

START = Workflow("start", "Start", SCOPE_APP, builtin=True,
                 activity_ids=("create_show", "import_show"))

SHOW_WORKFLOW = Workflow("show", "Show", SCOPE_SHOW, builtin=True,
                         activity_ids=("create_episode", "show_metadata"))

BUILTIN_WORKFLOWS: tuple[Workflow, ...] = (
    START, SHOW_WORKFLOW, FULL_EPISODE, QUICK_EPISODE)


def builtin_workflows(scope: str | None = None) -> tuple[Workflow, ...]:
    if scope is None:
        return BUILTIN_WORKFLOWS
    return tuple(w for w in BUILTIN_WORKFLOWS if w.scope == scope)


# -- what the navigation draws -----------------------------------------------
def progress(workflow: Workflow, known: dict[str, Activity], context: Context,
             installed: Iterable[str] = ()) -> list[tuple[Activity, str]]:
    """``[(activity, state), …]`` in the workflow's own order.

    The *current* step is the first one that is not done and can be served. One
    step is current at a time, because "where was I" should have one answer.
    """
    installed = set(installed)
    context.invalidate()
    rows, current_taken = [], False
    for activity in workflow.resolve(known):
        if not activity.is_available(installed):
            rows.append((activity, STATE_NEEDS_PLUGIN))
        elif activity.is_complete(context):
            rows.append((activity, STATE_DONE))
        elif not current_taken:
            rows.append((activity, STATE_CURRENT))
            current_taken = True
        else:
            rows.append((activity, STATE_READY))
    return rows


def phase_progress(workflow: Workflow, known: dict[str, Activity],
                   context: Context, installed: Iterable[str] = ()
                   ) -> list[tuple[str, str, list[tuple[Activity, str]]]]:
    """The same, grouped: ``[(phase, phase_state, rows), …]``.

    Phases appear in the order :data:`PHASES` declares, with anything unphased
    last, and only the phases this workflow actually uses are returned. A phase's
    own state summarises its activities: current if it holds the current step,
    done if every step in it is done, otherwise ready.
    """
    rows = progress(workflow, known, context, installed)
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
        if STATE_CURRENT in states:
            phase_state = STATE_CURRENT
        elif states == {STATE_DONE}:
            phase_state = STATE_DONE
        elif states == {STATE_NEEDS_PLUGIN}:
            phase_state = STATE_NEEDS_PLUGIN
        else:
            phase_state = STATE_READY
        out.append((phase, phase_state, entries))
    return out


def completion(workflow: Workflow, known: dict[str, Activity], context: Context,
               installed: Iterable[str] = ()) -> tuple[int, int]:
    """``(done, total)`` over the steps that can actually be served."""
    rows = [(a, s) for a, s in progress(workflow, known, context, installed)
            if s != STATE_NEEDS_PLUGIN]
    return sum(1 for _, s in rows if s == STATE_DONE), len(rows)
