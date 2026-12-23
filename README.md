# ![podlibre](ondine.svg) Podlibre

> The all-in-one, open-source, privacy-first desktop app made for podcasters — by podcasters.

An open-source desktop app for making podcasts, built so that every part of it is a plugin.

Podlibre takes a podcaster from raw recordings to a published episode: import, clean up the
audio, transcribe it, edit, add chapters and metadata, export and publish. It runs on Linux,
macOS and Windows, works offline, and keeps every show in a folder you can copy to another
machine.

**[Documentation](https://docs.podlibre.org/)** · **[Roadmap](https://codeberg.org/adaures/Podlibre/milestones)**

Development is funded by the [NLnet Foundation](https://nlnet.nl/project/Podlibre/) and
[Ad Aures](https://adaures.com/). Licensed under the [GPLv3](LICENSE).

![The home page: recent podcasts and recent episodes, each with the state of its steps](docs/assets/screenshots/home.png)

## ✨ What makes it different

**The plugin API is the application.** Importing a feed, reducing noise, transcribing, writing
show notes, publishing to a host — each is a plugin using the same public API anyone else can
use. There is no private back door for the ones we ship.

**The plugin system is not ours.** It is [pluggy](https://pluggy.readthedocs.io/), the library
pytest, tox and devpi are built on, so there is no bespoke framework to learn and none to
maintain. A plugin is a folder of Python with a class in it; what it contributes it declares in
code, not in a manifest kept in sync by hand.

**Anything slow is a task.** Plugins share Podlibre's process, so work that takes time runs on a
thread, reports its progress, and can be stopped from the Tasks tab. A plugin says what it
does — the network, your files, your audio — and the Plugins screen shows it, as a claim rather
than a permission: nothing enforces it, and Podlibre says so.

**A show is a folder.** Its audio sits beside one database file. Copy the folder and the show
arrives whole — episodes, transcripts, chapters, edits, and any fields a plugin invented.

**AI is yours to use, or not.** Podlibre lets a plugin bring AI to a step — transcribing,
translating, summarising — and whether one does is up to you. It is entirely optional: every
step works without a model, and nothing here needs one to finish a podcast. It can also stay
on your machine, with small open-weight models, so nothing you record has to leave it. Where a
model is available it drafts show notes, proposes chapters, and answers what you type in the
Prompt — that last one a plugin can do today, through a single hook.
[Ollama](https://ollama.com/) on your own machine is the path
Podlibre intends to support first; resolving a model, installing it and itemising what each
plugin spends are [designed and not built](docs/architecture/models.md).

## ✅ What you can do with it today

Podlibre is under active development, and this is the first milestone: the foundation every
later one plugs into. What works right now:

- **Make a podcast end to end**, without a hosting account: create a show, describe it, add an
  episode, import a recording from your disk, and write a folder holding the feed and every file
  it points at, ready to upload as it stands
- **Import a podcast you already publish**, from its RSS feed: what the channel says about
  itself, the episodes you choose, and its own copy of every file the feed points at — audio,
  covers, transcripts, chapters. A back catalogue is gigabytes, so an import you stop can be
  finished afterwards rather than started again
- **Keep shows as folders** you can move, copy and back up, each with its own database file
- **Clean up a recording** — noise reduction, compression, peak and loudness normalisation, in
  one pass that writes a new file and leaves the original as it was. Hear half a minute through
  the filters first, with level meters and a spectrum to show what they did, and start from a
  preset or from a default of your own
- **Work through the editing workflow** — sixteen activities in eight phases, each one knowing
  whether it is done by asking the data rather than by a flag that can lie
- **Listen to an episode while you work** — a player in the drawer at the foot of the window:
  its artwork, one bar for the whole episode across all its clips, thirty seconds back and on,
  the speed and the volume
- **Edit a show's and an episode's metadata** — every field in the model, including ones a plugin
  invented, in a form generated from the catalogue rather than written out by hand
- **Choose how a podcast is made** — pick a workflow, reorder it, add and remove steps; it is
  stored in the show, so it travels with it
- **Reach anything from the keyboard** through the Prompt in the header: every action and every
  page, every podcast in the library and every episode of the open one, each showing its own
  shortcut
- **Bookmark an episode to come back to**, stored in the show so it travels with it
- **Install a plugin** from a zip file or a folder, on the Plugins screen. Two small ones to
  try it with are in [`samples/`](samples/)
- **Write a plugin** against the same public API the shipped ones use, from a template with tests
- **Read it in your language** — English, French, German, Dutch, Italian and Spanish, all six
  written
- **Switch between a light and a dark theme**, each one fourteen colours in a file
- **Set how large the text is** — nine, ten, twelve or fourteen points, and every size in the
  interface follows it

![An episode on its workflow: the audio filters, and the tasks that ran](docs/assets/screenshots/workflow.png)

![The Prompt, open on its commands and the podcasts in the library](docs/assets/screenshots/prompt.png)

And what it does **not** do yet, stated plainly rather than implied:

| | Arrives in |
|---|---|
| Audio editing: cutting, music, mixing several takes | Milestone 4 |
| Transcription and diarisation | Milestone 3 |
| Language models, local or remote | After the six funded milestones |
| Chapter editing | Milestone 5 |
| Publishing to a host — Castopod, Funkwhale, Faircamp | Milestone 6 |

Transcription, audio editing, music, chapters and publishing to a host are already steps the
workflow engine knows, so the shape of the whole thing is in the code before all of it is built.
No shipped workflow holds a step until something serves it. Language models have no step.

Please be patient with us: this is one milestone of six, and the next features are coming
soon. The [roadmap](https://codeberg.org/adaures/Podlibre/milestones) shows what is being
worked on.

## 📚 Documentation

The whole of it is published at **[docs.podlibre.org](https://docs.podlibre.org/)**. What is
planned, milestone by milestone, is on the
**[roadmap](https://codeberg.org/adaures/Podlibre/milestones)** — every line is an issue, so
anything you want to work on can be claimed there.

| | |
|---|---|
| [What it looks like](docs/ux/screens.md) | The screens, and the thinking behind them |
| [Architecture](docs/architecture/overview.md) | How it fits together, and what that costs |
| [The show file](docs/architecture/show-file.md) | One folder, one database, an extensible model |
| [The data model](docs/architecture/data-model.md) | How one file holds every DTD's fields, plus a plugin's own |
| [The workflow engine](docs/architecture/workflow.md) | Activities, states, workflows, and who serves a step |
| [Writing a plugin](docs/plugins/writing-a-plugin.md) | From nothing to a working plugin |
| [What a plugin can do](docs/plugins/what-a-plugin-can-do.md) | And what it cannot, with worked examples |
| [Hook reference](docs/plugins/hooks.md) | Every hook and every event, with its meaning |
| [Milestone 1](docs/project/milestone-1.md) | What this version delivers, and what it does not |

## 🧩 Writing a plugin

Every feature is a plugin, including the ones Podlibre ships. The architecture is
[pluggy](https://pluggy.readthedocs.io/) — the library pytest and tox are built on — so there is no
framework of our own to learn.

Start from [`podlibre-plugin-template`](https://codeberg.org/adaures/podlibre-plugin-template):
press **Use this template** on Codeberg and you have your own repository with a working plugin in
it. The template carries an `AGENTS.md`, so an AI assistant pointed at a fresh clone knows the hooks
and the house rules and can write the plugin with you.

A plugin is a folder whose name is its id, and a class whose name ends with `Plugin`:

```python
from podlibre.plugin import Plugin, Step, Field


class MoodPlugin(Plugin):
    """How an episode feels, for listeners browsing a back catalogue."""

    name   = "Mood"
    uses   = ["models"]
    steps  = [Step("tag_mood", phase="enrich", requires=["transcript"])]
    fields = [Field("mood", on="episode", type="choice",
                    choices=("calm", "tense"), shared=True)]

    def build(self):
        return my_widget                       # or nothing at all

    def run(self, step):
        """Always called on a worker thread, so it may take as long as it takes."""
        with self.working(self.t("tagging"), total=1) as w:
            self.show.set_field(F.EPISODE, self.episode_id, "mood", mood)
            w.step(1)

    def episode_opened(self, episode_id, values):
        """Named methods, not event strings. Override the ones you care about."""
```

No manifest, no build step. Return a widget from `build()` and Podlibre mounts it as a page of its
own, reachable from your step and from the Prompt — and a plugin with no page at all is a
complete plugin: opening its step runs it.

A step id matching one Podlibre ships **replaces** that step, which is how a plugin takes over
transcription with its own engine. Two plugins may serve one step, and the one switched on most
recently serves it.

Underneath this are six pluggy hooks, and a plugin that wants them raw can implement them and
inherit nothing. The base class is a convenience, not a second architecture.

## ⚙️ Running from source

Running from source needs Python 3.14 or newer. On an Intel Mac, use Python 3.13: pedalboard is
not published for Intel on 3.14. A ready-made build needs nothing at all: it
carries its own Python and every library with it. The dependencies are listed, with the reason for
each, in `requirements.txt`: Qt for the window, pluggy for the plugin system, an HTTP client for
the plugins that fetch things, and numpy and pedalboard for the audio.
Everything else — the model, the workflow engine, translation, the show file — is the standard
library, and every one of those is tested with nothing installed.

```shell
git clone https://codeberg.org/adaures/Podlibre.git
cd Podlibre
python -m venv env
source env/bin/activate        # Windows: env\Scripts\activate
pip install -r requirements.txt
python -m podlibre
```

Run the tests with `python -m unittest discover -s tests`. They need no display and no
network, and take a few seconds.

## 📦 Building a binary

One file, no installer, no Python needed on the machine that runs it. On macOS it is
`dist/Podlibre.app` instead, the form Finder, the Dock and Gatekeeper expect.

```shell
pip install -r requirements-build.txt
pyinstaller podlibre.spec
bash tools/verify-binary.sh dist/podlibre                          # Linux, Windows
bash tools/verify-binary.sh dist/Podlibre.app/Contents/MacOS/podlibre   # macOS
```

The verification step is not optional politeness: nearly everything that breaks a packaged
build is invisible when running from source — a module nothing statically imports, a theme
or catalogue that was not bundled, state written beside the executable where a one-file
build deletes it on exit. The script checks each of those against the binary it just built
and exits non-zero if any of them fail.

A Linux binary starts only on systems at least as recent as the one that built it. The
published one is built in a Debian 12 container, which needs podman or docker:

```shell
bash tools/build-linux.sh
bash tools/verify-binary.sh dist/podlibre
```

The same spec builds on Windows and macOS, on a machine of that kind. Icons for all three
platforms are in the repository — `podlibre.svg` and the `podlibre.icns` generated from it,
`favicon.svg`, its simplified form for small sizes, and the `favicon.ico` generated from that —
and the spec picks the right one per platform. Regenerate them after
changing the logo:

```shell
env/bin/python tools/make-icons.py
```

### Application identifier

Podlibre's identifier is `org.podlibre.podlibre`, from podlibre.org, and the macOS bundle uses
it. The Linux desktop entry is `org.podlibre.Podlibre.desktop`, spelled the way a desktop file is
by convention — the same name as the Wayland `app_id` the window reports, which is what makes the
window carry the right icon. Once released neither must change, because systems key a user's
permissions and settings to them.

## 🔏 Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by
[SignPath Foundation](https://signpath.org/). Podlibre 0.1.0 is not signed. Who may change
the code, who approves a signed release and how the binary is built are in the
[code signing policy](https://docs.podlibre.org/project/code-signing/); the privacy policy
is at [podlibre.org/privacy](https://podlibre.org/privacy/).

## 🤝 Contributing

The project is for podcasters, and it is meant to be contributed to by them. If you can read
Python and have ever edited an episode, you are the audience. Start with
[Writing a plugin](docs/plugins/writing-a-plugin.md) — a plugin is the easiest useful thing to
build, and most of Podlibre is made of them.

Translations are welcome in any language. Podlibre ships in English, French, German, Dutch,
Italian and Spanish; the strings are gettext catalogues, so the usual tools work.

There is more than one way in:

| | |
|---|---|
| 🎙️ **Podcasters** | Say what your workflow actually needs, and tell us where this gets in the way |
| 💻 **Developers** | Write a plugin, improve the core, fix a bug |
| 🎨 **Designers** | The interface is meant to be calm and plain; help it get there |
| 🌍 **Translators** | Six languages are written — read one over, or add a seventh |
| ♿ **Accessibility** | Everything is reachable from the keyboard by design — tell us where it is not |
| ✍️ **Writers** | The documentation is a deliverable, not an afterthought |

[CONTRIBUTING.md](CONTRIBUTING.md) has the house rules, how to run the tests, and where things
live. Issues and discussion are on [Codeberg](https://codeberg.org/adaures/Podlibre/issues).

## 🦑 Ondine

Ondine is Podlibre's mascot, and there is one on your desk in about five minutes:
**[print the sheet](docs/assets/ondine-print.pdf)** double-sided at 100 %, flipping on the long
edge, cut along the marks and follow the five folds at the foot of the page. Four to a sheet,
because the first one is practice.

## 💜 Who pays for this

- [**NLnet Foundation**](https://nlnet.nl/project/Podlibre/) — funding the work across six
  milestones, through the NGI Zero programme
- [**Ad Aures**](https://adaures.com/) — leading development, and the people behind
  [Castopod](https://castopod.org/)

Podlibre grew out of real conversations with podcasters and from the Castopod community. The
plugin architecture is deliberately an open door for anyone offering transcription, metadata,
analytics, hosting or distribution: there is no private API for the plugins we ship.

You can support it by writing a plugin, reporting what breaks, improving the documentation,
translating it, or simply telling other podcasters it exists.

## ⚖️ Licence

**GPLv3.** See [LICENSE](LICENSE) for the full text.

This program is free software: you can redistribute it and modify it under the terms of the GNU
General Public License version 3. It is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the licence for details.

Copyright © 2026 Ad Aures.

GPLv3 was chosen before anything obliged it. The window is built on **PySide6**, which offers
Qt 6 under the **LGPL**, so the toolkit does not force this licence — PyQt6 would have. Choosing
the LGPL binding keeps the door open for parts of this work to be reused elsewhere, and the
copyleft on Podlibre itself is deliberate.

The audio does oblige it. **pedalboard**, which decodes, encodes and filters, is **GPLv3**
because its core is JUCE 6 — a floor under Podlibre's own licence rather than merely compatible
with it. Everything else in `requirements.txt` is permissive: **pluggy** (MIT), **requests**
(Apache-2.0), **numpy** (BSD-3-Clause). And everything
beyond that — the model, the workflow engine, the show file, translation — is the Python
standard library.

The plugin template ships **without** a licence file on purpose: the licence of a plugin is its
author's decision, and making it silently for everyone would be the wrong default.
