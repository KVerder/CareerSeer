"""Gateway building blocks: redaction, request keys, rate limits, retries, robots.txt."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from careerseer.gateway.keys import merge_params, request_key
from careerseer.gateway.ratelimit import HostRateLimiter
from careerseer.gateway.redact import REDACTED, Redactor, is_secret_param
from careerseer.gateway.retry import (
    backoff_delay,
    is_quota_failure,
    is_transient_status,
    parse_retry_after,
)
from careerseer.gateway.robots import RobotsPolicy
from careerseer.rng import make_rng
from careerseer.testing import FakeClock

SECRET = "fake-secret-value-42"


def test_redactor_removes_secret_params_placeholders_and_values() -> None:
    redactor = Redactor([SECRET, "abc"])
    url = f"https://api.example.com/{{secret:jooble_api_key}}/x?app_key={SECRET}&q=data&id=7"
    assert redactor.url(url, ["id"]) == f"https://api.example.com/{REDACTED}/x?q=data"
    assert redactor.text(f"failed: {SECRET} and abc") == f"failed: {REDACTED} and abc"
    assert redactor.text("fake-secret-value%2042") == "fake-secret-value%2042"
    encoded = Redactor(["a b/c?d=e"]).text("x=a%20b%2Fc%3Fd%3De")
    assert encoded == f"x={REDACTED}"
    assert redactor.url(f"not a url {SECRET}") == f"not a url {REDACTED}"
    assert is_secret_param("API_KEY")
    assert is_secret_param("custom", ["Custom"])
    assert not is_secret_param("q")


def test_request_key_ignores_secrets_and_param_order() -> None:
    redactor = Redactor([SECRET])
    a = redactor.url(merge_params("https://api.example.com/s?b=2", (("a", "1"), ("key", SECRET))))
    b = redactor.url(merge_params("https://API.example.com/s?a=1&key=other", (("b", "2"),)))
    assert a == b == "https://api.example.com/s?a=1&b=2"
    key = request_key("get", a, b"", None)
    assert key == request_key("GET", b, b"", "")
    assert key != request_key("GET", b, b"", "de")
    assert key != request_key("POST", b, b"{}", None)
    assert merge_params("https://x.example/p", ()) == "https://x.example/p"


def test_rate_limiter_spaces_requests_per_host() -> None:
    clock = FakeClock()
    limiter = HostRateLimiter(clock, 1.0, {"fast.example": 0.25})
    assert limiter.acquire("a.example") == 0
    assert limiter.acquire("a.example") == pytest.approx(1.0)
    assert limiter.acquire("fast.example") == 0
    assert limiter.acquire("fast.example") == pytest.approx(0.25)
    clock.advance(10)
    assert limiter.acquire("a.example") == 0
    assert clock.sleeps == [pytest.approx(1.0), pytest.approx(0.25)]
    with pytest.raises(ValueError, match="non-negative"):
        HostRateLimiter(clock, -1)
    with pytest.raises(ValueError, match="non-negative"):
        HostRateLimiter(clock, 1, {"x": -1})


def test_retry_classification() -> None:
    assert is_transient_status(503)
    assert is_transient_status(429)
    assert not is_transient_status(404)
    assert is_quota_failure(401, b"")
    assert is_quota_failure(402, b"")
    assert is_quota_failure(403, b'{"message": "You have exceeded the MONTHLY quota"}')
    assert not is_quota_failure(403, b"<h1>Forbidden</h1>")
    assert not is_quota_failure(429, b"quota")


def test_backoff_is_exponential_capped_and_jittered() -> None:
    rng = make_rng(0, "test")
    delays = [backoff_delay(n, 1.0, 8.0, rng) for n in range(1, 7)]
    ceilings = [1, 2, 4, 8, 8, 8]
    for delay, ceiling in zip(delays, ceilings, strict=True):
        assert ceiling / 2 <= delay <= ceiling
    assert backoff_delay(3, 1.0, 8.0, make_rng(0, "a")) == backoff_delay(
        3, 1.0, 8.0, make_rng(0, "a")
    )
    with pytest.raises(ValueError, match="1-based"):
        backoff_delay(0, 1.0, 8.0, rng)


def test_parse_retry_after() -> None:
    now = datetime(2026, 12, 7, 7, 0, 0, tzinfo=UTC)
    assert parse_retry_after(None, now) is None
    assert parse_retry_after(" 7 ", now) == 7.0
    assert parse_retry_after("Mon, 07 Dec 2026 07:00:30 GMT", now) == 30.0
    assert parse_retry_after("Mon, 07 Dec 2026 06:00:00 GMT", now) == 0.0
    assert parse_retry_after("soon", now) is None
    assert parse_retry_after("Mon, 07 Dec 2026 07:00:30 -0000", now) is None


ROBOTS = """
# comment
User-agent: OtherBot
Disallow: /

User-agent: *
Disallow: /private
Allow: /private/open$
Disallow: /*.pdf$
Sitemap: https://x.example/sitemap.xml
Crawl-delay: 5
Disallow:
"""


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/jobs/1", True),
        ("/private/x", False),
        ("/private/open", True),
        ("/private/open/more", False),
        ("/docs/cv.pdf", False),
        ("/docs/cv.pdf?x=1", True),
        ("/robots.txt", True),
        ("", True),
    ],
)
def test_robots_star_group(path: str, allowed: bool) -> None:
    policy = RobotsPolicy.parse(ROBOTS, "careerseer")
    assert policy.can_fetch(f"https://x.example{path}") is allowed


def test_robots_specific_group_wins_and_ties_favour_allow() -> None:
    text = (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: Googlebot\nUser-agent: CareerSeer\nDisallow: /a\nAllow: /a\n"
        "Disallow: /b/%7Ex\n"
    )
    policy = RobotsPolicy.parse(text, "careerseer")
    assert policy.can_fetch("https://x.example/a")
    assert policy.can_fetch("https://x.example/z")
    assert not policy.can_fetch("https://x.example/b/~x")


def test_robots_without_matching_group_allows_everything() -> None:
    policy = RobotsPolicy.parse("Disallow: /\nUser-agent: other\nDisallow: /\n", "careerseer")
    assert policy.can_fetch("https://x.example/anything")


def test_robots_status_handling() -> None:
    assert RobotsPolicy.from_status(404, b"", "careerseer").can_fetch("https://x.example/a")
    assert RobotsPolicy.from_status(401, b"", "careerseer").can_fetch("https://x.example/a")
    assert not RobotsPolicy.from_status(503, b"", "careerseer").can_fetch("https://x.example/a")
    body = b"User-agent: *\nDisallow: /a\n"
    assert not RobotsPolicy.from_status(200, body, "careerseer").can_fetch("https://x.example/a")
    assert not RobotsPolicy.deny_all().can_fetch("https://x.example/robots.txt")
