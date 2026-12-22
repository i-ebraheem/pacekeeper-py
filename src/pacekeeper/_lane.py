from __future__ import annotations

import asyncio
import enum
import inspect
import math
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from ._detect import Detector, Outcome, resolve_retry_after
from ._errors import CallTimeoutError, ClearedError, ClosedError, DroppedError, QueueFullError
from ._events import (
    CallResult,
    Done,
    ErrorEvent,
    Event,
    Idle,
    Paused,
    PauseReason,
    Queued,
    RemoteRateLimited,
    Resumed,
    Started,
)
from ._options import ResolvedOptions
from ._queue import PriorityQueue
from ._window import StartWindow

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class PacerStats:
    """Snapshot of one key. Durations are in seconds."""

    key: str
    queued: int = 0
    running: int = 0
    starts_in_window: int = 0
    paused: bool = False
    pause_reason: PauseReason | None = None
    """The pause source with the latest end."""
    paused_until: float | None = None
    """When the pause ends, on the ``time.time()`` scale."""
    oldest_wait: float = 0.0
    longest_running: float = 0.0


class _State(enum.Enum):
    QUEUED = enum.auto()
    GRANTED = enum.auto()  # holds a slot; its task has not woken up yet
    RUNNING = enum.auto()
    REMOVED = enum.auto()  # left the queue without starting


class _Call:
    __slots__ = ("closing", "priority", "queued_at", "scope", "slot", "started_at", "state")

    def __init__(self, priority: int, queued_at: float, slot: asyncio.Future[None]) -> None:
        self.priority = priority
        self.queued_at = queued_at
        self.started_at = 0.0
        self.slot = slot
        """Resolved when the call may start, or failed when it is removed."""
        self.state = _State.QUEUED
        self.scope: asyncio.Timeout | None = None
        self.closing = False
        """``aclose(cancel_running=True)`` asked this call to stop."""


class Lane:
    """Per-key state machine: queue, start window, running calls, pauses and one timer.

    Each call runs inside its caller's own task, so cancelling the caller
    cancels the call, and context variables and tracebacks work as usual.
    """

    def __init__(
        self,
        key: str,
        options: ResolvedOptions,
        loop: asyncio.AbstractEventLoop,
        emit: Callable[[Event], None],
        on_evictable: Callable[[Lane], None],
        evict_idle_after: float | None,
    ) -> None:
        self.key = key
        self._options = options
        self._loop = loop
        self._emit = emit
        self._on_evictable = on_evictable
        self._evict_idle_after = evict_idle_after
        """None when this key's state is never removed."""

        self._queue: PriorityQueue[_Call] = PriorityQueue()
        # Arrival and start order, for stats.
        self._waiting: OrderedDict[_Call, None] = OrderedDict()
        self._running: OrderedDict[_Call, None] = OrderedDict()
        self._window = StartWindow(options.limit, options.interval)
        self._last_activity = loop.time()
        self._busy = False

        # Pause end times on the loop's clock; -inf when none.
        self._manual_until = -math.inf
        self._retry_until = -math.inf
        self._quota_until = -math.inf
        self._reported_pause: float | None = None
        """The pause end last reported through events; None when not paused."""

        self._closed = False
        self._timer: asyncio.TimerHandle | None = None
        self._pumping = False
        self._pump_again = False

    @property
    def idle(self) -> bool:
        return not self._queue and not self._running

    # ------------------------------------------------------------------ calls

    async def run(
        self,
        fn: Callable[..., Awaitable[T]],
        args: tuple[Any, ...],
        priority: int,
        timeout: float | None,
    ) -> T:
        now = self._loop.time()
        if not self._has_room(priority, now):
            size = self._options.max_queue_size
            raise QueueFullError(f"Queue for key {self.key!r} is full ({size} calls)", key=self.key)
        call = _Call(priority, now, self._loop.create_future())
        self._queue.push(call, priority)
        self._waiting[call] = None
        self._busy = True
        self._emit(Queued(self.key, priority, len(self._queue)))
        self._pump()
        try:
            await call.slot
        except BaseException:
            self._abandon(call)
            raise
        return await self._execute(call, fn, args, timeout)

    def _has_room(self, priority: int, now: float) -> bool:
        """Make room for a new call, dropping a queued one if the policy allows."""
        size = self._options.max_queue_size
        if size is None or len(self._queue) < size:
            return True
        # An empty queue that can start the call at once never needs room.
        if not self._queue:
            return self._can_start(now)
        lowest = self._queue.lowest_priority()
        if self._options.overflow == "reject" or lowest is None or priority < lowest:
            return False
        oldest = self._queue.peek_lowest()
        if oldest is not None:
            error = DroppedError(f"Dropped from the full queue for key {self.key!r}", key=self.key)
            self._remove(oldest, error, "dropped")
        return True

    def _can_start(self, now: float) -> bool:
        limit = self._options.max_concurrent
        return (
            self._pause_end() <= now
            and (limit is None or len(self._running) < limit)
            and self._window.next_allowed_at(now) <= now
        )

    def _remove(self, call: _Call, error: Exception | None, result: CallResult) -> None:
        """Take a call that has not started out of the queue and emit its ``Done``."""
        self._queue.remove(call, call.priority)
        self._waiting.pop(call, None)
        call.state = _State.REMOVED
        if call.slot.cancelled():
            result = "cancelled"  # its caller was cancelled first; its task has yet to wake up
        elif error is not None and not call.slot.done():
            call.slot.set_exception(error)
        self._emit(Done(self.key, result, self._loop.time() - call.queued_at, None))

    def _abandon(self, call: _Call) -> None:
        """The wait for a slot ended with an exception."""
        if call.state is _State.QUEUED:  # the caller was cancelled
            self._remove(call, None, "cancelled")
            self._pump()
        elif call.state is _State.GRANTED:  # cancelled after the grant, before it ran
            self._window.release()
            self._finish(call, "cancelled", None)
        elif not call.slot.cancelled():
            call.slot.exception()  # mark as retrieved when a cancellation won the race

    def _grant(self, call: _Call, now: float) -> None:
        self._queue.remove(call, call.priority)
        del self._waiting[call]
        self._window.reserve()
        self._running[call] = None
        self._last_activity = now
        call.state = _State.GRANTED
        call.started_at = now
        call.slot.set_result(None)
        self._emit(Started(self.key, now - call.queued_at, len(self._running)))

    async def _execute(
        self,
        call: _Call,
        fn: Callable[..., Awaitable[T]],
        args: tuple[Any, ...],
        timeout: float | None,
    ) -> T:
        call.state = _State.RUNNING
        self._window.commit(self._loop.time())
        if len(self._queue):
            # Calls may be waiting for this slot's real start time to be known.
            self._reschedule(self._loop.time())
        if call.closing:
            self._finish(call, "closed", None, ran=False)
            raise ClosedError("Pacer is closed", key=self.key)

        raised_by_fn = False
        try:
            async with asyncio.timeout(timeout) as call.scope:
                try:
                    awaitable = fn(*args)
                    if not inspect.isawaitable(awaitable):
                        raise TypeError(
                            f"run() for key {self.key!r}: fn must return an awaitable, not "
                            f"{type(awaitable).__name__}; run blocking code with asyncio.to_thread"
                        )
                    value = await awaitable
                except Exception:
                    raised_by_fn = True
                    raise
        except TimeoutError as error:
            if raised_by_fn:
                self._finish(call, "failed", Outcome(error=error))
                raise
            # The scope cancelled fn: its time ran out, or the pacer is closing.
            if call.closing:
                self._finish(call, "closed", None)
                raise ClosedError("Pacer is closed", key=self.key) from error
            self._finish(call, "timed_out", None)
            raise CallTimeoutError(
                f"Call for key {self.key!r} timed out after {timeout} s", key=self.key
            ) from error
        except Exception as error:
            self._finish(call, "failed", Outcome(error=error))
            raise
        except BaseException:
            self._finish(call, "cancelled", None)
            raise
        self._finish(call, "succeeded", Outcome(value=value))
        return value

    def _finish(
        self, call: _Call, result: CallResult, outcome: Outcome | None, *, ran: bool = True
    ) -> None:
        now = self._loop.time()
        call.scope = None
        # Runs before the caller sees the result, so an immediate retry finds the key paused.
        if outcome is not None and self._options.detector is not None:
            self._detect(self._options.detector, outcome, now)
        del self._running[call]
        self._last_activity = now
        duration = now - call.started_at if ran and call.state is _State.RUNNING else None
        self._emit(Done(self.key, result, call.started_at - call.queued_at, duration))
        self._pump()

    # -------------------------------------------------------------- detection

    def _detect(self, detector: Detector, outcome: Outcome, now: float) -> None:
        limited = self._ask(detector.is_remote_rate_limit, outcome)
        if limited is True:  # only a real True counts
            self._on_rate_limited(detector, outcome, now)
        if self._options.pause_on_quota_exhausted and not self._closed:
            seconds = self._ask(
                getattr(detector, "quota_exhausted_for", None), outcome, time.time()
            )
            reset = None if isinstance(seconds, str) else resolve_retry_after(seconds, 0)
            if reset:
                until = now + min(reset, self._options.max_retry_after)
                self._quota_until = max(self._quota_until, until)
                self._update_pause_state(now)

    def _on_rate_limited(self, detector: Detector, outcome: Outcome, now: float) -> None:
        raw = self._ask(getattr(detector, "retry_after", None), outcome)
        retry_after = resolve_retry_after(raw, time.time())
        # A missing or invalid Retry-After uses fallback_pause (if set); a valid
        # 0 or past date still means "no pause".
        wanted = self._options.fallback_pause if retry_after is None else retry_after
        pause = min(wanted or 0.0, self._options.max_retry_after)
        paused_until = None
        if self._options.pause_on_retry_after and pause > 0 and not self._closed:
            self._retry_until = max(self._retry_until, now + pause)
            paused_until = self._to_wall(self._pause_end())
        self._emit(RemoteRateLimited(self.key, retry_after, paused_until))
        self._update_pause_state(now)

    def _ask(self, method: Callable[..., Any] | None, *args: object) -> Any:
        """Call a detector method. An error in it is reported and never affects the call."""
        if method is None:
            return None
        try:
            return method(*args)
        except Exception as error:
            self._emit(ErrorEvent(self.key, error, "detector"))
            return None

    # ----------------------------------------------------------------- pauses

    def pause(self, seconds: float) -> None:
        self._manual_until = max(self._manual_until, self._loop.time() + seconds)
        self._pump()

    def resume(self) -> None:
        self._manual_until = -math.inf
        self._pump()

    def clear_pause(self) -> None:
        self._retry_until = self._quota_until = -math.inf
        self._pump()

    def _pause_end(self) -> float:
        return max(self._manual_until, self._retry_until, self._quota_until)

    def _pause_reason(self) -> PauseReason:
        end = self._pause_end()
        if self._manual_until == end:
            return "manual"
        return "retry_after" if self._retry_until == end else "quota"

    def _to_wall(self, at: float) -> float:
        return at - self._loop.time() + time.time()

    def _update_pause_state(self, now: float) -> None:
        """Emit ``Paused`` when a pause starts or grows, ``Resumed`` when it ends."""
        end = self._pause_end()
        reported = self._reported_pause
        if end > now:
            self._reported_pause = end
            if reported is None or end > reported:
                self._emit(Paused(self.key, self._pause_reason(), self._to_wall(end)))
        elif reported is not None:
            self._reported_pause = None
            self._emit(Resumed(self.key))

    # -------------------------------------------------------------- lifecycle

    def stats(self) -> PacerStats:
        now = self._loop.time()
        end = self._pause_end()
        paused = end > now
        waiting = next(iter(self._waiting), None)
        running = next(iter(self._running), None)
        return PacerStats(
            key=self.key,
            queued=len(self._queue),
            running=len(self._running),
            starts_in_window=self._window.used(now),
            paused=paused,
            pause_reason=self._pause_reason() if paused else None,
            paused_until=self._to_wall(end) if paused else None,
            oldest_wait=0.0 if waiting is None else now - waiting.queued_at,
            longest_running=0.0 if running is None else now - running.started_at,
        )

    def clear_queue(self) -> None:
        for call in self._queue.drain():
            error = ClearedError(f"Queue cleared for key {self.key!r}", key=self.key)
            self._remove(call, error, "cleared")
        self._pump()

    def close(self) -> None:
        """Reject queued calls and stop the timer. Running calls continue."""
        self._closed = True
        self._clear_timer()
        for call in self._queue.drain():
            self._remove(call, ClosedError("Pacer is closed", key=self.key), "closed")
        self._check_idle()

    def cancel_running(self) -> None:
        """Cancel running calls; their callers get ``ClosedError``."""
        for call in self._running:
            if call.closing:
                continue
            scope = call.scope
            if scope is None:
                call.closing = True  # granted but not begun: _execute() stops it
            elif not scope.expired():  # otherwise its own timeout is already cancelling it
                call.closing = True
                scope.reschedule(self._loop.time())

    def _check_idle(self) -> None:
        if self._busy and self.idle:
            self._busy = False
            self._emit(Idle(self.key))

    # ------------------------------------------------------------- scheduling

    def _pump(self) -> None:
        """Start every call the limits allow, then arm the timer for the next useful time."""
        if self._closed:
            self._check_idle()
            return
        if self._loop.is_closed():  # a leftover coroutine is being garbage-collected
            return
        if self._pumping:  # a listener called back into the lane
            self._pump_again = True
            return
        self._pumping = True
        try:
            again = True
            while again:
                self._pump_again = False
                now = self._loop.time()
                self._update_pause_state(now)  # Resumed comes before the starts it allows
                while (call := self._queue.peek()) is not None and not self._closed:
                    if call.slot.done():  # its caller was cancelled a moment ago
                        self._remove(call, None, "cancelled")
                    elif self._can_start(now):
                        self._grant(call, now)
                    else:
                        break
                self._check_idle()
                self._reschedule(now)
                again = self._pump_again
        finally:
            self._pumping = False

    def _clear_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _reschedule(self, now: float) -> None:
        at = math.inf if self._closed else self._next_wake(now)
        if self._timer is not None and self._timer.when() == at:
            return
        self._clear_timer()
        if at != math.inf:
            self._timer = self._loop.call_at(at, self._on_timer)

    def _next_wake(self, now: float) -> float:
        pause_end = self._pause_end()
        if self._queue:
            if pause_end > now:
                return pause_end
            limit = self._options.max_concurrent
            if limit is not None and len(self._running) >= limit:
                return math.inf  # a finishing call pumps
            return self._window.next_allowed_at(now)
        if pause_end > now:
            return pause_end  # so that Resumed is emitted
        if not self._running:
            return self._evict_at()
        return math.inf

    def _evict_at(self) -> float:
        if self._evict_idle_after is None:
            return math.inf
        return max(
            self._window.newest + self._options.interval,
            self._last_activity + self._evict_idle_after,
            self._pause_end(),
        )

    def _on_timer(self) -> None:
        self._timer = None
        now = self._loop.time()
        self._update_pause_state(now)  # report a pause that just ended before eviction
        if not self._closed and self.idle and self._evict_at() <= now:
            self._on_evictable(self)
        else:
            self._pump()
