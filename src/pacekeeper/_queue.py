from __future__ import annotations

from bisect import bisect_left, insort
from collections import OrderedDict
from typing import Generic, TypeVar

T = TypeVar("T")


class PriorityQueue(Generic[T]):
    """Higher priority first, arrival order within a priority, O(1) removal.

    Buckets are ``OrderedDict`` rather than ``dict``: finding the first item of
    a ``dict`` slows down as items are deleted from its front.
    """

    __slots__ = ("_buckets", "_priorities", "_size")

    def __init__(self) -> None:
        self._buckets: dict[int, OrderedDict[T, None]] = {}
        self._priorities: list[int] = []  # ascending, only non-empty buckets
        self._size = 0

    def __len__(self) -> int:
        return self._size

    def push(self, item: T, priority: int) -> None:
        bucket = self._buckets.get(priority)
        if bucket is None:
            bucket = self._buckets[priority] = OrderedDict()
            insort(self._priorities, priority)
        bucket[item] = None
        self._size += 1

    def peek(self) -> T | None:
        """Oldest item of the highest priority."""
        return self._first(-1)

    def peek_lowest(self) -> T | None:
        """Oldest item of the lowest priority."""
        return self._first(0)

    def _first(self, index: int) -> T | None:
        if not self._priorities:
            return None
        return next(iter(self._buckets[self._priorities[index]]))

    def lowest_priority(self) -> int | None:
        return self._priorities[0] if self._priorities else None

    def remove(self, item: T, priority: int) -> bool:
        """Remove ``item``. Returns False if it was not queued."""
        bucket = self._buckets.get(priority)
        if bucket is None or item not in bucket:
            return False
        del bucket[item]
        self._size -= 1
        if not bucket:
            del self._buckets[priority]
            del self._priorities[bisect_left(self._priorities, priority)]
        return True

    def drain(self) -> list[T]:
        """Remove every item and return them, highest priority first."""
        items = [item for p in reversed(self._priorities) for item in self._buckets[p]]
        self._buckets.clear()
        self._priorities.clear()
        self._size = 0
        return items
