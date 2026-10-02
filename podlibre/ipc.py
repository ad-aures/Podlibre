"""
The line between the supervisor and a plugin.

One JSON object per line, over a pipe. That is the whole protocol, and the
choices behind it are worth stating because they are what the architecture rests
on.

**It is a protocol, not shared objects.** A plugin cannot hold a reference to the
show, the window or anything else; it asks. That costs a serialisation step and
buys three things: a plugin crash cannot corrupt Podlibre's memory, a plugin can
be killed at any instant, and a plugin need not be written in Python — the day
someone writes one in Rust, nothing here changes.

**Calls nest instead of needing threads.** While the supervisor waits for a
plugin's answer it keeps reading, because the plugin will ask things back —
*give me the show's episodes*, *fetch this URL*. The supervisor answers those on
the same connection and carries on waiting. Both ends run the same loop, so
neither needs a background thread and neither can deadlock on a lock it forgot.

**A line is framing enough.** JSON cannot contain a raw newline, so a reader is
three lines long and a developer can watch the traffic with ``cat``.
"""
from __future__ import annotations

import json
import sys
from typing import Callable

#: Anything larger is a bug on the other side, not a message. Audio never
#: travels this way — a plugin is handed a path and reads the file itself.
MAX_LINE = 8 * 1024 * 1024


class ProtocolError(Exception):
    """The other end sent something that is not a message."""


class RemoteError(Exception):
    """The other end raised. Carries its type so the cause is not flattened."""

    def __init__(self, type_name: str, message: str, plugin: str = ""):
        self.type_name = type_name
        self.message = message
        self.plugin = plugin
        who = plugin or "the other end"
        super().__init__(f"{who} raised {type_name}: {message}")


class Closed(Exception):
    """The other end went away — exited, crashed, or was killed."""


def send(stream, message: dict) -> None:
    line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    if len(line) > MAX_LINE:
        raise ProtocolError(f"message of {len(line)} bytes is beyond the limit")
    stream.write(line + "\n")
    stream.flush()


def receive(stream) -> dict | None:
    """The next message, or ``None`` when the other end has closed."""
    line = stream.readline()
    if not line:
        return None
    if len(line) > MAX_LINE:
        raise ProtocolError(f"line of {len(line)} bytes is beyond the limit")
    try:
        message = json.loads(line)
    except ValueError as exc:
        raise ProtocolError(f"not JSON: {line[:120]!r}") from exc
    if not isinstance(message, dict):
        raise ProtocolError(f"expected an object, got {type(message).__name__}")
    return message


class Connection:
    """One end of the line. Both ends are the same class.

    *handler* is called with ``(method, params)`` for requests arriving from the
    other end and returns the result. *on_notify* is called for messages with no
    id, which are progress and logging — things nobody waits for.
    """

    def __init__(self, reader, writer, *, handler: Callable | None = None,
                 on_notify: Callable | None = None, name: str = ""):
        self._reader, self._writer = reader, writer
        self._handler = handler
        self._on_notify = on_notify
        self.name = name
        self._next_id = 1

    # -- sending -----------------------------------------------------------
    def notify(self, method: str, params: dict | None = None) -> None:
        """Say something nobody waits for: progress, a log line."""
        send(self._writer, {"method": method, "params": params or {}})

    def request(self, method: str, params: dict | None = None):
        """Ask, and wait — serving whatever the other end asks meanwhile."""
        message_id = self._next_id
        self._next_id += 1
        send(self._writer, {"id": message_id, "method": method,
                            "params": params or {}})
        return self._pump(waiting_for=message_id)

    # -- receiving ---------------------------------------------------------
    def serve(self) -> None:
        """Answer requests until the other end closes. The worker's main loop."""
        self._pump(waiting_for=None)

    def _pump(self, waiting_for: int | None):
        while True:
            message = receive(self._reader)
            if message is None:
                if waiting_for is None:
                    return None
                raise Closed(f"{self.name or 'the other end'} closed while a "
                             f"request was in flight")

            if "id" in message and ("result" in message or "error" in message):
                if message["id"] != waiting_for:
                    raise ProtocolError(
                        f"answer to {message['id']}, which nobody asked")
                if "error" in message:
                    error = message["error"]
                    raise RemoteError(error.get("type", "Error"),
                                      error.get("message", ""),
                                      error.get("plugin", self.name))
                return message["result"]

            if "method" in message and "id" not in message:
                if self._on_notify is not None:
                    self._on_notify(message["method"], message.get("params", {}))
                continue

            if "method" in message:
                self._answer(message)
                continue

            raise ProtocolError(f"neither a request nor an answer: {message}")

    def _answer(self, message: dict) -> None:
        message_id, method = message["id"], message["method"]
        if self._handler is None:
            send(self._writer, {"id": message_id, "error": {
                "type": "ProtocolError",
                "message": f"{self.name or 'this end'} answers no requests"}})
            return
        try:
            result = self._handler(method, message.get("params", {}))
        except RemoteError as exc:
            # It already crossed the line once — a plugin asked the supervisor
            # for something and was refused, and did not catch it. Pass the
            # original type on rather than wrapping it again: two hops must not
            # turn a Denied into a RemoteError about a RemoteError.
            send(self._writer, {"id": message_id, "error": {
                "type": exc.type_name, "message": exc.message,
                "plugin": exc.plugin or self.name}})
        except Exception as exc:                      # noqa: BLE001
            # A plugin raising is ordinary: it becomes an error on the wire and
            # the caller decides. Letting it escape would kill the loop and take
            # down a process over one bad call.
            send(self._writer, {"id": message_id, "error": {
                "type": type(exc).__name__, "message": str(exc),
                "plugin": self.name}})
        else:
            send(self._writer, {"id": message_id, "result": result})


