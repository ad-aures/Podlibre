"""
Calling a plugin without the window waiting for it.

A plugin's call is a blocking read on a pipe. Doing that on the thread that
draws is the one mistake that would undo the whole architecture: the plugin
would be in its own process, properly isolated, and the window would still
freeze while it thought.

So each plugin gets a thread here whose only job is to wait. It runs no plugin
code — the plugin is in another process entirely — it waits on a pipe and hands
back what arrives. One thread per plugin, with a queue, because a connection
carries one conversation at a time and calls must not overtake each other.

Results come back as Qt signals, which cross threads safely, so nothing in the
window needs a lock.
"""
from __future__ import annotations

import queue
import threading

from PySide6.QtCore import QObject, Signal

from ..supervisor import PluginProcess

#: Put on the queue to end the thread.
_STOP = object()


class PluginRunner(QObject):
    """One plugin, called from the window without the window waiting.

    ``started`` fires when the plugin has loaded, with what it declared.
    ``finished`` and ``failed`` carry the command id, so a screen can tell which
    of several answers has arrived.
    """

    started = Signal(dict)
    finished = Signal(str, object)
    failed = Signal(str, str)
    progressed = Signal(int, int, object, str)      # done, total, task id, note
    said = Signal(str)

    def __init__(self, directory: str, *, bundled: bool = False, parent=None,
                 **process_kw):
        super().__init__(parent)
        self.directory = directory
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._process_kw = dict(process_kw, bundled=bundled)
        self.process: PluginProcess | None = None

    # -- life --------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"plugin:{self.directory}")
        self._thread.start()

    def call(self, command: str, **args) -> None:
        """Ask, and return immediately. The answer arrives as a signal."""
        self._queue.put((command, args))

    def stop(self) -> None:
        self._queue.put(_STOP)
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        if self.process is not None:
            self.process.stop()
            self.process = None

    # -- the waiting thread ------------------------------------------------
    def _run(self) -> None:
        try:
            self.process = PluginProcess(self.directory, **self._process_kw)
            self.process.tasks.listen(self._task_changed)
            self.started.emit(self.process.start())
        except Exception as exc:                                # noqa: BLE001
            self.failed.emit("load", f"{type(exc).__name__}: {exc}")
            return

        while True:
            job = self._queue.get()
            if job is _STOP:
                return
            command, args = job
            try:
                result = self.process.call(command, **args)
            except Exception as exc:                            # noqa: BLE001
                self.failed.emit(command, str(exc))
            else:
                self.finished.emit(command, result)
            finally:
                self._drain_log()

    def _task_changed(self, task) -> None:
        self.progressed.emit(task.done, task.total or 0, task.id, task.note or task.title)

    def _drain_log(self) -> None:
        if self.process is None:
            return
        while self.process.log:
            _kind, text = self.process.log.pop(0)
            self.said.emit(text)
