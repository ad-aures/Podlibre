"""
Finding plugins and registering them with pluggy.

Directories are scanned in order, a later one winning:

1. the bundled ``plugins/`` directory -- what Podlibre ships,
2. ``<data dir>/plugins/`` -- what the user installed,
3. any ``--plugin-dir`` given on the command line.

So a plugin whose directory name matches a bundled one replaces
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
import importlib.machinery
import importlib.util
import inspect
import os
import shutil
import sys
import zipfile

import pluggy

from . import log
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


class InstallError(Exception):
    """A folder or an archive is not a plugin, and why.

    Raised rather than reported: installing is something the user just asked
    for, so the answer belongs in front of them.
    """


class AlreadyInstalled(InstallError):
    """That id is installed. Its own class, because it is the one refusal
    the user can answer: replacing is how a plugin is updated."""

    def __init__(self, plugin_id: str):
        super().__init__(f"{plugin_id} is already installed")
        self.plugin_id = plugin_id


def manager() -> pluggy.PluginManager:
    """A plugin manager with Podlibre's hooks on it, and nothing registered."""
    pm = pluggy.PluginManager(PROJECT)
    pm.add_hookspecs(PodlibreHookSpecs)
    return pm


def _folders(directories):
    """``(name, path)`` for everything in *directories* that looks like a
    plugin folder, whether or not it can be loaded.

    One definition of "looks like a plugin", so :func:`discover` and
    :func:`unusable` cannot drift into disagreeing -- a folder neither
    discovered nor reported is exactly the "where did my plugin go?" case
    unusable exists to prevent.
    """
    for root in directories:
        if not root or not os.path.isdir(root):
            continue
        if modules_in(root):
            # A plugin's own folder rather than a folder of plugins: what
            # `--plugin-dir .` is, run from inside one.
            root = os.path.abspath(root)
            yield os.path.basename(root), root
            continue
        for entry in sorted(os.listdir(root)):
            path = os.path.join(root, entry)
            if entry.startswith((".", "__")) or not os.path.isdir(path):
                continue
            yield entry, path


#: Why a folder that looks like a plugin cannot be one.
NOT_A_MODULE_NAME = ("a plugin folder is imported as a Python package, so its "
                     "name must be a valid identifier: letters, digits and "
                     "underscores, not starting with a digit")


def discover(*directories: str) -> dict[str, str]:
    """``{plugin id: directory}``, later directories winning.

    A plugin's id is its directory name, which is what the user's settings name
    when they disable or reorder one. A name Python cannot import is left to
    :func:`unusable`, which says why.
    """
    return {name: path for name, path in _folders(directories)
            if name.isidentifier()}


def unusable(*directories: str) -> dict[str, str]:
    """``{directory name: why}`` for folders that look like plugins and cannot
    be loaded. Separated from :func:`discover` so the caller can say so rather
    than leaving somebody wondering where their plugin went."""
    return {name: NOT_A_MODULE_NAME for name, _path in _folders(directories)
            if not name.isidentifier()}


def modules_in(directory: str) -> list[str]:
    """The ``.py`` files in a plugin directory that should be imported."""
    return sorted(name for name in os.listdir(directory)
                  if name.endswith(".py") and not name.startswith("__"))


#: Entries a zip may carry that are not part of the plugin: the folder the
#: macOS archiver adds beside everything it zips, and whatever a file manager
#: dropped in. They are ignored when working out what the plugin is called,
#: and left behind in the staging folder rather than installed.
JUNK = ("__MACOSX", ".")


def _named_by(archive: zipfile.ZipFile, fallback: str) -> str:
    """The name of the single folder in *archive*, or *fallback*.

    A plugin zipped up the usual way holds one folder with everything inside
    it, and that folder's name is the plugin's id. A zip made by selecting
    the files instead has them at the root, and then the archive's own name
    is the best answer there is.
    """
    tops = {name.split("/")[0] for name in archive.namelist() if name.strip()}
    tops = {name for name in tops if not name.startswith(JUNK)}
    folders = {name for name in tops
               if any(entry.startswith(f"{name}/")
                      for entry in archive.namelist())}
    return tops.pop() if len(tops) == 1 and tops == folders else fallback


def _unpack(source: str, staging: str, stem: str) -> tuple[str, str]:
    """Put *source* in the empty folder *staging*: ``(where, plugin id)``.

    Nothing is executed and no link is followed: a plugin is a folder of
    Python that Podlibre imports when it loads it, and installing one is
    moving files and nothing more.
    """
    if os.path.isdir(source):
        name = os.path.basename(os.path.normpath(source))
        shutil.copytree(source, os.path.join(staging, name), symlinks=False)
        return os.path.join(staging, name), name

    with zipfile.ZipFile(source) as archive:
        for name in archive.namelist():
            # `extractall` drops these on its own. Said out loud instead,
            # because an archive reaching outside the folder it is unpacked
            # into is not a plugin with a mistake in it.
            if name.startswith(("/", "\\")) or ".." in name.split("/"):
                raise InstallError(
                    f"{os.path.basename(source)} holds {name!r}, which is a "
                    f"path outside the plugin's own folder")
        name = _named_by(archive, "")
        if name:
            archive.extractall(staging)
            return os.path.join(staging, name), name
        # Loose files: they are the plugin, and the archive names it.
        archive.extractall(os.path.join(staging, stem))
        return os.path.join(staging, stem), stem


def _the_plugin_in(folder: str) -> str:
    """The one plugin folder inside *folder*, or nothing.

    A zip downloaded from a forge is the whole repository -- `mood-plugin-main`
    with the plugin itself inside it, under a name Python can import. One
    level down and exactly one candidate: anything cleverer is guessing which
    folder somebody meant.
    """
    plugins = [os.path.join(folder, name) for name in sorted(os.listdir(folder))
               if name.isidentifier()
               and os.path.isdir(os.path.join(folder, name))
               and modules_in(os.path.join(folder, name))]
    return plugins[0] if len(plugins) == 1 else ""


def install(source: str, into: str, *, replace: bool = False) -> str:
    """Install the plugin at *source* under *into*, and say what it is called.

    *source* is a folder holding a plugin or a zip archive of one. The id is
    the folder's name, the name of the single folder in the archive, or the
    archive's own name when its files sit at the root -- the same rule the
    loader reads an installed plugin by, since the id *is* the folder name.

    Unpacked beside the destination and moved into place, so a half-copied
    plugin is never what the loader finds. *replace* is for an id that is
    already installed, which the caller asks about rather than deciding: it
    is how a plugin is updated, and how a shipped one is taken over.
    """
    if not os.path.exists(source):
        raise InstallError(f"there is nothing at {source}")
    stem = os.path.splitext(os.path.basename(os.path.normpath(source)))[0]
    staging = os.path.join(into, f".incoming-{stem}")
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    try:
        unpacked, plugin_id = _unpack(source, staging, stem)
        if not (plugin_id.isidentifier() and modules_in(unpacked)):
            deeper = _the_plugin_in(unpacked)
            if deeper:
                unpacked, plugin_id = deeper, os.path.basename(deeper)
        if not plugin_id.isidentifier():
            raise InstallError(f"{plugin_id!r}: {NOT_A_MODULE_NAME}")
        if not modules_in(unpacked):
            raise InstallError(
                f"{plugin_id} holds no Python file to import: every `.py` in "
                f"a plugin folder is imported, and a folder with none is not "
                f"a plugin")
        destination = os.path.join(into, plugin_id)
        if os.path.exists(destination):
            if not replace:
                raise AlreadyInstalled(plugin_id)
            shutil.rmtree(destination)
        os.replace(unpacked, destination)
        return plugin_id
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def uninstall(plugin_id: str, into: str) -> None:
    """Delete the plugin *plugin_id* from *into*.

    Only ever the user's own directory. What Podlibre ships lives inside the
    application, and a build that deleted a part of itself could not put it
    back -- the Plugins screen offers this for a plugin somebody installed
    and for no other.
    """
    if plugin_id != os.path.basename(plugin_id) or not plugin_id.isidentifier():
        raise InstallError(f"{plugin_id!r} is not a plugin's name")
    directory = os.path.join(into, plugin_id)
    if not os.path.isdir(directory):
        raise InstallError(f"{plugin_id} is not installed in {into}")
    shutil.rmtree(directory)
    forget_modules(plugin_id)


def forget_modules(plugin_id: str) -> None:
    """Drop a plugin's modules, so the next load reads its files again.

    Python hands back the module it imported the first time, so a plugin
    replaced on disk went on running the code it had. Switching one off and
    on again is now how a plugin author reloads their work, and it is what
    makes installing a new version of one take effect without a restart.
    """
    for name in [name for name in sys.modules
                 if name == plugin_id or name.startswith(f"{plugin_id}.")]:
        del sys.modules[name]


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
    def tell(where, exc):
        if report is not None:
            report(LoadError(where, exc))

    registered = []
    for filename, attribute, cls in classes_in(plugin_id, directory, tell):
        try:
            instance = cls(context) if _takes_an_argument(cls) else cls()
        except Exception as exc:                            # noqa: BLE001
            tell(f"{plugin_id}/{filename}:{attribute}", exc)
            continue
        pm.register(instance, name=f"{plugin_id}.{attribute}")
        registered.append(instance)
    return registered


def classes_in(plugin_id: str, directory: str, tell=None):
    """``(filename, attribute, class)`` for every plugin class in a folder.

    One definition of "this is the plugin class", so loading a plugin and
    reading one cannot drift into disagreeing about what counts.

    Importing a module runs it, so this is not free and not without effect --
    see :func:`describe`, which is the only caller that does it to a plugin the
    user has switched off.
    """
    _make_importable(directory)
    _pin(plugin_id, directory)
    for filename in modules_in(directory):
        try:
            module = importlib.import_module(f"{plugin_id}.{filename[:-3]}")
        except Exception as exc:                            # noqa: BLE001
            if tell is not None:
                tell(os.path.join(plugin_id, filename), exc)
            continue
        for attribute, value in vars(module).items():
            if not (inspect.isclass(value) and attribute.endswith("Plugin")):
                continue
            # Defined elsewhere and merely imported here: registering it would
            # register the same plugin twice.
            if value.__module__ != module.__name__:
                continue
            yield filename, attribute, value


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
        if plugin_id in disabled:
            continue
        registered = load_one(pm, plugin_id, directory, context=context,
                              report=report)
        # Only what actually contributed something. A directory whose every
        # module failed, or that holds no class ending in Plugin, is not a
        # plugin that loaded.
        if registered:
            loaded[plugin_id] = registered
    return loaded


def describe(plugin_id: str, directory: str) -> dict:
    """What a plugin says about itself, by reading its class.

    A plugin that is switched off is never loaded, and one with no description
    is one the user cannot decide about: they can see that something is off,
    but not what, nor what they would get back by switching it on.

    **This imports the plugin's modules**, which runs every top-level statement
    in them -- their imports included. Nothing is constructed, so no page is
    built, no event is heard and no thread starts; but "switched off" means
    "not registered", not "not run", and a plugin whose module does work at
    import time does that work anyway. Which is why this is called when the
    Plugins screen is opened rather than at startup: a user who switches a
    plugin off should not pay for it on every launch.

    Returns ``{}`` when there is nothing to read.
    """
    for _filename, _attribute, cls in classes_in(plugin_id, directory):
        return from_class(cls)
    return {}


def _serves(instance) -> str:
    """The steps one loaded plugin serves, asked through the hook.

    The hook rather than the `steps` attribute, which answers for any shape:
    a plugin written on the raw hooks has no such attribute, and that is
    exactly the plugin whose line in the log is worth reading.
    """
    declare = getattr(instance, "podlibre_activities", None)
    if declare is None:
        return ""
    return ", ".join(activity.id for activity in declare() or ())


def from_class(cls) -> dict:
    """What a plugin class says about itself. No import, no construction."""
    return {
        "name": getattr(cls, "name", "") or "",
        "identifier": getattr(cls, "identifier", "") or "",
        "author": getattr(cls, "author", "") or "",
        "version": getattr(cls, "version", "") or "",
        "date": getattr(cls, "date", "") or "",
        "homepage": getattr(cls, "homepage", "") or "",
        "description": _first_line(cls.__doc__)
                       or _first_line(sys.modules[cls.__module__].__doc__),
        "steps": [step.id for step in getattr(cls, "steps", ())],
        # What its steps wait for. The only dependency one plugin can have on
        # another here -- plugins never import each other, so what couples
        # them is a field one declares and another's step requires.
        "requires": list(dict.fromkeys(
            key for step in getattr(cls, "steps", ())
            for key in getattr(step, "requires", ()))),
        "fields": [field.key for field in getattr(cls, "fields", ())],
        "uses": list(getattr(cls, "uses", ())),
    }


def _make_importable(directory: str) -> None:
    """Put a plugin's parent on the path, so `import <id>.<module>` resolves
    and a plugin can import its own helpers the obvious way."""
    parent = os.path.dirname(directory)
    if parent not in sys.path:
        sys.path.insert(0, parent)


def _pin(plugin_id: str, directory: str) -> None:
    """Make the package *plugin_id* this folder and no other.

    A folder with no `__init__.py` is a namespace package, made of every
    folder of that name on the path: a plugin of the user's named like a
    bundled one could import the bundled one's modules as its own.
    """
    package = sys.modules.get(plugin_id)
    if package is not None and list(getattr(package, "__path__", ())) == [directory]:
        return
    forget_modules(plugin_id)
    spec = importlib.machinery.ModuleSpec(plugin_id, None, is_package=True)
    spec.submodule_search_locations = [directory]
    sys.modules[plugin_id] = importlib.util.module_from_spec(spec)


def _first_line(text: str | None) -> str:
    """The first real line of a docstring, which is the description.

    A plugin that says what it is in its docstring should not have to say it
    again somewhere else.
    """
    for line in (text or "").strip().splitlines():
        if line.strip():
            return line.strip()
    return ""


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


class Plugins:
    """Every plugin: where they live, which are switched on, which are loaded.

    The plugin system had no owner. The launcher kept its state on the window --
    the directories, the disabled record, the loaded instances, the failures --
    each one grafted on from outside, so "a plugin was switched on" had to be
    written as a second copy of the startup path, and the failure list had to be
    read back out of a screen's private attribute because nothing held it.

    What belongs to the shell stays in the shell: this registers and unregisters
    plugins, and the launcher mounts their pages.
    """

    def __init__(self, directories, settings=None):
        self.directories = list(directories)
        self.settings = settings
        self.manager = manager()
        self.loaded: dict[str, list] = {}
        #: ``[(where, why), …]`` — kept here because the Plugins screen is built
        #: long after loading and is the only place a user can find out.
        self.failures: list = []

    def went_wrong(self, where, why) -> None:
        """One plugin failed, whenever that happened.

        Said where a failure comes into existence, and so said once. The
        Plugins screen and the Errors panel both hold what is wrong *now* --
        a plugin switched off after it failed takes its own failure off both
        -- and the report is written afterwards. This was a `print` to the
        terminal that a windowed build has not got.
        """
        self.failures.append((where, str(why)))
        log.say(f"{where}: {why}", level=log.ERROR, source="plugins")

    def load(self, context) -> dict:
        """Find and register everything that is switched on."""
        self.failures = []
        for where, why in unusable(*self.directories).items():
            self.went_wrong(where, why)
        self.loaded = load_all(
            self.manager, self.directories, context=context,
            disabled=self.settings if self.settings else (),
            report=lambda problem: self.went_wrong(problem.where,
                                                   problem.cause))
        # What loaded and what each one serves. Half of "it says needs a
        # plugin" is answered by these lines, and the other half by the one
        # under them: a plugin that is installed and switched off looks
        # exactly like a plugin that is not installed, from the strip.
        for plugin_id, instances in self.loaded.items():
            for instance in instances:
                said = [plugin_id, getattr(instance, "version", ""),
                        f"serves: {_serves(instance) or 'nothing'}"]
                log.say(" ".join(part for part in said if part),
                        source="plugins")
        off = sorted(one for one in self.found() if not self.is_enabled(one))
        if off:
            log.say(f"switched off: {', '.join(off)}", source="plugins")
        return self.loaded

    def found(self) -> dict:
        """``{plugin id: directory}`` for everything installed, on or off."""
        return discover(*self.directories)

    def instances(self, plugin_id: str):
        return self.loaded.get(plugin_id, ())

    def is_enabled(self, plugin_id: str) -> bool:
        if self.settings is None:
            return True
        return self.settings.is_enabled(plugin_id)

    def disable(self, plugin_id: str) -> None:
        """Switch one off now: it stops hearing events immediately."""
        if self.settings is not None:
            self.settings.set_enabled(plugin_id, False)
        for instance in self.loaded.get(plugin_id, ()):
            self.manager.unregister(instance)
        self.loaded.pop(plugin_id, None)
        # Switched off, so what it did wrong is no longer what is wrong: the
        # Plugins screen and the Errors panel hold what is wrong *now*.
        self.forget_failures(plugin_id)
        # And the next time it is switched on, its files are read again
        # rather than the modules Python already has.
        forget_modules(plugin_id)

    def forget_failures(self, plugin_id: str) -> None:
        """Drop what this plugin failed at. A failure is reported as
        ``<id>/<file>`` or, for a folder Python cannot import, the name
        alone."""
        self.failures = [(where, why) for where, why in self.failures
                         if where != plugin_id
                         and not where.startswith(f"{plugin_id}/")]

    def enable(self, plugin_id: str, context) -> list:
        """Switch one on now, loading it where it stands.

        A plugin already loaded is not loaded again: Python would hand back the
        same module, and a second instance would hear every event twice.
        """
        if self.settings is not None:
            self.settings.set_enabled(plugin_id, True)
        if plugin_id in self.loaded:
            return self.loaded[plugin_id]

        directory = self.found().get(plugin_id)
        if directory is None:
            return []
        # Reported the way a failure at startup is: switching one on is
        # where a plugin just installed is first imported, and `print` goes
        # nowhere in a windowed build.
        instances = load_one(self.manager, plugin_id, directory,
                             context=context,
                             report=lambda problem: self.went_wrong(
                                 problem.where, problem.cause))
        if instances:
            self.loaded[plugin_id] = instances
        return instances
