# Writing a plugin

From nothing to a plugin that adds a step to the workflow, saves a field and does something slow
without freezing the window.

## Before you start

You need Podlibre installed, Python 3.14 or newer, and about twenty minutes. You will write
PySide6 widgets — a little Qt, not much — because a plugin builds its own page.

Two rules are the whole of how Podlibre finds you:

1. **The folder name is your plugin's id.** It is imported as a Python package, so it has to be a
   name Python can import: lowercase letters, digits and underscores, not starting with a digit.
   `my-plugin` will not load, and Podlibre says so by name rather than failing later.
2. **A class whose name ends with `Plugin`** is instantiated and registered. If it takes an
   argument, it is handed the main window.

There is no manifest. What you contribute, you declare in code.

### What you may import

Your plugin runs on Podlibre's interpreter, so you may import anything Podlibre depends on —
everything in its `requirements.txt` — and the whole standard library.

What you **cannot** do is bring a dependency of your own. There is no per-plugin environment and
no install step, and this is deliberate: a plugin that could pull packages in would make any two
Podlibre installations different from each other, neither reproducible nor reviewable, and would
put the licence of whatever it pulled into a GPLv3 application without anyone deciding to.

If yours genuinely needs something that is not there, that is a change to Podlibre's
`requirements.txt` and a conversation, not something a plugin settles on its own.

## 1. Start from the template

Press **Use this template** on
[`podlibre-plugin-template`](https://codeberg.org/adaures/podlibre-plugin-template) and you have a
repository with a plugin that already loads. Rename the folder to your id and the class to your
name, and run:

```shell
podlibre --plugin-dir .
```

There is no build step.

## 2. Say who you are

```python
from podlibre.loader import hookimpl


class MoodPlugin:
    name = "Mood"                      # shown wherever Podlibre names you

    def __init__(self, main_window):
        self.window = main_window
        self.episode_id = None
```

The window is how you reach everything: `window.current_show`, `window.tasks`,
`window.set_status`, `window.emit_event`.

## 3. Add a step to the workflow

The workflow is where people look for work to do, so a plugin that does not appear there is a
plugin nobody finds.

```python
    @hookimpl
    def podlibre_activities(self):
        return [W.Activity(
            "tag_mood", W.SCOPE_EPISODE, "enrich",
            provides=("mood",),
            title="Tag the mood",
            hint="How this episode feels, for listeners browsing a back catalogue.")]
```

An id matching one Podlibre ships **replaces** that step. That is how you take over transcription
with a different engine rather than adding a second entry beside it.

Say what you need and Podlibre can tell the user why your step is not ready yet:

```python
            requires=("transcript",),       # waits until there is one
            produces=("mood",),             # what you leave behind
            automatic=True,                 # and start by yourself when there is
```

## 4. Add a field

```python
    @hookimpl
    def podlibre_fields(self):
        return [F.FieldDef(key="mood", target=F.EPISODE, type="choice",
                           choices=("calm", "tense"), owner="mood",
                           shared=True)]
```

`shared=True` lets any other plugin read it. An exporter can put your field in the feed without
ever having heard of you — see [the data model](../architecture/data-model.md) for how your field
sits beside the iTunes and Podcasting 2.0 ones.

## 5. Build your page

Expose `self.page` and Podlibre mounts it, reachable from your workflow step and from the command
palette.

```python
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)

        title = QLabel("Mood")
        title.setObjectName("ScreenTitle")
        column.addWidget(title)
        self.page = page
```

Reuse Podlibre's objectNames — `EditorPage`, `ScreenTitle`, `ScreenSubtitle`, `Card` — and the
`variant` property on buttons (`primary`, `soft`), and you look native under every theme including
ones written after your plugin.

## 6. Listen

```python
    @hookimpl
    def on_event(self, event_name, event_data):
        if event_name == "current_info":
            self.episode_id = event_data.get("id")
        return event_data
```

Every plugin receives every event, so check the name and ignore what you do not know. This is what
lets a plugin be added or removed without any other plugin changing. The events are listed in
[the hook reference](hooks.md).

## 7. Take your time, visibly

**You share Podlibre's process.** Anything slow on the thread that draws stops the window
repainting, so it goes on a thread of its own:

```python
    def tag_everything(self):
        show = self.window.current_show
        note = self.note.text()

        def work():
            episodes = show.episodes()
            task = self.window.tasks.start("Tagging", total=len(episodes),
                                           owner="mood")
            for number, episode in enumerate(episodes, start=1):
                if self.window.tasks.get(task.id).state == "cancelled":
                    break
                show.set_field(F.EPISODE, episode.id, "mood", note)
                self.window.tasks.progress(task.id, number, episode.title)
            self.window.tasks.finish(task.id)
            self.worker.finished.emit(len(episodes))

        threading.Thread(target=work, daemon=True).start()
```

Three things matter here and each has cost somebody an afternoon:

- **Register a task.** It appears on the Tasks screen with a Stop button, and a step whose plugin
  has a task running reads as *ongoing* in the workflow.
- **Check for cancellation inside the loop.** A task that ignores Stop is worse than no task.
- **Never touch a widget from a thread.** Results come back through a Qt signal, which crosses
  threads safely. Doing otherwise crashes much later than the mistake.

## 8. Translate yourself

Your strings live in your own `locales/*.po`, read through your own catalogue. Podlibre's holds no
keys for an extension it has never heard of.

```python
    def on_event(self, event_name, event_data):
        if event_name == "language_changed":
            self.i18n = i18n.load(HERE / "locales", event_data["language"])
            self.retranslate()
        return event_data
```

The language travels with the event because Podlibre does not publish which language it is in.

## 9. Test without a window

Write the part that thinks separately from the part that draws, and the thinking is testable with
no Qt, no show file and no network. The bundled RSS importer keeps its whole feed parser in a
module that imports nothing from Podlibre, and that module has the most tests in the plugin.

## When it does not load

A plugin that fails to import is reported and skipped so that Podlibre still starts — which means
it fails quietly. **Run Podlibre from a terminal while you are working on a plugin**, and you will
see the file and the reason.

## Related

- [Hook reference](hooks.md) — every hook, every event
- [The workflow engine](../architecture/workflow.md) — activities, states, workflows
- [The data model](../architecture/data-model.md) — how fields work
- [Architecture](../architecture/overview.md) — where a plugin sits
