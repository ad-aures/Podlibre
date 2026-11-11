"""
What the user chose, kept between runs.

One file for the application's own preferences and a section per plugin, rather
than a file per question. The first persisted setting was which plugins are
switched off, and it had a module, a class and a file to itself; the next one
would have had the same again.

A plugin gets its own section, keyed by its folder name, because until now a
plugin had nowhere at all to keep anything -- an API key, a chosen model, a
server address -- and the alternatives are each plugin inventing its own file.

Nothing here raises on a damaged file. A hand-edited settings file that no
longer parses reads as "nothing chosen yet", which starts Podlibre with its
defaults; refusing to start because a preference is malformed helps nobody.
"""
from __future__ import annotations

from . import jsonstore


class Settings:
    """Everything the user chose, by section."""

    def __init__(self, path: str):
        self.path = path
        self._data: dict = {}
        self.load()

    def load(self) -> None:
        raw = jsonstore.read(self.path, default={}) or {}
        if not isinstance(raw, dict):
            raw = {}
        self._data = raw
        self._adopt_old_shape()

    def _adopt_old_shape(self) -> None:
        """Read the file this replaced: ``{"disabled": ["a", "b"]}``.

        Read rather than migrated on sight: rewriting a user's file the first
        time a new version merely *starts* is a change they did not ask for and
        cannot undo. It is written in the new shape the next time something
        actually changes.
        """
        disabled = self._data.get("disabled")
        # A string is iterable, so a stray `"disabled": "all"` would otherwise
        # switch off plugins called "a" and "l".
        if not isinstance(disabled, list):
            return
        plugins = self._data.setdefault("plugins", {})
        for plugin_id in disabled:
            if isinstance(plugin_id, str):
                plugins.setdefault(plugin_id, {})["enabled"] = False

    def save(self) -> None:
        jsonstore.write(self.path, self._data)

    def clear(self) -> None:
        """Forget the lot: every preference, and every plugin's own section.

        Written empty rather than deleted, so that the file on disk says what
        happened. A plugin reading its section finds nothing, which is what it
        found the first time it ran.
        """
        self._data = {}
        self.save()

    # ---- the application's own ------------------------------------------
    def get(self, key: str, default=None):
        """A preference Podlibre itself keeps."""
        app = self._data.get("app")
        return app.get(key, default) if isinstance(app, dict) else default

    def set(self, key: str, value) -> None:
        self._data.setdefault("app", {})[key] = value
        self.save()

    # ---- who serves a contested step -------------------------------------
    # Two plugins may declare the same step -- that is the supported way to
    # replace one -- and switching a plugin on is how the user says which of
    # them should serve it. Recorded here because the choice has to outlive the
    # session: at the next launch plugins load in discovery order, which is
    # alphabetical, and that handed the step straight back to whichever plugin
    # sorts last.
    #
    # Kept in the settings rather than in the show file, where the workflow
    # itself lives: which steps a podcast has and in what order is how *that
    # podcast* is made and travels with it, while which plugin serves a step is
    # a fact about this machine -- a show copied elsewhere may not have it.
    HOLDERS = "steps"

    def holder(self, step_id: str) -> str | None:
        """Which plugin the user last chose to serve *step_id*, if any."""
        held = self._data.get(self.HOLDERS)
        if not isinstance(held, dict):
            return None
        plugin_id = held.get(step_id)
        return plugin_id if isinstance(plugin_id, str) else None

    def set_holders(self, holders: dict, *, only_new: bool = False) -> None:
        """Record who serves each of these steps from now on.

        *only_new* writes nothing over a step that already has a holder. That
        is for the record kept at load time, which must not quietly reverse
        the user's choice between two plugins every time they launch -- while
        still leaving a name the strip can show for a step that has one.

        Takes the whole mapping because a plugin is switched on as one act and
        may declare several steps: a write per step is a write, a flush and a
        rename per step, on the thread that draws.

        A choice is kept when that plugin is switched off rather than cleared:
        switching it off is how you try the other one, and switching it back on
        is how you say you meant it. The other plugin serves the step in the
        meantime because this one is not loaded, not because the choice was
        forgotten.
        """
        if not holders:
            return
        held = self._data.get(self.HOLDERS)
        if not isinstance(held, dict):
            held = self._data[self.HOLDERS] = {}
        if only_new:
            holders = {step: who for step, who in holders.items()
                       if step not in held}
            if not holders:
                return
        held.update(holders)
        self.save()

    # ---- a plugin's own --------------------------------------------------
    def plugin(self, plugin_id: str) -> "PluginSettings":
        """The section belonging to one plugin."""
        return PluginSettings(self, plugin_id)

    def _section(self, plugin_id: str) -> dict:
        plugins = self._data.get("plugins")
        if not isinstance(plugins, dict):
            return {}
        section = plugins.get(plugin_id)
        return section if isinstance(section, dict) else {}

    def _write_section(self, plugin_id: str, key: str, value) -> None:
        plugins = self._data.setdefault("plugins", {})
        if not isinstance(plugins, dict):
            plugins = self._data["plugins"] = {}
        section = plugins.setdefault(plugin_id, {})
        if not isinstance(section, dict):
            section = plugins[plugin_id] = {}
        section[key] = value
        self.save()

    def forget_plugin(self, plugin_id: str) -> None:
        """Forget everything this file says about one plugin.

        Its own section and the steps it was recorded as serving. Called when
        a plugin is uninstalled: an `enabled: false` left behind would switch
        a reinstalled plugin off with nothing on screen to say why, and a
        step still held by a plugin that is gone names it as the one to wait
        for.
        """
        plugins = self._data.get("plugins")
        held = self._data.get(self.HOLDERS)
        changed = isinstance(plugins, dict) and plugins.pop(plugin_id, None)
        if isinstance(held, dict):
            mine = [step for step, who in held.items() if who == plugin_id]
            for step in mine:
                del held[step]
            changed = changed or mine
        if changed:
            self.save()

    def is_enabled(self, plugin_id: str) -> bool:
        """A plugin nobody has switched off is on.

        A plugin installed after this file was written therefore works without
        anyone having to say so, which is the right default for a folder
        somebody has just put there on purpose.
        """
        return self._section(plugin_id).get("enabled", True) is not False

    def set_enabled(self, plugin_id: str, enabled: bool) -> None:
        self._write_section(plugin_id, "enabled", bool(enabled))

    def __contains__(self, plugin_id: str) -> bool:
        """``plugin_id in settings`` asks whether it is switched *off*.

        What the loader asks, so that it can be handed this directly.
        """
        return not self.is_enabled(plugin_id)

    def __iter__(self):
        """The ids that are switched off."""
        plugins = self._data.get("plugins")
        if not isinstance(plugins, dict):
            return iter(())
        return iter(sorted(name for name in plugins
                           if not self.is_enabled(name)))


class PluginSettings:
    """One plugin's own corner of the settings file.

    Handed to a plugin as ``self.settings``. Keyed by the plugin's folder name,
    so two plugins cannot read or overwrite each other's by accident.
    """

    def __init__(self, settings: Settings, plugin_id: str):
        self._settings = settings
        self._id = plugin_id

    def get(self, key: str, default=None):
        return self._settings._section(self._id).get(key, default)

    def set(self, key: str, value) -> None:
        self._settings._write_section(self._id, key, value)

    @property
    def enabled(self) -> bool:
        return self._settings.is_enabled(self._id)
