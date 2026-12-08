"""Shared fixtures. Every test runs offline: sockets to anything but loopback are refused."""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, settings

from careerseer.config import BudgetConfig, CareerSeerConfig, ProviderConfig
from careerseer.context import Mode, RunContext
from careerseer.testing import FakeClock
from careerseer.testing.clock import DEFAULT_START
from careerseer.workspace import Workspace

settings.register_profile(
    "careerseer",
    database=None,
    deadline=None,
    derandomize=True,
    max_examples=200,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("careerseer")


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to reach the network."""


def _is_loopback(address: Any) -> bool:
    host = address[0] if isinstance(address, tuple) else address
    if not isinstance(host, str):
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    original_connect = socket.socket.connect
    original_getaddrinfo = socket.getaddrinfo

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if not _is_loopback(address):
            raise NetworkBlockedError(f"network access blocked in tests: {address!r}")
        original_connect(self, address)

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_loopback(host):
            raise NetworkBlockedError(f"DNS lookup blocked in tests: {host!r}")
        return original_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never see real credentials or a real config path."""
    for name in list(os.environ):
        if name.upper().startswith("CAREERSEER_"):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    ws = Workspace.at(tmp_path / "careerseer-data")
    ws.ensure()
    return ws


@pytest.fixture
def config() -> CareerSeerConfig:
    return CareerSeerConfig(
        seed=3,
        providers={
            "board": ProviderConfig(enabled=True, budget=BudgetConfig(requests=10)),
            "paid": ProviderConfig(
                enabled=True, budget=BudgetConfig(credits=0.02), cost_per_request=0.005
            ),
            "web": ProviderConfig(enabled=True),
        },
    )


@pytest.fixture
def make_ctx(config: CareerSeerConfig) -> Callable[..., RunContext]:
    def factory(
        mode: Mode = "live", cfg: CareerSeerConfig | None = None, run_id: str | None = None
    ) -> RunContext:
        return RunContext.create(
            as_of=DEFAULT_START, mode=mode, config=cfg or config, run_id=run_id
        )

    return factory
