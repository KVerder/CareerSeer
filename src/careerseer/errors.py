"""Exit codes and the exception hierarchy (design section 18).

Every error CareerSeer raises on purpose derives from `CareerSeerError` and carries the exit
code the command line returns for it. Anything else is an unexpected error (exit 1).
"""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """Process exit codes of the `careerseer` command (design section 18)."""

    OK = 0
    UNEXPECTED_ERROR = 1
    INVALID_CONFIG = 2
    DEGRADED = 3
    BUDGET_EXHAUSTED = 4
    OFFLINE_CACHE_MISS = 5


class CareerSeerError(Exception):
    """Base class for errors that map to a documented exit code."""

    exit_code: ExitCode = ExitCode.UNEXPECTED_ERROR


class ConfigError(CareerSeerError):
    """A configuration or profile file is invalid (unknown key, duplicate key, bad value)."""

    exit_code = ExitCode.INVALID_CONFIG


class BudgetExhaustedError(CareerSeerError):
    """A provider's budget for this run is spent; the gateway refused the request."""

    exit_code = ExitCode.BUDGET_EXHAUSTED

    def __init__(self, provider: str, detail: str) -> None:
        super().__init__(f"budget exhausted for provider {provider!r}: {detail}")
        self.provider = provider


class OfflineCacheMissError(CareerSeerError):
    """Offline mode needed a response that the store does not hold."""

    exit_code = ExitCode.OFFLINE_CACHE_MISS

    def __init__(self, request_key: str, url: str) -> None:
        super().__init__(f"offline cache miss for {url} (request key {request_key})")
        self.request_key = request_key
        self.url = url


class GatewayError(CareerSeerError):
    """Base class for gateway refusals and failures that degrade a run."""


class ProviderUnavailableError(GatewayError):
    """The provider's circuit breaker is open for the rest of the run (quota or auth failure)."""

    def __init__(self, provider: str, reason: str) -> None:
        super().__init__(f"provider {provider!r} unavailable for this run: {reason}")
        self.provider = provider
        self.reason = reason


class RobotsDisallowedError(GatewayError):
    """robots.txt disallows a generic web fetch."""

    def __init__(self, url: str) -> None:
        super().__init__(f"robots.txt disallows {url}")
        self.url = url


class FetchFailedError(GatewayError):
    """A request failed after all retries (network error or persistent transient status)."""

    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"fetch failed for {url}: {reason}")
        self.url = url
        self.reason = reason


class StoreError(CareerSeerError):
    """The content-addressed store or an index is corrupt or inconsistent."""


class RunnerError(CareerSeerError):
    """A stage graph is invalid or a stage could not run."""
