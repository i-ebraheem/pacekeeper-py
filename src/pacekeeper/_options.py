from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any, Literal, TypedDict

from ._detect import Detector, is_number

MAX_LIMIT = 1_000_000

Overflow = Literal["reject", "drop_oldest"]


class KeyOptions(TypedDict, total=False):
    """Per-key settings a ``keys`` resolver may return. Missing ones use the pacer's."""

    limit: int
    interval: float
    max_concurrent: int | None
    max_queue_size: int | None
    overflow: Overflow
    pause_on_retry_after: bool
    max_retry_after: float
    fallback_pause: float | None
    pause_on_quota_exhausted: bool
    detector: Detector | None


def _is_int(value: object, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def is_positive(value: Any) -> bool:
    return is_number(value) and math.isfinite(value) and value > 0


def is_non_negative(value: Any) -> bool:
    return is_number(value) and math.isfinite(value) and value >= 0


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedOptions:
    limit: int
    interval: float
    max_concurrent: int | None = None
    max_queue_size: int | None = None
    overflow: Overflow = "reject"
    pause_on_retry_after: bool = False
    max_retry_after: float = 60.0
    fallback_pause: float | None = None
    pause_on_quota_exhausted: bool = False
    detector: Detector | None = None

    def validate(self, where: str) -> None:
        def check(ok: bool, field: str, expected: str, kind: type[Exception] = ValueError) -> None:
            if not ok:
                value = getattr(self, field)
                raise kind(f"Invalid {field} {where}: expected {expected}, received {value!r}")

        check(
            _is_int(self.limit, 1) and self.limit <= MAX_LIMIT,
            "limit",
            f"an integer from 1 to {MAX_LIMIT}",
        )
        check(is_positive(self.interval), "interval", "a finite number of seconds greater than 0")
        check(
            self.max_concurrent is None or _is_int(self.max_concurrent, 1),
            "max_concurrent",
            "an integer >= 1 or None",
        )
        check(
            self.max_queue_size is None or _is_int(self.max_queue_size, 0),
            "max_queue_size",
            "an integer >= 0 or None",
        )
        check(self.overflow in ("reject", "drop_oldest"), "overflow", "'reject' or 'drop_oldest'")
        for flag in ("pause_on_retry_after", "pause_on_quota_exhausted"):
            check(isinstance(getattr(self, flag), bool), flag, "a bool", TypeError)
        check(
            self.detector is None
            or (
                not isinstance(self.detector, type)
                and callable(getattr(self.detector, "is_remote_rate_limit", None))
            ),
            "detector",
            "an object with an is_remote_rate_limit method",
            TypeError,
        )
        check(
            not self.pause_on_retry_after or self.detector is not None,
            "pause_on_retry_after",
            "a detector to be set when True",
        )
        check(
            not self.pause_on_quota_exhausted
            or callable(getattr(self.detector, "quota_exhausted_for", None)),
            "pause_on_quota_exhausted",
            "a detector with quota_exhausted_for to be set when True",
        )
        check(is_non_negative(self.max_retry_after), "max_retry_after", "a finite number >= 0")
        check(
            self.fallback_pause is None or is_positive(self.fallback_pause),
            "fallback_pause",
            "a finite number greater than 0 or None",
        )
        check(
            self.fallback_pause is None or self.pause_on_retry_after,
            "fallback_pause",
            "pause_on_retry_after to be True when set",
        )

    def override(self, override: object, key: str) -> ResolvedOptions:
        """Merge what the ``keys`` resolver returned for ``key`` and validate it."""
        if override is None:
            return self
        if not isinstance(override, Mapping):
            raise TypeError(
                f"keys({key!r}) must return a dict or None, received {type(override).__name__}"
            )
        merged: dict[str, Any] = {f.name: getattr(self, f.name) for f in fields(self)}
        if unknown := [name for name in override if name not in merged]:
            raise TypeError(
                f"Unknown option {unknown[0]!r} returned by keys({key!r}); "
                f"known options: {', '.join(merged)}"
            )
        resolved = ResolvedOptions(**{**merged, **override})
        resolved.validate(f"for key {key!r}")
        return resolved
