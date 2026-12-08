"""The HTTP gateway: record/replay, offline mode, secrets, retries, budgets, breakers, robots."""

from __future__ import annotations

from base64 import b64encode
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from careerseer.config import BudgetConfig, CareerSeerConfig, ProviderConfig
from careerseer.context import Mode, RunContext
from careerseer.credentials import load_secrets
from careerseer.errors import (
    BudgetExhaustedError,
    ExitCode,
    FetchFailedError,
    OfflineCacheMissError,
    ProviderUnavailableError,
    RobotsDisallowedError,
)
from careerseer.gateway import (
    AuthSpec,
    Gateway,
    HttpRequest,
    HttpxTransport,
    PreparedRequest,
    Response,
    TransportFailureError,
)
from careerseer.models import BudgetSpend
from careerseer.store import Store
from careerseer.testing import FakeClock, Reply, ScriptedTransport
from careerseer.workspace import Workspace

URL = "https://api.example.org/jobs"
SECRET = "fake-adzuna-key-0042"
OTHER_SECRET = "fake-adzuna-key-0099"

GatewayFactory = Callable[..., tuple[Gateway, RunContext]]


@pytest.fixture
def make_gateway(
    make_ctx: Callable[..., RunContext], workspace: Workspace, clock: FakeClock
) -> GatewayFactory:
    def factory(
        transport: ScriptedTransport | None = None,
        *,
        mode: Mode = "live",
        cfg: CareerSeerConfig | None = None,
        **kwargs: object,
    ) -> tuple[Gateway, RunContext]:
        ctx = make_ctx(mode, cfg)
        gateway = Gateway(
            ctx=ctx,
            store=Store.for_workspace(workspace),
            clock=clock,
            transport=transport,
            **kwargs,  # type: ignore[arg-type]
        )
        return gateway, ctx

    return factory


def _get(url: str = URL, provider: str = "board", **kwargs: object) -> HttpRequest:
    return HttpRequest(url=url, provider=provider, **kwargs)  # type: ignore[arg-type]


def test_live_fetch_is_recorded(make_gateway: GatewayFactory, workspace: Workspace) -> None:
    transport = ScriptedTransport().add(URL, Reply(body=b'{"jobs": [1]}'))
    gateway, ctx = make_gateway(transport)
    response = gateway.fetch(_get())
    assert response.ok
    assert response.json() == {"jobs": [1]}
    assert not response.replayed
    assert response.document.url == URL
    assert response.document.fetched_at.isoformat() == "2026-12-07T07:00:00+00:00"
    entries = Store.for_workspace(workspace).index.entries()
    assert len(entries) == 1
    assert gateway.responses_used == {entries[0].request_key: entries[0].entry_id}
    assert ctx.budget.spent()["board"] == BudgetSpend(requests=1)
    assert dict(transport.sent[0].headers)["User-Agent"].startswith("CareerSeer/")


def test_repeats_within_a_run_are_served_from_memory(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, Reply(body=b"x"))
    gateway, ctx = make_gateway(transport)
    gateway.fetch(_get(params=(("q", "data"),)))
    again = gateway.fetch(_get(url=f"{URL}?q=data"))
    assert again.replayed
    assert len(transport.sent) == 1
    assert ctx.budget.spent()["board"].requests == 1


def test_concurrent_identical_requests_are_sent_once(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, Reply(body=b"x"))
    gateway, _ = make_gateway(transport)
    with ThreadPoolExecutor(max_workers=8) as pool:
        bodies = list(pool.map(lambda _: gateway.fetch(_get()).body, range(16)))
    assert bodies == [b"x"] * 16
    assert len(transport.sent) == 1


def test_offline_replays_latest_or_pinned(make_gateway: GatewayFactory, clock: FakeClock) -> None:
    first, _ = make_gateway(ScriptedTransport().add(URL, Reply(body=b"monday")))
    first.fetch(_get())
    pins = first.responses_used
    clock.advance(86400)
    second, _ = make_gateway(ScriptedTransport().add(URL, Reply(body=b"tuesday")))
    second.fetch(_get())
    latest, ctx = make_gateway(mode="offline")
    replayed = latest.fetch(_get())
    assert replayed.body == b"tuesday"
    assert replayed.replayed
    assert ctx.budget.spent()["board"].requests == 1
    pinned, _ = make_gateway(mode="offline", pins=pins)
    assert pinned.fetch(_get()).body == b"monday"


def test_offline_cache_miss_is_exit_code_5(make_gateway: GatewayFactory) -> None:
    gateway, _ = make_gateway(mode="offline")
    with pytest.raises(OfflineCacheMissError) as info:
        gateway.fetch(_get())
    assert info.value.exit_code == ExitCode.OFFLINE_CACHE_MISS
    pinned, _ = make_gateway(mode="offline", pins={})
    with pytest.raises(OfflineCacheMissError):
        pinned.fetch(_get())


def test_live_mode_needs_a_transport(make_gateway: GatewayFactory) -> None:
    with pytest.raises(ValueError, match="transport"):
        make_gateway(None)


def _secret_setup(monkeypatch: pytest.MonkeyPatch, value: str) -> dict[str, object]:
    monkeypatch.setenv("CAREERSEER_ADZUNA_APP_KEY", value)
    monkeypatch.setenv("CAREERSEER_JOOBLE_API_KEY", value + "-jooble")
    monkeypatch.setenv("CAREERSEER_JSEARCH_API_KEY", value + "-rapid")
    return {
        "secrets": load_secrets(),
        "auth": {
            "adzuna": [AuthSpec("query", "app_key", "adzuna_app_key")],
            "jsearch": [AuthSpec("header", "X-RapidAPI-Key", "jsearch_api_key")],
        },
    }


def test_secrets_are_injected_but_never_stored(
    make_gateway: GatewayFactory, workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    adzuna = "https://api.adzuna.example/v1/search"
    jooble = "https://jooble.example/api/{secret:jooble_api_key}"
    transport = ScriptedTransport()
    transport.add(
        f"{adzuna}?what=analyst&app_key={SECRET}",
        Reply(body=b"ok", final_url=f"{adzuna}?app_key={SECRET}&page=2"),
    )
    transport.add(f"https://jooble.example/api/{SECRET}-jooble", Reply(body=b"ok"))
    transport.add("https://jsearch.example/search", Reply(body=b"ok"))
    gateway, _ = make_gateway(transport, **_secret_setup(monkeypatch, SECRET))
    first = gateway.fetch(_get(adzuna, "adzuna", params=(("what", "analyst"),)))
    gateway.fetch(HttpRequest(url=jooble, provider="jooble", method="POST", body=b"{}"))
    gateway.fetch(_get("https://jsearch.example/search", "jsearch"))
    assert ("X-RapidAPI-Key", f"{SECRET}-rapid") in transport.sent[2].headers
    assert first.document.final_url == f"{adzuna}?page=2"
    stored = b"".join(p.read_bytes() for p in workspace.store.rglob("*") if p.is_file())
    assert SECRET.encode() not in stored
    assert b"REDACTED" in (workspace.store / "index.jsonl").read_bytes()
    assert "url=<hidden>" in repr(transport.sent[0])

    rotated, _ = make_gateway(
        ScriptedTransport().add(f"{adzuna}?what=analyst&app_key={OTHER_SECRET}", Reply(body=b"ok")),
        **_secret_setup(monkeypatch, OTHER_SECRET),
    )
    rotated.fetch(_get(adzuna, "adzuna", params=(("what", "analyst"),)))
    assert set(rotated.responses_used) <= set(gateway.responses_used)


def test_auth_prefix_and_basic_username_are_injected_and_redacted(
    make_gateway: GatewayFactory,
    workspace: Workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "company-house-secret-77"
    encoded = b64encode(f"{key}:".encode()).decode()
    monkeypatch.setenv("CAREERSEER_COMPANIES_HOUSE_API_KEY", key)
    transport = ScriptedTransport().add(
        "https://api.company-information.service.gov.uk/search", Reply(body=b"ok")
    )
    gateway, _ = make_gateway(
        transport,
        secrets=load_secrets(),
        auth={
            "companies_house": [
                AuthSpec(
                    "header",
                    "Authorization",
                    "companies_house_api_key",
                    prefix="Basic ",
                    encoding="basic_username",
                )
            ]
        },
    )
    gateway.fetch(_get("https://api.company-information.service.gov.uk/search", "companies_house"))
    assert ("Authorization", f"Basic {encoded}") in transport.sent[0].headers
    assert gateway._redactor.text(f"Basic {encoded}") == "REDACTED"
    stored = b"".join(path.read_bytes() for path in workspace.store.rglob("*") if path.is_file())
    assert encoded.encode() not in stored
    assert key.encode() not in stored


def test_gateway_wait_uses_injected_clock(make_gateway: GatewayFactory, clock: FakeClock) -> None:
    gateway, _ = make_gateway(ScriptedTransport())
    gateway.wait(2.5)
    assert clock.sleeps[-1] == 2.5
    assert clock.monotonic() == 1002.5
    with pytest.raises(ValueError, match="non-negative"):
        gateway.wait(-1)


def test_source_rate_limit_overrides_are_merged_conservatively(
    make_gateway: GatewayFactory,
) -> None:
    policy = SimpleNamespace(request_hosts=("api.example.org",), min_interval_s=7.0)
    gateway, _ = make_gateway(
        ScriptedTransport(),
        host_min_interval_s={"api.example.org": 3.0},
        source_policies=(policy,),
    )
    assert gateway._limiter.interval("api.example.org") == 7.0
    invalid = SimpleNamespace(request_hosts=("https://api.example.org",), min_interval_s=7.0)
    with pytest.raises(ValueError, match="not canonical"):
        make_gateway(ScriptedTransport(), source_policies=(invalid,))


def test_missing_secret_opens_the_breaker(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport()
    gateway, _ = make_gateway(
        transport, auth={"adzuna": [AuthSpec("query", "app_key", "adzuna_app_key")]}
    )
    with pytest.raises(ProviderUnavailableError, match="CAREERSEER_ADZUNA_APP_KEY"):
        gateway.fetch(_get(provider="adzuna"))
    with pytest.raises(ProviderUnavailableError):
        gateway.fetch(_get(url=f"{URL}/2", provider="adzuna"))
    assert transport.sent == []
    assert gateway.degraded_providers() == {
        "adzuna": "unavailable: CAREERSEER_ADZUNA_APP_KEY is not set"
    }


def test_transient_status_is_retried_with_jittered_backoff(
    make_gateway: GatewayFactory, clock: FakeClock, workspace: Workspace
) -> None:
    transport = ScriptedTransport().add(
        URL, Reply(status=503), Reply(status=502), Reply(body=b"ok")
    )
    gateway, ctx = make_gateway(transport)
    assert gateway.fetch(_get()).body == b"ok"
    assert len(transport.sent) == 3
    backoffs = [s for s in clock.sleeps if s not in (pytest.approx(1.0),)]
    assert 0.5 <= clock.sleeps[0] <= 1.0
    assert backoffs
    assert Store.for_workspace(workspace).index.entries()[0].attempts == 3
    assert ctx.budget.spent()["board"].requests == 3
    assert gateway.degraded_providers() == {}


def test_jitter_is_deterministic(make_gateway: GatewayFactory, clock: FakeClock) -> None:
    for _ in range(2):
        transport = ScriptedTransport().add(URL, Reply(status=503), Reply(body=b"ok"))
        gateway, _ = make_gateway(transport)
        gateway.fetch(_get())
    assert clock.sleeps[0] == clock.sleeps[len(clock.sleeps) // 2]


def test_retry_after_is_honoured(make_gateway: GatewayFactory, clock: FakeClock) -> None:
    transport = ScriptedTransport().add(
        URL, Reply(status=429, headers=(("retry-after", "3"),)), Reply(body=b"ok")
    )
    gateway, _ = make_gateway(transport)
    assert gateway.fetch(_get()).ok
    assert 3.0 in clock.sleeps


def test_retry_after_beyond_the_limit_gives_up(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, Reply(status=429, headers=(("retry-after", "9999"),)))
    gateway, _ = make_gateway(transport)
    response = gateway.fetch(_get())
    assert response.status == 429
    assert len(transport.sent) == 1
    assert gateway.degraded_providers() == {"board": "failing: HTTP 429"}


def test_persistent_transient_status_returns_last_response(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, Reply(status=503))
    gateway, _ = make_gateway(transport)
    assert gateway.fetch(_get()).status == 503
    assert len(transport.sent) == 5


def test_network_failures_are_recorded_and_replayed(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, TransportFailureError("ConnectTimeout"))
    gateway, live_ctx = make_gateway(transport)
    with pytest.raises(FetchFailedError, match="ConnectTimeout"):
        gateway.fetch(_get())
    with pytest.raises(FetchFailedError):
        gateway.fetch(_get())
    assert len(transport.sent) == 5
    assert gateway.degraded_providers() == {"board": "failing: ConnectTimeout"}
    replay, offline_ctx = make_gateway(mode="offline")
    with pytest.raises(FetchFailedError, match="ConnectTimeout"):
        replay.fetch(_get())
    assert offline_ctx.budget.spent() == live_ctx.budget.spent()


def test_permanent_transport_failure_is_not_retried(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, TransportFailureError("too big", transient=False))
    gateway, _ = make_gateway(transport)
    with pytest.raises(FetchFailedError, match="too big"):
        gateway.fetch(_get())
    assert len(transport.sent) == 1


def _budget(requests: int) -> CareerSeerConfig:
    return CareerSeerConfig(
        seed=3, providers={"board": ProviderConfig(budget=BudgetConfig(requests=requests))}
    )


def test_budget_refuses_and_replay_refuses_identically(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, Reply(body=b"a")).add(f"{URL}/2", Reply(body=b"b"))
    gateway, ctx = make_gateway(transport, cfg=_budget(1))
    gateway.fetch(_get())
    with pytest.raises(BudgetExhaustedError) as info:
        gateway.fetch(_get(f"{URL}/2"))
    assert info.value.exit_code == ExitCode.BUDGET_EXHAUSTED
    assert len(transport.sent) == 1
    assert gateway.degraded_providers() == {"board": "budget exhausted"}
    replay, replay_ctx = make_gateway(mode="offline", cfg=_budget(1))
    replay.fetch(_get())
    with pytest.raises(BudgetExhaustedError):
        replay.fetch(_get(f"{URL}/2"))
    assert replay_ctx.budget.spent() == ctx.budget.spent()


def test_budget_running_out_mid_retry_is_replayed(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(
        URL, Reply(status=503), Reply(status=503), Reply(body=b"ok")
    )
    gateway, ctx = make_gateway(transport, cfg=_budget(2))
    with pytest.raises(BudgetExhaustedError):
        gateway.fetch(_get())
    assert len(transport.sent) == 2
    replay, replay_ctx = make_gateway(mode="offline", cfg=_budget(2))
    with pytest.raises(BudgetExhaustedError, match="request limit 2"):
        replay.fetch(_get())
    assert replay_ctx.budget.spent() == ctx.budget.spent()
    roomier, _ = make_gateway(mode="offline", cfg=_budget(5))
    with pytest.raises(BudgetExhaustedError, match="replayed"):
        roomier.fetch(_get())


def test_credit_budgets_use_cost_per_request(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport()
    for n in range(6):
        transport.add(f"{URL}/{n}", Reply(body=b"x"))
    gateway, ctx = make_gateway(transport)
    for n in range(4):
        gateway.fetch(_get(f"{URL}/{n}", "paid"))
    with pytest.raises(BudgetExhaustedError, match="credit limit"):
        gateway.fetch(_get(f"{URL}/4", "paid"))
    gateway.fetch(_get(f"{URL}/5", "web", cost=0.5))
    assert ctx.budget.spent()["paid"] == BudgetSpend(requests=4, credits=0.02)
    assert ctx.budget.spent()["web"] == BudgetSpend(requests=1, credits=0.5)


@pytest.mark.parametrize(
    ("status", "body"), [(401, b""), (402, b""), (403, b'{"error": "quota exceeded"}')]
)
def test_quota_and_auth_failures_open_the_breaker(
    make_gateway: GatewayFactory, status: int, body: bytes
) -> None:
    transport = ScriptedTransport().add(URL, Reply(status=status, body=body))
    transport.add("https://other.example/", Reply(body=b"fine"))
    gateway, _ = make_gateway(transport)
    with pytest.raises(ProviderUnavailableError, match=f"HTTP {status}"):
        gateway.fetch(_get())
    with pytest.raises(ProviderUnavailableError):
        gateway.fetch(_get(f"{URL}/next"))
    assert gateway.fetch(_get("https://other.example/", "web")).body == b"fine"
    assert len(transport.sent) == 2
    replay, _ = make_gateway(mode="offline")
    with pytest.raises(ProviderUnavailableError):
        replay.fetch(_get())


def test_plain_forbidden_is_an_ordinary_response(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport().add(URL, Reply(status=403, body=b"<h1>Forbidden</h1>"))
    gateway, _ = make_gateway(transport)
    assert gateway.fetch(_get()).status == 403
    assert gateway.degraded_providers() == {}


SITE = "https://careers.example.com"


def _robots(transport: ScriptedTransport, reply: Reply | TransportFailureError) -> None:
    transport.add(f"{SITE}/robots.txt", reply)


def test_robots_txt_is_obeyed_for_web_fetches(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport()
    _robots(
        transport, Reply(body=b"User-agent: *\nDisallow: /private\n", content_type="text/plain")
    )
    transport.add(f"{SITE}/jobs/1", Reply(body=b"job", content_type="text/html"))
    transport.add(f"{SITE}/jobs/2", Reply(body=b"job", content_type="text/html"))
    gateway, ctx = make_gateway(transport)
    assert gateway.fetch(_get(f"{SITE}/jobs/1", "web", access="web")).body == b"job"
    gateway.fetch(_get(f"{SITE}/jobs/2", "web", access="web"))
    with pytest.raises(RobotsDisallowedError):
        gateway.fetch(_get(f"{SITE}/private/x", "web", access="web"))
    assert transport.urls().count(f"{SITE}/robots.txt") == 1
    assert ctx.budget.spent()["robots"].requests == 1
    assert ctx.budget.spent()["web"].requests == 2
    assert gateway.fetch(_get(f"{SITE}/private/x", "board")).status == 404  # API access: no robots
    direct = gateway.fetch(_get(f"{SITE}/robots.txt", "web", access="web"))
    assert direct.replayed


@pytest.mark.parametrize(
    ("reply", "allowed"),
    [
        (Reply(status=404), True),
        (Reply(status=401), True),
        (Reply(status=503), False),
        (TransportFailureError("refused", transient=False), False),
    ],
)
def test_robots_fetch_outcomes(
    make_gateway: GatewayFactory, reply: Reply | TransportFailureError, allowed: bool
) -> None:
    transport = ScriptedTransport(fallback=Reply(body=b"page", content_type="text/html"))
    _robots(transport, reply)
    gateway, _ = make_gateway(transport)
    request = _get(f"{SITE}/jobs/1", "web", access="web")
    if allowed:
        assert gateway.fetch(request).body == b"page"
    else:
        with pytest.raises(RobotsDisallowedError):
            gateway.fetch(request)
    assert gateway.degraded_providers() == {}


def test_http_request_validation() -> None:
    with pytest.raises(ValueError, match="credentials"):
        HttpRequest(url=URL, provider="p", headers=(("Authorization", "Bearer x"),))
    with pytest.raises(ValueError, match="provider"):
        HttpRequest(url=URL, provider="")
    with pytest.raises(ValueError, match="non-negative"):
        HttpRequest(url=URL, provider="p", cost=-1)


def test_response_text_decoding(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport()
    transport.add(
        f"{URL}/1", Reply(body="café".encode("latin-1"), content_type="text/plain; charset=latin-1")
    )
    transport.add(f"{URL}/2", Reply(body="café".encode(), content_type="text/plain; charset=bogus"))
    transport.add(f"{URL}/3", Reply(body=b"\xff", content_type=""))
    gateway, _ = make_gateway(transport)
    assert gateway.fetch(_get(f"{URL}/1")).text() == "café"
    assert gateway.fetch(_get(f"{URL}/2")).text() == "café"
    third: Response = gateway.fetch(_get(f"{URL}/3"))
    assert third.text() == "\ufffd"
    assert third.document.content_type == ""


def _prepared(url: str = "https://api.example.org/x") -> PreparedRequest:
    return PreparedRequest(method="GET", url=url, headers=(("User-Agent", "t"),))


def test_httpx_transport_success_and_redirects() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"Location": "https://api.example.org/new"})
        assert request.headers["User-Agent"] == "t"
        return httpx.Response(200, content=b"hello", headers={"Content-Type": "text/plain"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    transport = HttpxTransport(max_body_bytes=100, client=client)
    raw = transport.send(_prepared("https://api.example.org/old"), 5.0)
    assert raw.status == 200
    assert raw.body == b"hello"
    assert raw.final_url == "https://api.example.org/new"
    assert raw.header("Content-Type") == "text/plain"
    assert raw.header("missing") is None
    transport.close()


@pytest.mark.parametrize(
    ("handler", "transient"),
    [
        (lambda request: httpx.Response(200, content=b"x" * 101), False),
        (lambda request: (_ for _ in ()).throw(httpx.ConnectError("boom", request=request)), True),
        (lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=request)), True),
        (
            lambda request: httpx.Response(302, headers={"Location": str(request.url)}),
            False,
        ),
    ],
)
def test_httpx_transport_failures(
    handler: Callable[[httpx.Request], httpx.Response], transient: bool
) -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), follow_redirects=True, max_redirects=3
    )
    transport = HttpxTransport(max_body_bytes=100, client=client)
    with pytest.raises(TransportFailureError) as info:
        transport.send(_prepared(), 5.0)
    assert info.value.transient is transient


def test_httpx_transport_invalid_url() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    transport = HttpxTransport(max_body_bytes=100, client=client)
    with pytest.raises(TransportFailureError) as info:
        transport.send(_prepared("https://[::1/"), 5.0)
    assert not info.value.transient


def test_default_httpx_transport_constructs(tmp_path: Path) -> None:
    transport = HttpxTransport(max_body_bytes=10)
    transport.close()


def test_accept_language_is_sent_and_part_of_the_key(make_gateway: GatewayFactory) -> None:
    transport = ScriptedTransport(fallback=Reply(body=b"x"))
    gateway, _ = make_gateway(transport)
    gateway.fetch(_get(accept_language="de"))
    gateway.fetch(_get(accept_language="en"))
    assert ("Accept-Language", "de") in transport.sent[0].headers
    assert len(transport.sent) == 2
    assert len(gateway.responses_used) == 2


def test_invalid_request_urls_are_rejected_before_anything_is_sent(
    make_gateway: GatewayFactory,
) -> None:
    transport = ScriptedTransport()
    gateway, ctx = make_gateway(transport)
    with pytest.raises(ValueError, match="not an http"):
        gateway.fetch(_get("ftp://files.example.org/jobs"))
    assert transport.sent == []
    assert ctx.budget.spent() == {}


def test_path_secrets_are_url_encoded(
    make_gateway: GatewayFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CAREERSEER_JOOBLE_API_KEY", "fake/key+value")
    transport = ScriptedTransport(fallback=Reply(body=b"ok"))
    gateway, _ = make_gateway(transport, secrets=load_secrets())
    gateway.fetch(_get("https://jooble.example/api/{secret:jooble_api_key}", "jooble"))
    assert transport.sent[0].url == "https://jooble.example/api/fake%2Fkey%2Bvalue"
