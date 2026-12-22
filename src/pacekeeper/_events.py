from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

CallResult = Literal[
    "succeeded", "failed", "timed_out", "cancelled", "dropped", "cleared", "closed"
]
PauseReason = Literal["manual", "retry_after", "quota"]


@dataclass(frozen=True, slots=True)
class Event:
    """Base class of every event. ``key`` is the key it happened on."""

    key: str


@dataclass(frozen=True, slots=True)
class Queued(Event):
    """A call was accepted (also when it starts at once)."""

    priority: int
    queued: int


@dataclass(frozen=True, slots=True)
class Started(Event):
    """A call was let go."""

    wait: float
    running: int


@dataclass(frozen=True, slots=True)
class Done(Event):
    """A call ended. ``duration`` is None if its function never ran."""

    result: CallResult
    wait: float
    duration: float | None


@dataclass(frozen=True, slots=True)
class RemoteRateLimited(Event):
    """The detector reported a rate limit. ``paused_until`` is on the ``time.time()`` scale."""

    retry_after: float | None
    paused_until: float | None


@dataclass(frozen=True, slots=True)
class Paused(Event):
    """A key became paused, or its pause end moved later."""

    reason: PauseReason
    until: float


@dataclass(frozen=True, slots=True)
class Resumed(Event):
    """A key stopped being paused."""


@dataclass(frozen=True, slots=True)
class Idle(Event):
    """A key went from busy to nothing queued or running."""


@dataclass(frozen=True, slots=True)
class ErrorEvent(Event):
    """A detector or a listener raised."""

    error: Exception
    source: Literal["detector", "listener"]


EVENT_TYPES: tuple[type[Event], ...] = (
    Queued,
    Started,
    Done,
    RemoteRateLimited,
    Paused,
    Resumed,
    Idle,
    ErrorEvent,
)

E = TypeVar("E", bound=Event)


class Emitter:
    """Calls listeners synchronously. A listener that raises affects nobody else."""

    def __init__(self) -> None:
        self._listeners: dict[type[Event], list[Callable[[Any], object]]] = {}

    def on(self, event: type[E], listener: Callable[[E], object]) -> Callable[[], None]:
        if event not in EVENT_TYPES:
            names = ", ".join(t.__name__ for t in EVENT_TYPES)
            raise TypeError(f"on(): expected an event class ({names}), received {event!r}")
        if not callable(listener) or inspect.iscoroutinefunction(listener):
            raise TypeError("on(): expected listener to be a plain (not async) function")
        listeners = self._listeners.setdefault(event, [])
        if listener not in listeners:
            listeners.append(listener)
        return lambda: self.off(event, listener)

    def off(self, event: type[E], listener: Callable[[E], object]) -> None:
        listeners = self._listeners.get(event, [])
        if listener in listeners:
            listeners.remove(listener)

    def emit(self, event: Event) -> None:
        for listener in tuple(self._listeners.get(type(event), ())):
            try:
                listener(event)
            except Exception as error:
                # An error listener's own error is dropped, so reporting cannot loop.
                if not isinstance(event, ErrorEvent):
                    self.emit(ErrorEvent(event.key, error, "listener"))
