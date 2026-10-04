"""
Reading ``plugin.toml``.

A plugin's manifest is the whole of its relationship with Podlibre. Nothing is
discovered by scanning code: what a plugin provides, where it may appear, what
fields it adds and what it needs permission to touch are all declared here, and
the user sees that declaration before anything runs.

So this module's errors matter more than most. They are read by someone writing
their first plugin, usually at the moment it refuses to load, and they name the
plugin, the key and what was expected.

TOML is read with :mod:`tomllib`, which is in the standard library — one fewer
thing for a plugin author, and for anyone packaging Podlibre, to install.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field as _dc

from . import fields as F
from . import workflow as W

#: The plugin API this build speaks. A manifest naming another is refused rather
#: than loaded hopefully: a plugin written against a different API will fail
#: somewhere less obvious, in front of a user.
API_VERSION = "1"

#: What a surface may be. See ``docs/plugins/surfaces.md``.
SURFACE_KINDS = ("screen", "editor_pane", "side_panel", "dialog", "palette",
                 "field_editor")

#: What ``files`` may be narrowed to.
FILE_SCOPES = ("show", "episode", "ask")

MANIFEST_NAME = "plugin.toml"


class ManifestError(Exception):
    """A manifest that cannot be trusted. The message names the key."""


@dataclass(frozen=True)
class Permissions:
    """What a plugin asked for. Granting is a separate, later decision."""

    files: tuple[str, ...] = ()
    network: tuple[str, ...] = ()
    llm_local: tuple[str, ...] = ()
    llm_remote: tuple[str, ...] = ()
    transcription: bool = False
    audio: bool = False
    #: Widgets in the UI process. Bundled plugins only — see :meth:`Manifest.check`.
    native: bool = False

    @property
    def names(self) -> tuple[str, ...]:
        """The capabilities asked for, for the permission dialog."""
        asked = []
        if self.files:
            asked.append("files")
        if self.network:
            asked.append("network")
        if self.llm_local:
            asked.append("llm.local")
        if self.llm_remote:
            asked.append("llm.remote")
        if self.transcription:
            asked.append("transcription")
        if self.audio:
            asked.append("audio")
        if self.native:
            asked.append("native")
        return tuple(asked)

    @property
    def reaches_outside(self) -> bool:
        """Whether anything it asked for leaves this machine."""
        return bool(self.network or self.llm_remote)


@dataclass(frozen=True)
class Surface:
    """Where a plugin may appear. See ``docs/plugins/surfaces.md``."""

    kind: str
    activity: str | None = None
    view: str | None = None
    field: str | None = None


@dataclass(frozen=True)
class Manifest:
    """A parsed ``plugin.toml``."""

    id: str
    name: str
    version: str
    api: str
    description: str = ""
    homepage: str = ""
    permissions: Permissions = _dc(default_factory=Permissions)
    activities: tuple[W.Activity, ...] = ()
    surfaces: tuple[Surface, ...] = ()
    fields: tuple[F.FieldDef, ...] = ()
    commands: tuple[str, ...] = ()
    #: Where it was loaded from, so a view path can be resolved against it.
    directory: str = ""
    #: Shipped with Podlibre rather than installed. Only these may ask for
    #: ``native``, and they are reviewed like the shell itself.
    bundled: bool = False

    def view_path(self, surface: Surface) -> str | None:
        if not surface.view:
            return None
        return os.path.join(self.directory, surface.view)

    def check(self) -> None:
        """Rules that need the whole manifest, not one table of it."""
        if self.permissions.native and not self.bundled:
            raise ManifestError(
                f"{self.id}: only plugins shipped with Podlibre may ask for "
                f"'native'. An installed plugin describes its interface instead — "
                f"see docs/plugins/surfaces.md")

        editors = {s.field for s in self.surfaces if s.kind == "field_editor"}
        declared = {f.key for f in self.fields}
        for key in editors - declared:
            if key is not None:
                raise ManifestError(
                    f"{self.id}: field_editor for {key!r}, which this plugin does "
                    f"not declare")

        seen = set()
        for definition in self.fields:
            slot = (definition.target, definition.key)
            if slot in seen:
                raise ManifestError(
                    f"{self.id}: field {definition.key!r} declared twice on "
                    f"{definition.target}")
            seen.add(slot)

        # A step that requires a field nobody defines can never become ready,
        # and would sit in the workflow saying "waiting" for ever with nothing
        # to wait for. Caught here, where the plugin author can still fix it,
        # rather than at install time on a stranger's machine.
        known = {f.key for f in F.shipped_fields()} | declared
        for activity in self.activities:
            for name, keys in (("requires", activity.requires),
                               ("produces", activity.produces)):
                for key in keys:
                    if key not in known:
                        raise ManifestError(
                            f"{self.id}: activity {activity.id!r} {name} "
                            f"{key!r}, which is neither a field Podlibre ships "
                            f"nor one this plugin declares")
            if activity.automatic and not activity.requires:
                raise ManifestError(
                    f"{self.id}: activity {activity.id!r} is automatic but "
                    f"requires nothing, so there is nothing to wait for and it "
                    f"would start the moment the workflow is drawn")


def _require(table: dict, key: str, where: str, kind=str):
    if key not in table:
        raise ManifestError(f"{where}: missing {key!r}")
    value = table[key]
    if not isinstance(value, kind):
        raise ManifestError(
            f"{where}: {key!r} should be {kind.__name__}, got {type(value).__name__}")
    return value


def _string_list(value, where: str) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, bool):
        raise ManifestError(f"{where}: expected a name or a list, got a true/false")
    if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        return tuple(value)
    raise ManifestError(f"{where}: expected a name or a list of names")


def _permissions(raw: dict, where: str) -> Permissions:
    unknown = set(raw) - {"files", "network", "llm", "transcription", "audio",
                          "native"}
    if unknown:
        raise ManifestError(
            f"{where}: unknown permission(s) {', '.join(sorted(unknown))}. "
            f"See docs/plugins/permissions.md for the list.")

    files = _string_list(raw.get("files", ()), f"{where}.files") if "files" in raw else ()
    for scope in files:
        if scope not in FILE_SCOPES:
            raise ManifestError(
                f"{where}.files: {scope!r} is not one of {', '.join(FILE_SCOPES)}")

    llm = raw.get("llm", {})
    if llm and not isinstance(llm, dict):
        raise ManifestError(f"{where}.llm: expected a table, e.g. "
                            f'llm = {{ local = ["summarise"] }}')

    return Permissions(
        files=files,
        network=_string_list(raw["network"], f"{where}.network") if "network" in raw else (),
        llm_local=_string_list(llm["local"], f"{where}.llm.local") if "local" in llm else (),
        llm_remote=_string_list(llm["remote"], f"{where}.llm.remote") if "remote" in llm else (),
        transcription=bool(raw.get("transcription", False)),
        audio=bool(raw.get("audio", False)),
        native=bool(raw.get("native", False)),
    )


def _translated(translate, key: str) -> str:
    """The plugin's own string, or "" when its catalogue does not have one."""
    said = translate(key)
    return "" if said == key else said


def _keys(entry: dict, name: str, where: str) -> tuple[str, ...]:
    """A list of field keys from the manifest, checked for shape."""
    value = entry.get(name, ())
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ManifestError(f"{where}: {name} must be a list of field keys")
    for key in value:
        if not isinstance(key, str) or not key:
            raise ManifestError(f"{where}: {name} holds something that is not "
                                f"a field key: {key!r}")
    return tuple(value)


def _activities(raw: list, plugin_id: str, translate) -> tuple[W.Activity, ...]:
    out = []
    for n, entry in enumerate(raw, start=1):
        where = f"{plugin_id}: [[activities]] #{n}"
        if not isinstance(entry, dict):
            raise ManifestError(f"{where}: expected a table")
        activity_id = _require(entry, "id", where)
        scope = entry.get("scope", W.SCOPE_EPISODE)
        if scope not in W.SCOPES:
            raise ManifestError(
                f"{where}: scope {scope!r} is not one of {', '.join(W.SCOPES)}")
        phase = entry.get("phase", W.OTHER_PHASE)
        if phase not in W.PHASES + (W.OTHER_PHASE,):
            raise ManifestError(
                f"{where}: phase {phase!r} is not one of "
                f"{', '.join(W.PHASES)}")
        # The plugin brings its own strings: Podlibre's catalogue holds no keys
        # for an extension it has never heard of. A catalogue that has not heard
        # of a key hands the key back, so storing that as the title would make
        # `activity.<id>.title` the activity's name for ever -- which is what a
        # plugin written without translations used to be called on screen.
        out.append(W.Activity(
            id=activity_id, scope=scope, phase=phase, provides=(plugin_id,),
            icon=entry.get("icon"),
            title=_translated(translate, f"activity.{activity_id}.title"),
            hint=_translated(translate, f"activity.{activity_id}.hint"),
            requires=_keys(entry, "requires", where),
            produces=_keys(entry, "produces", where),
            automatic=bool(entry.get("automatic", False))))
    return tuple(out)


def _surfaces(raw: list, plugin_id: str, activity_ids: set[str]) -> tuple[Surface, ...]:
    out = []
    for n, entry in enumerate(raw, start=1):
        where = f"{plugin_id}: [[surfaces]] #{n}"
        if not isinstance(entry, dict):
            raise ManifestError(f"{where}: expected a table")
        kind = _require(entry, "kind", where)
        if kind not in SURFACE_KINDS:
            raise ManifestError(
                f"{where}: kind {kind!r} is not one of {', '.join(SURFACE_KINDS)}")
        activity = entry.get("activity")
        if kind == "screen":
            if not activity:
                raise ManifestError(
                    f"{where}: a screen needs the activity that opens it")
            if activity not in activity_ids:
                raise ManifestError(
                    f"{where}: activity {activity!r} is not declared by this plugin")
        if kind == "field_editor" and not entry.get("field"):
            raise ManifestError(f"{where}: a field_editor needs the field it edits")
        out.append(Surface(kind=kind, activity=activity, view=entry.get("view"),
                           field=entry.get("field")))
    return tuple(out)


def _fields(raw: list, plugin_id: str) -> tuple[F.FieldDef, ...]:
    out = []
    for n, entry in enumerate(raw, start=1):
        where = f"{plugin_id}: [[fields]] #{n}"
        if not isinstance(entry, dict):
            raise ManifestError(f"{where}: expected a table")
        key = _require(entry, "key", where)
        target = _require(entry, "on", where)
        try:
            out.append(F.FieldDef(
                key=key, target=target, type=entry.get("type", "text"),
                choices=tuple(entry.get("values", ())),
                label_key=f"field.{key}",
                rss_tag=entry.get("rss"), id3_frame=entry.get("id3"),
                owner=plugin_id, shared=bool(entry.get("shared", False))))
        except ValueError as exc:
            raise ManifestError(f"{where}: {exc}") from exc
    return tuple(out)


def parse(text: str, *, directory: str = "", bundled: bool = False,
          translate=None) -> Manifest:
    """Parse the contents of a ``plugin.toml``.

    *translate* resolves the plugin's own strings; it defaults to returning the
    key, which is what the tests and a plugin with no catalogue yet want.
    """
    translate = translate or (lambda key: key)
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ManifestError(f"{MANIFEST_NAME} is not valid TOML: {exc}") from exc

    if "plugin" not in raw:
        raise ManifestError(f"{MANIFEST_NAME}: missing the [plugin] table")
    info = raw["plugin"]
    plugin_id = _require(info, "id", "[plugin]")
    if not plugin_id.replace("_", "").isalnum() or not plugin_id.islower():
        raise ManifestError(
            f"[plugin]: id {plugin_id!r} should be lowercase letters, digits "
            f"and underscores — it is also the folder name")

    api = str(_require(info, "api", f"{plugin_id}: [plugin]"))
    if api != API_VERSION:
        raise ManifestError(
            f"{plugin_id}: written for plugin API {api}, this Podlibre speaks "
            f"{API_VERSION}")

    activities = _activities(raw.get("activities", []), plugin_id, translate)
    manifest = Manifest(
        id=plugin_id,
        name=_require(info, "name", f"{plugin_id}: [plugin]"),
        version=str(_require(info, "version", f"{plugin_id}: [plugin]")),
        api=api,
        description=info.get("description", ""),
        homepage=info.get("homepage", ""),
        permissions=_permissions(raw.get("permissions", {}),
                                 f"{plugin_id}: [permissions]"),
        activities=activities,
        surfaces=_surfaces(raw.get("surfaces", []), plugin_id,
                           {a.id for a in activities}),
        fields=_fields(raw.get("fields", []), plugin_id),
        commands=tuple(c["id"] for c in raw.get("commands", []) if "id" in c),
        directory=directory,
        bundled=bundled,
    )
    manifest.check()
    return manifest


def load(directory: str, *, bundled: bool = False, translate=None) -> Manifest:
    """Read the manifest of the plugin in *directory*."""
    path = os.path.join(directory, MANIFEST_NAME)
    try:
        with open(path, "rb") as handle:
            text = handle.read().decode("utf-8")
    except FileNotFoundError:
        raise ManifestError(f"{directory} holds no {MANIFEST_NAME}") from None
    return parse(text, directory=os.path.abspath(directory), bundled=bundled,
                 translate=translate)
