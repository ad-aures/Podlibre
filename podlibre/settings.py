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

    # ---- the application's own ------------------------------------------
    def get(self, key: str, default=None):
        """A preference Podlibre itself keeps."""
        app = self._data.get("app")
        return app.get(key, default) if isinstance(app, dict) else default

    def set(self, key: str, value) -> None:
        self._data.setdefault("app", {})[key] = value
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
