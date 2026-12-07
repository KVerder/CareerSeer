"""Retry policy: transient statuses, backoff with jitter, Retry-After, quota detection.

Design section 20: transient errors (timeouts, 5xx, 429) are retried with exponential backoff,
at most `max_attempts` times, with jitter drawn from the run RNG. Quota and auth failures
(401, 402, or 403 with a quota body) open the provider's circuit breaker instead.
"""

from __future__ import annotations

import re
from datetime import datetime
from email.utils import parsedate_to_datetime

from careerseer.clock import ensure_utc
from careerseer.rng import Rng

TRANSIENT_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
_QUOTA_BODY = re.compile(
    rb"quota|rate.?limit|limit (?:reached|exceeded)|exceeded|credits?|billing|subscription",
    re.IGNORECASE,
)


def is_transient_status(status: int) -> bool:
    """Return True for statuses worth retrying."""
    return status in TRANSIENT_STATUSES


def is_quota_failure(status: int, body: bytes) -> bool:
    """Return True for responses that mean the provider will refuse the rest of the run."""
    if status in {401, 402}:
        return True
    return status == 403 and _QUOTA_BODY.search(body[:4096]) is not None


def backoff_delay(attempt: int, base_s: float, cap_s: float, rng: Rng) -> float:
    """Return the wait before retry number `attempt` (1-based): equal-jitter exponential."""
    if attempt < 1:
        raise ValueError("attempt is 1-based")
    ceiling = min(cap_s, base_s * 2.0 ** (attempt - 1))
    return ceiling / 2.0 + float(rng.random()) * ceiling / 2.0


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Parse a Retry-After header (seconds or an HTTP date) into seconds from `now`."""
    if value is None:
        return None
    text = value.strip()
    if text.isdigit():
        return float(int(text))
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        return None
    return max(0.0, (ensure_utc(when) - ensure_utc(now)).total_seconds())
