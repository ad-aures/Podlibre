"""
Finding plugins and registering them with pluggy.

Two directories are scanned, the user's first:

1. ``<data dir>/plugins/`` -- what the user installed,
2. the bundled ``plugins/`` directory -- what Podlibre ships.

The user's wins, so a plugin whose directory name matches a bundled one replaces
it. That is the supported way to swap out stock behaviour without patching the
application.

In each plugin directory every ``.py`` file not starting with ``__`` is
imported, and every class whose **name ends with** ``Plugin`` is instantiated
and registered. The naming convention is the whole of the registration
mechanism: there is no manifest to keep in sync with the code.

Each import happens inside its own ``try``. A plugin that raises while importing
or constructing is reported and skipped, and Podlibre still starts -- a missing
optional dependency should cost one feature, not the application.
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import sys

import pluggy

from .hookspecs import PROJECT, PodlibreHookSpecs

#: What a plugin decorates its implementations with::
#:
#:     from podlibre.loader import hookimpl
#:
#:     class MoodPlugin:
#:         @hookimpl
#:         def on_event(self, event_name, event_data):
#:             ...
hookimpl = pluggy.HookimplMarker(PROJECT)


class LoadError(Exception):
    """One plugin failed. Carries which, so the message can name it."""

    def __init__(self, where: str, cause: BaseException):
        super().__init__(f"{where}: {type(cause).__name__}: {cause}")
        self.where = where
        self.cause = cause


def manager() -> pluggy.PluginManager:
    """A plugin manager with Podlibre's hooks on it, and nothing registered."""
    pm = pluggy.PluginManager(PROJECT)
    pm.add_hookspecs(PodlibreHookSpecs)
    return pm


def discover(*directories: str) -> dict[str, str]:
    """``{plugin id: directory}``, later directories winning.

    A plugin's id is its directory name, which is what the user's settings name
    when they disable or reorder one.
    """
    found: dict[str, str] = {}
    for root in directories:
        if not root or not os.path.isdir(root):
            continue
        for entry in sorted(os.listdir(root)):
            directory = os.path.join(root, entry)
            if entry.startswith((".", "__")) or not os.path.isdir(directory):
                continue
            # A plugin directory is imported as a package, so its name has to
            # be one Python can import: `my-plugin` cannot be, and failing here
            # with the reason is better than an ImportError further in that
            # names the module rather than the folder.
            if not entry.isidentifier():
                continue
            found[entry] = directory
    return found


def unusable(*directories: str) -> dict[str, str]:
    """``{directory name: why}`` for directories that look like plugins and
    cannot be loaded. Separated from :func:`discover` so the caller can say so
    rather than leaving somebody wondering where their plugin went."""
    refused = {}
    for root in directories:
        if not root or not os.path.isdir(root):
            continue
        for entry in sorted(os.listdir(root)):
            if entry.startswith((".", "__")):
                continue
            if not os.path.isdir(os.path.join(root, entry)):
                continue
            if not entry.isidentifier():
                refused[entry] = (
                    "a plugin folder is imported as a Python package, so its "
                    "name must be a valid identifier: letters, digits and "
                    "underscores, not starting with a digit")
    return refused


def modules_in(directory: str) -> list[str]:
    """The ``.py`` files in a plugin directory that should be imported."""
    return sorted(name for name in os.listdir(directory)
                  if name.endswith(".py") and not name.startswith("__"))


def load_one(pm: pluggy.PluginManager, plugin_id: str, directory: str,
             *, context=None, report=None) -> list:
    """Import a plugin directory and register what it declares.

    *context* is handed to each plugin's constructor when it takes one, which is
    how a plugin reaches the shell. A class taking no argument is constructed
    with none, so a plugin that needs nothing says nothing.

    Each file is imported inside its own ``try``, and so is each class that is
    constructed. A file that fails is reported through *report* and the rest of
    the plugin still loads: isolation is per file, not per directory, so one
    stale module does not discard the modules beside it.

    Returns the instances registered.
    """
    parent = os.path.dirname(directory)
    if parent not in sys.path:
        # So `import <plugin_id>.<module>` resolves, and a plugin can import its
        # own helpers the obvious way.
        sys.path.insert(0, parent)

    def tell(where, exc):
        if report is not None:
            report(LoadError(where, exc))

    registered = []
    for filename in modules_in(directory):
        name = f"{plugin_id}.{filename[:-3]}"
        try:
            module = importlib.import_module(name)
        except Exception as exc:                            # noqa: BLE001
            tell(os.path.join(plugin_id, filename), exc)
            continue

        for attribute, value in vars(module).items():
            if not (inspect.isclass(value) and attribute.endswith("Plugin")):
                continue
            # Defined elsewhere and merely imported here: registering it would
            # register the same plugin twice.
            if value.__module__ != module.__name__:
                continue
            try:
                instance = value(context) if _takes_an_argument(value) else value()
            except Exception as exc:                        # noqa: BLE001
                tell(f"{plugin_id}/{filename}:{attribute}", exc)
                continue
            pm.register(instance, name=f"{plugin_id}.{attribute}")
            registered.append(instance)
    return registered


def load_all(pm: pluggy.PluginManager, directories, *, context=None,
             disabled=(), report=None) -> dict[str, list]:
    """Load every plugin found, skipping the ones that fail.

    *report* is called with a :class:`LoadError` for each file or class that
    failed. Nothing is raised: one broken plugin must not stop Podlibre
    starting, and a missing optional dependency should cost one feature rather
    than the application.
    """
    loaded: dict[str, list] = {}
    for plugin_id, directory in discover(*directories).items():
        if plugin_id in set(disabled):
            continue
        registered = load_one(pm, plugin_id, directory, context=context,
                              report=report)
        # Only what actually contributed something. A directory whose every
        # module failed, or that holds no class ending in Plugin, is not a
        # plugin that loaded.
        if registered:
            loaded[plugin_id] = registered
    return loaded


def _takes_an_argument(cls) -> bool:
    """Whether ``cls(...)`` wants the context passed to it."""
    try:
        signature = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        return False
    parameters = [p for name, p in signature.parameters.items()
                  if name != "self"
                  and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    return bool(parameters)
