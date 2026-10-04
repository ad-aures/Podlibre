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
        begins by checking whether the name is one it knows. The shell itself is
        registered too, and hears its own traffic.

        :param event_name: what happened -- ``current_info`` when an episode is
            opened, ``episode_closed``, ``update_time_cursor`` for the shared
            playhead, ``language_changed``.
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

    @hookspec(firstresult=False)
    def podlibre_fields(self):
        """Metadata fields this plugin adds to the model.

        A list of :class:`podlibre.fields.FieldDef`. They sit alongside the
        iTunes and Podcasting 2.0 layers and are read and written through the
        same calls -- see docs/architecture/data-model.md.
        """
