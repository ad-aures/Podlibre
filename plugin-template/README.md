# Podlibre plugin template

A working [Podlibre](https://codeberg.org/adaures/Podlibre) plugin, meant to be
copied. Press **Use this template** on Codeberg and you have your own repository
with a plugin in it that already loads, shows a page, saves a field and runs a
stoppable task.

## Make it yours

1. Rename the folder to your plugin's id — lowercase letters, digits and
   underscores. The folder name **is** the id, and because a plugin folder is
   imported as a Python package it has to be a name Python can import, so no
   hyphens.
2. Rename `template_plugin.py` and the class inside it. The only rule is that
   the class name ends with `Plugin`; that is how Podlibre finds it.
3. Rewrite what the class declares — `steps`, `fields`, `uses`, and
   `workflows` if your steps go in an order — and the two methods that matter:
   `build()` for your page, `run()` for your work.
4. Put your strings in `locales/en.po`.

Then load it:

```shell
podlibre --plugin-dir .
```

There is no build step and no manifest. What you contribute is declared in the
code, so there is nothing to keep in sync.

## What a plugin can and cannot do

You share Podlibre's process, which has two consequences worth knowing before
you write anything.

**Anything slow goes in `run()`.** Podlibre calls it on a worker thread, so you
never write threading code and cannot freeze the window by accident. Wrap the
work in `self.working(...)` and it appears on the Tasks screen with a Stop
button that your loop can actually honour.

**You may import what Podlibre imports, and nothing else.** There is no
per-plugin environment and no install step, so your plugin is written against
Podlibre's own dependencies — see its `requirements.txt` — and the standard
library. If you genuinely need something that is not there, that is a change to
Podlibre and a conversation, not something a plugin settles on its own.

You reach Podlibre through the window handed to your constructor: the open show,
the task registry, the status line. You build your page with PySide6 yourself,
reusing Podlibre's own objectNames so you look native under every theme.

## Writing it with an AI assistant

`AGENT.md` describes the hooks, the loading rules and the house style, so an
assistant pointed at a fresh clone can write the plugin with you rather than
guess at the framework. Read what it writes.

## Documentation

- [Writing a plugin](https://codeberg.org/adaures/Podlibre/src/branch/milestone-1/docs/plugins/writing-a-plugin.md)
- [The workflow engine](https://codeberg.org/adaures/Podlibre/src/branch/milestone-1/docs/architecture/workflow.md)
- [The data model](https://codeberg.org/adaures/Podlibre/src/branch/milestone-1/docs/architecture/data-model.md)

## Licence

**Not chosen yet — pick one before you publish your plugin.**

Podlibre is GPLv3, and a plugin now runs inside its process and imports it
directly rather than talking to it over a protocol. Take that into account when
you choose: GPLv3 keeps your plugin unambiguously in the same family. The
template ships without a licence file so the choice is yours and visible.

## Running the tests

Your plugin imports `podlibre`, and this repository does not contain it. Point
the tests at a checkout:

```shell
PODLIBRE=/path/to/Podlibre python -m unittest discover -s tests
```

A folder called `Podlibre` beside this one is found without being told.
