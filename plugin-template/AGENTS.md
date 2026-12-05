# Writing a Podlibre plugin

Instructions for an assistant helping somebody write a plugin from this
template. Read it before touching anything; most of what goes wrong comes from
guessing at the framework.

## What a plugin is

```
my_plugin/
  template_plugin.py   the code (rename it): a class ending in Plugin, inheriting from Plugin
  locales/en.po        your strings, and fr.po beside it
  tests/               your tests
```

Two rules are the whole of how Podlibre finds a plugin:

1. The **folder name is the plugin's id**. It is imported as a Python package, so it must be a
   valid identifier — letters, digits and underscores, not starting with a digit.
   `my-plugin` will not load. No `__init__.py` is needed.
2. A class whose **name ends with `Plugin`** is the plugin. Inherit from
   `podlibre.plugin.Plugin`.

There is no manifest. Everything a plugin contributes, it declares in code.

## The whole of a plugin

```python
from podlibre.plugin import Plugin, Step, Field, Flow


class MoodPlugin(Plugin):
    """One sentence; it is shown in the plugin list."""

    name   = "Mood"
    uses   = ["network"]                      # network files audio models processes
    steps  = [Step("tag_mood", phase="enrich",
                   requires=["transcript"], produces=["mood"],
                   automatic=False)]
    fields = [Field("mood", on="episode", type="text", shared=True)]
    workflows = []                            # Flow(...), if your steps go in an order

    def build(self):
        return my_widget                      # or nothing at all

    def run(self, step):
        with self.working(self.t("tagging"), total=n) as w:
            for i in range(n):
                if w.stopped:
                    break
                ...
                w.step(i + 1)
```

A step id matching one Podlibre ships **replaces** that step: that is how a plugin takes over
transcription with another engine. Two plugins may declare the same step, and the one switched on
most recently serves it, so installing a second does not break the first.

`workflows` is for a plugin whose steps only make sense in an order:
`Flow("simple", "Simple", steps=["import_audio", "tag_mood", "metadata"])`. It joins the shipped
workflows and the user's own in the workflow editor, and the user chooses — offered, not imposed.

## The three rules that remove the decisions

- **`build()` is the only method on the thread that draws.** Return a widget and Podlibre makes
  it a page. Return nothing and the plugin still works: opening its step runs it, which is what
  an uploader wants.
- **`run()` is always on a worker thread.** Never write `threading.Thread`. Never touch a widget
  from it — read what you need out of the widgets before `self.start()`, and use `self.say()` or
  `self.drawing(job)` to get back to them.
- **A plugin never names itself.** Its id is its folder name and Podlibre fills it in everywhere.

## What the base class hands you

| | |
|---|---|
| `self.show` | the open show, or None — check it |
| `self.episode_id` | the open episode, kept current |
| `self.t(key, **kw)` | your own strings from `locales/` |
| `self.say(message)` | the status line, safe from a thread |
| `self.working(title, total)` | a task with progress and a Stop button |
| `self.start(step)` | run a step on a thread yourself |
| `self.drawing(job)` | run `job` on the thread that draws, from inside `run()` |
| `self.settings` | your own settings, kept between runs — `get`/`set` |

`self.settings` lives in a section of Podlibre's settings file keyed by your plugin's id, so a
chosen model or a server address survives a restart. Not for secrets: it is a readable file, and an
API key belongs in the user's environment.

`working()` finishes its task even if the body raises, and `w.stopped` is the **only** way the
Stop button reaches a loop. A long loop that never reads it is a task the user cannot interrupt.

## What Podlibre tells you

Override these, not event names: `episode_opened(episode_id, values)`, `episode_closed()`,
`show_changed()`, `retranslate()`.

## Reaching the show

Through the window you were given:

```python
show = self.show                         # None when none is open: check it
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
- [ ] `name`, `identifier`, `author`, `version` and `date` are yours, not the template's
- [ ] Nothing slow runs on the thread that draws
- [ ] Every loop that can be long checks for cancellation
- [ ] You import nothing Podlibre does not already depend on
- [ ] Your strings are in `locales/`, not in the code
- [ ] The tests pass, and you have said so with their output
