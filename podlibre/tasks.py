"""
The task registry: everything slow, where the user can see and stop it.

A task is anything that might take longer than a frame — fetching a feed,
transcribing, mixing down, exporting. It has an id, a title, progress, and a
cancelled flag the worker doing it is expected to check. The Tasks screen is
this registry drawn.

Cancelling is cooperative first and brutal second. Setting the flag lets a
thread stop between two files, finishing what it started and leaving the show
consistent. It is the only kind available now that plugins share this process:
a thread that never checks cannot be killed from outside, which is why every
long loop in a plugin is expected to look.
"""
from __future__ import annotations

import itertools
import threading
import time
import traceback
from dataclasses import dataclass, field

from . import log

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
    #: When it started, on the clock that cannot go backwards: how long it
    #: has been going must not jump when the system clock is set.
    started_at: float = field(default_factory=time.monotonic)
    #: And on the wall clock, which is the only one of the two that can be
    #: written down as a time of day. A monotonic reading is seconds since
    #: nothing in particular, so the two are not interchangeable.
    began: float = field(default_factory=time.time)
    #: When it stopped running, monotonic again. Nothing while it runs.
    ended_at: float | None = None
    #: Set when the user asks it to stop. The worker doing the task is expected
    #: to notice; one that does not is killed instead.
    cancelled: bool = False

    @property
    def fraction(self) -> float | None:
        if not self.total:
            return None
        return max(0.0, min(1.0, self.done / self.total))

    @property
    def percent(self) -> int | None:
        """How far along, as a whole number, or nothing when it cannot be told.

        Nothing rather than nought: a task whose total nobody knows is not a
        task that has made no progress, and a bar reading "0%" through work
        that is halfway done is the kind of lie this was written to stop.
        """
        fraction = self.fraction
        return None if fraction is None else round(fraction * 100)

    @property
    def elapsed(self) -> float:
        """How long it has been going, or how long it took once it is over.

        A number that goes on growing after the work has finished is not a
        duration, and the card showing it is a card about nothing.
        """
        return (time.monotonic() if self.ended_at is None
                else self.ended_at) - self.started_at


class TaskRegistry:
    """Every task, running or lately finished.

    *on_change* is called whenever anything moves, so the window can redraw
    without polling. It is called on whichever thread moved the task, which is
    rarely the one that draws; the window's own listener is responsible for
    getting back to its thread.
    """

    def __init__(self, on_change=None, keep: int = 20):
        self._tasks: dict[int, Task] = {}
        self._ids = itertools.count(1)
        self._listeners = [on_change] if on_change else []
        self._keep = keep
        self._threads: dict[int, threading.Thread] = {}
        self._running_here = threading.local()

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
        # Work that went well used to be worth no line at all, which left a
        # log that could say what failed and never what was being done when
        # it did. A task is the unit of slow work here, so its two ends are
        # the cheapest true account of a session there is.
        log.say(f"start: {title}", source=owner or "task")
        self._changed(task)
        return task

    def run(self, title: str, work, *, owner: str = "",
            total: int | None = None, name: str | None = None) -> Task:
        """Do *work* on a thread, as a task.

        The registry owns the thread so that background work is a task by
        construction. When the caller created the thread and merely registered
        a task alongside it, work that forgot to register was work the user
        could not see, could not attribute, could not stop and could not wait
        for -- and whether it was visible was up to the plugin.

        The task is finished whichever way *work* ends, so nothing is left
        running for ever because something raised.
        """
        task = self.start(title, total=total, owner=owner)

        def body():
            self._running_here.task = task
            try:
                work()
            except Exception as exc:                            # noqa: BLE001
                # The traceback as well as the message. `finish` puts the
                # message on the task, which is what the user reads; the
                # stack is the half a maintainer needs and it went nowhere
                # at all -- a windowed build has no terminal behind it.
                log.say(traceback.format_exc(), level=log.ERROR,
                        source=owner or "task")
                self.finish(task.id, error=f"{type(exc).__name__}: {exc}")
            else:
                self.finish(task.id)
            finally:
                self._running_here.task = None

        thread = threading.Thread(target=body, daemon=True,
                                  name=name or f"{owner or 'task'}:{task.id}")
        self._threads[task.id] = thread
        thread.start()
        return task

    def current(self) -> Task | None:
        """The task this thread is running, if the registry started it.

        How a block deep inside the work can report progress against the task
        it is already part of, rather than opening a second one for the same
        piece of work.
        """
        return getattr(self._running_here, "task", None)

    def rename(self, task_id: int, title: str,
               total: int | None = None) -> None:
        """Say what a running task is, now that the work knows.

        A new total starts the counting again: the two halves of publishing
        are one task counted two ways -- milliseconds of audio, then files --
        and the second of them inherited the first's finished count, so the
        bar sat at 100% through the whole of it.
        """
        task = self.get(task_id)
        task.title = title
        if total is not None:
            task.total = total
            task.done = 0
        self._changed(task)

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
            # Inside the guard: finishing a finished task must not stretch
            # how long it took.
            task.ended_at = time.monotonic()
            took = f"{task.elapsed:.1f}s"
            if task.state == FAILED:
                # The Errors panel holds what is wrong *now*, and a failure
                # drops off it as soon as the registry forgets the task. The
                # log is what is left to hand to whoever is asked about it.
                log.say(f"{task.title}: {error} (after {took})",
                        level=log.ERROR, source=task.owner or "task")
            else:
                # How long it took, because "it hangs" and "it takes four
                # minutes" are the same report until something writes the
                # number down.
                log.say(f"{task.state}: {task.title} in {took}",
                        source=task.owner or "task")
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

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for every thread this registry started. True if all finished.

        For shutdown, and for a test that would otherwise race the work.
        """
        for thread in list(self._threads.values()):
            thread.join(timeout)
        return not any(t.is_alive() for t in self._threads.values())

    def _forget_old(self) -> None:
        """Keep the last few finished ones; a user wants to see what just ended."""
        finished = [t for t in self._tasks.values() if t.state != RUNNING]
        for task in sorted(finished, key=lambda t: t.started_at)[:-self._keep or None]:
            del self._tasks[task.id]
            self._threads.pop(task.id, None)
