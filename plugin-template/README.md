# Podlibre plugin template

A working [Podlibre](https://codeberg.org/adaures/Podlibre) plugin, meant to be
copied. Press **Use this template** on Codeberg and you have your own repository
with a plugin in it that already loads, shows a screen, saves a field and runs a
stoppable task.

## Make it yours

1. Change `id` and `name` in `plugin.toml`, and rename the folder to match the id.
2. Rewrite `plugin.py`. The two commands there are examples; delete them.
3. Rewrite `views/main.toml` — what your screen looks like, described rather
   than drawn.
4. Put your strings in `locales/en.po`.

Then load it:

```shell
podlibre --plugin-dir .
```

Podlibre reloads it when you save. There is no build step.

## What a plugin can and cannot do

Your code runs in a process of its own, so it cannot freeze Podlibre's window
and the user can stop it at any moment. In exchange you never touch a widget:
you describe a screen and Podlibre builds it, which also means you never have to
learn a toolkit.

You get exactly what your manifest asked for and the user agreed to. There is no
`ctx.net` here because `plugin.toml` does not ask for the network; adding the
line is what makes it appear, and what makes the user be asked.

## Writing it with an AI assistant

`AGENT.md` and `CLAUDE.md` describe the API, the manifest schema and the house
rules, so an assistant pointed at a fresh clone can write the plugin with you
rather than guess at the framework. Read what it writes, and check that the
manifest asks only for what the plugin actually uses.

## Documentation

- [Writing a plugin](https://codeberg.org/adaures/Podlibre/src/branch/milestone-1/docs/plugins/writing-a-plugin.md)
- [Manifest reference](https://codeberg.org/adaures/Podlibre/src/branch/milestone-1/docs/plugins/manifest.md)
- [Surfaces](https://codeberg.org/adaures/Podlibre/src/branch/milestone-1/docs/plugins/surfaces.md)
- [Permissions](https://codeberg.org/adaures/Podlibre/src/branch/milestone-1/docs/plugins/permissions.md)

## Licence

**Not chosen yet — pick one before you publish your plugin.**

Podlibre itself is GPLv3. A plugin runs in its own process and talks to Podlibre
over a protocol rather than linking to it, so a plugin is not obliged to be
GPLv3; the template is deliberately shipped without a licence file so that the
choice is yours and visible. If you have no preference, GPLv3 keeps your plugin
in the same family as Podlibre, and MIT lets anyone reuse parts of it.

## Running the tests

Your plugin imports `podlibre` for the `@plugin.command` decorator, and this
repository does not contain Podlibre. Point the tests at a checkout of it:

```shell
PODLIBRE=/path/to/Podlibre python -m unittest discover -s tests
```

A folder called `Podlibre` beside this one is found without being told.
