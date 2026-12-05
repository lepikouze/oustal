"""The single inference queue (decision 5): one request at a time on the local model server.

Every call to the local OpenAI-compatible server — a chat turn, Ask AI, an AI task run, a title, an app's ``ctx.ai``
— takes a :class:`Ticket` and waits for its turn. Tickets are served by priority (interactive work before background
work), then in arrival order. A ticket knows its position (0 = running), can be cancelled while it waits, and gives up
after its wait timeout.

The queue lives in the web process (no external worker), like the rest of Oustal's scheduling.
"""
from __future__ import annotations

import itertools
import threading
import time

INTERACTIVE = 0          # chat, Ask AI, an app feature the person is waiting for
BACKGROUND = 1           # AI tasks, titles
LOW = 2                  # an app's background work (core API 1.8 ctx.ai(background=True): summaries made by a job)


class QueueTimeout(Exception):
    """Waited too long for the model."""


class Cancelled(Exception):
    """The person stopped the request."""


class Ticket:
    def __init__(self, queue: "InferenceQueue", label: str, priority: int, seq: int):
        self.queue, self.label, self.priority, self.seq = queue, label, priority, seq
        self.created = time.monotonic()
        self.started = None
        self.cancelled = False
        self.done = False

    @property
    def key(self):
        return (self.priority, self.seq)

    def position(self) -> int:
        """0 when running, else 1 + the number of tickets served before this one."""
        return self.queue.position(self)

    def wait(self, timeout: float = 600.0, on_position=None, poll: float = 0.5):
        """Block until this ticket may run. ``on_position(n)`` is called each time the position changes."""
        self.queue.wait(self, timeout, on_position, poll)

    def cancel(self):
        self.queue.cancel(self)

    def release(self):
        self.queue.release(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


class InferenceQueue:
    def __init__(self, slots: int = 1):
        self.slots = max(1, int(slots))
        self.cond = threading.Condition()
        self.waiting: list[Ticket] = []
        self.running: list[Ticket] = []
        self._seq = itertools.count(1)
        self.served = 0

    def ticket(self, label: str = "", priority: int = INTERACTIVE) -> Ticket:
        with self.cond:
            t = Ticket(self, label, priority, next(self._seq))
            self.waiting.append(t)
            self.waiting.sort(key=lambda x: x.key)
            self.cond.notify_all()
            return t

    def position(self, ticket: Ticket) -> int:
        with self.cond:
            if ticket in self.running:
                return 0
            if ticket not in self.waiting:
                return -1
            return self.waiting.index(ticket) + 1

    def _may_start(self, ticket):
        free = self.slots - len(self.running)
        return free > 0 and ticket in self.waiting[:free]

    def wait(self, ticket: Ticket, timeout=600.0, on_position=None, poll=0.5):
        deadline = time.monotonic() + timeout
        last = None
        with self.cond:
            while True:
                if ticket.cancelled:
                    self._drop(ticket)
                    raise Cancelled()
                if self._may_start(ticket):
                    self.waiting.remove(ticket)
                    self.running.append(ticket)
                    ticket.started = time.monotonic()
                    self.cond.notify_all()
                    break
                pos = self.waiting.index(ticket) + 1 if ticket in self.waiting else -1
                if pos != last and on_position is not None:
                    last = pos
                    self.cond.release()
                    try:
                        on_position(pos)
                    finally:
                        self.cond.acquire()
                    continue
                left = deadline - time.monotonic()
                if left <= 0:
                    self._drop(ticket)
                    raise QueueTimeout()
                self.cond.wait(min(poll, left))
        if on_position is not None and last != 0:
            on_position(0)

    def _drop(self, ticket):
        if ticket in self.waiting:
            self.waiting.remove(ticket)
        self.cond.notify_all()

    def cancel(self, ticket: Ticket):
        with self.cond:
            ticket.cancelled = True
            self.cond.notify_all()

    def release(self, ticket: Ticket):
        with self.cond:
            if ticket in self.running:
                self.running.remove(ticket)
                self.served += 1
            self._drop(ticket)
            ticket.done = True
            self.cond.notify_all()

    def status(self) -> dict:
        with self.cond:
            return {"running": [t.label for t in self.running], "waiting": [t.label for t in self.waiting],
                    "served": self.served, "slots": self.slots}
