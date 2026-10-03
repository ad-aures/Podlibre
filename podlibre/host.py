"""
The worker process that holds one plugin.

Started by the supervisor as ``python -m podlibre.host <plugin folder>``. It
loads the plugin, answers calls on stdin and stdout, and that is all it does.

Three things follow from a plugin living here rather than in the window:

* **It cannot freeze Podlibre.** A plugin that loops forever loops in this
  process. The window is not waiting on it.
* **It can be killed.** There is no cleanup to coordinate, no lock to release:
  the supervisor sends a signal and the process is gone.
* **It cannot hold anything of Podlibre's.** The show, the network, the models:
  each is a request back to the supervisor, which is where permission is
  checked. A plugin cannot reach past the gate because it has nothing to reach
  with.

Anything the plugin prints is captured and forwarded as a log notification.
Standard output belongs to the protocol here, and a stray ``print`` in a plugin
would otherwise corrupt the stream — an exceptionally confusing failure, and one
every plugin author would hit once.
"""
from __future__ import annotations

import importlib.util
import io
import os
import sys
import traceback

from . import capabilities as C
from . import ipc, plugin as plugin_api, streams
from .manifest import MANIFEST_NAME, ManifestError, load


class _Forward(io.TextIOBase):
    """Stands in for stdout so a plugin's prints reach the log, not the wire."""

    def __init__(self, connection: ipc.Connection, stream: str):
        self._connection, self._stream = connection, stream

    def write(self, text: str) -> int:
        if text.strip():
            self._connection.notify("log", {"stream": self._stream,
                                            "text": text.rstrip("\n")})
        return len(text)

    def writable(self) -> bool:
        return True


class Host:
    """Loads a plugin and answers the supervisor's calls."""

    def __init__(self, directory: str, connection: ipc.Connection):
        self.directory = os.path.abspath(directory)
        self.connection = connection
        self.manifest = None
        self.module = None

    # -- loading -----------------------------------------------------------
    def load(self) -> dict:
        """Read the manifest, import the module, and report what was found."""
        self.manifest = load(self.directory)
        self.connection.name = self.manifest.id

        entry = os.path.join(self.directory, "plugin.py")
        if not os.path.isfile(entry):
            raise ManifestError(
                f"{self.manifest.id}: {MANIFEST_NAME} is here but plugin.py is "
                f"not — a plugin needs both")

        plugin_api.reset()
        spec = importlib.util.spec_from_file_location(
            f"podlibre_plugin_{self.manifest.id}", entry)
        module = importlib.util.module_from_spec(spec)
        # Importable as a package, so a plugin can split itself across files.
        sys.path.insert(0, self.directory)
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(self.directory)
        self.module = module

        return {
            "id": self.manifest.id,
            "name": self.manifest.name,
            "version": self.manifest.version,
            "commands": sorted(plugin_api.registered()),
            "activities": [a.id for a in self.manifest.activities],
            "fields": [f.key for f in self.manifest.fields],
            "permissions": list(self.manifest.permissions.names),
        }

    # -- answering ---------------------------------------------------------
    def handle(self, method: str, params: dict):
        if method == "load":
            return self.load()
        if method == "describe":
            return {"commands": sorted(plugin_api.registered())}
        if method == "call":
            return self.call(params.get("command", ""), params.get("args") or {})
        if method == "ping":
            return "pong"
        raise ipc.ProtocolError(f"a plugin host does not answer {method!r}")

    def call(self, command_id: str, args: dict):
        function = plugin_api.lookup(command_id)
        ctx = RemoteContext(self.connection, self.manifest)
        return function(ctx, **_wanted(function, args))


def _wanted(function, args: dict) -> dict:
    """The arguments *function* actually takes, out of everything offered.

    A screen hands over every field on it, and a command usually wants two of
    them. Passing the lot would mean adding a field to a view breaks a command
    that never asked for it, which is a trap for a plugin author who would
    reasonably expect those two files to be independent.

    A function taking **kwargs gets everything; a missing *required* argument
    still fails, loudly, because that is a real mistake.
    """
    import inspect

    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        return args
    parameters = signature.parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return args
    return {k: v for k, v in args.items() if k in parameters}


class RemoteContext:
    """The ``ctx`` a plugin's functions receive, on this side of the line.

    Every attribute is a stub that turns a call into a request to the supervisor,
    where the capability gate decides. A plugin holding this object holds nothing
    but a pipe.
    """

    def __init__(self, connection: ipc.Connection, manifest):
        self._connection = connection
        self.plugin = manifest.id
        self._manifest = manifest
        # Stubs for whatever the manifest asked for. Whether the user actually
        # granted it is the supervisor's to decide: it refuses the call, with a
        # better message than this side could give.
        asked = set(manifest.permissions.names)
        for capability in C.CAPABILITIES:
            if capability.name not in asked or not capability.attribute:
                continue
            setattr(self, capability.attribute,
                    _Net(connection) if capability.name == C.NETWORK
                    else _Remote(connection, capability.attribute))
        self.show = _Remote(connection, "show")
        self.episode = _Remote(connection, "episode")

    def t(self, key: str, **kw) -> str:
        return self._connection.request("t", {"key": key, "args": kw})

    def notify(self, message: str) -> None:
        self._connection.notify("notify", {"message": message})

    def task(self, title: str, total: int | None = None):
        return _Task(self._connection, title, total)

    def __getattr__(self, name: str):
        capability = next((c for c, a in C.ATTRIBUTES.items() if a == name), None)
        if capability is None:
            raise AttributeError(name)
        asked = object.__getattribute__(self, "_manifest").permissions.names
        raise AttributeError(
            C.absent_capability(self.plugin, name, capability, asked))


class _Remote:
    """Turns ``ctx.show.add_episode(title=…)`` into one request."""

    def __init__(self, connection: ipc.Connection, namespace: str):
        self._connection, self._namespace = connection, namespace

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(**kw):
            return self._connection.request(
                f"{self._namespace}.{name}", kw)
        call.__name__ = f"{self._namespace}.{name}"
        return call


class _Response:
    """What a plugin gets back from a request.

    A real response object does not cross a pipe, and most of one is of no use
    to a plugin anyway. This is the part that is: the status, the body, and the
    headers.
    """

    def __init__(self, raw: dict):
        self.status = raw.get("status", 0)
        self.text = raw.get("text", "")
        self.headers = raw.get("headers", {})

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class _Net:
    """``ctx.net``. The supervisor makes the call; this only asks for it."""

    def __init__(self, connection: ipc.Connection):
        self._connection = connection

    def get(self, url: str, **kw) -> _Response:
        return _Response(self._connection.request("net.get", {"url": url, **kw}))

    def post(self, url: str, **kw) -> _Response:
        return _Response(self._connection.request("net.post", {"url": url, **kw}))

    def download(self, url: str, to: str) -> dict:
        """Fetch *url* into *to*, a path inside the folder you were given.

        The bytes never come through this process: the supervisor checks the
        host and the path, then writes the file itself. Returns how much landed.
        """
        return self._connection.request("net.download", {"url": url, "to": to})


class _Task:
    """A unit of slow work, visible in the Tasks screen and cancellable there.

    ``cancelled`` is read from the supervisor, so a loop that checks it notices
    the user pressing Stop. A plugin that never checks is killed instead, which
    works but loses whatever it had not written.
    """

    def __init__(self, connection: ipc.Connection, title: str, total: int | None):
        self._connection, self._title, self._total = connection, title, total
        self.id = None

    def __enter__(self) -> "_Task":
        self.id = self._connection.request(
            "task.start", {"title": self._title, "total": self._total})
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._connection.request("task.finish", {
            "id": self.id,
            "error": None if exc is None else f"{type(exc).__name__}: {exc}"})
        return False

    def step(self, done: int, note: str = "") -> None:
        self._connection.notify("task.progress",
                                {"id": self.id, "done": done, "note": note})

    @property
    def cancelled(self) -> bool:
        return bool(self._connection.request("task.cancelled", {"id": self.id}))


def main(argv: list[str] | None = None) -> int:
    # Stdout is the protocol, so it has to exist before anything else happens.
    streams.ensure()
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: python -m podlibre.host <plugin folder>", file=sys.stderr)
        return 2

    real_stdout = sys.stdout
    connection = ipc.Connection(sys.stdin, real_stdout, name=os.path.basename(argv[0]))
    host = Host(argv[0], connection)
    connection._handler = host.handle            # noqa: SLF001

    # From here, stdout is the protocol. Give the plugin somewhere safe to print.
    sys.stdout = _Forward(connection, "stdout")
    try:
        connection.serve()
    except ipc.Closed:
        pass
    except Exception:                            # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        return 1
    finally:
        sys.stdout = real_stdout
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
