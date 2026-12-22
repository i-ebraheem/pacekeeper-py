from __future__ import annotations

import asyncio
import contextvars
import time
from typing import Any

import pytest
from helpers import WALL, Response, now, settle, virtual, work

from pacekeeper import (
    CallTimeoutError,
    ClearedError,
    ClosedError,
    Done,
    DroppedError,
    ErrorEvent,
    Event,
    HttpDetector,
    Idle,
    KeyOptions,
    Outcome,
    Pacer,
    Paused,
    Queued,
    QueueFullError,
    RemoteRateLimited,
    Resumed,
    Started,
)

EVENTS = (Queued, Started, Done, RemoteRateLimited, Paused, Resumed, Idle, ErrorEvent)


def record(pacer: Pacer) -> list[Event]:
    log: list[Event] = []
    for event in EVENTS:
        pacer.on(event, log.append)
    return log


def spawn(pacer: Any, starts: list[float], duration: float = 0.0, **options: Any) -> Any:
    async def fn() -> float:
        starts.append(now())
        await asyncio.sleep(duration)
        return now()

    return asyncio.ensure_future(pacer.run(fn, **options))


# ----------------------------------------------------------------- pacing


@virtual
async def test_rolling_window() -> None:
    pacer = Pacer(limit=2, interval=1)
    starts: list[float] = []
    await asyncio.gather(*(spawn(pacer, starts) for _ in range(5)))
    assert starts == [0, 0, 1, 1, 2]


@virtual
async def test_window_counts_starts_not_running_calls() -> None:
    pacer = Pacer(limit=2, interval=1)
    starts: list[float] = []
    await asyncio.gather(*(spawn(pacer, starts, d) for d in (5, 0.5, 0)))
    assert starts == [0, 0, 1]


@virtual
async def test_max_concurrent() -> None:
    pacer = Pacer(limit=100, interval=1, max_concurrent=2)
    starts: list[float] = []
    await asyncio.gather(*(spawn(pacer, starts, 3) for _ in range(5)))
    assert starts == [0, 0, 3, 3, 6]


@virtual
async def test_priority_then_arrival_order() -> None:
    pacer = Pacer(limit=1, interval=1)
    order: list[str] = []

    async def fn(name: str) -> None:
        order.append(name)

    jobs = [("first", 0), ("low", -1), ("a", 0), ("high", 9), ("b", 0)]
    await asyncio.gather(*(pacer.run(fn, name, priority=p) for name, p in jobs))
    assert order == ["first", "high", "a", "b", "low"]


@virtual
async def test_a_blocked_event_loop_never_squeezes_starts_together() -> None:
    """The window counts from when a call really begins, not from when it was let go."""
    pacer = Pacer(limit=1, interval=1)
    loop: Any = asyncio.get_running_loop()
    starts: list[float] = []
    first = spawn(pacer, starts)
    second = spawn(pacer, starts)
    await first

    def block(_: Started) -> None:
        loop.now += 5  # like time.sleep(5) between the grant and the task's wake-up

    off = pacer.on(Started, block)
    await asyncio.sleep(1)
    off()
    third = spawn(pacer, starts)
    await asyncio.gather(second, third)
    assert starts == [0, 6, 7]


@virtual
async def test_keys_are_independent() -> None:
    def keys(key: str) -> KeyOptions | None:
        return {"limit": 2, "max_concurrent": None} if key == "fast" else None

    pacer = Pacer(limit=1, interval=1, max_concurrent=1, keys=keys)
    fast: list[float] = []
    slow: list[float] = []
    await asyncio.gather(
        *(spawn(pacer.key("fast"), fast) for _ in range(3)),
        *(spawn(pacer.key("slow"), slow) for _ in range(3)),
    )
    assert fast == [0, 0, 1]
    assert slow == [0, 1, 2]


@virtual
async def test_bad_keys_resolver_fails_the_call_and_creates_no_state() -> None:
    returned: Any = {"limt": 1}
    pacer = Pacer(limit=1, interval=1, keys=lambda _: returned)
    with pytest.raises(TypeError, match="limt"):
        await pacer.key("k").run(work)
    returned = 5
    with pytest.raises(TypeError, match="dict or None"):
        await pacer.key("k").run(work)
    returned = {"limit": 0}
    with pytest.raises(ValueError, match="for key 'k'"):
        await pacer.key("k").run(work)
    assert pacer.stats() == []


# ------------------------------------------------------ results and wrappers


@virtual
async def test_results_errors_and_context_pass_through() -> None:
    pacer = Pacer(limit=100, interval=1)
    error = KeyError("mine")
    var = contextvars.ContextVar("var", default="unset")
    var.set("caller")

    async def fail() -> None:
        raise error

    async def read(prefix: str) -> str:
        return prefix + var.get()

    with pytest.raises(KeyError) as caught:
        await pacer.run(fail)
    assert caught.value is error
    assert await pacer.run(read, "from ") == "from caller"


@virtual
async def test_wrap() -> None:
    pacer = Pacer(limit=1, interval=1)
    api = pacer.key("api")

    @api.wrap
    async def plain(a: int, *, b: int) -> float:
        """Docs."""
        return a + b + now()

    @api.wrap(timeout=1)
    async def slow() -> None:
        await asyncio.sleep(5)

    assert plain.__doc__ == "Docs."
    results = await asyncio.gather(plain(1, b=2), plain(1, b=2))
    assert list(results) == [3, 4]
    with pytest.raises(CallTimeoutError):
        await slow()
    with pytest.raises(ValueError, match="timeout"):
        api.wrap(work, timeout=0)


@virtual
async def test_bad_run_arguments() -> None:
    pacer = Pacer(limit=1, interval=1)
    bad: Any = pacer
    with pytest.raises(TypeError, match="lambda"):
        await bad.run(work())
    with pytest.raises(TypeError, match="received int"):
        await bad.run(5)
    with pytest.raises(TypeError, match="priority"):
        await bad.run(work, priority=1.5)
    with pytest.raises(ValueError, match="timeout"):
        await bad.run(work, timeout=-1)
    with pytest.raises(TypeError, match="string"):
        bad.key(5)
    assert pacer.stats() == []
    with pytest.raises(TypeError, match="to_thread"):
        await bad.run(lambda: 5)
    assert pacer.stats()[0].running == 0


# --------------------------------------------------- cancellation and timeout


@virtual
async def test_cancelling_a_queued_call_uses_no_start() -> None:
    pacer = Pacer(limit=1, interval=1)
    log = record(pacer)
    starts: list[float] = []
    first, second, third = (spawn(pacer, starts) for _ in range(3))
    await first
    second.cancel()
    await asyncio.wait([second, third])
    assert second.cancelled()
    assert starts == [0, 1]
    assert Done("", "cancelled", 0, None) in log


@virtual
async def test_cancelling_a_running_call_frees_its_slot() -> None:
    pacer = Pacer(limit=10, interval=1, max_concurrent=1)
    log = record(pacer)
    starts: list[float] = []
    first, second = spawn(pacer, starts, 100), spawn(pacer, starts)
    await asyncio.sleep(3)
    first.cancel()
    await second
    assert first.cancelled()
    assert starts == [0, 3]
    assert Done("", "cancelled", 0, 3) in log


@virtual
async def test_cancelling_between_grant_and_wake_up() -> None:
    pacer = Pacer(limit=1, interval=1, max_concurrent=1)
    starts: list[float] = []
    first, second, third = (spawn(pacer, starts) for _ in range(3))
    await first

    def cancel_second(_: Started) -> None:
        off()
        second.cancel()

    off = pacer.on(Started, cancel_second)
    await third
    assert second.cancelled()
    assert starts == [0, 1]  # the cancelled call never ran, so it used no start
    assert pacer.stats()[0].running == 0


@virtual
async def test_cancelled_call_is_skipped_before_its_task_wakes_up() -> None:
    pacer = Pacer(limit=1, interval=1, max_queue_size=2, overflow="drop_oldest")
    log = record(pacer)
    starts: list[float] = []
    calls = [spawn(pacer, starts) for _ in range(3)]
    await settle()
    calls[1].cancel()
    pacer.key("").pause(1)  # pumps while the cancelled call is still in the queue
    pacer.key("").resume()
    await asyncio.wait(calls)
    assert calls[1].cancelled()
    assert starts == [0, 1]
    assert [e.result for e in log if isinstance(e, Done)].count("cancelled") == 1


@virtual
async def test_cancel_wins_over_clear() -> None:
    pacer = Pacer(limit=1, interval=1)
    starts: list[float] = []
    calls = [spawn(pacer, starts) for _ in range(3)]
    await settle()
    calls[1].cancel()
    pacer.clear_queue()
    calls[2].cancel()  # its ClearedError is already set, but nobody will read it
    await asyncio.wait(calls)
    assert calls[1].cancelled()
    assert calls[2].cancelled()


@virtual
async def test_timeout_counts_from_the_start() -> None:
    pacer = Pacer(limit=1, interval=10)
    log = record(pacer)
    await pacer.run(work)
    with pytest.raises(CallTimeoutError, match="timed out after 2") as caught:
        await pacer.run(work, 100, timeout=2)
    assert now() == 12
    assert isinstance(caught.value, TimeoutError)
    assert log[-2] == Done("", "timed_out", 10, 2)


@virtual
async def test_timeout_does_not_hide_what_fn_does() -> None:
    pacer = Pacer(limit=100, interval=1)
    own = TimeoutError("mine")

    async def raises_own() -> None:
        raise own

    async def finishes_anyway() -> str:
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            return "cleaned up"
        return "not reached"

    async def fails_in_cleanup() -> None:
        try:
            await asyncio.sleep(10)
        finally:
            raise own

    for fn in (raises_own, fails_in_cleanup):
        with pytest.raises(TimeoutError) as caught:
            await pacer.run(fn, timeout=1)
        assert caught.value is own
    assert await pacer.run(finishes_anyway, timeout=1) == "cleaned up"


# ------------------------------------------------------------- queue limits


@virtual
async def test_overflow_reject() -> None:
    pacer = Pacer(limit=1, interval=1, max_queue_size=1)
    starts: list[float] = []
    calls = [spawn(pacer, starts) for _ in range(3)]
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert isinstance(results[2], QueueFullError)
    assert starts == [0, 1]


@virtual
async def test_overflow_drop_oldest_of_the_lowest_priority() -> None:
    pacer = Pacer(limit=1, interval=1, max_queue_size=2, overflow="drop_oldest")
    starts: list[float] = []
    calls = [spawn(pacer, starts, priority=p) for p in (0, 1, 0, 0, -1)]
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert isinstance(results[2], DroppedError)
    assert isinstance(results[4], QueueFullError)
    assert starts == [0, 1, 2]


@virtual
async def test_zero_queue_size_accepts_only_calls_that_start_at_once() -> None:
    pacer = Pacer(limit=1, interval=1, max_queue_size=0)
    await pacer.run(work)
    with pytest.raises(QueueFullError):
        await pacer.run(work)
    await asyncio.sleep(1)
    await pacer.run(work)


@virtual
async def test_clear_queue() -> None:
    pacer = Pacer(limit=1, interval=1)
    starts: list[float] = []
    calls = [spawn(pacer, starts), spawn(pacer, starts), spawn(pacer.key("k"), starts)]
    calls.append(spawn(pacer.key("k"), starts))
    await settle()
    pacer.key("k").clear_queue()
    assert pacer.stats()[0].queued == 1
    pacer.clear_queue()
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert [type(r) for r in results] == [float, ClearedError, float, ClearedError]


# ----------------------------------------------------------------- detection


@virtual
async def test_retry_after_pauses_before_the_caller_can_retry() -> None:
    pacer = Pacer(limit=100, interval=1, detector=HttpDetector(), pause_on_retry_after=True)
    log = record(pacer)
    response = Response(429, {"Retry-After": "30"})
    assert await pacer.run(work, 0, response) is response
    await pacer.run(work)
    assert now() == 30
    assert log[2:6] == [
        RemoteRateLimited("", 30, WALL + 30),
        Paused("", "retry_after", WALL + 30),
        Done("", "succeeded", 0, 0),
        Idle(""),
    ]
    assert Resumed("") in log


@pytest.mark.parametrize(
    ("header", "options", "expected"),
    [
        ("500", {}, 60),
        ("500", {"max_retry_after": 90}, 90),
        ("0", {"fallback_pause": 5}, 0),
        ("soon", {}, 0),
        ("soon", {"fallback_pause": 5}, 5),
        ("Thu, 01 Jan 2026 00:00:07 GMT", {}, 7),
    ],
)
@virtual
async def test_pause_length(header: str, options: dict[str, Any], expected: float) -> None:
    pacer = Pacer(
        limit=100, interval=1, detector=HttpDetector(), pause_on_retry_after=True, **options
    )
    await pacer.run(work, 0, Response(429, {"Retry-After": header}))
    await pacer.run(work)
    assert now() == expected


@virtual
async def test_overlapping_pauses_end_at_the_latest() -> None:
    pacer = Pacer(limit=100, interval=1, detector=HttpDetector(), pause_on_retry_after=True)
    calls = [
        pacer.run(work, at, Response(429, {"Retry-After": s})) for at, s in ((0, "9"), (1, "2"))
    ]
    await asyncio.gather(*calls)
    await pacer.run(work)
    assert now() == 9


@virtual
async def test_quota_pause() -> None:
    pacer = Pacer(limit=100, interval=1, detector=HttpDetector(), pause_on_quota_exhausted=True)
    api = pacer.key("api")
    exhausted = Response(200, {"RateLimit": '"default";r=0;t=40'})
    await api.run(work, 0, exhausted)
    stats = api.stats()
    assert (stats.paused, stats.pause_reason, stats.paused_until) == (True, "quota", WALL + 40)
    await api.run(work)
    assert now() == 40
    await api.run(work, 0, exhausted)
    api.clear_pause()
    await api.run(work)
    assert now() == 40


@virtual
async def test_a_broken_detector_never_affects_the_call() -> None:
    class Broken:
        def is_remote_rate_limit(self, outcome: Outcome) -> bool:
            if outcome.value == "limited":
                return True
            raise ValueError("a")

        def retry_after(self, outcome: Outcome) -> float:
            raise ValueError("b")

        def quota_exhausted_for(self, outcome: Outcome, now: float) -> float:
            raise ValueError("c")

    pacer = Pacer(limit=9, interval=1, detector=Broken(), pause_on_quota_exhausted=True)
    errors: list[str] = []
    pacer.on(ErrorEvent, lambda e: errors.append(f"{e.source} {e.error}"))
    assert await pacer.run(work, 0, 1) == 1
    assert await pacer.run(work, 0, "limited") == "limited"
    assert errors == ["detector a", "detector c", "detector b", "detector c"]


# ------------------------------------------------------------ manual pauses


@virtual
async def test_manual_pause_extends_but_never_shortens() -> None:
    pacer = Pacer(limit=9, interval=1)
    api = pacer.key("api")
    log = record(pacer)
    api.pause(5)
    api.pause(2)
    api.pause(8)
    await api.run(work)
    assert now() == 8
    assert [e.until - WALL for e in log if isinstance(e, Paused)] == [5, 8]
    api.pause(5)
    api.resume()
    await api.run(work)
    assert now() == 8
    for bad in (0, -1, float("inf"), "1"):
        with pytest.raises(ValueError, match="pause"):
            api.pause(bad)  # type: ignore[arg-type]


# --------------------------------------------------------- events and stats


@virtual
async def test_event_order_and_stats() -> None:
    pacer = Pacer(limit=1, interval=2)
    api = pacer.key("k")
    log = record(pacer)
    starts: list[float] = []
    calls = [spawn(api, starts, 3), spawn(api, starts, 3, priority=1)]
    await asyncio.sleep(1.5)
    stats = api.stats()
    assert pacer.stats() == [stats]
    assert (stats.queued, stats.running, stats.starts_in_window) == (1, 1, 1)
    assert (stats.oldest_wait, stats.longest_running) == (1.5, 1.5)
    await asyncio.gather(*calls)
    assert log == [
        Queued("k", 0, 1),
        Started("k", 0, 1),
        Queued("k", 1, 1),
        Started("k", 2, 2),
        Done("k", "succeeded", 0, 3),
        Done("k", "succeeded", 2, 3),
        Idle("k"),
    ]


@virtual
async def test_listeners_may_call_back_into_the_pacer() -> None:
    pacer = Pacer(limit=1, interval=1)
    starts: list[float] = []

    def on_started(_: Started) -> None:
        pacer.clear_queue()

    pacer.on(Started, on_started)
    calls = [spawn(pacer, starts) for _ in range(3)]
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert starts == [0, 1]
    assert [type(r) for r in results] == [float, float, ClearedError]


# ----------------------------------------------------------------- lifecycle


@virtual
async def test_idle_keys_are_evicted_and_recreated() -> None:
    created: list[str] = []

    def keys(key: str) -> None:
        created.append(key)

    pacer = Pacer(limit=1, interval=1, keys=keys, evict_idle_after=5)
    api = pacer.key("k")
    api.resume()
    api.clear_pause()
    api.clear_queue()
    await api.wait_idle()
    assert api.stats().queued == 0
    assert created == []
    await asyncio.gather(api.run(work), pacer.run(work))
    await asyncio.sleep(4.5)
    assert len(pacer.stats()) == 2
    await asyncio.sleep(1)
    assert [s.key for s in pacer.stats()] == [""]  # the default key stays
    await api.run(work)
    assert created == ["k", "", "k"]


@virtual
async def test_eviction_waits_for_the_window_and_pauses() -> None:
    pacer = Pacer(limit=1, interval=10, evict_idle_after=0)
    api = pacer.key("k")
    await api.run(work)
    api.pause(20)
    await asyncio.sleep(15)
    assert len(pacer.stats()) == 1
    await asyncio.sleep(6)
    assert pacer.stats() == []


@virtual
async def test_no_eviction_when_disabled() -> None:
    pacer = Pacer(limit=1, interval=1, evict_idle_after=None)
    await pacer.key("k").run(work)
    await asyncio.sleep(1_000_000)
    assert len(pacer.stats()) == 1


@virtual
async def test_wait_idle() -> None:
    pacer = Pacer(limit=1, interval=1)
    starts: list[float] = []
    calls = [spawn(pacer.key("a"), starts), spawn(pacer.key("b"), starts, 7)]
    await settle()
    impatient = asyncio.ensure_future(pacer.wait_idle())
    await settle()
    impatient.cancel()
    await pacer.key("a").wait_idle()
    assert now() == 0
    await pacer.wait_idle()
    assert now() == 7
    await asyncio.gather(*calls)


@virtual
async def test_aclose_rejects_queued_and_waits_for_running() -> None:
    starts: list[float] = []
    async with Pacer(limit=1, interval=1) as pacer:
        calls = [spawn(pacer, starts, 5), spawn(pacer, starts)]
        await settle()
    assert now() == 5
    assert pacer.closed
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert [type(r) for r in results] == [float, ClosedError]
    with pytest.raises(ClosedError):
        await pacer.run(work)
    pacer.key("k").pause(1)
    await pacer.aclose()
    assert pacer.stats() == []


@virtual
async def test_aclose_can_cancel_running_later() -> None:
    pacer = Pacer(limit=9, interval=1)
    log = record(pacer)
    starts: list[float] = []
    call = spawn(pacer, starts, 100)
    timed_out = spawn(pacer, starts, 100, timeout=3)
    await settle()
    closing = asyncio.ensure_future(pacer.aclose())
    await asyncio.sleep(3)
    await asyncio.gather(pacer.aclose(cancel_running=True), pacer.aclose(cancel_running=True))
    await closing
    assert now() == 3
    results = await asyncio.gather(call, timed_out, return_exceptions=True)
    assert [type(r) for r in results] == [ClosedError, CallTimeoutError]
    assert Done("", "closed", 0, 3) in log


@virtual
async def test_aclose_stops_a_granted_call_before_it_runs() -> None:
    pacer = Pacer(limit=1, interval=1)
    starts: list[float] = []
    first, second = spawn(pacer, starts), spawn(pacer, starts)
    await first
    closing: list[asyncio.Task[None]] = []

    def close(_: Started) -> None:
        for lane in pacer._lanes.values():
            lane.close()
            lane.cancel_running()
        closing.append(asyncio.ensure_future(pacer.aclose()))

    pacer.on(Started, close)
    with pytest.raises(ClosedError):
        await second
    await asyncio.gather(*closing)
    assert starts == [0]


@virtual
async def test_a_failing_block_does_not_wait_for_running_calls() -> None:
    starts: list[float] = []
    pacer = Pacer(limit=1, interval=1)
    call = spawn(pacer, starts, 100)
    with pytest.raises(KeyError):  # noqa: PT012
        async with pacer:
            await settle()
            raise KeyError
    assert now() == 0
    with pytest.raises(ClosedError):
        await call


def test_a_pacer_belongs_to_one_loop() -> None:
    pacer = Pacer(limit=1, interval=1)  # may be created outside a loop
    with asyncio.Runner() as runner:
        runner.run(pacer.run(lambda: asyncio.sleep(0)))
    with asyncio.Runner() as runner, pytest.raises(RuntimeError, match="different event loop"):
        runner.run(pacer.run(lambda: asyncio.sleep(0)))


def test_on_a_real_event_loop() -> None:
    async def main() -> list[float]:
        pacer = Pacer(limit=2, interval=0.05)
        starts: list[float] = []

        async def fn() -> None:
            starts.append(time.monotonic())

        await asyncio.gather(*(pacer.run(fn) for _ in range(6)))
        return starts

    starts = asyncio.run(main())
    # Allow for the clock's resolution; asyncio may fire a timer that much early.
    margin = time.get_clock_info("monotonic").resolution + 1e-6
    assert all(b - a >= 0.05 - margin for a, b in zip(starts, starts[2:], strict=False))
