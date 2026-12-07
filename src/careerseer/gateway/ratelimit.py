"""Per-host rate limits (design sections 19 and 20).

Each host gets a minimum interval between request starts. Slots are reserved under a lock and
slept outside it, so concurrent callers queue fairly without holding the lock while waiting.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping

from careerseer.clock import Clock


class HostRateLimiter:
    """Spaces requests to the same host at least `interval(host)` seconds apart."""

    def __init__(
        self,
        clock: Clock,
        default_interval_s: float,
        host_intervals_s: Mapping[str, float] | None = None,
    ) -> None:
        if default_interval_s < 0:
            raise ValueError("intervals must be non-negative")
        self._clock = clock
        self._default = default_interval_s
        self._hosts = dict(host_intervals_s or {})
        if any(value < 0 for value in self._hosts.values()):
            raise ValueError("intervals must be non-negative")
        self._next_slot: dict[str, float] = {}
        self._lock = threading.Lock()

    def interval(self, host: str) -> float:
        """Return the minimum interval for `host`."""
        return self._hosts.get(host, self._default)

    def acquire(self, host: str) -> float:
        """Wait until `host` may be contacted again; return the seconds waited."""
        with self._lock:
            now = self._clock.monotonic()
            start = max(now, self._next_slot.get(host, now))
            self._next_slot[host] = start + self.interval(host)
        delay = start - now
        if delay > 0:
            self._clock.sleep(delay)
        return delay
