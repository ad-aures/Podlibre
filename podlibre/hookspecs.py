"""
The hooks a Podlibre plugin may implement.

Podlibre's plugin architecture is built on `pluggy
<https://pluggy.readthedocs.io/>`_, the same library pytest, tox and devpi use.
A plugin framework is a solved problem; the one thing a project this size should
not be writing is its own.

The contract is deliberately small. One stringly-typed event hook is weakly
checked, and in exchange a plugin can be added, removed or replaced without any
other plugin knowing it exists -- which is the property the whole architecture
rests on. Hooks are added here only when something cannot be said through an
event.
"""
from pluggy import HookspecMarker

#: Both markers use this name, and it has to match the PluginManager's.
PROJECT = "podlibre"

hookspec = HookspecMarker(PROJECT)

#: The vocabulary for :meth:`PodlibreHookSpecs.podlibre_uses`.
#:
#: Fixed rather than free-form, so that two plugins describing the same thing
#: use the same word and a reader can compare them. A plugin needing a word
#: that is not here is a conversation, not a new string.
#: Every event a plugin can be sent, and the whole of the vocabulary.
#:
#: Fixed rather than free-form for the same reason as :data:`USES`, and for one
#: more: this is the only hook that is not typed, so nothing but this tuple can
#: say whether a name is real. It was prose in a docstring, and the prose named
#: an event -- ``update_time_cursor`` -- that had no sender and no listener and
#: never had: an event could be written down, documented and shipped without
#: existing, and nothing noticed. `tests/test_docs.py` now checks this tuple
#: against what the shell sends and what the base class routes, so a name here
#: is a promise that something keeps.
EVENTS = (
    "current_info",         # an episode was opened; the data is its fields
    "episode_closed",       # the episode that was open is not open any more
    "show_changed",         # a plugin wrote something worth redrawing
    "language_changed",     # the user chose another language
    "start_activity",       # run this step, now
)

USES = (
    "network",      # fetches things from the internet
    "files",        # reads or writes outside the show's own folder
    "audio",        # decodes, filters or writes the show's audio
    "models",       # sends text to a language model, local or remote
    "processes",    # runs other programs on the machine
)


class PodlibreHookSpecs:
    """What the shell calls on every registered plugin."""

    @hookspec(firstresult=False)
    def on_event(self, event_name, event_data):
        """Something happened. Handle it, or ignore it.

        Every registered plugin receives every event, so an implementation
        begins by checking whether the name is one it knows.

        :param event_name: one of :data:`EVENTS`.
        :param event_data: a dict. Returning it, changed, passes the change on.
        """

    @hookspec(firstresult=False)
    def podlibre_activities(self):
        """Workflow steps this plugin serves.

        A list of :class:`podlibre.workflow.Activity`. An activity whose id
        matches one Podlibre ships *replaces* it, which is how a plugin takes
        over a step -- transcribing with a different engine, say -- rather than
        appearing beside it.

        Returning nothing is normal: a plugin that only listens to events has no
        step of its own.
        """

    @hookspec(firstresult=False)
    def podlibre_workflows(self):
        """Workflows this plugin offers.

        A list of :class:`podlibre.workflow.Workflow`. They join the shipped
        ones and the user's own in the workflow editor, so a plugin that serves
        several steps can also say how they go together -- which is what a
        plugin covering a whole way of working needs, and what it could not say
        before.

        **Offered, not imposed.** Which workflow a show uses stays the user's
        choice, and a workflow naming steps nothing serves still draws them,
        reading "needs a plugin": the workflow is a map of the work, and hiding
        the parts you cannot do yet is what stops it being one.
        """

    @hookspec(firstresult=False)
    def podlibre_uses(self):
        """What this plugin says it does, from the vocabulary in :data:`USES`.

        **A claim, not a permission.** Podlibre does not enforce it and cannot:
        a plugin shares this process and can do anything the person running
        Podlibre can do. What this is for is reading a plugin before trusting
        it -- an importer that says it uses the network is unremarkable, and a
        spellchecker that says so is worth a second look.

        Saying nothing is honest for a plugin that only reads and writes the
        open show.
        """

    @hookspec(firstresult=True)
    def podlibre_answer(self, question):
        """Answer a question typed into the Prompt, or return ``None``.

        The field in the header is a command line and a question box at
        once: what is typed is matched against the commands and the open
        show's episodes, and anything that is none of those can be asked
        instead. Podlibre ships nothing that answers -- the models arrive
        with the milestone that funds them -- so until a plugin implements
        this, the Prompt says what would make it work rather than
        pretending to offer it.

        **The first answer wins.** Several plugins may be able to answer and
        the user asked once, so this is the one hook that stops at the first
        plugin to return something. Returning ``None`` is how a plugin says
        "not mine", which is what every plugin that is not an assistant
        does by not implementing this at all.

        **It runs on a worker thread**, as a task, because a local model
        takes seconds and the window must not stop. Answer with text; the
        shell puts it on screen.
        """

    @hookspec(firstresult=False)
    def podlibre_fields(self):
        """Metadata fields this plugin adds to the model.

        A list of :class:`podlibre.fields.FieldDef`. They sit alongside the
        iTunes and Podcasting 2.0 layers and are read and written through the
        same calls -- see docs/architecture/data-model.md.
        """
