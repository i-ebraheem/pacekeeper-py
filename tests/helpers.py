"""A virtual-time event loop: sleeping costs nothing and timing is exact."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable, Coroutine
from typing import Any, ParamSpec

P = ParamSpec("P")

WALL = 1_767_225_600.0  # 2026-01-01T00:00:00Z


class VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        super().__init__()
        self.now = 0.0
        selector = self._selector  # type: ignore[attr-defined]
        real_select = selector.select

        def select(timeout: float | None = None) -> Any:
            if timeout is None:
                raise RuntimeError("deadlock: nothing is scheduled")
            self.now += max(timeout, 0)
            return real_select(0)

        selector.select = select

    def time(self) -> float:
        return self.now


def virtual(test: Callable[P, Coroutine[Any, Any, None]]) -> Callable[P, None]:
    """Run an async test on a fresh ``VirtualLoop``."""

    @functools.wraps(test)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> None:
        with asyncio.Runner(loop_factory=VirtualLoop) as runner:
            runner.run(test(*args, **kwargs))

    return wrapper


def now() -> float:
    return asyncio.get_running_loop().time()


async def settle() -> None:
    """Let every ready callback run without moving time."""
    for _ in range(10):
        await asyncio.sleep(0)


async def work(duration: float = 0.0, value: Any = None) -> Any:
    await asyncio.sleep(duration)
    return value


class Response:
    def __init__(self, status_code: int = 200, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
