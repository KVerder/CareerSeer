"""A deterministic `Clock` for tests: time moves only when told to (or when slept)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from careerseer.clock import ensure_utc

DEFAULT_START = datetime(2026, 12, 7, 7, 0, 0, tzinfo=UTC)


class FakeClock:
    """A `Clock` whose `sleep` advances time instantly and is recorded."""

    def __init__(self, start: datetime = DEFAULT_START, monotonic_start: float = 1000.0) -> None:
        self._start = ensure_utc(start)
        self._monotonic_start = monotonic_start
        self._elapsed = 0.0
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        """Return the start time plus the elapsed time."""
        return self._start + timedelta(seconds=self._elapsed)

    def monotonic(self) -> float:
        """Return the monotonic start plus the elapsed time."""
        return self._monotonic_start + self._elapsed

    def sleep(self, seconds: float) -> None:
        """Record the sleep and advance time by `seconds`."""
        if seconds < 0:
            raise ValueError("cannot sleep a negative time")
        self.sleeps.append(seconds)
        self._elapsed += seconds

    def advance(self, seconds: float) -> None:
        """Advance time without recording a sleep."""
        if seconds < 0:
            raise ValueError("time only moves forward")
        self._elapsed += seconds
