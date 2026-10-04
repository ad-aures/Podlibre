# Writing a Podlibre plugin

Instructions for an assistant helping somebody write a plugin from this
template. Read it before touching anything; most of what goes wrong comes from
guessing at the framework.

## What a plugin is

```
my_plugin/
  __init__.py          makes the folder a package, so your modules import as part of it
  my_plugin.py         the code: a class whose name ends with Plugin
  locales/en.po        your strings, in gettext format
  tests/               your tests
```

Two rules are the whole of how Podlibre finds a plugin:

1. The **folder name is the plugin's id**. Because the folder is imported as a
   Python package, it must be a valid identifier: lowercase letters, digits and
   underscores, not starting with a digit. `my-plugin` will not load.
2. Every `.py` file not starting with `__` is imported, and **every class whose
   name ends with `Plugin`** is instantiated and registered. If the class takes
   an argument, it is given the main window.

There is no manifest. Everything a plugin contributes is declared in code.

## The hooks

Decorate with `@hookimpl` from `podlibre.loader`. All three are optional.

```python
from podlibre.loader import hookimpl
```

### `podlibre_activities()`

Return a list of `podlibre.workflow.Activity`. Each is a step in the workflow,
which is where people look for work to do.

```python
W.Activity(
    "my_step",                  # stable: it keys your marks, never change it
    W.SCOPE_EPISODE,            # SCOPE_APP | SCOPE_SHOW | SCOPE_EPISODE
    "enrich",                   # start show prepare transcribe edit enrich publish
    provides=("my_plugin",),    # your id: this is what makes the step servable
    requires=("transcript",),   # fields you need before you can start
    produces=("my_note",),      # fields you leave behind
    automatic=False,            # start by yourself once `requires` is satisfied
    title="My step",            # from your own catalogue
    hint="What it does.")
```

An id matching one Podlibre ships **replaces** that step rather than appearing
beside it. That is how a plugin takes over transcription with a different
engine.

`requires` is what makes a step read as *waiting* rather than *ready*, and lets
Podlibre tell the user which field is missing. An `automatic` step with no
`requires` is a mistake: there would be nothing to wait for.

### `podlibre_fields()`

Return a list of `podlibre.fields.FieldDef`. Your fields sit beside the iTunes
and Podcasting 2.0 ones and are read and written through the same calls.

```python
F.FieldDef(key="my_note", target=F.EPISODE, type="text",
           owner="my_plugin", shared=True)
```

`shared=True` lets any other plugin read it — an exporter can put it in the feed
without having heard of you. Do not declare a key another layer already owns;
that is refused.

### `on_event(event_name, event_data)`

Everything Podlibre tells you. **Every plugin receives every event**, so start by
checking whether the name is one you know, and ignore the rest. Returning the
data, changed, passes the change to the plugins after you.

Events worth knowing: `current_info` (an episode was opened; the payload holds
its id), `episode_closed`, `language_changed` (the payload holds the language
code), `start_activity` (an automatic step of yours should begin),
`show_changed`.

## Your page

Expose `self.page`, a `QWidget`, and Podlibre makes it a page of its own. Build
it with PySide6 — not PyQt6.

Reuse Podlibre's objectNames so you look native under every theme: `EditorPage`
for a page background, `ScreenTitle` and `ScreenSubtitle` for headings, `Card`
for a list or a panel, and the `variant` property on a button (`primary` or
`soft`). A widget that sets its own background needs
`WA_StyledBackground`.

## Taking your time

You share Podlibre's process. **Anything slow must go on a thread**, or the
window stops repainting while you work.

```python
threading.Thread(target=work, daemon=True).start()
```

Results come back to the thread that draws through a Qt signal — never touch a
widget from a thread. Register a task so the user can watch and stop it:

```python
task = self.window.tasks.start("Doing the thing", total=n, owner="my_plugin")
...
if self.window.tasks.get(task.id).state == "cancelled":
    break
self.window.tasks.progress(task.id, done, note)
...
self.window.tasks.finish(task.id)
```

Never loop without checking for cancellation. A task that ignores Stop is worse
than no task.

## What you may import

Podlibre's own dependencies — see its `requirements.txt` — and the standard
library. **You cannot bring a dependency of your own**: there is no per-plugin
environment and no install step. A plugin needing something new is a change to
Podlibre's requirements and a conversation.

## Reaching the show

Through the window you were given:

```python
show = self.window.current_show          # None when none is open: check it
show.episodes()
show.field(F.EPISODE, episode_id, "my_note")
show.set_field(F.EPISODE, episode_id, "my_note", value)
show.set_fields(F.EPISODE, episode_id, {...})    # several at once: one transaction
```

Writing several fields? Send them together. Each call is a transaction in the
show file.

## Failure

Your plugin is imported inside a `try`, and so is its constructor. If either
raises, you are reported and skipped and Podlibre still starts — a missing
optional dependency should cost one feature, not the application. This means a
broken plugin fails quietly: run Podlibre from a terminal while developing.

## House style

- Comments say **why**, not what. The code already says what.
- No bare `except`. Fail loudly; a swallowed error is a bug you find much later.
- Translations in `locales/*.po`, read through your own catalogue. Podlibre's
  catalogue has no keys for you.
- Tests that assert something. Run them before saying anything works.

## Before you call it done

- [ ] The folder name is a valid Python identifier and matches your id
- [ ] The class name ends with `Plugin`
- [ ] Nothing slow runs on the thread that draws
- [ ] Every loop that can be long checks for cancellation
- [ ] You import nothing Podlibre does not already depend on
- [ ] Your strings are in `locales/`, not in the code
- [ ] The tests pass, and you have said so with their output
