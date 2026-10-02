"""
The capability gate: what a plugin is allowed to reach.

A plugin's manifest asks, the user grants, and this module enforces. The shape of
the enforcement matters as much as the fact of it: a plugin's context has **no
attribute** for a capability it was not given, so the mistake surfaces the first
time the plugin runs — ``AttributeError: no 'net'`` with a sentence explaining
why — rather than silently in somebody's installation months later.

What this is, and is not
------------------------
Running a plugin in its own process stops it hanging the window, confines a
crash, and lets the user kill it. Permissions make what it reaches visible and
revocable, and confine its file access to one folder.

It is **not** a security sandbox. A plugin is Python running as the user, and a
determined one can ignore all of this. Calling the gate a guardrail rather than a
jail is the honest description; what it reliably prevents is accident and
overreach, not malice. Podlibre shows where a plugin came from so that trust
stays the user's decision.

Providers
---------
A capability is supplied by a *provider* — an object this module hands to the
plugin. Podlibre registers the providers it has. A manifest asking for one that
this build does not supply is refused at install time with a message saying so,
rather than being granted something that does not work.
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from urllib.parse import urlparse

from .manifest import Manifest, Permissions

#: Capability names, as a manifest spells them.
FILES = "files"
NETWORK = "network"
LLM_LOCAL = "llm.local"
LLM_REMOTE = "llm.remote"
TRANSCRIPTION = "transcription"
AUDIO = "audio"
NATIVE = "native"

@dataclass(frozen=True)
class Capability:
    """One thing a plugin may ask for.

    A row rather than a constant plus an ``if`` in six modules: before this, a
    seventh capability meant editing the permissions dataclass, the context's
    attribute lookup in two processes, the consent record, the manifest reader
    and the permission dialog, and forgetting one of them was silent.

    :param name: what a manifest and the user's consent record call it.
    :param field: the attribute on :class:`Permissions` that holds the request.
    :param attribute: what it is called on a plugin's ``ctx``. ``None`` for a
        capability that is not something a plugin calls.
    :param consent: whether the user is asked. ``native`` is not: it is settled
        by whether the plugin ships with Podlibre.
    """

    name: str
    field: str
    attribute: str | None = None
    consent: bool = True
    #: Optionally refines the hint from what the plugin actually declared,
    #: as a ``(translation key, arguments)`` pair. This module stays free of
    #: i18n and of Qt: whoever is drawing the dialog does the wording.
    detail: object = None

    @property
    def title_key(self) -> str:
        return f"capability.{self.name}.title"

    @property
    def hint_key(self) -> str:
        return f"capability.{self.name}.hint"


def _network_detail(permissions) -> tuple[str, dict]:
    """Which hosts, named, because "the network" is not a thing to agree to."""
    hosts = ", ".join(permissions.network)
    if not hosts or hosts == "*":
        return ("capability.network.any_host", {})
    return ("capability.network.only_hosts", {"hosts": hosts})


#: Every capability, in the order the user is shown them.
CAPABILITIES: tuple[Capability, ...] = (
    Capability(FILES, "files", "files"),
    Capability(NETWORK, "network", "net", detail=_network_detail),
    Capability(LLM_LOCAL, "llm_local", "llm"),
    Capability(LLM_REMOTE, "llm_remote", "llm"),
    Capability(TRANSCRIPTION, "transcription", "transcribe"),
    Capability(AUDIO, "audio", "audio"),
    Capability(NATIVE, "native", None, consent=False),
)

BY_NAME = {c.name: c for c in CAPABILITIES}

#: The attribute each capability takes on a plugin's context.
ATTRIBUTES = {c.name: c.attribute for c in CAPABILITIES if c.attribute}


def needs_consent(name: str) -> bool:
    """Whether the user is asked about this one."""
    capability = BY_NAME.get(name)
    return capability.consent if capability else True


class Denied(Exception):
    """A plugin reached for something it was not granted, or outside its bounds.

    Carries the plugin and the capability so the message a user eventually sees
    can say which extension misbehaved.
    """

    def __init__(self, plugin: str, capability: str, detail: str = ""):
        self.plugin, self.capability = plugin, capability
        message = f"{plugin} is not allowed to use {capability}"
        super().__init__(f"{message}: {detail}" if detail else message)


class NotProvided(Exception):
    """The capability exists in the manifest but not in this build."""


@dataclass(frozen=True)
class Grant:
    """What the user actually allowed, which is never more than was asked for.

    Created from a manifest and the user's answer. Keeping the two apart matters:
    a plugin that asks for the network and is refused must still load and still
    work as far as it can, rather than failing to install.
    """

    plugin: str
    asked: Permissions
    allowed: frozenset[str] = frozenset()
    #: A ceiling in euros on what ``llm.remote`` may spend per month, or ``None``.
    monthly_limit: float | None = None

    @classmethod
    def everything_asked(cls, manifest: Manifest, **kw) -> "Grant":
        """Grant exactly what the manifest asked for — the usual case once the
        user has said yes to the permission dialog."""
        return cls(plugin=manifest.id, asked=manifest.permissions,
                   allowed=frozenset(manifest.permissions.names), **kw)

    @classmethod
    def nothing(cls, manifest: Manifest) -> "Grant":
        """Granted nothing: the plugin loads, and can do only what needs no one's
        permission."""
        return cls(plugin=manifest.id, asked=manifest.permissions)

    def has(self, capability: str) -> bool:
        return capability in self.allowed

    def without(self, capability: str) -> "Grant":
        """The same grant with one capability revoked, as the user may do later."""
        return Grant(self.plugin, self.asked, self.allowed - {capability},
                     self.monthly_limit)


class Files:
    """Read and write under one folder, and nowhere else.

    Confinement is checked on the *resolved* path, so neither ``..`` nor a
    symlink planted inside the folder gets out. Paths a plugin passes are always
    relative to its root; an absolute one is refused rather than quietly
    reinterpreted, because a plugin that thinks in absolute paths has
    misunderstood where it lives.
    """

    def __init__(self, plugin: str, root: str):
        self.plugin = plugin
        self.root = os.path.realpath(root)

    def _resolve(self, relative: str) -> str:
        if os.path.isabs(relative):
            raise Denied(self.plugin, FILES,
                         f"{relative!r} is absolute; paths are relative to the "
                         f"folder you were given")
        full = os.path.realpath(os.path.join(self.root, relative))
        if full != self.root and not full.startswith(self.root + os.sep):
            raise Denied(self.plugin, FILES,
                         f"{relative!r} resolves outside the folder you were given")
        return full

    def path(self, relative: str) -> str:
        """The absolute path of *relative*, checked. For handing to a decoder."""
        return self._resolve(relative)

    def read_bytes(self, relative: str) -> bytes:
        with open(self._resolve(relative), "rb") as handle:
            return handle.read()

    def read_text(self, relative: str, encoding: str = "utf-8") -> str:
        return self.read_bytes(relative).decode(encoding)

    def write_bytes(self, relative: str, data: bytes) -> None:
        full = self._resolve(relative)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(data)

    def write_text(self, relative: str, text: str, encoding: str = "utf-8") -> None:
        self.write_bytes(relative, text.encode(encoding))

    def listdir(self, relative: str = ".") -> list[str]:
        return sorted(os.listdir(self._resolve(relative)))

    def exists(self, relative: str) -> bool:
        try:
            return os.path.exists(self._resolve(relative))
        except Denied:
            return False


class Net:
    """HTTP, to the hosts the manifest named and no others.

    The plugin never holds the client. It asks for a URL; the gate checks the
    host against what was declared and makes the call. A publisher that named
    ``api.castopod.org`` can be held to it, and the user can see at a glance that
    it is not phoning somewhere else.
    """

    def __init__(self, plugin: str, hosts: tuple[str, ...], transport=None):
        self.plugin = plugin
        self.hosts = tuple(hosts)
        #: Injected so the gate is testable without a network. Podlibre passes a
        #: real session; the tests pass something that records calls.
        self._transport = transport

    def allows(self, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        if not host:
            return False
        return any(pattern == "*" or fnmatch.fnmatch(host, pattern.lower())
                   for pattern in self.hosts)

    def _check(self, url: str) -> str:
        scheme = urlparse(url).scheme
        if scheme not in ("http", "https"):
            raise Denied(self.plugin, NETWORK,
                         f"{scheme or 'that'} is not a scheme this gate speaks")
        if not self.allows(url):
            raise Denied(self.plugin, NETWORK,
                         f"{urlparse(url).hostname!r} is not among the hosts it "
                         f"declared ({', '.join(self.hosts)})")
        return url

    def _session(self):
        if self._transport is None:
            import requests          # deferred: nothing imports it until used
            self._transport = requests.Session()
        return self._transport

    def get(self, url: str, **kw):
        return self._session().get(self._check(url), timeout=kw.pop("timeout", 30), **kw)

    def post(self, url: str, **kw):
        return self._session().post(self._check(url), timeout=kw.pop("timeout", 30), **kw)


class PluginContext:
    """What a plugin's functions are handed as ``ctx``.

    Built per call by :meth:`Gate.context_for`. Capabilities appear as attributes
    only where they were granted; everything else about the context — the open
    show, the episode in hand, translation — is always there and needs no
    permission.
    """

    def __init__(self, plugin: str, *, show=None, episode_id=None,
                 translate=None, capabilities: dict | None = None,
                 grant: Grant | None = None):
        self.plugin = plugin
        self.show = show
        self.episode_id = episode_id
        self._translate = translate or (lambda key, **kw: key)
        self._grant = grant
        for attribute, provider in (capabilities or {}).items():
            setattr(self, attribute, provider)

    def t(self, key: str, **kw) -> str:
        """A string from this plugin's own catalogue."""
        return self._translate(key, **kw)

    def __getattr__(self, name: str):
        """Explain an absent capability instead of saying ``AttributeError``.

        Only reached when normal lookup failed, so it costs nothing in the
        ordinary case and turns the commonest plugin-authoring mistake into a
        sentence that says what to do about it.
        """
        capability = next((c for c, a in ATTRIBUTES.items() if a == name), None)
        if capability is None:
            raise AttributeError(name)
        grant = object.__getattribute__(self, "_grant")
        plugin = object.__getattribute__(self, "plugin")
        raise AttributeError(absent_capability(plugin, name, capability,
                                               grant.asked.names if grant else ()))


def absent_capability(plugin: str, attribute: str, capability: str,
                      asked=()) -> str:
    """Why ``ctx.<attribute>`` is not there, said the same way in both processes.

    The two cases read differently on purpose: one is a line missing from the
    manifest, the other is the user having said no.
    """
    if capability in asked:
        return (f"{plugin} asked for {capability!r} but the user has not "
                f"granted it, so ctx.{attribute} does not exist")
    return (f"{plugin} has no ctx.{attribute}: add {capability!r} to "
            f"[permissions] in plugin.toml and the user will be asked")


class Gate:
    """Builds a plugin's context from what it was granted.

    Providers are supplied by Podlibre: a factory per capability, called with the
    grant and the context's surroundings. A capability nobody registered is
    refused at install time rather than granted and broken.
    """

    def __init__(self, providers: dict | None = None):
        self.providers = dict(providers or {})

    def register(self, capability: str, factory) -> None:
        self.providers[capability] = factory

    def unsupported(self, manifest: Manifest) -> tuple[str, ...]:
        """Capabilities this manifest asks for that this build cannot supply."""
        return tuple(c for c in manifest.permissions.names
                     if needs_consent(c) and c not in self.providers)

    def check_installable(self, manifest: Manifest) -> None:
        missing = self.unsupported(manifest)
        if missing:
            raise NotProvided(
                f"{manifest.id} needs {', '.join(missing)}, which this build of "
                f"Podlibre does not provide")

    def context_for(self, manifest: Manifest, grant: Grant, *, show=None,
                    episode_id=None, translate=None) -> PluginContext:
        capabilities = {}
        for capability in manifest.permissions.names:
            if not needs_consent(capability) or not grant.has(capability):
                continue
            factory = self.providers.get(capability)
            if factory is None:
                continue        # check_installable has already said so, loudly
            provider = factory(grant=grant, show=show, episode_id=episode_id)
            if provider is not None:
                capabilities[ATTRIBUTES[capability]] = provider
        return PluginContext(manifest.id, show=show, episode_id=episode_id,
                             translate=translate, capabilities=capabilities,
                             grant=grant)


# -- the providers Podlibre supplies today -----------------------------------
def files_provider(*, grant: Grant, show=None, episode_id=None, **_):
    """``ctx.files``, rooted at whichever folder the manifest narrowed to."""
    if show is None:
        return None
    scopes = grant.asked.files
    root = show.directory
    if "episode" in scopes and "show" not in scopes:
        if episode_id is None:
            return None
        root = os.path.join(show.directory, show.episode(episode_id).directory)
    return Files(grant.plugin, root)


def network_provider(*, grant: Grant, transport=None, **_):
    """``ctx.net``, held to the hosts the manifest declared."""
    return Net(grant.plugin, grant.asked.network, transport=transport)


def default_gate(*, transport=None) -> Gate:
    """The capabilities this build can actually supply.

    Files and the network. Models, transcription and audio arrive with the
    milestones that fund them; until then a manifest asking for one is refused at
    install with a message saying which, which is better than a plugin that
    installs and then does nothing.
    """
    return Gate({
        FILES: files_provider,
        NETWORK: lambda **kw: network_provider(transport=transport, **kw),
    })
