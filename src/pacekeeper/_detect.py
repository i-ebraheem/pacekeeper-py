from __future__ import annotations

import calendar
import math
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class Outcome:
    """How a call ended: the value it returned, or the exception it raised."""

    value: Any = None
    error: Exception | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


class Detector(Protocol):
    """Decides whether a call's outcome means the remote service rate-limited us.

    Two more methods are optional:

    ``retry_after(outcome) -> float | str | None``
        How long the service asked us to wait: seconds as a number, or the raw
        ``Retry-After`` header value (seconds or HTTP-date) as a string.

    ``quota_exhausted_for(outcome, now) -> float | None``
        Called for every finished call on a key with ``pause_on_quota_exhausted``.
        When the response shows no requests are left, return the seconds until
        the quota resets. ``now`` is the current ``time.time()``.
    """

    def is_remote_rate_limit(self, outcome: Outcome, /) -> bool: ...


_DAY_SHORT = "(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
_DAY_LONG = "(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH = f"(?P<month>{'|'.join(_MONTHS)})"
_TIME = "(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"

# RFC 9110 section 5.6.7. Case-sensitive, fixed patterns.
_HTTP_DATES = (
    re.compile(f"{_DAY_SHORT}, (?P<day>[0-9]{{2}}) {_MONTH} (?P<year>[0-9]{{4}}) {_TIME} GMT"),
    re.compile(f"{_DAY_LONG}, (?P<day>[0-9]{{2}})-{_MONTH}-(?P<year>[0-9]{{2}}) {_TIME} GMT"),
    re.compile(f"{_DAY_SHORT} {_MONTH} (?P<day> [0-9]|[0-9]{{2}}) {_TIME} (?P<year>[0-9]{{4}})"),
)
_INTEGER = re.compile("[0-9]+")
_SECONDS = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_MAX_DELAY_SECONDS = 2**53 - 1
# Reset values at or above this are epoch seconds, not a delay (2001-09-09).
_EPOCH_SECONDS_FROM = 1e9


def _parse_http_date(value: str, now: float) -> float | None:
    match = next((m for p in _HTTP_DATES if (m := p.fullmatch(value))), None)
    if match is None:
        return None
    year = int(match["year"])
    if len(match["year"]) == 2:
        # More than 50 years in the future means the past century.
        current = time.gmtime(now).tm_year
        year += current - current % 100
        if year - current > 50:
            year -= 100
    month, day = _MONTHS.index(match["month"]) + 1, int(match["day"])
    hour, minute, second = int(match["hour"]), int(match["minute"]), int(match["second"])
    if hour > 23 or minute > 59 or second > 60:  # 60 is a leap second
        return None
    try:
        date(year, month, day)
    except ValueError:
        return None
    return calendar.timegm((year, month, day, hour, minute, second))


def parse_retry_after(value: str, now: float) -> float | None:
    """Parse a ``Retry-After`` value (RFC 9110 section 10.2.3) into seconds.

    A date in the past gives 0. Returns None for anything invalid.
    """
    value = value.strip(" \t")
    if _INTEGER.fullmatch(value):
        seconds = float(value)
        return seconds if seconds <= _MAX_DELAY_SECONDS else None
    at = _parse_http_date(value, now)
    return None if at is None else max(0.0, at - now)


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def resolve_retry_after(raw: object, now: float) -> float | None:
    """Turn a detector's ``retry_after`` result into seconds, or None for "not given"."""
    if isinstance(raw, str):
        return parse_retry_after(raw, now)
    if isinstance(raw, (int, float)) and is_number(raw) and math.isfinite(raw) and raw >= 0:
        return float(raw)
    return None


def read_header(headers: object, name: str) -> str | None:
    """Read a header from any mapping-like object, ignoring case."""
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    value = getter(name) if callable(getter) else None
    if value is None and isinstance(headers, Mapping):
        value = next((v for k, v in headers.items() if str(k).lower() == name.lower()), None)
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    if isinstance(value, str):
        return value.strip()
    return str(value) if is_number(value) else None


def _from_rate_limit_field(field: str) -> float | None:
    """Longest ``t`` among the policies with ``r=0`` in ``"default";r=0;t=30``."""
    longest: float | None = None
    for policy in field.split(","):
        params = {}
        for param in policy.split(";")[1:]:
            name, _, raw = param.partition("=")
            params[name.strip()] = raw.strip()
        if params.get("r") == "0" and _INTEGER.fullmatch(params.get("t", "")):
            longest = max(longest or 0.0, float(params["t"]))
    return longest


def quota_reset(headers: object, now: float) -> float | None:
    """Seconds until the quota resets when no requests are left, else None.

    Understands, in this order:

    - ``RateLimit: "policy";r=0;t=30`` (current IETF draft)
    - ``RateLimit-Remaining`` with ``RateLimit-Reset`` (delay in seconds)
    - ``X-RateLimit-Remaining`` with ``X-RateLimit-Reset-After`` (delay) or
      ``X-RateLimit-Reset`` (epoch seconds when at least 1e9, else a delay)
    """
    seconds: float | None = None
    if (field := read_header(headers, "ratelimit")) is not None:
        seconds = _from_rate_limit_field(field)
    elif (remaining := read_header(headers, "ratelimit-remaining")) is not None:
        reset = read_header(headers, "ratelimit-reset") or ""
        if remaining == "0" and _SECONDS.fullmatch(reset):
            seconds = float(reset)
    elif read_header(headers, "x-ratelimit-remaining") == "0":
        after = read_header(headers, "x-ratelimit-reset-after") or ""
        reset = read_header(headers, "x-ratelimit-reset") or ""
        if _SECONDS.fullmatch(after):
            seconds = float(after)
        elif _SECONDS.fullmatch(reset):
            seconds = float(reset)
            if seconds >= _EPOCH_SECONDS_FROM:
                seconds -= now
    if seconds is None or not math.isfinite(seconds) or seconds <= 0:
        return None
    return seconds


class HttpDetector:
    """Detects rate limits in the responses and errors of common HTTP clients.

    Works with httpx, aiohttp, requests and anything shaped like them, and
    imports none of them. It looks at the returned response, or at the
    exception raised by ``raise_for_status()``: its ``response`` (httpx,
    requests) or the exception itself (aiohttp).
    """

    def __init__(self, statuses: Iterable[int] = (429,)) -> None:
        self.statuses = frozenset(statuses)
        if not all(isinstance(s, int) and not isinstance(s, bool) for s in self.statuses):
            raise TypeError("HttpDetector: expected statuses to be integers")

    @staticmethod
    def _response(outcome: Outcome) -> object:
        if outcome.error is None:
            return outcome.value
        # Compare with None: a requests.Response is falsy when its status is an error.
        response = getattr(outcome.error, "response", None)
        return outcome.error if response is None else response

    def is_remote_rate_limit(self, outcome: Outcome) -> bool:
        response = self._response(outcome)
        status = getattr(response, "status_code", None)
        if status is None:
            status = getattr(response, "status", None)
        return isinstance(status, int) and status in self.statuses

    def retry_after(self, outcome: Outcome) -> str | None:
        return read_header(getattr(self._response(outcome), "headers", None), "retry-after")

    def quota_exhausted_for(self, outcome: Outcome, now: float) -> float | None:
        return quota_reset(getattr(self._response(outcome), "headers", None), now)
