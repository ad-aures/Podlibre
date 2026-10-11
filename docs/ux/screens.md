# What it looks like

The interface is deliberately plain. It borrows GNOME's shape — a header bar, a sidebar, boxed
lists, no menu bar — because that shape is familiar, quiet, and well understood by the people who
will contribute to this project.

A clickable prototype of every screen was agreed before any of this was written. The screens
below are the result.

## The header bar

Left to right: the sidebar toggle, back, bookmark, then where you are, then the two ways of
asking — the command palette and the assistant.

Where you are is a **trail**, beside the back button rather than centred: *Ondes Courtes ›
Episode 4 › Transcribe*, each part clickable, with the subtitle under it. A trail says where you
are *and* what you are inside, and the back button is the other half of that question; centred
text could only ever say the last part.

The assistant sits beside the palette, because both are ways of asking rather than places to go.
It is **off until something can answer**, and says why — *"Enable an LLM plugin to use the
assistant"* — rather than being hidden. A feature nobody can find is a feature nobody enables.
There is no model in this version.

Buttons are disabled rather than hidden when they do not apply: one that comes and goes moves the
ones beside it, and the title with them.

## The sidebar

Shows at the top, bookmarks under them, and Podlibre's own pages — Plugins, Tasks, Preferences —
pinned at the bottom. Episodes are **not** in the sidebar: a show can have hundreds, and the
command palette finds one faster than a tree ever will.

A bookmark can be an episode or a moment inside one. *"Pickup to re-record"* points at a position
in the audio, not merely at a file.

## First run

Create a podcast — and, when a plugin can do it, import one you already publish. A podcaster with
an existing feed would be working inside a minute, which is the whole argument for an importer;
nothing bundled does it at the moment, so the button is not drawn at all. A primary button
offering something the installation cannot do is worse than no button.

## A show, and an episode

Two levels, and the difference matters because everything else follows from it.

**A show has files and episodes.** Its folder, its own metadata — title, author, description,
the feed it came from — and the episodes in it. The show's own page is what it holds, where it
lives on disk, and the way into each episode. Making a new episode belongs here, because an
episode belongs to a show — and it is made on the spot, numbered, with nothing asked. The title
is the last thing a podcaster decides, usually after there is a recording to name, so a dialog
demanding one first stands between the user and the work with nothing to offer. It is an
ordinary field afterwards, edited in the form or by the rename command.

A show has a **workflow** of its own as well: describe the podcast, work through its episodes,
publish it. The strip above shows its phases wherever you are in the show, and the workflow page
shows the three steps with their state, exactly as it does for an episode.

**Opening either one opens the first step of its workflow**, not the list of its steps: a
podcast opens on describing it, an episode on bringing its audio in. The list is a map, and a
map is what you consult, not where you stand — the strip's tab and the breadcrumb both go to it.

**An episode has fields and a workflow.** Its own metadata as rows in the model, and the
sequence of work to be done on it.

Podlibre was briefly built without the first of these — a library of shows, and an episode's
workflow, and nothing in between — so opening a show had nowhere to land and dropped the user
into whichever episode came first. That is not what opening a show means, and the shape of the
data says so plainly.

## The workflow is the episode's home

An episode's work is grouped into phases — Prepare, Transcribe, Edit, Enrich and Export — with
each step's state beside it. There is no Publish among them: one feed covers every episode, so
publishing is the podcast's own phase, and what an episode ends with is a file. Finished steps stay visible. Steps that no installed
plugin provides stay visible too, greyed, saying *Needs a plugin*.

Above the page, a **strip** shows the phases and their state, so you can tell where you are
without leaving what you are doing. The phase you are in is ringed in the accent colour and its
name set in bold — it keeps its state's colour, so *where I am* and *how this is going* stay two
signals rather than one fighting the other. It shows the phases and nothing else: the page is
where steps are read and chosen — and clicking a phase on the strip opens the work in it, the
same step clicking the row below would. A phase nothing can serve yet says so rather than going
quiet. A **tab** hangs from the bottom edge of the header bar, labelled *Workflow*
with a `−` when the strip is showing and a `+` when it is not; it is drawn in the strip's own
shape, and rolled up it is the only thing left of the strip, which is what says where the strip
went. A **pencil** on the strip opens the workflow editor — it edits the workflow, so it belongs
to the workflow rather than to the title bar, where it would have nothing to act on.

That last choice is deliberate and costs something: a user sees things they cannot do. The reason
is that a workflow which hides what you cannot do is no longer a map of the work, and the map is
the point. Podcasting has a shape, and a first-time podcaster deserves to see it.

## One editor, not four

Four workflow steps — edit the audio, insert music, correct the transcript, mark the chapters —
open the same screen with a different pane in focus. Tracks and their waveforms on top, chapters
on the same timeline, the transcript below as a document.

The transcript behaves like a word processor, not a table of rows. The caret follows playback and
playback follows the caret. Every edit in this screen can be made from the keyboard:

| Key | Does |
|---|---|
| `Ctrl Space` | play / pause |
| `Tab` | jump to the next correction suggestion |
| `Alt S` | change the speaker of this turn |
| `Ctrl ↵` | chapter at the playhead |
| `Ctrl ⇧ S` | split the clip at the playhead |
| `F2` | rename the chapter |

## Editing metadata

A show's fields and an episode's fields are forms, reached from the workflow — *Show metadata* and
*Metadata* are steps like any other, served by Podlibre itself.

The forms are **generated from the field catalogue**, not written out by hand: the catalogue
already knows each field's target, type, permitted values and owner, so a hand-built form would
be a second list of the same thing — and the one that goes stale, because a plugin can add a field
at runtime. A plugin that declares a field therefore gets an editor for it, grouped under its own
name, without writing any interface at all.

Fields are grouped — the standard (iTunes) fields first because they are what every directory
reads, then Podcasting 2.0, then each plugin's own. Each type gets the control that suits it: a
line, a paragraph, a number, a date, a list, a choice, a switch, a file to browse for.

There is **no Save button**. A value is saved as you leave the field, because the workflow's
completion is derived from the values: a step ticks itself the moment its field has something in
it, and a Save button would put a second, losable step between typing and that happening.

## The workflow editor

Which workflow this show uses, and what is in it. Two lists — the steps in use, in order, and the
steps available to add — and the order is drag-and-drop, because the order *is* the workflow.

Since a plugin appears as the steps it declares, adding a step adds a plugin to the way you work
and removing one takes it out without uninstalling anything. Neither a shipped workflow nor one a
plugin offers can be deleted; saving changes to either makes a copy of your own, so the originals
are always there to go back to.

## Plugins

One card per plugin found — switched on or off, loaded or not. Each says what it is, who wrote it,
its version and date, what steps it provides, what fields it adds, and what it says it does, from
a fixed vocabulary: *network*, *files*, *audio*, *models*, *processes*. The list scrolls; the
caveat below stays above it, because it is the one thing here nobody should be able to scroll
past unread.

A card also says **what the plugin waits for**, and which plugin provides it. Plugins never
import one another, so the only dependency one can have on another is a field its steps require
and another declares — and a plugin stuck waiting for one looks broken when it is merely alone.
The four audio filters spent a whole milestone saying nothing about why they would not start.
Where the plugin that provides it is installed but switched off, the card says that too, because
that is the answer rather than a dead end.

Above the list, the thing that matters most: those claims are **declared by the plugin, not
enforced by Podlibre**. A plugin shares this application's process and can do anything you can do.
The screen says so in full rather than implying a sandbox that does not exist.

Each card has a switch, and switching one off takes effect immediately: it stops hearing events,
its page goes, and its steps read *Needs a plugin* again. The card keeps its size either way, so
switching one off does not send the rest of the list jumping under the pointer that just clicked.
Where two plugins provide the same step, each of their cards names the one currently serving it.

A plugin that will not load is listed here with the file and the reason, rather than disappearing:
one that fails is skipped so that Podlibre still starts, which means it fails quietly, and this is
the only place to find out. A plugin that gives a homepage gets a link to it.

## The command palette

`Ctrl K` from anywhere. It searches the commands — every action in Podlibre is one — then the
open show's episodes by title, ranked with recency, so yesterday's episode comes before last
year's. Typing nothing lists what you were last working on.

Both halves are matched the same way: letters in order, anywhere, the way an editor does it, so
`lsds` finds *Le son du silence*. Each group keeps a share of the list, because a shell with
eight commands in it would otherwise push every episode out of sight.

Asking a local model a question from the same box is intended, and arrives with the models in
Milestone 3. There is no model in this version, so the palette does not pretend to offer one.

The palette is not a shortcut for experts bolted onto a menu system. It is the primary way to
reach anything, and the menus are a second view of the same registry.

### Keyboard

Every command the palette lists shows its keystroke beside it, which is how people stop needing
the palette for the things they do constantly.

| Key | Does |
|---|---|
| `Ctrl+K` | Open the command palette. `Ctrl+Shift+P` does the same |
| `Ctrl+B` | Show or hide the sidebar |
| `Ctrl+D` | Bookmark the episode on screen |
| `Ctrl+Q` | Quit |

`Ctrl+P` is deliberately not the palette: it stays Print, which is what it is everywhere else.

## Tasks

Everything slow is listed, with progress and a Stop button, and a line along the bottom of the
window shows what is running without interrupting anything. A failed task says what failed and
what it means — *"The server answered 404. The episode imported without its audio."* — not an
error code.

## Themes and language

One light theme and one dark, following the system by default. Six languages at launch: English,
French, German, Dutch, Italian and Spanish.

Icons come from three places, in order: the **desktop's own icon theme**, so Podlibre looks like
the rest of a GNOME session and follows whatever the user has chosen; **PodcastFont**, for the
things only podcasting has — the Podcasting 2.0 tags, a chapter, a transcript; and shapes
**painted by Podlibre** for anything the first two do not have, which is the path Windows and
macOS take, since neither ships an icon theme. Symbolic icons are tinted to the current text
colour, because a theme that changes the background does not recolour them by itself.
