# Writing a Podlibre plugin

Instructions for an AI assistant working in this repository with its owner.
This file is the API reference, the house rules, and the things that are easy to
get wrong. Read it before writing code.

## What this repository is

One Podlibre plugin. Podlibre is an open-source desktop app for making podcasts
where every feature is a plugin — importing a feed, reducing noise, transcribing,
publishing. This is a working example of one, meant to be renamed and rewritten.

## The shape of a plugin

```
plugin.toml      the manifest: what you provide, where you appear, what you need
plugin.py        the code: functions decorated with @plugin.command
views/*.toml     what your screens look like, described rather than drawn
locales/*.po     your strings, translated independently of Podlibre
tests/           ordinary unittest; no toolkit, no window
```

## Three constraints, and why

**Your code runs in its own process.** Not in Podlibre's window. You cannot
freeze the interface, a crash takes only you down, and the user can kill you at
any instant. There is no way to get a reference to a widget, the window, or the
database.

**You cannot draw.** You describe a screen in a view file from a fixed
vocabulary, and Podlibre builds it. If the vocabulary cannot express something,
that is an issue to raise with Podlibre, not a thing to work around.

**You get only what you asked for.** `ctx.net` does not exist unless
`[permissions] network` is in the manifest and the user agreed. Reaching for a
capability you did not declare raises `AttributeError` with a message naming the
line you are missing.

## The manifest

```toml
[plugin]
id = "my_plugin"        # lowercase, digits, underscores; also the folder name
name = "My Plugin"
version = "0.1.0"
api = "1"               # do not change; Podlibre refuses a manifest for another API
description = "One sentence."

[permissions]           # everything optional; what you omit, you cannot do
files = ["episode"]     # show | episode | ask
network = ["host.example"]   # name hosts; "*" is honest but tells the user nothing
llm = { local = ["summarise"] }
transcription = true
audio = true

[[activities]]          # a step in the workflow; repeatable
id = "my_step"
scope = "episode"       # application | show | episode
phase = "enrich"        # start show prepare transcribe edit enrich publish

[[surfaces]]            # where you appear; repeatable
kind = "screen"         # screen | editor_pane | side_panel | dialog | palette | field_editor
activity = "my_step"    # required for a screen, and must be one of yours
view = "views/main.toml"

[[fields]]              # a field you add to the model; repeatable
key = "my_note"         # unique across all plugins; prefix it with your id if unsure
on = "episode"          # show | episode
type = "text"           # text longtext html url email number duration date bool choice list image
values = ["a", "b"]     # required when type = "choice"
shared = true           # false by default; true lets other plugins read it
rss = "podcast:mood"    # where it goes on export, if anywhere
id3 = "TMOO"
```

`native = true` exists and is **not available to you**: it is for the two
plugins that ship inside Podlibre. A manifest asking for it is refused.

## The code

```python
from podlibre import plugin

@plugin.command("my_plugin.do_something")
def do_something(ctx, some_value=""):
    ...
    return {"anything": "json-serialisable"}
```

Command ids are `<plugin id>.<verb>`. The arguments are whatever the screen's
widgets are called: a widget with `id = "note"` arrives as `note=`.

## What `ctx` has

Always:

| | |
|---|---|
| `ctx.show.episodes()` | `[{"id", "slug", "title", "directory"}, …]` |
| `ctx.show.add_episode(title=…)` | the same shape, for the new one |
| `ctx.show.field(key=…)` / `set_field(key=…, value=…)` | the show's metadata |
| `ctx.episode.field(key=…)` / `set_field(key=…, value=…)` | the open episode's; pass `episode_id=` for another |
| `ctx.t("some.key")` | a string from your catalogue |
| `ctx.notify("…")` | say something to the user |
| `ctx.task(title, total=…)` | see below |

Only if the manifest asked and the user agreed:

| | |
|---|---|
| `ctx.files.read_text(relative=…)` / `write_text(relative=…, text=…)` | inside your folder only |
| `ctx.files.path(relative=…)` | an absolute path, checked, for handing to a decoder |
| `ctx.net.get(url)` / `post(url)` | returns an object with `.status`, `.text`, `.ok`, `.json()` |
| `ctx.net.download(url, to)` | straight to disk; the bytes never pass through you |

## Taking your time

Anything that might take longer than a moment is a task. It appears in
Podlibre's Tasks screen with a Stop button.

```python
with ctx.task(ctx.t("task.working"), total=len(things)) as t:
    for n, thing in enumerate(things, start=1):
        if t.cancelled:
            return {"stopped_after": n - 1}   # leave cleanly
        ...
        t.step(n, thing["title"])
```

**Never loop without checking `t.cancelled`.** It is the only thing between a
user and a process they cannot get rid of. A plugin that ignores it is killed
instead, and loses whatever it had not written.

## Views

```toml
[[widgets]]
kind = "input"        # heading text input url number choice switch list button progress separator
id = "note"           # the name this value arrives under
label = "@screen.note_label"   # @ means "look this up in my catalogue"
```

`kind = "button"` takes `command` and optionally `variant = "primary"`. A
command's result fills widgets of the same name: returning `{"episodes": [...]}`
fills the list whose `id` is `episodes`, and you never say how.

A `list` with `selectable = true` sends what the user chose. Name it with
`selection_as` if your command's argument is called something else:

```toml
[[widgets]]
kind         = "list"
id           = "episodes"
selectable   = true
selection_as = "guids"      # arrives as guids=[...] rather than episodes_selected
text_key     = "title"      # which key of your row to show
detail_keys  = ["pub_date"] # appended after it
value_key    = "guid"       # which key the selection sends
```

Podlibre has no idea what is in your rows, so say which keys to read. The
defaults are `text_key = "title"` and `value_key = "id"`; get them wrong and
your rows draw as `{'title': ...}`, which is the usual first mistake.

Your command is called with the arguments it accepts and no others, so a view
with extra fields on it will not break a command that does not want them. A
missing *required* argument still fails.

## What your command returns

Keys are matched to widget ids: return `{"episodes": [...]}` and the list called
`episodes` fills itself. One key is special — `message` is written under the
screen as the status line:

```python
return {"episodes": rows,
        "message": ctx.t("found.count", count=len(rows))}
```

Word it yourself, out of your own catalogue. Podlibre will not invent a sentence
from your field names: it does not know whether your numbers are episodes or
minutes, and it does not have your translations.

## Strings

Every user-visible string goes in `locales/en.po` and is referenced as
`@some.key` in manifests and views, or `ctx.t("some.key")` in code. Podlibre
reads `.po` directly — do not run `msgfmt`. An untranslated entry falls back to
English. Your activity's name must be `activity.<id>.title` and `.hint`.

## Tests

```python
from podlibre.testing import fake_context

def test_it_saves():
    ctx = fake_context(episode={"title": "Pilot"})
    save(ctx, note="hello")
    assert ctx.episode.field(key="my_note") == "hello"
```

Your plugin is ordinary Python with no toolkit in it, so it tests like ordinary
Python. It does import `podlibre` for the decorator, and this repository does not
contain Podlibre, so point at a checkout of it:

```shell
PODLIBRE=/path/to/Podlibre python -m unittest discover -s tests
```

A folder called `Podlibre` beside this one is found without being told.

## House rules

- **Ask for the least that works.** Narrow `network` to the hosts you will
  actually use. `["*"]` is shown to the user as "anywhere on the internet", and
  it should be.
- **Do not catch and swallow.** A failure should reach the user with a sentence
  saying what happened and what to do, not vanish into a log.
- **Do not print.** Use `ctx.notify`. Standard output belongs to the protocol;
  a stray print is captured, but it is not where anybody will look for it.
- **Keep parsing separate from the plugin.** Put the part with no `ctx` in it in
  its own module, as `feed.py` is in Podlibre's own RSS importer. It is then
  testable with no Podlibre at all.
- **English in the code.** Comments, names, docstrings, commit messages. Only
  user-facing strings are translated, and only through the catalogue.
- **Do not invent API.** If something you need is not in this file, it probably
  does not exist. Ask, or check Podlibre's `docs/plugins/`.

## Checklist before saying it is done

- [ ] `plugin.toml` asks for nothing the code does not use
- [ ] every user-visible string is in `locales/en.po`
- [ ] every loop that can run long checks `t.cancelled`
- [ ] `python -m unittest discover -s tests` passes
- [ ] the plugin loads: `podlibre --plugin-dir .`
