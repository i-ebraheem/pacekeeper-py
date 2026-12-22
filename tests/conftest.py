from __future__ import annotations

import asyncio
import time

import pytest
from helpers import WALL


@pytest.fixture(autouse=True)
def wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tie ``time.time()``, as the library sees it, to the virtual loop's clock."""

    class FakeTime:
        gmtime = staticmethod(time.gmtime)

        @staticmethod
        def time() -> float:
            return WALL + asyncio.get_running_loop().time()

    monkeypatch.setattr("pacekeeper._lane.time", FakeTime)
