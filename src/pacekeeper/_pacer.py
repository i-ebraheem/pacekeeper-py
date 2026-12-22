from __future__ import annotations

import asyncio
import functools
import inspect
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Any, ParamSpec, TypeVar, TypeVarTuple, overload

from ._detect import Detector
from ._errors import ClosedError
from ._events import E, Emitter, Event, Idle
from ._lane import Lane, PacerStats
from ._options import KeyOptions, Overflow, ResolvedOptions, is_non_negative, is_positive

T = TypeVar("T")
P = ParamSpec("P")
Ts = TypeVarTuple("Ts")

DEFAULT_KEY = ""
"""Key used by ``Pacer.run()``."""


def _validate_call(method: str, fn: object, priority: object, timeout: object) -> None:
    if not callable(fn):
        if inspect.iscoroutine(fn):
            fn.close()  # it will never be awaited; avoid a second, confusing warning
            raise TypeError(
                f"{method}() expects a function, received a coroutine; "
                f"write {method}(lambda: call(...)) instead of {method}(call(...))"
            )
        raise TypeError(f"{method}() expects a function, received {type(fn).__name__}")
    if not isinstance(priority, int) or isinstance(priority, bool):
        raise TypeError(f"{method}(): expected priority to be an integer, received {priority!r}")
    if timeout is not None and not is_positive(timeout):
        raise ValueError(
            f"{method}(): expected timeout to be a finite number greater than 0 or None, "
            f"received {timeout!r}"
        )


class _Runner:
    """``run`` and ``wrap`` on one key; shared by ``Pacer`` and ``KeyHandle``."""

    def _run(
        self,
        fn: Callable[..., Awaitable[T]],
        args: tuple[Any, ...],
        priority: int,
        timeout: float | None,
    ) -> Awaitable[T]:
        raise NotImplementedError

    async def run(
        self,
        fn: Callable[[*Ts], Awaitable[T]],
        /,
        *args: *Ts,
        priority: int = 0,
        timeout: float | None = None,
    ) -> T:
        """Wait for a slot, then return ``await fn(*args)``.

        ``fn`` runs in the calling task, so cancelling that task cancels the
        call, queued or running. Higher ``priority`` starts first. ``timeout``
        is in seconds, counts from the start (not the wait), cancels ``fn`` and
        raises ``CallTimeoutError``.
        """
        return await self._run(fn, args, priority, timeout)

    @overload
    def wrap(
        self, fn: Callable[P, Awaitable[T]], /, *, priority: int = 0, timeout: float | None = None
    ) -> Callable[P, Awaitable[T]]: ...
    @overload
    def wrap(
        self, /, *, priority: int = 0, timeout: float | None = None
    ) -> Callable[[Callable[P, Awaitable[T]]], Callable[P, Awaitable[T]]]: ...
    def wrap(
        self,
        fn: Callable[..., Awaitable[Any]] | None = None,
        /,
        *,
        priority: int = 0,
        timeout: float | None = None,
    ) -> Any:
        """Return ``fn`` with every call paced. Also works as a decorator,
        with or without options."""
        if fn is None:
            return functools.partial(self.wrap, priority=priority, timeout=timeout)
        _validate_call("wrap", fn, priority, timeout)

        @functools.wraps(fn)
        async def paced(*args: Any, **kwargs: Any) -> Any:
            call = functools.partial(fn, *args, **kwargs)
            return await self._run(call, (), priority, timeout)

        return paced


class KeyHandle(_Runner):
    """One key of a pacer. It looks up the key's state on every call, so it never goes stale."""

    def __init__(self, pacer: Pacer, key: str) -> None:
        self._pacer = pacer
        self.key = key

    def __repr__(self) -> str:
        return f"<KeyHandle {self.key!r}>"

    def _run(
        self,
        fn: Callable[..., Awaitable[T]],
        args: tuple[Any, ...],
        priority: int,
        timeout: float | None,
    ) -> Awaitable[T]:
        return self._pacer._run_on(self.key, fn, args, priority, timeout)

    def stats(self) -> PacerStats:
        """Zeros if the key has no state; never creates it."""
        lane = self._pacer._lanes.get(self.key)
        return PacerStats(self.key) if lane is None else lane.stats()

    async def wait_idle(self) -> None:
        """Wait until nothing is queued or running on this key."""
        await self._pacer._wait_idle(self.key)

    def pause(self, seconds: float) -> None:
        """Start nothing for ``seconds``. Extends an active pause to the later end."""
        if not is_positive(seconds):
            raise ValueError(
                f"pause(): expected a finite number of seconds greater than 0, received {seconds!r}"
            )
        if not self._pacer.closed:
            self._pacer._lane_for(self.key).pause(seconds)

    def resume(self) -> None:
        """End the manual pause."""
        if (lane := self._pacer._lanes.get(self.key)) is not None:
            lane.resume()

    def clear_pause(self) -> None:
        """End the ``Retry-After`` and quota pauses."""
        if (lane := self._pacer._lanes.get(self.key)) is not None:
            lane.clear_pause()

    def clear_queue(self) -> None:
        """Reject every queued call with ``ClearedError``."""
        if (lane := self._pacer._lanes.get(self.key)) is not None:
            lane.clear_queue()


class Pacer(_Runner):
    """Paces outgoing asyncio calls per key.

    At most ``limit`` calls start in any ``interval`` seconds, and at most
    ``max_concurrent`` run at once. All durations are in seconds.

    A pacer belongs to the event loop it is first used on and, like asyncio's
    own primitives, is not thread-safe.
    """

    def __init__(
        self,
        *,
        limit: int,
        interval: float,
        max_concurrent: int | None = None,
        max_queue_size: int | None = None,
        overflow: Overflow = "reject",
        detector: Detector | None = None,
        pause_on_retry_after: bool = False,
        max_retry_after: float = 60.0,
        fallback_pause: float | None = None,
        pause_on_quota_exhausted: bool = False,
        keys: Callable[[str], KeyOptions | None] | None = None,
        evict_idle_after: float | None = 60.0,
    ) -> None:
        self._options = ResolvedOptions(
            limit=limit,
            interval=interval,
            max_concurrent=max_concurrent,
            max_queue_size=max_queue_size,
            overflow=overflow,
            detector=detector,
            pause_on_retry_after=pause_on_retry_after,
            max_retry_after=max_retry_after,
            fallback_pause=fallback_pause,
            pause_on_quota_exhausted=pause_on_quota_exhausted,
        )
        self._options.validate("in Pacer options")
        if keys is not None and not callable(keys):
            raise TypeError(f"Invalid keys: expected a function or None, received {keys!r}")
        if evict_idle_after is not None and not is_non_negative(evict_idle_after):
            raise ValueError(
                "Invalid evict_idle_after: expected a finite number >= 0 or None, "
                f"received {evict_idle_after!r}"
            )
        self._keys = keys
        self._evict_idle_after = evict_idle_after
        self._emitter = Emitter()
        self._lanes: dict[str, Lane] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._idle_waiters: list[tuple[str | None, asyncio.Future[None]]] = []
        self._closed = False

    async def __aenter__(self) -> Pacer:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        # When the block failed, do not hold its exception up behind slow calls.
        await self.aclose(cancel_running=exc_type is not None)

    @property
    def closed(self) -> bool:
        return self._closed

    def key(self, key: str) -> KeyHandle:
        """A handle for ``key``. Creates no state."""
        if not isinstance(key, str):
            raise TypeError(f"key() expects a string, received {type(key).__name__}")
        return KeyHandle(self, key)

    def on(self, event: type[E], listener: Callable[[E], object]) -> Callable[[], None]:
        """Call ``listener`` for every ``event``. Returns an unsubscribe function."""
        return self._emitter.on(event, listener)

    def off(self, event: type[E], listener: Callable[[E], object]) -> None:
        self._emitter.off(event, listener)

    def stats(self) -> list[PacerStats]:
        """One entry per key that currently has state."""
        return [lane.stats() for lane in self._lanes.values()]

    def clear_queue(self) -> None:
        """Reject the queued calls of every key with ``ClearedError``."""
        for lane in list(self._lanes.values()):
            lane.clear_queue()

    async def wait_idle(self) -> None:
        """Wait until nothing is queued or running on any key."""
        await self._wait_idle(None)

    async def aclose(self, *, cancel_running: bool = False) -> None:
        """Reject queued calls with ``ClosedError`` and wait for running ones.

        With ``cancel_running``, also cancel the running calls; their callers
        get ``ClosedError``. Safe to call again, also while a first call waits.
        Do not call it from inside a paced call: it would wait for itself.
        """
        self._closed = True
        for lane in list(self._lanes.values()):
            lane.close()
            if cancel_running:
                lane.cancel_running()
        await self._wait_idle(None)
        self._lanes.clear()

    # --------------------------------------------------------------- internals

    def _run(
        self,
        fn: Callable[..., Awaitable[T]],
        args: tuple[Any, ...],
        priority: int,
        timeout: float | None,
    ) -> Awaitable[T]:
        return self._run_on(DEFAULT_KEY, fn, args, priority, timeout)

    async def _run_on(
        self,
        key: str,
        fn: Callable[..., Awaitable[T]],
        args: tuple[Any, ...],
        priority: int,
        timeout: float | None,
    ) -> T:
        _validate_call("run", fn, priority, timeout)
        if self._closed:
            raise ClosedError("Pacer is closed", key=key)
        return await self._lane_for(key).run(fn, args, priority, timeout)

    def _lane_for(self, key: str) -> Lane:
        """The key's state, created (and its options resolved) on first use."""
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            raise RuntimeError("This Pacer is bound to a different event loop")
        lane = self._lanes.get(key)
        if lane is None:
            override = None if self._keys is None else self._keys(key)
            lane = self._lanes[key] = Lane(
                key,
                self._options.override(override, key),
                loop,
                self._emit,
                self._evict,
                None if key == DEFAULT_KEY else self._evict_idle_after,
            )
        return lane

    def _evict(self, lane: Lane) -> None:
        if self._lanes.get(lane.key) is lane:
            del self._lanes[lane.key]

    def _emit(self, event: Event) -> None:
        self._emitter.emit(event)
        if type(event) is Idle:
            self._wake_idle_waiters()

    def _is_idle(self, key: str | None) -> bool:
        if key is None:
            return all(lane.idle for lane in self._lanes.values())
        lane = self._lanes.get(key)
        return lane is None or lane.idle

    async def _wait_idle(self, key: str | None) -> None:
        if self._is_idle(key):
            return
        waiter = (key, asyncio.get_running_loop().create_future())
        self._idle_waiters.append(waiter)
        try:
            await waiter[1]
        finally:
            if waiter in self._idle_waiters:
                self._idle_waiters.remove(waiter)

    def _wake_idle_waiters(self) -> None:
        for waiter in list(self._idle_waiters):
            key, future = waiter
            if self._is_idle(key):
                self._idle_waiters.remove(waiter)
                if not future.done():
                    future.set_result(None)
