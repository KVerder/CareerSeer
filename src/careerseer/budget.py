"""The budget ledger: requests and credits per provider per run (design section 20).

Credits are counted in integer micro-credits, so totals do not depend on the order in which
concurrent requests were charged.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass

from careerseer.errors import BudgetExhaustedError
from careerseer.models import BudgetSpend

_MICRO = 1_000_000


@dataclass(frozen=True, slots=True)
class BudgetLimit:
    """The most a provider may use in one run. `None` means no limit on that axis."""

    requests: int | None = None
    credits: float | None = None

    def __post_init__(self) -> None:
        if self.requests is not None and self.requests <= 0:
            raise ValueError("a request budget must be positive")
        if self.credits is not None and self.credits <= 0:
            raise ValueError("a credit budget must be positive")


def to_micro(amount: float) -> int:
    """Convert credits to integer micro-credits (rounded half to even)."""
    if amount < 0:
        raise ValueError("credits must be non-negative")
    return round(amount * _MICRO)


class BudgetLedger:
    """Thread-safe accounting of what each provider has used in this run."""

    def __init__(self, limits: Mapping[str, BudgetLimit] | None = None) -> None:
        self._limits = dict(limits or {})
        self._requests: dict[str, int] = {}
        self._micro: dict[str, int] = {}
        self._exhausted: set[str] = set()
        self._lock = threading.Lock()

    def limit(self, provider: str) -> BudgetLimit:
        """Return the provider's limit (unlimited when none is configured)."""
        return self._limits.get(provider, BudgetLimit())

    def charge(self, provider: str, cost: float = 0.0) -> None:
        """Record one request costing `cost` credits, or refuse it if it would pass the budget.

        Raises:
            BudgetExhaustedError: the request would pass the provider's request or credit
                limit. Nothing is recorded and the provider is marked exhausted.
        """
        micro = to_micro(cost)
        limit = self.limit(provider)
        with self._lock:
            requests = self._requests.get(provider, 0) + 1
            spent = self._micro.get(provider, 0) + micro
            if limit.requests is not None and requests > limit.requests:
                self._exhausted.add(provider)
                raise BudgetExhaustedError(provider, f"request limit {limit.requests} reached")
            if limit.credits is not None and spent > to_micro(limit.credits):
                self._exhausted.add(provider)
                raise BudgetExhaustedError(provider, f"credit limit {limit.credits} reached")
            self._requests[provider] = requests
            self._micro[provider] = spent

    @property
    def exhausted(self) -> frozenset[str]:
        """Providers that refused at least one request."""
        with self._lock:
            return frozenset(self._exhausted)

    def spent(self) -> dict[str, BudgetSpend]:
        """Return the spend per provider, sorted by provider name."""
        with self._lock:
            names = sorted(set(self._requests) | set(self._micro))
            return {
                name: BudgetSpend(
                    requests=self._requests.get(name, 0),
                    credits=self._micro.get(name, 0) / _MICRO,
                )
                for name in names
            }
