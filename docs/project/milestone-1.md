# Milestone 1 — Core System

Podlibre is funded by the [NLnet Foundation](https://nlnet.nl/project/Podlibre/) and
[Ad Aures](https://adaures.com/), across six milestones totalling 100 person-days.
Milestone 1 is the foundation every later milestone plugs into: 26 person-days, covering
the database, the core system, the plugin architecture, internationalisation, packaging
for three platforms, and documentation.

## What this version delivers

| Deliverable | What it means here |
|---|---|
| **Database** | One SQLite file per show, beside its audio, with the layered field model |
| **Core system** | The workflow engine, the command registry, the supervisor and its task registry |
| **Plugin architecture** | The out-of-process plugin API, its permissions, its surfaces, and a template to start from |
| **Internationalisation** | Six languages from gettext catalogues; plugins translated independently |
| **Packaging** | Built and verified on all three platforms: one file on Linux and Windows, an application bundle on macOS |
| **Documentation** | This site, written before the code |

Plus one plugin written end to end against the public API: **RSS import**. It is not in the
original project description. It earns its place by proving the plugin API carries real work, and
by letting a podcaster with an existing show be useful inside a minute.

### Where packaging actually stands

All three are built and verified on a real machine of that kind. The same script checks each
binary rather than the source: the entry point, the plugin host, every catalogue, both themes,
the icon, that a show opened in it is still in the library after a restart, and that nothing
writable sits beside the executable.

Each platform turned up a fault the others could not have shown, which is the argument for
building on all three rather than trusting one.

**Windows** starts a windowed build with `stdin`, `stdout` and `stderr` set to `None`. Every
`print()` raised, `--help` printed nothing, and the plugin host — whose entire protocol is JSON
over stdout — could not speak. Worse, the handler meant to report that wrote to `stderr` and
failed identically, so the application answered with a modal exception dialog, which is the one
thing a window must never do. The streams are now rebuilt from the operating system's own
handles before anything can print.

**macOS** needed a bundle rather than a single file. A one-file build took about fourteen seconds
on *every* launch, the process blocked inside dyld while the system re-checked each freshly
unpacked library; the bundle takes under a second after the first run. A bare executable also
shows a generic icon and opens Terminal when double-clicked. It is built for Intel and Apple
Silicon together. And because APFS treats the two Unicode spellings of an accented folder name
as one folder, a show reached by either spelling was listed twice — the file system decides now,
so Linux, where those really are two folders, is unchanged.

**The check itself was wrong on macOS**, which is the finding worth keeping: there is no
`timeout` command there, so every timed run failed with "command not found" and still counted as
a pass, because the script only looked for error words in output that was never produced.

Unsigned builds remain unsigned. macOS shows *"Apple could not verify…"* with no Open button
until the user goes to System Settings, and removing that needs a paid Apple Developer account
and notarisation — a decision rather than a task.

## What it does not deliver

Transcription and language models have their permissions and their place in the workflow, and no
implementation at all. A plugin asking for one is refused when it is installed, with a message
naming what this build cannot provide — rather than installing and silently doing nothing, which
is what a stub would mean in practice.

The engines arrive in Milestone 3 and after, where the project description funds them. Naming
their seams now is what stops the architecture being rewritten to accommodate them later; writing
hollow versions of them now would only be a way of appearing further along than we are.

The same applies to audio filters (Milestone 2), the editor's deeper features (Milestone 4),
chapter and metadata editing (Milestone 5) and publishing (Milestone 6). Each is an activity the
workflow already knows about, greyed until its plugin exists.

## Decisions on the record

- **Plugins run out of process and describe their interface.** The brief requires that the window
  never hang and that plugins ask permission for what they touch; both follow from this, and so
  does a plugin API with no toolkit in it.
- **A show is a folder with one database file**, so it can be moved and copied.
- **The model is data.** iTunes tags, Podcasting 2.0 tags and plugin-invented fields are rows in
  one table, so adding one needs no release.
- **The workflow is the centre**, and the command palette is how everything is reached.
- **PySide6 rather than PyQt6** — Qt under the LGPL rather than the GPL, which is the kinder
  licence for anything a community might later want to reuse.
- **Completion is derived, never stored.** Asking the data is slower than reading a flag and
  always true; a flag can lie after a file is deleted or a show is copied.
- **The permission gate is a guardrail, not a sandbox.** It stops accident and overreach, confines
  a crash, and lets the user kill a plugin. It does not stop a determined one: a plugin is Python
  running as you. Saying so plainly is part of the design.
- **Previous technical choices may be reused; no code is.** This branch shares no history with the
  earlier implementation.
- **The tutorial is executed, not proof-read.** The script for the plugin screencast is a
  working document rather than part of this site, and the test suite pulls it apart, assembles
  the plugin it dictates and runs it. A script that would waste a recording session fails on
  the machine where the recording is prepared.
