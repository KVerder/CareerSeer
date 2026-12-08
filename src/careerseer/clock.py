"""The clock interface and UTC helpers (design section 15).

Core code never reads the system time. Stages read the run clock (`RunContext.as_of`); the
imperative shell (the gateway's rate limiter and retries) receives a `Clock`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """A source of wall-clock time, monotonic time and sleeping."""

    def now(self) -> datetime:
        """Return the current time as a timezone-aware UTC datetime."""
        ...

    def monotonic(self) -> float:
        """Return a monotonic time in seconds, for measuring intervals."""
        ...

    def sleep(self, seconds: float) -> None:
        """Block for `seconds` (non-negative)."""
        ...


def ensure_utc(value: datetime) -> datetime:
    """Return `value` converted to UTC; reject naive datetimes.

    Raises:
        ValueError: if `value` has no timezone.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"naive datetime {value.isoformat()} has no timezone; use UTC")
    return value.astimezone(UTC)


def isoformat_utc(value: datetime) -> str:
    """Format an aware datetime as ISO 8601 UTC with a `Z` suffix."""
    text = ensure_utc(value).isoformat()
    return text.removesuffix("+00:00") + "Z"
