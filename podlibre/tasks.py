"""
The task registry: everything slow, where the user can see and stop it.

A task is anything that might take longer than a frame — fetching a feed,
transcribing, mixing down, exporting. It has an id, a title, progress, and a
cancelled flag the worker doing it is expected to check. The Tasks screen is
this registry drawn.

Cancelling is cooperative first and brutal second. Setting the flag lets a
worker stop between two files, finishing what it started and leaving the show
consistent; killing the process works on a worker that never checks, at the cost
of whatever it had not written. The supervisor does the first, waits, then does
the second.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

RUNNING = "running"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"


@dataclass
class Task:
    id: int
    title: str
    owner: str = ""
    total: int | None = None
    done: int = 0
    note: str = ""
    state: str = RUNNING
    error: str | None = None
    started_at: float = field(default_factory=time.monotonic)
    #: Set when the user asks it to stop. The worker doing the task is expected
    #: to notice; one that does not is killed instead.
    cancelled: bool = False

    @property
    def fraction(self) -> float | None:
        if not self.total:
            return None
        return max(0.0, min(1.0, self.done / self.total))

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started_at


class TaskRegistry:
    """Every task, running or lately finished.

    *on_change* is called whenever anything moves, so the window can redraw
    without polling. It is called in the supervisor, never in the UI thread; the
    window's own listener is responsible for getting back to its thread.
    """

    def __init__(self, on_change=None, keep: int = 20):
        self._tasks: dict[int, Task] = {}
        self._ids = itertools.count(1)
        self._listeners = [on_change] if on_change else []
        self._keep = keep

    def listen(self, callback) -> None:
        """Be told when anything moves.

        A list rather than one slot: every running plugin watches the same
        registry, and with a single slot each new plugin silently replaced the
        last one's listener and only the newest reported progress.
        """
        self._listeners.append(callback)

    def start(self, title: str, total: int | None = None, owner: str = "") -> Task:
        task = Task(id=next(self._ids), title=title, total=total, owner=owner)
        self._tasks[task.id] = task
        self._changed(task)
        return task

    def get(self, task_id: int) -> Task:
        try:
            return self._tasks[task_id]
        except KeyError:
            raise KeyError(f"no task {task_id}") from None

    def progress(self, task_id: int, done: int, note: str = "") -> None:
        task = self.get(task_id)
        task.done, task.note = done, note or task.note
        self._changed(task)

    def finish(self, task_id: int, error: str | None = None) -> None:
        task = self.get(task_id)
        if task.state == RUNNING:
            task.state = (CANCELLED if task.cancelled else
                          FAILED if error else DONE)
        task.error = error
        self._changed(task)
        self._forget_old()

    def cancel(self, task_id: int) -> None:
        """Ask. A worker that checks will stop; one that does not gets killed."""
        task = self.get(task_id)
        task.cancelled = True
        self._changed(task)

    def running(self) -> list[Task]:
        return [t for t in self._tasks.values() if t.state == RUNNING]

    def all(self) -> list[Task]:
        return list(self._tasks.values())

    def _changed(self, task: Task) -> None:
        for listener in self._listeners:
            listener(task)

    def _forget_old(self) -> None:
        """Keep the last few finished ones; a user wants to see what just ended."""
        finished = [t for t in self._tasks.values() if t.state != RUNNING]
        for task in sorted(finished, key=lambda t: t.started_at)[:-self._keep or None]:
            del self._tasks[task.id]
