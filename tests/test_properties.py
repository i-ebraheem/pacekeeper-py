"""Random programs must hold every guarantee the README makes."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from helpers import VirtualLoop, now, settle
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from pacekeeper import ErrorEvent, Outcome, Pacer, Paused, Resumed, Started

KEYS = ("a", "b", "c")
# Times are multiples of 1/64 s, so floating-point sums are exact.
TICK = 1 / 64


def ticks(low: int, high: int) -> st.SearchStrategy[float]:
    return st.integers(low, high).map(lambda n: n * TICK)


@dataclass(frozen=True)
class Run:
    key: str
    duration: float
    priority: int
    ending: str
    retry_after: float
    timeout: float | None


@dataclass(frozen=True)
class Cancel:
    index: int


@dataclass(frozen=True)
class Control:
    key: str
    action: str
    seconds: float


@dataclass(frozen=True)
class Advance:
    seconds: float


runs = st.builds(
    Run,
    key=st.sampled_from(KEYS),
    duration=ticks(0, 30),
    priority=st.integers(-1, 1),
    ending=st.sampled_from(["return", "raise", "limited"]),
    retry_after=ticks(0, 40),
    timeout=st.none() | ticks(1, 30),
)
steps = st.lists(
    st.one_of(
        runs,
        runs,
        runs,
        st.builds(Advance, ticks(0, 25)),
        st.builds(Advance, ticks(0, 25)),
        st.builds(Cancel, st.integers(0, 30)),
        st.builds(
            Control,
            st.sampled_from(KEYS),
            st.sampled_from(["pause", "resume", "clear_pause", "clear_queue"]),
            ticks(1, 40),
        ),
    ),
    max_size=60,
)
configs = st.fixed_dictionaries(
    {
        "limit": st.integers(1, 4),
        "interval": ticks(1, 20),
        "max_concurrent": st.sampled_from([1, 2, 3, None]),
        "max_queue_size": st.sampled_from([0, 2, None]),
        "overflow": st.sampled_from(["reject", "drop_oldest"]),
        "pause_on_retry_after": st.booleans(),
        "max_retry_after": ticks(0, 30),
    }
)


class LimitedDetector:
    def is_remote_rate_limit(self, outcome: Outcome) -> bool:
        return isinstance(outcome.value, tuple)

    def retry_after(self, outcome: Outcome) -> float:
        seconds: float = outcome.value[1]
        return seconds


@dataclass
class Submitted:
    step: Run
    submitted_at: float
    value: object
    error: Exception = field(default_factory=lambda: RuntimeError("own error"))
    ran: int = 0


async def run_program(config: dict[str, Any], program: list[Any], cancel_running: bool) -> None:
    pacer = Pacer(**config, detector=LimitedDetector(), evict_idle_after=5 * TICK)
    limit, interval, cap = config["limit"], config["interval"], config["max_concurrent"]
    starts: dict[str, list[float]] = defaultdict(list)
    order: dict[tuple[str, int], list[int]] = defaultdict(list)
    running: dict[str, int] = defaultdict(int)
    calls: list[tuple[Submitted, asyncio.Task[Any]]] = []
    paused: set[str] = set()
    violations: list[str] = []

    def on_started(event: Started) -> None:
        if event.key in paused:
            violations.append(f"started while paused: {event}")

    pacer.on(Paused, lambda e: paused.add(e.key))
    pacer.on(Resumed, lambda e: paused.discard(e.key))
    pacer.on(Started, on_started)
    pacer.on(ErrorEvent, lambda e: violations.append(f"error event: {e}"))

    async def body(index: int, call: Submitted) -> object:
        key = call.step.key
        call.ran += 1
        starts[key].append(now())
        order[key, call.step.priority].append(index)
        running[key] += 1
        if cap is not None and running[key] > cap:
            violations.append(f"{running[key]} running on {key}")
        try:
            await asyncio.sleep(call.step.duration)
            if call.step.ending == "raise":
                raise call.error
            return call.value
        finally:
            running[key] -= 1

    for step in program:
        match step:
            case Run():
                limited = step.ending == "limited"
                value = ("limited", step.retry_after) if limited else object()
                call = Submitted(step, now(), value)
                paced = pacer.key(step.key).run(
                    body, len(calls), call, priority=step.priority, timeout=step.timeout
                )
                calls.append((call, asyncio.ensure_future(paced)))
            case Cancel(index) if index < len(calls):
                calls[index][1].cancel()
            case Control(key, "pause", seconds):
                pacer.key(key).pause(seconds)
            case Control(key, action, _):
                getattr(pacer.key(key), action)()
            case Advance(seconds):
                await asyncio.sleep(seconds)
        await settle()
        for stats in pacer.stats():
            # No idle gap: calls wait only while something blocks them.
            free = cap is None or stats.running < cap
            if stats.queued and not stats.paused and free:
                assert stats.starts_in_window == limit

    await pacer.aclose(cancel_running=cancel_running)
    await settle()
    assert not violations
    assert pacer.stats() == []

    for call, task in calls:
        assert task.done()
        assert call.ran <= 1
        if task.cancelled():
            continue
        error = task.exception()
        if error is None:
            assert task.result() is call.value
        if call.ran and error is not None:
            assert error is call.error or type(error).__name__ in (
                "CallTimeoutError",
                "ClosedError",
            )

    for times in starts.values():
        assert all(
            later - first >= interval for first, later in zip(times, times[limit:], strict=False)
        )
    for indexes in order.values():
        assert indexes == sorted(indexes)


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(config=configs, program=steps, cancel_running=st.booleans())
def test_random_programs(config: dict[str, Any], program: list[Any], cancel_running: bool) -> None:
    with asyncio.Runner(loop_factory=VirtualLoop) as runner:
        runner.run(run_program(config, program, cancel_running))
