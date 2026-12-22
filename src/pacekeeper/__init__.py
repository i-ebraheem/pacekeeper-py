"""Pace outgoing asyncio calls so a program stays under a remote service's rate limit."""

from ._detect import Detector, HttpDetector, Outcome
from ._errors import (
    CallTimeoutError,
    ClearedError,
    ClosedError,
    DroppedError,
    PacekeeperError,
    QueueFullError,
)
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
from ._lane import PacerStats
from ._options import KeyOptions
from ._pacer import KeyHandle, Pacer

__all__ = [
    "CallResult",
    "CallTimeoutError",
    "ClearedError",
    "ClosedError",
    "Detector",
    "Done",
    "DroppedError",
    "ErrorEvent",
    "Event",
    "HttpDetector",
    "Idle",
    "KeyHandle",
    "KeyOptions",
    "Outcome",
    "PacekeeperError",
    "Pacer",
    "PacerStats",
    "PauseReason",
    "Paused",
    "QueueFullError",
    "Queued",
    "RemoteRateLimited",
    "Resumed",
    "Started",
]
