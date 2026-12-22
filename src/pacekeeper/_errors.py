from __future__ import annotations


class PacekeeperError(Exception):
    """Base class of every error this library creates."""

    def __init__(self, message: str = "", *, key: str | None = None) -> None:
        super().__init__(message)
        self.key = key


class QueueFullError(PacekeeperError):
    """The queue is full and the new call was rejected."""


class DroppedError(PacekeeperError):
    """A queued call was removed to make room under ``overflow="drop_oldest"``."""


class ClearedError(PacekeeperError):
    """A queued call was removed by ``clear_queue()``."""


class ClosedError(PacekeeperError):
    """The pacer is, or became, closed."""


class CallTimeoutError(PacekeeperError, TimeoutError):
    """A running call reached its ``timeout``. Also a built-in ``TimeoutError``."""
