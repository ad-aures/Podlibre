# The workflow engine

Making a podcast is a sequence of activities, and Podlibre models that sequence rather than
presenting a drawer of tools. This is the part of the application the project description calls
the core system.

## Activities

An **activity** is one thing a podcaster does.

| Field | Meaning |
|---|---|
| `id` | Stable identifier. Keys its strings and its completion marks, so it never changes once released. |
| `scope` | `application`, `show`, or `episode` — which level of the work it belongs to. |
| `phase` | Which group it sits in, so a long workflow stays readable. |
| `provides` | Which plugins serve it. The shipped activities name none: an engine with a favourite plugin is not an engine. |
| `shell` | Whether Podlibre itself serves it, with no plugin at all — making a show, making an episode. |
| `complete` | A test answering *has this been done?* from the data itself. |
| `requires` | Field keys that must have a value before it can start. |
| `produces` | Field keys it leaves behind. |
| `automatic` | Whether it starts itself as soon as its requirements are met. |

Completion is derived, never stored as a flag. A flag can lie: a file is deleted, an edit is
undone, a show is copied from another machine. Asking the data is slower and always true. A user
may still mark a step done by hand, for the activities that leave no trace.

## States

Every step is judged on its own, in this order. The order is the whole definition.

| State | When |
|---|---|
| `needs_plugin` | Nothing installed serves it. |
| `done` | The data says so, or the user did. |
| `ongoing` | A task is running for it right now. |
| `not_ready` | Something it requires does not exist yet. |
| `ready` | It can be started. |

There is deliberately no *current* step. Work on a podcast is not a queue: several steps are
commonly under way at once, and several can be waiting on different things. Singling out one place
as *where you are* hides that, and was wrong as often as it was right.

`ongoing` is read from the task registry rather than stored, so a crash cannot leave a step
claiming to be running. `not_ready` is computed from `requires`, and the interface says *which*
field is missing — "not ready" with no reason is a slower way of saying no.

## Steps that start themselves

An activity declared `automatic` runs as soon as everything it `requires` exists, nothing is
running for it, and it is not already done. This is how a hand-made step chains into a machine one:
the user marks the audio imported, the workflow is drawn again, and transcription begins without
being asked.

Nothing is remembered about having started one. It will not be offered again while its task runs,
nor once its work is there — and both of those are read from the data, so a crash loses nothing and
repeats nothing. The engine only *says* which steps are waiting to start; it starts nothing itself,
because it has no idea what a process is.

## Workflows

A **workflow** is an ordered list of activity ids with a name. Podlibre ships four: `full` and
`quick` for an episode, plus one for a show and one for the application.

Workflows belong to the show, not to the application. A show chooses which it uses, and may hold
workflows of its own; both live in `workflow_state` in the show file, so copying the folder to
another machine takes the way of working with it. Editing one is adding and removing steps — and
since a plugin appears as the steps it declares, that is the same thing as adding and removing
plugins. A shipped workflow is never overwritten: saving under its id makes a copy of your own that
takes precedence, so the originals are always there to go back to.

## Plugins contribute

A plugin declares activities in its manifest. An activity whose id matches one Podlibre ships
*replaces* it, which is how a third party takes over a step — serving `transcribe` with a
different engine, say — rather than adding a competing entry beside it.

## Commands and the palette

Every action in Podlibre is a **command**: an id, a title, the scope it makes sense in, and what
it does. Menus, keyboard shortcuts and the command palette are three views of one registry, so a
plugin that adds a command gets all three at once, and nothing is reachable by one route and not
another.

The palette searches commands first, then episodes by title across every show, ranked with
recency. With a local model enabled, the typed text can be sent to it as a question instead.
