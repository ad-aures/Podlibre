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
    def podlibre_fields(self):
        """Metadata fields this plugin adds to the model.

        A list of :class:`podlibre.fields.FieldDef`. They sit alongside the
        iTunes and Podcasting 2.0 layers and are read and written through the
        same calls -- see docs/architecture/data-model.md.
        """
