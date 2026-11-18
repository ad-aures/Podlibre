# Contributing to Podlibre

Podlibre is for podcasters, and it is meant to be contributed to by them. If you
can read Python and you have ever edited an episode, you are the audience this
is written for.

## The shortest useful thing to build is a plugin

Most of Podlibre is plugins, and a plugin is the one part you can write without
understanding the rest. Start from
[`podlibre-plugin-template`](https://codeberg.org/adaures/podlibre-plugin-template)
and read [Writing a plugin](docs/plugins/writing-a-plugin.md). It should take an
afternoon. If it takes longer, that is a bug in our architecture and we want to
hear about it — open an issue saying where you got stuck.

You will write a little Qt: a plugin builds its own page with PySide6 and
returns it from `build()`. Not much — reuse Podlibre's own objectNames and it
looks native under every theme — and a plugin with no page at all is a complete
plugin, which is what an uploader or a converter wants to be.

Because a plugin shares this process, anything slow goes in `run()`, which
Podlibre always calls on a worker thread. That is the one rule to read twice:
you never write threading code, and you cannot freeze the window by accident.

## Running it

Python 3.14 or newer.

```shell
git clone https://codeberg.org/adaures/Podlibre.git
cd Podlibre
python -m venv env
source env/bin/activate          # Windows: env\Scripts\activate
pip install -r requirements.txt
python -m podlibre
```

`requirements.txt` says what each dependency is for: Qt for the window, pluggy
for the plugin system, an HTTP client for the plugins that fetch things, and the
audio and transcription libraries. Everything else — the model, the workflow
engine, translation, the show file — is the standard library, and every one of
those is tested with nothing installed.

That file is also every plugin's dependency list: a plugin may import what is in
it and nothing else.

## The tests

```shell
python -m unittest discover -s tests -v
```

They take a few seconds and need no display, because most of Podlibre has no
toolkit in it: the model, the workflow engine, the task registry and the plugin
loader all run headless. The ones that do need Qt run offscreen.

**Changes to behaviour come with tests.** A bug fix comes with a test that fails
before the fix. A test that passes whatever the implementation does is worse than
no test.

## Translating

Podlibre ships in English, French, German, Dutch, Italian and Spanish. The
catalogues are plain gettext in `locales/`, so the usual tools work, and Podlibre
reads `.po` directly — there is no compilation step.

All six are written. Reviewing one is a genuinely useful first contribution and
needs no Python at all — the newest strings were written by the people building
the features, not by native speakers of all six. A missing string falls back to
English rather than showing a key, so a half-finished language is still
shippable.

A plugin carries its own catalogue and is translated independently of Podlibre.

## Themes

A theme is fourteen colours in a TOML file. Copy `themes/light.toml`, change
them, and Podlibre offers yours in Preferences. The stylesheet is generated from
those values, so you do not need to know what a `QAbstractScrollArea` is.

## House rules

These are not style preferences; each one is here because its absence has cost
us something before.

- **Errors are not swallowed.** No bare `except`, no returning `None` to hide a
  failure. An error should reach the user with a sentence saying what happened.
- **No placeholders.** No commented-out blocks, no `pass  # TODO`, no functions
  that do nothing yet. If something is not built, it is not in the file — the
  screens that are not built say so on screen instead.
- **Nothing writable goes next to the application.** State belongs in the
  per-user directory; a show belongs wherever the user put it. Writing beside
  the executable works perfectly from source and destroys people's work in a
  packaged build.
- **Comments explain why, not what.** The code says what it does.
- **English in the code** — names, comments, docstrings, commit messages. Only
  user-facing strings are translated, and only through a catalogue.
- **Look at it.** If you change the interface, run it and look. Most of the
  layout bugs we have had were invisible to the tests and obvious on screen.

## Commits and pull requests

- Imperative subject under about 72 characters, a blank line, then the reasoning
  if it is not obvious from the diff.
- One logical change per commit. Do not bundle a refactor with a fix.
- A pull request that explains *why* is easier to accept than one that explains
  what — the diff already says what.

## Where things are

| | |
|---|---|
| `podlibre/` | The model, the engines, the plugin loader. The model and the engines import no Qt. |
| `podlibre/__main__.py` | The launcher: where the model and the window are introduced to each other. |
| `podlibre/ui/` | The window. Draws what it is handed; never reads a show file. |
| `plugins/` | The plugins Podlibre ships, written against the public API. |
| `plugin-template/` | What a plugin author starts from. |
| `docs/` | Written before the code, and kept true to it. |
| `locales/`, `themes/` | Catalogues and palettes. |
| `tools/` | Odd jobs: verify a built binary, rebuild the icons from the logo, make a show to open. |
| `launcher.py` | The entry point for the packaged build only. From source it is `python -m podlibre`. |

[Architecture](docs/architecture/overview.md) explains what runs where, and why
the window cannot be made to hang.

## Reporting something

Say what you did, what you expected and what happened instead. If Podlibre
showed you an error, paste it — the errors are written to be useful, and if one
was not, that is itself worth reporting.

## Licence

GPLv3. By contributing you agree your contribution is licensed the same way.
