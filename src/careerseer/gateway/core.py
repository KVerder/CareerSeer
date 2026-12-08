"""The HTTP gateway: the only network client (design sections 6.2, 15, 16 and 20).

Every request passes through `Gateway.fetch`, which
1. computes the request key (secrets removed) and serves repeats within a run from memory;
2. refuses providers whose circuit breaker is open;
3. checks robots.txt for generic web fetches (robots.txt itself is fetched through the
   gateway, so it is recorded and replayed like any response);
4. in **live** mode charges the budget per attempt, waits for the host's rate limit, sends,
   and retries transient failures with backoff and RNG jitter; then records the final
   outcome (response or failure) in the store;
5. in **offline** mode replays the pinned or latest recorded outcome, charging the budget
   exactly as the live run did, so a replay reproduces a degraded run faithfully. A request
   with no recorded outcome raises `OfflineCacheMissError` (exit code 5).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Protocol
from urllib.parse import quote

from careerseer.clock import Clock
from careerseer.context import RunContext
from careerseer.credentials import Secrets
from careerseer.errors import (
    BudgetExhaustedError,
    FetchFailedError,
    OfflineCacheMissError,
    ProviderUnavailableError,
    RobotsDisallowedError,
)
from careerseer.gateway.http import (
    USER_AGENT,
    AuthSpec,
    HttpRequest,
    PreparedRequest,
    RawResponse,
    Response,
    Transport,
    TransportFailureError,
)
from careerseer.gateway.keys import merge_params, request_key
from careerseer.gateway.ratelimit import HostRateLimiter
from careerseer.gateway.redact import PLACEHOLDER, Redactor
from careerseer.gateway.retry import (
    backoff_delay,
    is_quota_failure,
    is_transient_status,
    parse_retry_after,
)
from careerseer.gateway.robots import RobotsPolicy
from careerseer.hashing import sha256_bytes
from careerseer.rng import Rng
from careerseer.store import Store
from careerseer.store.index import NETWORK_FAILURE_STATUS, IndexEntry
from careerseer.urls import url_host, url_origin

ROBOTS_PROVIDER = "robots"
"""Pseudo-provider for robots.txt fetches: rate-limited per host, never budget-limited."""

BUDGET_FAILURE = "budget exhausted"
"""`error` of an entry recording a retry the budget refused (replayed as a refusal)."""


class SourceRatePolicy(Protocol):
    """The source policy fields needed to configure per-host throttling."""

    @property
    def request_hosts(self) -> Sequence[str]:
        """Actual API hostnames contacted by this source."""
        ...

    @property
    def min_interval_s(self) -> float:
        """Minimum interval between requests to each declared host."""
        ...


class Gateway:
    """The recording, replaying, rate-limited, budgeted HTTP client of one run."""

    def __init__(
        self,
        *,
        ctx: RunContext,
        store: Store,
        clock: Clock,
        transport: Transport | None = None,
        secrets: Secrets | None = None,
        auth: Mapping[str, Sequence[AuthSpec]] | None = None,
        pins: Mapping[str, str] | None = None,
        host_min_interval_s: Mapping[str, float] | None = None,
        source_policies: Sequence[SourceRatePolicy] = (),
    ) -> None:
        """Create the gateway for one run.

        Args:
            ctx: The run context (mode, budget ledger, RNG, configuration).
            store: Where responses are recorded and replayed from.
            clock: Wall clock for `fetched_at`, and monotonic time and sleep for waits.
            transport: Sends requests; required in live mode, unused offline.
            secrets: Credentials to inject and to redact.
            auth: Per provider, how its secrets are sent.
            pins: Offline only: `{request_key: entry_id}` to replay exactly (from a manifest).
                Without pins, offline mode replays the latest recorded entry per key.
            host_min_interval_s: Per-host intervals from active source policies.
            source_policies: Policies for selected sources; each API host receives the
                strictest declared `min_interval_s`.
        """
        if ctx.mode == "live" and transport is None:
            raise ValueError("live mode needs a transport")
        self._ctx = ctx
        self._store = store
        self._clock = clock
        self._transport = transport
        self._secrets = secrets
        self._auth = {name: tuple(specs) for name, specs in (auth or {}).items()}
        self._pins = dict(pins) if pins is not None else None
        self._config = ctx.config.gateway
        secret_values = secrets.values() if secrets is not None else frozenset()
        derived_values: set[str] = set()
        if secrets is not None:
            derived_values = {
                spec.encode(value)
                for provider_specs in self._auth.values()
                for spec in provider_specs
                if spec.encoding != "raw"
                if (value := secrets.get(spec.secret)) is not None
            }
        self._redactor = Redactor((*secret_values, *derived_values))
        intervals = dict(self._config.host_min_interval_s)
        for host, interval in (host_min_interval_s or {}).items():
            normalized_host = url_host(f"https://{host}/")
            intervals[normalized_host] = max(intervals.get(normalized_host, 0.0), interval)
        for policy in source_policies:
            if not policy.request_hosts:
                raise ValueError("source policy must declare at least one request host")
            if policy.min_interval_s < 0:
                raise ValueError("source policy intervals must be non-negative")
            for host in policy.request_hosts:
                normalized_host = url_host(f"https://{host}/")
                if normalized_host != host:
                    raise ValueError(f"source request host {host!r} is not canonical")
                intervals[host] = max(intervals.get(host, 0.0), policy.min_interval_s)
        self._limiter = HostRateLimiter(clock, self._config.default_min_interval_s, intervals)
        self._lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self._used: dict[str, str] = {}
        self._robots: dict[str, RobotsPolicy] = {}
        self._breakers: dict[str, str] = {}
        self._failing: dict[str, str] = {}

    # ------------------------------------------------------------------ public API

    def wait(self, delay_s: float) -> None:
        """Wait on this run's injected clock (useful for bounded provider polling)."""
        if delay_s < 0:
            raise ValueError("delay_s must be non-negative")
        self._clock.sleep(delay_s)

    def fetch(self, request: HttpRequest) -> Response:
        """Fetch `request` and return the recorded response.

        Raises:
            ValueError: `request.url` is not an absolute http(s) URL.
            BudgetExhaustedError: the provider's budget is spent.
            ProviderUnavailableError: the provider's circuit breaker is open.
            RobotsDisallowedError: robots.txt disallows this generic web fetch.
            FetchFailedError: no response after all retries.
            OfflineCacheMissError: offline mode, and nothing is recorded for this request.
        """
        key_url = self._key_url(request)
        key = request_key(request.method, key_url, request.body, request.accept_language)
        with self._key_lock(key):
            known = self._used_entry(key)
            if known is not None:
                return self._deliver(request.provider, known, replayed=True)
            self._check_breaker(request.provider)
            if request.access == "web":
                self._check_robots(request.url, key_url)
            if self._ctx.offline:
                entry = self._replay(request, key, key_url)
            else:
                entry = self._live(request, key, key_url)
            with self._lock:
                self._used[key] = entry.entry_id
            return self._deliver(request.provider, entry, replayed=self._ctx.offline)

    @property
    def responses_used(self) -> dict[str, str]:
        """`{request_key: entry_id}` for every request this run made, sorted by key."""
        with self._lock:
            return dict(sorted(self._used.items()))

    def degraded_providers(self) -> dict[str, str]:
        """Providers that could not serve the whole run, with the reason, sorted by name."""
        with self._lock:
            reasons = dict(self._failing)
            reasons.update({name: f"unavailable: {why}" for name, why in self._breakers.items()})
        for name in self._ctx.budget.exhausted:
            reasons[name] = "budget exhausted"
        return dict(sorted(reasons.items()))

    # ------------------------------------------------------------------ request shaping

    def _secret_params(self, provider: str) -> list[str]:
        return [spec.name for spec in self._auth.get(provider, ()) if spec.location == "query"]

    def _key_url(self, request: HttpRequest) -> str:
        merged = merge_params(request.url, request.params)
        return self._redactor.url(merged, self._secret_params(request.provider), strict=True)

    def _secret(self, provider: str, name: str) -> str:
        value = self._secrets.get(name) if self._secrets is not None else None
        if value is None:
            reason = f"{Secrets.env_var(name)} is not set"
            with self._lock:
                self._breakers.setdefault(provider, reason)
            raise ProviderUnavailableError(provider, reason)
        return value

    def _prepare(self, request: HttpRequest) -> PreparedRequest:
        provider = request.provider
        url = PLACEHOLDER.sub(
            lambda match: quote(self._secret(provider, match.group(1)), safe=""), request.url
        )
        params = list(request.params)
        headers = [("User-Agent", USER_AGENT), *request.headers]
        if request.accept_language:
            headers.append(("Accept-Language", request.accept_language))
        for spec in self._auth.get(request.provider, ()):
            value = self._secret(provider, spec.secret)
            if spec.location == "query":
                params.append((spec.name, spec.encode(value)))
            else:
                headers.append((spec.name, spec.encode(value)))
        return PreparedRequest(
            method=request.method,
            url=merge_params(url, tuple(params)),
            headers=tuple(headers),
            body=request.body,
        )

    # ------------------------------------------------------------------ guards

    @contextmanager
    def _key_lock(self, key: str) -> Iterator[None]:
        with self._lock:
            lock = self._key_locks.setdefault(key, threading.Lock())
        with lock:
            yield

    def _used_entry(self, key: str) -> IndexEntry | None:
        with self._lock:
            entry_id = self._used.get(key)
        return None if entry_id is None else self._store.index.get(entry_id)

    def _check_breaker(self, provider: str) -> None:
        with self._lock:
            reason = self._breakers.get(provider)
        if reason is not None:
            raise ProviderUnavailableError(provider, reason)

    def _check_robots(self, url: str, key_url: str) -> None:
        origin = url_origin(key_url)
        if key_url.removeprefix(origin).split("?", 1)[0] == "/robots.txt":
            return
        with self._lock:
            policy = self._robots.get(origin)
        if policy is None:
            robots = HttpRequest(url=f"{origin}/robots.txt", provider=ROBOTS_PROVIDER)
            try:
                result = self.fetch(robots)
                policy = RobotsPolicy.from_status(result.status, result.body, "careerseer")
            except FetchFailedError:
                policy = RobotsPolicy.deny_all()
            with self._lock:
                self._robots[origin] = policy
        if not policy.can_fetch(key_url):
            raise RobotsDisallowedError(self._redactor.text(url))

    def _charge(self, request: HttpRequest) -> None:
        cost = request.cost
        if cost is None:
            provider = self._ctx.config.providers.get(request.provider)
            cost = provider.cost_per_request if provider is not None else 0.0
        self._ctx.budget.charge(request.provider, cost)

    # ------------------------------------------------------------------ offline replay

    def _replay(self, request: HttpRequest, key: str, key_url: str) -> IndexEntry:
        self._charge(request)
        entry = self._lookup(key)
        if entry is None:
            raise OfflineCacheMissError(key, key_url)
        for _ in range(entry.attempts - 1):
            self._charge(request)
        if entry.error == BUDGET_FAILURE:
            self._charge(request)
            raise BudgetExhaustedError(request.provider, "replayed from the recorded run")
        return entry

    def _lookup(self, key: str) -> IndexEntry | None:
        if self._pins is None:
            return self._store.index.latest(key)
        entry_id = self._pins.get(key)
        return None if entry_id is None else self._store.index.get(entry_id)

    # ------------------------------------------------------------------ live fetch

    def _live(self, request: HttpRequest, key: str, key_url: str) -> IndexEntry:
        transport = self._transport
        if transport is None:  # pragma: no cover - guarded in __init__
            raise RuntimeError("live mode needs a transport")
        prepared = self._prepare(request)
        host = url_host(key_url)
        rng = self._ctx.rng(f"gateway.retry/{key}")
        attempts = 0
        last_error = "no attempt made"
        while True:
            try:
                self._charge(request)
            except BudgetExhaustedError:
                if attempts:
                    self._record_failure(request, key, key_url, attempts, BUDGET_FAILURE)
                raise
            attempts += 1
            self._limiter.acquire(host)
            try:
                raw = transport.send(prepared, self._config.timeout_s)
            except TransportFailureError as exc:
                last_error = str(exc)
                if exc.transient and attempts < self._config.max_attempts:
                    self._sleep_backoff(attempts, rng)
                    continue
                return self._record_failure(request, key, key_url, attempts, last_error)
            if is_transient_status(raw.status) and attempts < self._config.max_attempts:
                delay = parse_retry_after(raw.header("retry-after"), self._clock.now())
                if delay is None:
                    self._sleep_backoff(attempts, rng)
                    continue
                if delay <= self._config.max_retry_after_s:
                    self._clock.sleep(delay)
                    continue
            return self._record_response(request, key, key_url, attempts, raw)

    def _sleep_backoff(self, attempt: int, rng: Rng) -> None:
        cfg = self._config
        self._clock.sleep(backoff_delay(attempt, cfg.backoff_base_s, cfg.backoff_cap_s, rng))

    def _record_response(
        self, request: HttpRequest, key: str, key_url: str, attempts: int, raw: RawResponse
    ) -> IndexEntry:
        entry = IndexEntry(
            request_key=key,
            provider=request.provider,
            method=request.method,
            url=key_url,
            final_url=self._redactor.url(raw.final_url, self._secret_params(request.provider)),
            status=raw.status,
            fetched_at=self._clock.now(),
            content_type=raw.header("content-type") or "",
            blob=sha256_bytes(raw.body),
            attempts=attempts,
        )
        self._store.record(entry, raw.body)
        return entry

    def _record_failure(
        self, request: HttpRequest, key: str, key_url: str, attempts: int, error: str
    ) -> IndexEntry:
        entry = IndexEntry(
            request_key=key,
            provider=request.provider,
            method=request.method,
            url=key_url,
            final_url=key_url,
            status=NETWORK_FAILURE_STATUS,
            fetched_at=self._clock.now(),
            blob=sha256_bytes(b""),
            attempts=attempts,
            error=self._redactor.text(error),
        )
        self._store.record(entry, b"")
        return entry

    # ------------------------------------------------------------------ outcome

    def _deliver(self, provider: str, entry: IndexEntry, *, replayed: bool) -> Response:
        tracked = provider != ROBOTS_PROVIDER
        if entry.is_failure:
            if tracked:
                with self._lock:
                    self._failing.setdefault(provider, f"failing: {entry.error}")
            raise FetchFailedError(entry.url, entry.error or "network failure")
        body = self._store.read(entry)
        if tracked and is_quota_failure(entry.status, body):
            with self._lock:
                self._breakers.setdefault(provider, f"HTTP {entry.status}")
            raise ProviderUnavailableError(provider, f"HTTP {entry.status}")
        if tracked and is_transient_status(entry.status):
            with self._lock:
                self._failing.setdefault(provider, f"failing: HTTP {entry.status}")
        return Response(document=entry.to_document(), body=body, replayed=replayed)
