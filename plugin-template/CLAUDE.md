# Claude Code — working in this repository

Read **AGENT.md** first. It is the plugin API, the house rules, and the things
that are easy to get wrong; everything below is in addition to it.

## What you are working on

One Podlibre plugin. Podlibre is a GPLv3 desktop app for making podcasts where
every feature is a plugin. This repository started as the template and is meant
to be renamed and rewritten.

## Before you write anything

1. Read `AGENT.md`.
2. Read `plugin.toml`. It says what this plugin provides and what it may touch,
   and it is the shortest description of the plugin that exists.
3. Ask the owner what the plugin should do, if it is not obvious. One focused
   question is cheaper than a wrong afternoon.

## How to work here

- **Do not add a permission to make something work.** If the code needs
  `ctx.net`, say so and let the owner decide whether this plugin should reach
  the network at all. The permission list is what a user is shown before
  installing; it is a promise, not a configuration detail.
- **Run the tests.** `python -m unittest discover -s tests`. Report the real
  result, including when it fails.
- **Load the plugin.** `podlibre --plugin-dir .` and check it appears. A plugin
  that passes its tests and does not load has not been tested.
- **Small, reviewable changes.** The owner reads everything.
- **No placeholders.** No commented-out blocks, no `pass  # TODO`, no functions
  that do nothing yet. If something is not built, it is not in the file.
- **Errors are not swallowed.** No bare `except`, no returning `None` to hide a
  failure.
- **English in the code**, always. User-facing strings go in `locales/*.po` and
  nowhere else.

## Things that will bite

- `ctx.net` and `ctx.files` do not exist unless `plugin.toml` asked for them.
  The `AttributeError` names the missing line; read it rather than guessing.
- A long loop without `if t.cancelled: return` makes a plugin the user cannot
  stop except by killing it.
- Podlibre reads `.po` directly. Do not add a build step.
- A view cannot contain arbitrary widgets. Check the list in `AGENT.md` before
  designing a screen around something that does not exist.

## Git

- Commit only when asked.
- Imperative commit subjects under about 72 characters, then a blank line, then
  the reasoning if it is not obvious from the diff.
- One logical change per commit.
