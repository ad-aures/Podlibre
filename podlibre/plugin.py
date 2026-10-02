"""
What a plugin author imports.

This is the whole of it::

    from podlibre import plugin

    @plugin.command("mood_tagger.save")
    def save(ctx, mood):
        ctx.episode.set_field("episode_mood", mood)

A decorated function is reachable by name: from a button in the plugin's own
view, from the command palette, from a workflow step. It is called with a
context carrying the open show, the capabilities the plugin was granted, and a
way to start a task when something will take time.

The registry is module-level because a plugin is loaded once into a process of
its own, and that process holds exactly one plugin. Nothing here is shared with
another plugin — the isolation is the process, not a namespace.
"""
from __future__ import annotations

from typing import Callable

#: ``{command id: function}`` for the plugin loaded in this process.
_COMMANDS: dict[str, Callable] = {}


def command(command_id: str):
    """Make a function reachable by name.

    The id is conventionally ``<plugin id>.<verb>``; it is what a view's button,
    a palette entry or a workflow step names.
    """
    if not command_id or "." not in command_id:
        raise ValueError(
            f"{command_id!r} should look like 'my_plugin.do_something'")

    def register(function: Callable) -> Callable:
        if command_id in _COMMANDS:
            raise ValueError(f"{command_id!r} is already registered")
        _COMMANDS[command_id] = function
        return function
    return register


def registered() -> dict[str, Callable]:
    """Every command this process's plugin declared."""
    return dict(_COMMANDS)


def lookup(command_id: str) -> Callable:
    try:
        return _COMMANDS[command_id]
    except KeyError:
        known = ", ".join(sorted(_COMMANDS)) or "none"
        raise KeyError(
            f"no command {command_id!r} in this plugin; it has: {known}") from None


def reset() -> None:
    """Forget every registration. For tests, which load plugins repeatedly."""
    _COMMANDS.clear()
