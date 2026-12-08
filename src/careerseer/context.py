"""The run context: run clock, mode, configuration, seeds and budget (sections 6.3 and 15).

Stages get time and randomness only from here. `as_of` is the run clock: one fixed UTC instant
for the whole run, so a run never sees time pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

from careerseer.budget import BudgetLedger
from careerseer.clock import ensure_utc
from careerseer.config import CareerSeerConfig
from careerseer.hashing import base32_digest
from careerseer.rng import Rng, make_rng

Mode = Literal["live", "offline"]


def derive_run_id(as_of: datetime, mode: Mode, config_hash: str) -> str:
    """Return a deterministic run ID: `YYYYMMDDTHHMMSSZ-<mode>-<8 chars>`.

    The suffix comes from the config hash, so the same run clock, mode and configuration
    always give the same ID, and different configurations never share a run directory.
    """
    stamp = ensure_utc(as_of).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{mode}-{base32_digest(config_hash, 8)}"


@dataclass(frozen=True, slots=True)
class RunContext:
    """Everything a stage may read about the run it belongs to.

    Attributes:
        run_id: The run's ID (also its directory name).
        as_of: The run clock, a timezone-aware UTC datetime.
        mode: `live` (network allowed, responses recorded) or `offline` (replay only).
        config: The resolved configuration.
        budget: The run's budget ledger, built from the configured provider budgets.
        config_hash: SHA-256 of the configuration (computed).
    """

    run_id: str
    as_of: datetime
    mode: Mode
    config: CareerSeerConfig
    budget: BudgetLedger = field(compare=False)
    config_hash: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "as_of", ensure_utc(self.as_of))
        object.__setattr__(self, "config_hash", self.config.config_hash())
        if self.mode not in ("live", "offline"):
            raise ValueError(f"mode must be 'live' or 'offline', got {self.mode!r}")
        if not self.run_id:
            raise ValueError("run_id must not be empty")

    @classmethod
    def create(
        cls,
        *,
        as_of: datetime,
        mode: Mode,
        config: CareerSeerConfig,
        run_id: str | None = None,
    ) -> RunContext:
        """Build a context with a fresh budget ledger and, by default, a derived run ID."""
        resolved_id = run_id or derive_run_id(as_of, mode, config.config_hash())
        return cls(
            run_id=resolved_id,
            as_of=as_of,
            mode=mode,
            config=config,
            budget=BudgetLedger(config.budget_limits()),
        )

    @property
    def seed(self) -> int:
        """The configured seed."""
        return self.config.seed

    @property
    def offline(self) -> bool:
        """True when the run may not touch the network."""
        return self.mode == "offline"

    @property
    def today(self) -> date:
        """The run clock's UTC date."""
        return self.as_of.date()

    def rng(self, namespace: str) -> Rng:
        """Return a fresh generator for `namespace` (PCG64, seeded from seed and namespace)."""
        return make_rng(self.seed, namespace)
