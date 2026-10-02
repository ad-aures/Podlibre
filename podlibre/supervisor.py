"""
The supervisor's side of a plugin: start it, call it, answer it, kill it.

Everything a plugin asks for arrives here as a request, and here is where the
capability gate decides. The plugin holds a pipe and nothing else, so there is
no route around this file — which is the difference between permissions that are
enforced and permissions that are documented.

Killing is two steps, in this order: set the task's cancelled flag and wait a
moment, so a worker that checks can stop between two files and leave the show
consistent; then terminate, then kill. A plugin that ignores the flag still dies,
at the cost of whatever it had not written.
"""
from __future__ import annotations

import os
import subprocess
import sys

from . import capabilities as C
from . import fields as F
from . import ipc
from .manifest import load
from .tasks import TaskRegistry


#: The argument a frozen Podlibre recognises as "be a plugin host, not a window".
HOST_FLAG = "--plugin-host"


def host_command(python: str, directory: str) -> list[str]:
    """How to start a worker, from source and from a frozen build.

    Running from source there is a Python to run `-m podlibre.host` with. In a
    one-file build there is not: sys.executable *is* Podlibre, and handing it
    `-m` would open a second window. So the executable re-runs itself with a
    flag its own entry point looks for before it builds anything.
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, HOST_FLAG, directory]
    return [python, "-m", "podlibre.host", directory]


class PluginProcess:
    """One plugin, in one process, for as long as it is active."""

    #: How long a worker is given to notice a cancellation before being killed.
    GRACE = 2.0

    def __init__(self, directory: str, *, gate: C.Gate | None = None,
                 grant: C.Grant | None = None, show=None, episode_id=None,
                 tasks: TaskRegistry | None = None, translate=None,
                 python: str | None = None, bundled: bool = False,
                 manifest=None):
        self.directory = os.path.abspath(directory)
        # Whoever is starting this plugin has usually read its manifest already,
        # to decide what to ask the user. Reading it again is a second file read
        # and a second full validation for nothing.
        self.manifest = manifest or load(self.directory, bundled=bundled)
        self.gate = gate or C.default_gate()
        self.grant = grant or C.Grant.everything_asked(self.manifest)
        self.show = show
        self.episode_id = episode_id
        self.tasks = tasks or TaskRegistry()
        self.translate = translate or (lambda key, **kw: key)
        self.python = python or sys.executable
        self.process: subprocess.Popen | None = None
        self.connection: ipc.Connection | None = None
        self.log: list[tuple[str, str]] = []
        self._stderr: str | None = None
        self._ctx = None
        self._my_tasks: set[int] = set()

    # -- life --------------------------------------------------------------
    def start(self) -> dict:
        """Spawn the worker and load the plugin in it. Returns what it found."""
        self.gate.check_installable(self.manifest)
        env = dict(os.environ)
        # The worker imports podlibre from wherever this one did.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = os.pathsep.join(
            [root] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))

        self.process = subprocess.Popen(
            host_command(self.python, self.directory),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=env, bufsize=1)
        self.connection = ipc.Connection(
            self.process.stdout, self.process.stdin,
            handler=self._answer, on_notify=self._notified,
            name=self.manifest.id)
        self._ctx = self.gate.context_for(
            self.manifest, self.grant, show=self.show,
            episode_id=self.episode_id, translate=self.translate)
        return self.connection.request("load")

    def call(self, command: str, **args):
        """Run one of the plugin's commands and wait for its answer."""
        if self.connection is None:
            raise RuntimeError(f"{self.manifest.id} was never started")
        return self.connection.request("call", {"command": command, "args": args})

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def stop(self, *, grace: float | None = None) -> None:
        """Ask the plugin's tasks to stop, then end the process regardless."""
        for task_id in list(self._my_tasks):
            try:
                self.tasks.cancel(task_id)
            except KeyError:
                pass
        if self.process is None:
            return
        try:
            self.process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.process.wait(timeout=self.GRACE if grace is None else grace)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self._drain_and_close()
        self._finish_my_tasks("the plugin was stopped")

    def _drain_and_close(self) -> None:
        """Keep what the worker said on stderr, then let go of every pipe.

        A leaked pipe is three file descriptors per plugin, which is invisible
        with one plugin and fatal with a hundred.
        """
        if self.process is None:
            return
        if self.process.stderr is not None and self._stderr is None:
            try:
                self._stderr = self.process.stderr.read() or ""
            except (OSError, ValueError):
                self._stderr = ""
        for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
            try:
                if pipe is not None:
                    pipe.close()
            except (OSError, ValueError):
                pass

    def __enter__(self) -> "PluginProcess":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    # -- answering the plugin ---------------------------------------------
    def _answer(self, method: str, params: dict):
        namespace, _, name = method.partition(".")
        route = {
            "t": self._translate,
            "net": self._net,
            "files": self._files,
            "show": self._show,
            "episode": self._episode,
            "task": self._task,
        }.get(namespace)
        if route is None:
            raise ipc.ProtocolError(f"the supervisor answers no {method!r}")
        return route(name, params)

    def _translate(self, _name: str, params: dict) -> str:
        return self.translate(params.get("key", ""), **(params.get("args") or {}))

    def _net(self, name: str, params: dict):
        net = getattr(self._ctx, "net", None)
        if net is None:
            raise C.Denied(self.manifest.id, C.NETWORK, "it was not granted")
        url = params.pop("url", "")
        if name == "download":
            return self._download(net, url, params.get("to", ""))
        response = getattr(net, name)(url, **params)
        # A Response does not cross a pipe; what a plugin needs of one does.
        return {"status": getattr(response, "status_code", 200),
                "text": getattr(response, "text", str(response)),
                "headers": dict(getattr(response, "headers", {}) or {})}

    def _download(self, net, url: str, to: str) -> dict:
        """Fetch a file straight to disk, both ends checked, nothing in between.

        An episode's audio is tens of megabytes; sending it through the pipe so
        a plugin can hand it back would double the memory and halve the speed for
        no gain. The plugin names a URL and a path, the gate checks the host and
        the path, and the bytes never leave this process.
        """
        files = getattr(self._ctx, "files", None)
        if files is None:
            raise C.Denied(self.manifest.id, C.FILES,
                           "downloading needs somewhere to put the file")
        destination = files.path(to)          # refuses anything outside the root
        response = net.get(url, stream=True)
        written = 0
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "wb") as handle:
            for chunk in getattr(response, "iter_content", lambda **_: [])(
                    chunk_size=1 << 16):
                if chunk:
                    handle.write(chunk)
                    written += len(chunk)
            if written == 0:                  # a transport with no streaming
                body = getattr(response, "content", b"")
                handle.write(body)
                written = len(body)
        return {"path": to, "bytes": written,
                "status": getattr(response, "status_code", 200)}

    def _files(self, name: str, params: dict):
        files = getattr(self._ctx, "files", None)
        if files is None:
            raise C.Denied(self.manifest.id, C.FILES, "it was not granted")
        return getattr(files, name)(**params)

    def _show(self, name: str, params: dict):
        if self.show is None:
            raise RuntimeError(f"{self.manifest.id}: no show is open")
        if name == "episodes":
            return [{"id": e.id, "slug": e.slug, "title": e.title,
                     "directory": e.directory} for e in self.show.episodes()]
        if name == "add_episode":
            episode = self.show.add_episode(params.get("title", ""))
            return {"id": episode.id, "slug": episode.slug,
                    "title": episode.title, "directory": episode.directory}
        if name == "field":
            return self.show.show_field(params["key"])
        if name == "set_field":
            self.show.set_show_field(params["key"], params.get("value"))
            return None
        if name == "set_fields":
            self.show.set_fields(F.SHOW, 1, params.get("values") or {})
            return None
        raise ipc.ProtocolError(f"the show answers no {name!r}")

    def _episode(self, name: str, params: dict):
        episode_id = params.pop("episode_id", None) or self.episode_id
        if self.show is None or episode_id is None:
            raise RuntimeError(f"{self.manifest.id}: no episode is open")
        if name == "field":
            return self.show.field(F.EPISODE, episode_id, params["key"])
        if name == "set_field":
            self.show.set_field(F.EPISODE, episode_id, params["key"],
                                params.get("value"))
            return None
        if name == "set_fields":
            self.show.set_fields(F.EPISODE, episode_id,
                                 params.get("values") or {})
            return None
        if name == "fields":
            return self.show.all_fields(F.EPISODE, episode_id)
        raise ipc.ProtocolError(f"an episode answers no {name!r}")

    def _task(self, name: str, params: dict):
        if name == "start":
            task = self.tasks.start(params.get("title", ""),
                                    params.get("total"), owner=self.manifest.id)
            self._my_tasks.add(task.id)
            return task.id
        if name == "cancelled":
            return self.tasks.get(params["id"]).cancelled
        if name == "finish":
            self.tasks.finish(params["id"], params.get("error"))
            self._my_tasks.discard(params["id"])
            return None
        raise ipc.ProtocolError(f"a task answers no {name!r}")

    # -- notifications -----------------------------------------------------
    def _notified(self, method: str, params: dict) -> None:
        if method == "task.progress":
            try:
                self.tasks.progress(params["id"], params.get("done", 0),
                                    params.get("note", ""))
            except KeyError:
                pass          # a task the user already cleared; not worth a crash
        elif method in ("log", "notify"):
            self.log.append((method, params.get("text") or params.get("message", "")))

    def _finish_my_tasks(self, reason: str) -> None:
        for task_id in list(self._my_tasks):
            try:
                self.tasks.finish(task_id, reason)
            except KeyError:
                pass
        self._my_tasks.clear()

    def stderr(self) -> str:
        """Whatever the worker wrote to stderr — a traceback, usually.

        Read once and kept, so it survives the pipes being closed and can still
        be shown in the plugin list after the plugin has gone.
        """
        if self._stderr is not None:
            return self._stderr
        if self.process is None or self.process.stderr is None:
            return ""
        try:
            self._stderr = self.process.stderr.read() or ""
        except (OSError, ValueError):
            self._stderr = ""
        return self._stderr
