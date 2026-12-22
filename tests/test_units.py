from __future__ import annotations

import math
import pickle
from typing import Any

import pytest

from pacekeeper import (
    CallTimeoutError,
    ErrorEvent,
    HttpDetector,
    Idle,
    PacekeeperError,
    Pacer,
    QueueFullError,
    Resumed,
)
from pacekeeper._events import Emitter
from pacekeeper._queue import PriorityQueue
from pacekeeper._window import StartWindow


def test_window_is_half_open() -> None:
    window = StartWindow(2, 10)
    for t in (0, 4):
        assert window.next_allowed_at(t) == t
        window.reserve()
        window.commit(t)
    assert window.next_allowed_at(5) == 10
    assert window.used(9.99) == 2
    assert window.next_allowed_at(10) == 10
    assert window.used(10) == 1
    assert window.newest == 4


def test_window_counts_a_reserved_slot_until_it_commits_or_is_released() -> None:
    window = StartWindow(1, 10)
    window.reserve()
    assert window.next_allowed_at(1000) == math.inf
    window.release()
    assert window.next_allowed_at(1000) == 1000
    window.reserve()
    window.commit(1003)  # counts from when it really began
    assert window.next_allowed_at(1010) == 1013


def test_queue_order_and_removal() -> None:
    queue: PriorityQueue[str] = PriorityQueue()
    assert queue.peek() is None
    assert queue.lowest_priority() is None
    for item, priority in [("a", 0), ("b", 5), ("c", 0), ("d", -1), ("e", 5)]:
        queue.push(item, priority)
    assert (queue.peek(), queue.peek_lowest(), queue.lowest_priority()) == ("b", "d", -1)
    assert queue.remove("b", 5)
    assert not queue.remove("b", 5)
    assert not queue.remove("zz", 99)
    assert len(queue) == 4
    assert queue.drain() == ["e", "a", "c", "d"]
    assert len(queue) == 0


def test_emitter_isolates_listeners() -> None:
    emitter = Emitter()
    seen: list[object] = []

    def bad(_: object) -> None:
        raise ValueError("bad")

    emitter.on(Idle, bad)
    off = emitter.on(Idle, seen.append)
    emitter.on(Idle, seen.append)  # the same listener is added once
    emitter.on(ErrorEvent, bad)  # its own error is dropped
    emitter.on(ErrorEvent, lambda e: seen.append((e.source, str(e.error))))
    emitter.emit(Idle("k"))
    assert seen == [("listener", "bad"), Idle("k")]
    off()
    off()
    emitter.off(Resumed, bad)
    emitter.emit(Idle("k"))
    assert seen[2:] == [("listener", "bad")]


def test_emitter_rejects_bad_arguments() -> None:
    async def listener(_: object) -> None: ...

    with pytest.raises(TypeError, match="not async"):
        Emitter().on(Idle, listener)
    with pytest.raises(TypeError, match="event class"):
        Emitter().on("idle", print)  # type: ignore[arg-type]


def test_errors() -> None:
    error = CallTimeoutError("late", key="k")
    assert isinstance(error, TimeoutError)
    assert isinstance(error, PacekeeperError)
    for original in (error, QueueFullError("full", key="k")):
        copy = pickle.loads(pickle.dumps(original))
        assert (type(copy), str(copy), copy.key) == (type(original), str(original), "k")


class MinimalDetector:
    def is_remote_rate_limit(self, outcome: object) -> bool:
        return False


@pytest.mark.parametrize(
    ("options", "field"),
    [
        *(({"limit": v}, "limit") for v in (0, -1, 1.5, True, "1", None, 1_000_001)),
        *(({"interval": v}, "interval") for v in (0, -1, math.inf, math.nan, "1", None, True)),
        *(({"max_concurrent": v}, "max_concurrent") for v in (0, 1.5, math.inf, True)),
        *(({"max_queue_size": v}, "max_queue_size") for v in (-1, 1.5)),
        ({"overflow": "drop-oldest"}, "overflow"),
        ({"detector": object()}, "detector"),
        ({"detector": HttpDetector}, "detector"),
        ({"pause_on_retry_after": True}, "pause_on_retry_after"),
        ({"pause_on_retry_after": 1}, "pause_on_retry_after"),
        ({"pause_on_quota_exhausted": True}, "pause_on_quota_exhausted"),
        (
            {"pause_on_quota_exhausted": True, "detector": MinimalDetector()},
            "pause_on_quota_exhausted",
        ),
        *(({"max_retry_after": v}, "max_retry_after") for v in (-1, math.inf, None)),
        ({"fallback_pause": 0}, "fallback_pause"),
        ({"fallback_pause": 5}, "fallback_pause"),
        ({"evict_idle_after": -1}, "evict_idle_after"),
        ({"keys": {}}, "keys"),
        ({"max_concurent": 1}, "max_concurent"),
    ],
)
def test_invalid_options(options: dict[str, Any], field: str) -> None:
    with pytest.raises((TypeError, ValueError), match=field):
        Pacer(**{"limit": 1, "interval": 1, **options})
