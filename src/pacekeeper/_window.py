from __future__ import annotations

import math
from collections import deque


class StartWindow:
    """Rolling log of start times.

    A slot is taken in two steps. ``reserve()`` claims it when the pacer lets a
    call go; ``commit()`` records the time when the call's task actually wakes
    up and begins. A reserved slot always counts as used, so a busy event loop
    that delays the wake-up can never squeeze extra starts into one window.

    The window is half-open: a start at ``t`` counts while ``now < t + interval``.
    """

    __slots__ = ("_interval", "_limit", "_newest", "_reserved", "_times")

    def __init__(self, limit: int, interval: float) -> None:
        self._limit = limit
        self._interval = interval
        self._times: deque[float] = deque()
        self._reserved = 0
        self._newest = -math.inf

    @property
    def newest(self) -> float:
        """Time of the most recent start, or ``-inf``."""
        return self._newest

    def _prune(self, now: float) -> None:
        times = self._times
        while times and times[0] + self._interval <= now:
            times.popleft()

    def next_allowed_at(self, now: float) -> float:
        """Earliest time one more start keeps the limit.

        ``inf`` when every slot is reserved: a commit or release must come first.
        """
        self._prune(now)
        if len(self._times) + self._reserved < self._limit:
            return now
        return self._times[0] + self._interval if self._times else math.inf

    def reserve(self) -> None:
        self._reserved += 1

    def commit(self, now: float) -> None:
        self._reserved -= 1
        self._times.append(now)
        self._newest = now

    def release(self) -> None:
        """Give back a reserved slot whose call never began."""
        self._reserved -= 1

    def used(self, now: float) -> int:
        self._prune(now)
        return len(self._times) + self._reserved
