"""Errors, clocks, RNG, run context and the budget ledger."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone

import pytest

from careerseer.budget import BudgetLedger, BudgetLimit, to_micro
from careerseer.clock import ensure_utc, isoformat_utc
from careerseer.config import CareerSeerConfig
from careerseer.context import RunContext, derive_run_id
from careerseer.errors import (
    BudgetExhaustedError,
    CareerSeerError,
    ConfigError,
    ExitCode,
    FetchFailedError,
    OfflineCacheMissError,
    ProviderUnavailableError,
    RobotsDisallowedError,
    RunnerError,
    StoreError,
)
from careerseer.models import BudgetSpend
from careerseer.rng import make_rng, namespace_words
from careerseer.system import SystemClock, wall_clock_as_of
from careerseer.testing import FakeClock


def test_exit_codes_match_design_section_18() -> None:
    assert [code.value for code in ExitCode] == [0, 1, 2, 3, 4, 5]
    assert CareerSeerError().exit_code == ExitCode.UNEXPECTED_ERROR
    assert ConfigError().exit_code == ExitCode.INVALID_CONFIG
    assert BudgetExhaustedError("x", "y").exit_code == ExitCode.BUDGET_EXHAUSTED
    assert OfflineCacheMissError("k", "u").exit_code == ExitCode.OFFLINE_CACHE_MISS
    assert StoreError().exit_code == RunnerError().exit_code == ExitCode.UNEXPECTED_ERROR


def test_error_messages_carry_context() -> None:
    assert "u" in str(OfflineCacheMissError("k", "u"))
    assert ProviderUnavailableError("p", "HTTP 401").reason == "HTTP 401"
    assert RobotsDisallowedError("https://a.example/x").url == "https://a.example/x"
    assert FetchFailedError("https://a.example", "timeout").reason == "timeout"


def test_ensure_utc_converts_and_rejects_naive() -> None:
    cet = timezone(timedelta(hours=1))
    assert ensure_utc(datetime(2026, 1, 1, 8, tzinfo=cet)) == datetime(2026, 1, 1, 7, tzinfo=UTC)
    with pytest.raises(ValueError, match="naive"):
        ensure_utc(datetime(2026, 1, 1))  # noqa: DTZ001


def test_isoformat_utc_uses_z_suffix() -> None:
    assert isoformat_utc(datetime(2026, 12, 7, 7, tzinfo=UTC)) == "2026-12-07T07:00:00Z"


def test_system_clock_is_aware_and_monotonic() -> None:
    clock = SystemClock()
    assert clock.now().tzinfo is not None
    first = clock.monotonic()
    clock.sleep(0)
    clock.sleep(-1)
    assert clock.monotonic() >= first
    assert wall_clock_as_of().microsecond == 0


def test_fake_clock_advances_only_when_told() -> None:
    clock = FakeClock()
    start = clock.now()
    clock.sleep(2.5)
    clock.advance(0.5)
    assert clock.now() - start == timedelta(seconds=3)
    assert clock.monotonic() == 1003.0
    assert clock.sleeps == [2.5]
    with pytest.raises(ValueError, match="negative"):
        clock.sleep(-1)
    with pytest.raises(ValueError, match="forward"):
        clock.advance(-1)


def test_rng_is_reproducible_and_namespaced() -> None:
    a = make_rng(1, "alpha").random(4).tolist()
    assert a == make_rng(1, "alpha").random(4).tolist()
    assert a != make_rng(1, "beta").random(4).tolist()
    assert a != make_rng(2, "alpha").random(4).tolist()
    assert len(namespace_words("x")) == 8


def test_rng_stream_is_pinned() -> None:
    # The raw PCG64 stream is stable across platforms and numpy versions: pin it.
    raw = make_rng(0, "pin").bit_generator.random_raw(2).tolist()
    assert raw == [17785597702098423827, 10993496661643513921]


@pytest.mark.parametrize(("seed", "namespace"), [(-1, "x"), (0, "")])
def test_rng_rejects_bad_input(seed: int, namespace: str) -> None:
    with pytest.raises(ValueError, match=r"seed|namespace"):
        make_rng(seed, namespace)


def test_run_id_is_derived_from_clock_mode_and_config() -> None:
    as_of = datetime(2026, 12, 7, 7, tzinfo=UTC)
    run_id = derive_run_id(as_of, "live", "a" * 64)
    assert run_id.startswith("20261207T070000Z-live-")
    assert run_id == derive_run_id(as_of, "live", "a" * 64)
    assert run_id != derive_run_id(as_of, "live", "b" * 64)
    assert run_id != derive_run_id(as_of, "offline", "a" * 64)


def test_run_context(make_ctx: Callable[..., RunContext], config: CareerSeerConfig) -> None:
    ctx = make_ctx()
    assert ctx.seed == 3
    assert not ctx.offline
    assert make_ctx("offline").offline
    assert ctx.today.isoformat() == "2026-12-07"
    assert ctx.config_hash == config.config_hash()
    assert ctx.rng("n").random() == ctx.rng("n").random()
    assert ctx.budget.limit("board") == BudgetLimit(requests=10)
    assert make_ctx(run_id="custom").run_id == "custom"


def test_run_context_validates() -> None:
    cfg = CareerSeerConfig()
    with pytest.raises(ValueError, match="naive"):
        RunContext.create(as_of=datetime(2026, 1, 1), mode="live", config=cfg)  # noqa: DTZ001
    with pytest.raises(ValueError, match="mode"):
        RunContext(
            run_id="r",
            as_of=datetime(2026, 1, 1, tzinfo=UTC),
            mode="sometimes",  # type: ignore[arg-type]
            config=cfg,
            budget=BudgetLedger(),
        )
    with pytest.raises(ValueError, match="run_id"):
        RunContext(
            run_id="",
            as_of=datetime(2026, 1, 1, tzinfo=UTC),
            mode="live",
            config=cfg,
            budget=BudgetLedger(),
        )


def test_budget_limits_requests_and_credits() -> None:
    ledger = BudgetLedger({"a": BudgetLimit(requests=2), "b": BudgetLimit(credits=0.01)})
    ledger.charge("a")
    ledger.charge("a")
    with pytest.raises(BudgetExhaustedError, match="request limit"):
        ledger.charge("a")
    ledger.charge("b", 0.005)
    ledger.charge("b", 0.005)
    with pytest.raises(BudgetExhaustedError, match="credit limit"):
        ledger.charge("b", 0.005)
    ledger.charge("free", 1.0)
    assert ledger.exhausted == frozenset({"a", "b"})
    assert ledger.spent() == {
        "a": BudgetSpend(requests=2, credits=0.0),
        "b": BudgetSpend(requests=2, credits=0.01),
        "free": BudgetSpend(requests=1, credits=1.0),
    }


def test_budget_credits_do_not_depend_on_charge_order() -> None:
    costs = [0.1, 0.2, 0.3, 0.005, 1e-7]
    forward, backward = BudgetLedger(), BudgetLedger()
    for cost in costs:
        forward.charge("p", cost)
    for cost in reversed(costs):
        backward.charge("p", cost)
    assert forward.spent() == backward.spent()


@pytest.mark.parametrize("kwargs", [{"requests": 0}, {"credits": 0.0}, {"credits": -1.0}])
def test_budget_limit_must_be_positive(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="positive"):
        BudgetLimit(**kwargs)  # type: ignore[arg-type]


def test_to_micro_rejects_negative() -> None:
    assert to_micro(0.0000015) == 2
    with pytest.raises(ValueError, match="non-negative"):
        to_micro(-0.1)
