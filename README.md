# Podlibre

An open-source desktop app for making podcasts, built so that every part of it is a plugin.

Podlibre takes a podcaster from raw recordings to a published episode: import, clean up the
audio, transcribe it, edit, add chapters and metadata, export and publish. It runs on Linux,
macOS and Windows, works offline, and keeps every show in a folder you can copy to another
machine.

Development is funded by the [NLnet Foundation](https://nlnet.nl/project/Podlibre/) and
[Ad Aures](https://adaures.com/). Licensed under the [GPLv3](LICENSE).

> **This branch is a rewrite.** The architecture is settled and documented; the code is being
> written against it. The previous implementation lives on `benjamin-milestone-1`.

## What makes it different

**The plugin API is the application.** Importing a feed, reducing noise, transcribing, writing
show notes, publishing to a host — each is a plugin using the same public API anyone else can
use. There is no private back door for the ones we ship.

**Plugin code never runs in the window.** A plugin runs in its own process and describes its
interface rather than drawing it. So no plugin can freeze Podlibre, every plugin can be stopped
by the user, and writing one needs no knowledge of a widget toolkit.

**A plugin asks before it reaches.** Network, your files, a language model, transcription: each
is requested in the plugin's manifest, granted by you, and revocable.

**A show is a folder.** Its audio sits beside one database file. Copy the folder and the show
arrives whole — episodes, transcripts, chapters, edits, and any fields a plugin invented.

**Language models are optional.** Every step works without one. Where one is available it drafts
show notes, proposes chapters and answers questions. [Ollama](https://ollama.com/) on your own
machine is the recommended path; external providers are supported on your own key, and what each
plugin spends is itemised.

## Documentation

| | |
|---|---|
| [What it looks like](docs/ux/screens.md) | The screens, and the thinking behind them |
| [Architecture](docs/architecture/overview.md) | Processes, components, and why it cannot hang |
| [The show file](docs/architecture/show-file.md) | One folder, one database, an extensible model |
| [Writing a plugin](docs/plugins/writing-a-plugin.md) | From nothing to a working plugin |
| [Manifest reference](docs/plugins/manifest.md) | Every key, with its meaning |
| [Milestone 1](docs/project/milestone-1.md) | What this version delivers, and what it does not |

## Writing a plugin

Start from [`podlibre-plugin-template`](docs/plugins/writing-a-plugin.md): press **Use this
template** on Codeberg and you have your own repository with a working plugin in it. The template
carries an `AGENT.md` and a `CLAUDE.md`, so an AI assistant pointed at a fresh clone knows the
API and the house rules and can write the plugin with you.

A plugin is a manifest and some Python:

```toml
# plugin.toml
[plugin]
id = "rss_import"
name = "RSS Import"
version = "1.0.0"
api = "1"

[permissions]
network = ["*"]
files = ["show"]
```

```python
# plugin.py
from podlibre import plugin

@plugin.command("rss_import.read_feed")
def read_feed(ctx, url):
    return parse(ctx.net.get(url).text)   # ctx.net exists because the manifest asked for it
```

## Running from source

Podlibre needs Python 3.11 or newer. Two dependencies: Qt for the window, and an HTTP
client for the plugins that fetch things. Everything else is the standard library.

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

## Building a binary

One file, no installer, no Python needed on the machine that runs it.

```shell
pip install -r requirements-build.txt
pyinstaller podlibre.spec
bash tools/verify-binary.sh dist/podlibre
```

The verification step is not optional politeness: nearly everything that breaks a packaged
build is invisible when running from source — a module nothing statically imports, a theme
or catalogue that was not bundled, state written beside the executable where a one-file
build deletes it on exit. The script checks each of those against the binary it just built
and exits non-zero if any of them fail.

Windows and macOS need an icon (`podlibre.ico`, `podlibre.icns`) and a machine of that kind
to build on; the spec already picks the right one per platform.

## Contributing

The project is for podcasters, and it is meant to be contributed to by them. If you can read
Python and have ever edited an episode, you are the audience. Start with
[Writing a plugin](docs/plugins/writing-a-plugin.md) — a plugin is the easiest useful thing to
build, and most of Podlibre is made of them.

Translations are welcome in any language. Podlibre ships in English, French, German, Dutch,
Italian and Spanish; the strings are gettext catalogues, so the usual tools work.
