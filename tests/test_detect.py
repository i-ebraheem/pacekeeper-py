from __future__ import annotations

from typing import Any

import httpx
import pytest
from helpers import WALL as NOW
from helpers import Response

from pacekeeper import HttpDetector, Outcome
from pacekeeper._detect import parse_retry_after, quota_reset, read_header, resolve_retry_after

DAY = 86_400


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("30", 30),
        ("0", 0),
        (" 30 ", 30),
        ("\t5\t", 5),
        ("9007199254740991", 9007199254740991),
        ("Thu, 01 Jan 2026 00:00:45 GMT", 45),
        ("Wed, 31 Dec 2025 23:59:00 GMT", 0),  # in the past
        ("Thursday, 01-Jan-26 00:01:00 GMT", 60),
        ("Saturday, 01-Jan-77 00:00:00 GMT", 0),  # 51 years ahead means 1977
        ("Wednesday, 01-Jan-76 00:00:00 GMT", 3_345_062_400 - NOW),  # 50 years ahead: 2076
        ("Thu Jan  1 00:00:10 2026", 10),
        ("Sat Jan 10 00:00:00 2026", 9 * DAY),
        ("Mon, 01 Jan 2026 00:00:05 GMT", 5),  # day names are not checked against the date
        ("Thu, 01 Jan 2026 00:00:60 GMT", 60),
        ("Tue, 29 Feb 2028 00:00:00 GMT", 789 * DAY),
    ],
)
def test_parse_retry_after(value: str, expected: float) -> None:
    assert parse_retry_after(value, NOW) == expected


@pytest.mark.parametrize(
    "value",
    [
        *("-5", "1.5", "0x10", "1e3", "", " ", "+3", "9" * 400, "9" * 5000, "soon", "30s", "٣"),
        "30\n",
        "9007199254740993",
        "Xyz, 01 Jan 2026 00:00:05 GMT",
        "thu, 01 Jan 2026 00:00:05 GMT",
        "Thu, 01 jan 2026 00:00:05 GMT",
        "Mon, 31 Nov 2026 00:00:00 GMT",
        "Thu, 29 Feb 2026 00:00:00 GMT",
        "Sat, 01 Jan 0000 00:00:00 GMT",
        "Thu, 01 Jan 2026 24:00:00 GMT",
        "Thu, 01 Jan 2026 00:60:00 GMT",
        "Thu, 01 Jan 2026 00:00:61 GMT",
        "Thu, 1 Jan 2026 00:00:05 GMT",
        "Thu, 01 Jan 2026 00:00:05 UTC",
        "Thu,  01 Jan 2026 00:00:05 GMT",
        "2026-01-01T00:00:05Z",
        "Thursday, 01-Jan-2026 00:00:05 GMT",
        "Thu Jan 1 00:00:10 2026",
    ],
)
def test_parse_retry_after_ignores_invalid_values(value: str) -> None:
    assert parse_retry_after(value, NOW) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(1.5, 1.5), (0, 0), ("2", 2), ("soon", None), (None, None), (True, None), ({}, None)]
    + [(n, None) for n in (float("nan"), -1, float("inf"), float("-inf"))],
)
def test_resolve_retry_after(raw: object, expected: float | None) -> None:
    assert resolve_retry_after(raw, NOW) == expected


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        (httpx.Headers({"Retry-After": "30"}), "30"),
        (httpx.Headers(), None),
        ({"Retry-After": "7"}, "7"),
        ({"RETRY-AFTER": 8}, "8"),
        ({"retry-after": b" 9 "}, "9"),
        ({"retry-after": True}, None),
        ({}, None),
        (None, None),
        ("x", None),
    ],
)
def test_read_header(headers: object, expected: str | None) -> None:
    assert read_header(headers, "retry-after") == expected


X_LEFT, X_RESET, X_AFTER = (
    "X-RateLimit-Remaining",
    "X-RateLimit-Reset",
    "X-RateLimit-Reset-After",
)


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"RateLimit": '"default";r=0;t=30'}, 30),
        ({"RateLimit": '"a";r=0;t=5, "b";r=0;t=60, "c";r=9;t=99'}, 60),
        ({"RateLimit": '"default";r=4;t=30'}, None),
        ({"RateLimit": '"default";r=0'}, None),
        ({"RateLimit": '"default";r=0;t=1.5'}, None),
        ({"RateLimit": '"default";r=5;t=30', X_LEFT: "0", X_RESET: "9"}, None),
        ({"RateLimit-Remaining": "0", "RateLimit-Reset": "12"}, 12),
        ({"RateLimit-Remaining": "3", "RateLimit-Reset": "12"}, None),
        ({"RateLimit-Remaining": "0"}, None),
        ({X_LEFT: "0", X_RESET: str(int(NOW) + 90)}, 90),
        ({X_LEFT: "0", X_RESET: "45"}, 45),
        ({X_LEFT: "0", X_RESET: str(int(NOW) + 90), X_AFTER: "1.25"}, 1.25),
        ({X_LEFT: "1", X_RESET: "45"}, None),
        ({X_LEFT: "0", X_RESET: str(int(NOW) - 5)}, None),
        ({X_LEFT: "0", X_RESET: "x"}, None),
        ({X_LEFT: "0", X_AFTER: "9" * 400}, None),
        ({}, None),
    ],
)
def test_quota_reset(headers: dict[str, str], expected: float | None) -> None:
    assert quota_reset(headers, NOW) == expected
    assert quota_reset(httpx.Headers(headers), NOW) == expected


class AiohttpStyleError(Exception):
    status = 429
    headers = {"Retry-After": "4"}  # noqa: RUF012


class FalsyResponse(Response):
    """requests.Response is falsy when its status is an error."""

    def __bool__(self) -> bool:
        return False


class RequestsStyleError(Exception):
    response = FalsyResponse(429, {"Retry-After": "4"})


def httpx_error() -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.com")
    response = httpx.Response(429, headers={"Retry-After": "4"}, request=request)
    return httpx.HTTPStatusError("429", request=request, response=response)


@pytest.mark.parametrize(
    "outcome",
    [
        Outcome(httpx.Response(429, headers={"Retry-After": "4"})),
        Outcome(FalsyResponse(429, {"Retry-After": "4"})),
        Outcome(error=httpx_error()),
        Outcome(error=RequestsStyleError()),
        Outcome(error=AiohttpStyleError()),
    ],
)
def test_http_detector_reads_responses_and_errors(outcome: Outcome) -> None:
    detector = HttpDetector()
    assert detector.is_remote_rate_limit(outcome)
    assert detector.retry_after(outcome) == "4"


@pytest.mark.parametrize("value", [None, 429, "429", Response(200), Response(503)])
def test_http_detector_ignores_everything_else(value: Any) -> None:
    detector = HttpDetector()
    assert not detector.is_remote_rate_limit(Outcome(value))
    assert not detector.is_remote_rate_limit(Outcome(error=ValueError(value)))
    assert detector.retry_after(Outcome(value)) is None
    assert detector.quota_exhausted_for(Outcome(value), NOW) is None


def test_http_detector_statuses() -> None:
    detector = HttpDetector(statuses=[429, 503])
    assert detector.is_remote_rate_limit(Outcome(Response(503)))
    with pytest.raises(TypeError, match="statuses"):
        HttpDetector(statuses=["429"])  # type: ignore[list-item]
