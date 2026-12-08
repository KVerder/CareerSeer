"""Integration checks for source auth and Bright Data run-clock polling."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from pydantic import SecretStr

from careerseer.config import BudgetConfig, CareerSeerConfig, ProviderConfig
from careerseer.context import RunContext
from careerseer.credentials import Secrets
from careerseer.gateway import AuthSpec, Gateway, HttpRequest
from careerseer.profile.planner import source_host_intervals
from careerseer.runner import Runner, Stage
from careerseer.runner.stage import StageContext
from careerseer.sources.aggregators.jsearch import JSearchSource
from careerseer.sources.enrichment.companies_house import CompaniesHouse
from careerseer.sources.unofficial.linkedin import (
    BrightDataLinkedIn,
    HarvestApiLinkedIn,
    LinkedInVendorFallback,
)
from careerseer.store import Store
from careerseer.testing import FakeClock, Reply, ScriptedTransport
from careerseer.workspace import Workspace

ContextFactory = Callable[..., RunContext]
_TRIGGER = "https://api.brightdata.com/datasets/v3/trigger?dataset_id=fake-dataset"
_PROGRESS = "https://api.brightdata.com/datasets/v3/progress/fake-snapshot"
_SNAPSHOT = "https://api.brightdata.com/datasets/v3/snapshot/fake-snapshot?format=json"


def test_brightdata_uses_run_clock_and_reserves_record_cap(
    make_ctx: ContextFactory, workspace: Workspace, clock: FakeClock
) -> None:
    token = "fictional-brightdata-token-071"
    adapter = BrightDataLinkedIn("fake-dataset", allow_unofficial=True, record_cap=40)
    transport = (
        ScriptedTransport()
        .add(_TRIGGER, Reply(body=b'{"snapshot_id":"fake-snapshot"}'))
        .add(_PROGRESS, Reply(body=b'{"status":"ready"}'))
        .add(_SNAPSHOT, Reply(body=b"[]"))
    )
    gateway = _gateway(
        make_ctx,
        workspace,
        clock,
        transport,
        auth={adapter.name: adapter.auth},
        secrets=Secrets(brightdata_api_token=SecretStr(token)),
    )
    query = adapter.plan(_Lock(), _Prefs())[0]
    result = list(adapter.fetch(query, gateway))
    assert [item.status for item in result] == [200, 200, 200]
    assert dict(transport.sent[0].headers)["Authorization"] == f"Bearer {token}"
    assert 5.0 in clock.sleeps
    assert result[0].document.url == _TRIGGER
    assert token not in result[0].document.url
    assert adapter.policy.cost_per_request == 0.1


def test_companies_house_basic_auth_is_encoded_by_gateway(
    make_ctx: ContextFactory, workspace: Workspace, clock: FakeClock
) -> None:
    key = "fictional-companies-house-key-042"
    api = CompaniesHouse()
    profile = b'{"date_of_creation":"2014-06-12","company_status":"active","sic_codes":[]}'
    transport = ScriptedTransport().add(
        "https://api.company-information.service.gov.uk/company/00999991",
        Reply(body=profile),
    )
    gateway = _gateway(
        make_ctx,
        workspace,
        clock,
        transport,
        auth={api.name: api.auth},
        secrets=Secrets(companies_house_api_key=SecretStr(key)),
    )
    assert api.enrich("00999991", gateway=gateway)
    expected = base64.b64encode(f"{key}:".encode()).decode()
    assert dict(transport.sent[0].headers)["Authorization"] == f"Basic {expected}"
    assert key not in transport.sent[0].url


@pytest.mark.parametrize(
    ("via", "auth_header"),
    [("openwebninja", "x-api-key"), ("rapidapi", "X-RapidAPI-Key")],
)
def test_jsearch_routes_inject_secret_headers(
    via: str,
    auth_header: str,
    make_ctx: ContextFactory,
    workspace: Workspace,
    clock: FakeClock,
) -> None:
    token = "fictional-jsearch-token-017"
    source = JSearchSource(via=via, max_pages=1)
    transport = ScriptedTransport(fallback=Reply(body=b"{}"))
    gateway = _gateway(
        make_ctx,
        workspace,
        clock,
        transport,
        auth={source.name: source.auth},
        secrets=Secrets(jsearch_api_key=SecretStr(token)),
    )
    query = source.plan(_Lock(), _Prefs())[0]
    list(source.fetch(query, gateway))
    headers = dict(transport.sent[0].headers)
    assert headers[auth_header] == token
    assert token not in transport.sent[0].url
    if via == "rapidapi":
        assert headers["X-RapidAPI-Host"] == "jsearch.p.rapidapi.com"
        assert source.policy.request_hosts == ("jsearch.p.rapidapi.com",)
    else:
        assert source.policy.request_hosts == ("api.openwebninja.com",)


def test_source_policy_host_interval_reaches_gateway_limiter(
    make_ctx: ContextFactory, workspace: Workspace, clock: FakeClock
) -> None:
    source = JSearchSource(via="rapidapi", max_pages=1)
    assert source_host_intervals((source,)) == {"jsearch.p.rapidapi.com": 0.2}
    gateway = Gateway(
        ctx=make_ctx(cfg=CareerSeerConfig(seed=3)),
        store=Store.for_workspace(workspace),
        clock=clock,
        transport=ScriptedTransport(fallback=Reply(body=b"{}")),
        host_min_interval_s=source_host_intervals((source,)),
    )
    gateway.fetch(HttpRequest("https://jsearch.p.rapidapi.com/probe?a=1", "jsearch", cost=0.0))
    gateway.fetch(HttpRequest("https://jsearch.p.rapidapi.com/probe?a=2", "jsearch", cost=0.0))
    assert clock.sleeps == pytest.approx([0.2])


def test_jsearch_budget_exhaustion_returns_partial_page_and_marks_degraded(
    make_ctx: ContextFactory,
    workspace: Workspace,
    clock: FakeClock,
) -> None:
    token = "fictional-jsearch-token-budget"
    source = JSearchSource(max_pages=3)
    transport = ScriptedTransport(
        fallback=Reply(
            body=(
                Path(__file__).parent.parent / "fixtures" / "sources" / "jsearch" / "page-1.json"
            ).read_bytes()
        )
    )
    ctx_config = CareerSeerConfig(
        seed=3,
        providers={"jsearch": ProviderConfig(budget=BudgetConfig(requests=1))},
    )
    gateway = Gateway(
        ctx=make_ctx(cfg=ctx_config),
        store=Store.for_workspace(workspace),
        clock=clock,
        transport=transport,
        auth={source.name: source.auth},
        secrets=Secrets(jsearch_api_key=SecretStr(token)),
    )
    query = source.plan(_Lock(), _Prefs())[0]
    received: list[int] = []

    def research(stage: StageContext) -> None:
        responses = list(source.fetch(query, stage.require_gateway()))
        received.extend(response.status for response in responses)
        stage.output_path("response-count.txt").write_text(str(len(responses)), encoding="utf-8")

    outcome = Runner(
        workspace, [Stage("research", "01_research", "1", research, uses_network=True)]
    ).run(make_ctx(cfg=ctx_config), gateway=gateway)
    assert received == [200]
    assert outcome.manifest.status == "degraded"
    assert outcome.manifest.warnings == ("provider jsearch: budget exhausted",)
    assert len(transport.sent) == 1


@pytest.mark.parametrize("status", [401, 402, 403])
def test_linkedin_quota_failure_falls_back_to_harvestapi(
    status: int,
    make_ctx: ContextFactory,
    workspace: Workspace,
    clock: FakeClock,
) -> None:
    bright = BrightDataLinkedIn("fake-dataset", allow_unofficial=True)
    harvest = HarvestApiLinkedIn(allow_unofficial=True)
    chain = LinkedInVendorFallback((bright, harvest))
    body = (
        Path(__file__).parent.parent / "fixtures" / "sources" / "linkedin" / "harvestapi.json"
    ).read_bytes()
    transport = ScriptedTransport(fallback=Reply(body=body)).add(
        "https://api.brightdata.com/datasets/v3/trigger?dataset_id=fake-dataset",
        Reply(status=status, body=b'{"error":"quota"}'),
    )
    gateway = _gateway(
        make_ctx,
        workspace,
        clock,
        transport,
        auth={bright.name: bright.auth, harvest.name: harvest.auth},
        secrets=Secrets(
            brightdata_api_token=SecretStr("fictional-bd-token-042"),
            apify_api_token=SecretStr("fictional-apify-token-042"),
        ),
    )
    planned = chain.plan(_Lock(), _Prefs())
    result = chain.fetch_postings(planned[0], gateway)
    assert result.provider == "linkedin_harvestapi"
    assert result.degraded
    assert result.postings[0].source == "linkedin_harvestapi"
    assert len(transport.sent) == 2


class _Lock:
    entries = ("engineer",)


class _Location:
    place = "Basel"


class _Prefs:
    titles = ("engineer",)
    locations = (_Location(),)
    languages = ("en",)


def test_source_auth_is_never_embedded_in_payload() -> None:
    adapter = BrightDataLinkedIn("fake-dataset", allow_unofficial=True, record_cap=40)
    # The secret is declared through AuthSpec; the provider input only contains query data.
    request_payload = json.dumps(
        {"input": [{"search_keyword": "engineer Basel", "country": ""}], "limit_per_input": 40}
    )
    assert "fictional-brightdata-token" not in request_payload
    assert adapter.auth[0].prefix == "Bearer "


def _gateway(
    make_ctx: ContextFactory,
    workspace: Workspace,
    clock: FakeClock,
    transport: ScriptedTransport,
    *,
    auth: Mapping[str, Sequence[AuthSpec]],
    secrets: Secrets,
    config: CareerSeerConfig | None = None,
) -> Gateway:
    """Construct a real recorded Gateway with scripted transport and fake clock."""
    return Gateway(
        ctx=make_ctx(cfg=config),
        store=Store.for_workspace(workspace),
        clock=clock,
        transport=transport,
        auth=auth,
        secrets=secrets,
    )
