"""The system clock: the only place outside tests that reads the real time.

This module belongs to the imperative shell. It is exempt from the banned-API lint rules
(design section 15); everything else receives a `Clock` or reads `RunContext.as_of`.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime


class SystemClock:
    """A `Clock` backed by the operating system."""

    def now(self) -> datetime:
        """Return the current UTC time."""
        return datetime.now(UTC)

    def monotonic(self) -> float:
        """Return `time.monotonic()`."""
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        """Sleep for `seconds`; non-positive values return immediately."""
        if seconds > 0:
            time.sleep(seconds)


def wall_clock_as_of() -> datetime:
    """Return the current UTC time truncated to whole seconds, for a new run clock."""
    return datetime.now(UTC).replace(microsecond=0)
