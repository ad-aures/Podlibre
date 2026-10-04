# Hook reference

Everything a plugin contributes, it declares in code. There is no manifest.

Podlibre's plugin system is [pluggy](https://pluggy.readthedocs.io/). You mark your
implementations with `hookimpl`, and Podlibre calls them:

```python
from podlibre.loader import hookimpl
```

All four hooks are optional. A plugin that implements none of them loads, registers and does
nothing, which is a reasonable place to start.

## How you are found

| | |
|---|---|
| The folder name | your plugin's id |
| A class whose name ends in `Plugin` | instantiated and registered |
| Its constructor argument, if it takes one | the main window |

The folder is imported as a Python package, so its name must be one Python can import: lowercase
letters, digits and underscores, not starting with a digit. `my-plugin` is refused, by name, with
the reason.

Every `.py` file not starting with `__` is imported, each inside its own `try`. A file that fails
is reported and skipped and the rest of your plugin still loads.

A plugin directory in the user's plugin folder replaces a bundled one of the same name. That is the
supported way to swap out stock behaviour without patching the application.

---

## `on_event(event_name, event_data)`

Everything Podlibre tells you.

**Every plugin receives every event**, so begin by checking whether the name is one you know.
Returning `event_data`, changed, passes the change to the plugins called after you. Returning
nothing is fine.

A single stringly-typed event is weakly checked, and in exchange a plugin can be added, removed or
replaced without any other plugin knowing it exists. That is the property the architecture rests
on, and it is why there are not twenty hooks here.

| Event | Carries | Means |
|---|---|---|
| `current_info` | the episode's fields, including `id` | an episode was opened |
| `episode_closed` | — | it was closed |
| `show_changed` | `source` | a plugin wrote something worth redrawing |
| `language_changed` | `language` | the user chose another language |
| `start_activity` | `activity`, `episode_id` | an automatic step of yours should begin |

The language travels with its event because a plugin keeps its own catalogue and Podlibre does not
publish which language it is in.

Implementations are called in pluggy's order — last registered, first heard. One that raises is
named in the status bar and the others still receive the event.

---

## `podlibre_activities()`

Return a list of [`workflow.Activity`](../architecture/workflow.md). Each is a step in the
workflow, which is where people look for work to do.

```python
@hookimpl
def podlibre_activities(self):
    return [W.Activity(
        "transcribe",                  # stable: it keys your marks and your strings
        W.SCOPE_EPISODE,               # SCOPE_APP | SCOPE_SHOW | SCOPE_EPISODE
        "transcribe",                  # the phase it belongs to
        provides=("my_plugin",),       # your id: what makes the step servable
        requires=("audio_file",),      # fields you need before you can start
        produces=("transcript",),      # fields you leave behind
        automatic=True,                # start by yourself once `requires` is met
        title=self.i18n.get("activity.transcribe.title"),
        hint=self.i18n.get("activity.transcribe.hint"))]
```

| Field | Meaning |
|---|---|
| `id` | Stable. Matching one Podlibre ships **replaces** that step rather than appearing beside it. |
| `scope` | Which level of the work it belongs to. An activity has one; a plugin working at two levels declares two activities. |
| `phase` | Which group of the workflow it sits in. |
| `provides` | Plugin ids that serve it. Yours, or the step reads as *needs a plugin*. |
| `requires` | Field keys that must have a value first. |
| `produces` | Field keys it leaves behind. |
| `automatic` | Start as soon as `requires` is satisfied. Needs `requires`. |
| `icon` | A glyph name, drawn beside the step. Optional. |
| `title`, `hint` | From your own catalogue: Podlibre's holds no keys for you. |

`requires` is what turns *ready* into *waiting*, and it lets Podlibre tell the user **which** field
is missing rather than only that something is. An `automatic` activity with no `requires` would
start the instant the workflow was drawn, for ever.

Asked again after a language change, so your titles follow it.

## `podlibre_fields()`

Return a list of [`fields.FieldDef`](../architecture/data-model.md). Your fields sit beside the
iTunes and Podcasting 2.0 layers and are read and written through the same calls.

```python
@hookimpl
def podlibre_fields(self):
    return [F.FieldDef(key="mood", target=F.EPISODE, type="choice",
                       choices=("calm", "tense"), owner="my_plugin",
                       shared=True)]
```

| Field | Meaning |
|---|---|
| `key` | The name used in code. Unique per `target`. |
| `target` | `F.SHOW` or `F.EPISODE`. |
| `type` | One of the twelve: `text` `longtext` `html` `url` `email` `number` `duration` `date` `bool` `choice` `list` `image`. |
| `choices` | For `type="choice"`. |
| `label_key` | A translation key. Omit to use the key itself. |
| `rss_tag`, `id3_frame` | Where it goes on the way out, if anywhere. |
| `owner` | Your plugin id. |
| `shared` | Whether other plugins may read it. |

`shared=True` is how a field becomes useful beyond you: an exporter can put it in the feed without
ever having heard of your plugin.

You may not redefine a field another layer already owns. Declaring `title` on `episode` is refused
rather than silently replacing the iTunes definition — use your own key.

## `podlibre_uses()`

What your plugin says it does, from a fixed vocabulary.

```python
@hookimpl
def podlibre_uses(self):
    return ["network"]
```

| Word | Means |
|---|---|
| `network` | fetches things from the internet |
| `files` | reads or writes outside the show's own folder |
| `audio` | decodes, filters or writes the show's audio |
| `models` | sends text to a language model, local or remote |
| `processes` | runs other programs on the machine |

The vocabulary is fixed rather than free-form, so that two plugins describing the same thing use
the same word and a reader can compare them. Anything outside it is dropped rather than shown, so
no plugin can invent a reassuring phrase of its own. Saying nothing is honest for a plugin that
only reads and writes the open show.

**This is a claim, not a permission.** Podlibre does not enforce it and cannot: your plugin shares
this process and can do anything the person running Podlibre can do. The Plugins screen says so,
in full, above the list. What the declaration is for is reading a plugin before trusting it — an
importer that says it uses the network is unremarkable, and a spellchecker that says so is worth a
second look.

If you want a sentence rather than a word, write it in your own documentation. This list exists to
be scanned, not read.

## Your page

Not a hook. Expose `self.page`, a `QWidget`, and Podlibre mounts it as a page of its own, reachable
from the workflow step you declared and from the command palette.

A plugin written against the earlier version may expose `self.dock` instead; the shell lifts its
widget out, as that version did.
