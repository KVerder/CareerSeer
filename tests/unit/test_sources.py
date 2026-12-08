"""Tests for the shared posting source normalizer."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from careerseer.config import CareerSeerConfig, ProviderConfig
from careerseer.context import RunContext
from careerseer.credentials import Secrets
from careerseer.errors import BudgetExhaustedError
from careerseer.gateway import AuthSpec, Gateway
from careerseer.gateway.http import Response
from careerseer.hashing import sha256_bytes
from careerseer.models import Posting
from careerseer.profile.keywords import KeywordEntry, KeywordLock
from careerseer.profile.preferences import Preferences
from careerseer.runner.stage import StageContext
from careerseer.sources.base import Query, RawPosting, Source, SourcePolicy
from careerseer.sources.execution import SourceRun, WebSearchRun, gateway_for_sources
from careerseer.sources.normalize import normalize_raw_posting
from careerseer.sources.search.base import SearchResult, WebSearchSource
from careerseer.testing import FakeClock
from careerseer.workspace import Workspace


def _raw(remote_text: str | None) -> RawPosting:
    return RawPosting(
        source="jsearch",
        source_ref="example-123",
        url="https://jobs.example.org/role?utm_source=synthetic",
        title=" Data Analyst ",
        company_name="Example Org",
        company_website="https://example.co.uk",
        locations=(" Berlin ", "Berlin"),
        remote_text=remote_text,
        employment_type="Full-time",
        description="Synthetic description",
        posted_at="2026-01-02T03:04:05Z",
        valid_through=None,
        salary_text=None,
        apply_url="https://jobs.example.org/apply",
        doc_id="a" * 64,
        publisher="LinkedIn",
    )


def test_raw_posting_normalization_preserves_publisher_and_provenance() -> None:
    posting = normalize_raw_posting(_raw("true"))
    assert posting.publisher == "LinkedIn"
    assert posting.company_id == "example.co.uk"
    assert posting.locations == ("Berlin",)
    assert posting.remote is not None
    assert posting.remote.mode == "remote"
    assert posting.doc_ids == ("a" * 64,)
    assert posting.canonical_url == "https://jobs.example.org/role"


def test_boolean_remote_text_is_normalized_explicitly() -> None:
    remote = normalize_raw_posting(_raw("True"))
    unspecified = normalize_raw_posting(_raw("False"))
    assert remote.remote is not None
    assert remote.remote.mode == "remote"
    assert unspecified.remote is None


def test_source_run_writes_normalized_postings(tmp_path: Path) -> None:
    class FakeSource:
        name = "jsearch"
        kind = "aggregator"
        policy = SourcePolicy(
            terms_url="https://example.org/terms",
            request_hosts=("api.example.org",),
            auth="none",
            min_interval_s=0,
            cost_per_request=0,
            access_class="aggregator",
            requires_opt_in=False,
        )
        auth = ()

        def plan(self, lock: object, prefs: object) -> list[Query]:
            del lock, prefs
            return [Query("jsearch", (("query", "Data Analyst"),), "Data Analyst")]

        def fetch(self, query: Query, gateway: object) -> Iterator[Response]:
            del query, gateway
            yield cast(Response, type("OkResponse", (), {"ok": True, "status": 200})())

        def parse(self, response: Response) -> Iterator[RawPosting]:
            del response
            yield _raw("True")

    source = cast(Source, FakeSource())
    config = CareerSeerConfig(providers={"jsearch": ProviderConfig(enabled=True)})
    context = RunContext.create(
        as_of=datetime(2026, 1, 1, tzinfo=UTC), mode="offline", config=config
    )
    lock = KeywordLock(
        cv_hash=sha256_bytes(b"cv"),
        preferences_hash=sha256_bytes(b"prefs"),
        entries=(KeywordEntry(term="Data Analyst", kind="title", weight=1, origin="manual"),),
    )
    preferences = Preferences(titles=("Data Analyst",))
    workspace = Workspace.at(tmp_path / "workspace")
    workspace.ensure()
    output = workspace.run_dir(context.run_id) / "01_research"
    output.mkdir(parents=True)

    class FakeGateway:
        def degraded_providers(self) -> dict[str, str]:
            return {}

    stage_context = StageContext(
        run=context,
        out_dir=output,
        inputs={},
        gateway=cast(Gateway, FakeGateway()),
    )
    result = SourceRun((source,), lock, preferences).run(stage_context)
    rows = (output / "postings.jsonl").read_text(encoding="utf-8").splitlines()
    assert not result.degraded
    assert len(rows) == 1
    posting = Posting.model_validate_json(rows[0])
    assert posting.publisher == "LinkedIn"


def test_web_search_stage_records_fallback_provider_and_degradation(tmp_path: Path) -> None:
    class FailingProvider:
        name = "brave"
        policy = SourcePolicy(
            terms_url="https://example.org/terms",
            request_hosts=("api.example.org",),
            auth="none",
            min_interval_s=0,
            cost_per_request=0,
            access_class="official",
            requires_opt_in=False,
        )

        def search(self, query: str, *, gateway: Gateway) -> list[SearchResult]:
            del query, gateway
            raise BudgetExhaustedError("brave", "budget cap")

    class WorkingProvider:
        name = "firecrawl"
        policy = SourcePolicy(
            terms_url="https://example.org/terms",
            request_hosts=("api.example.org",),
            auth="none",
            min_interval_s=0,
            cost_per_request=0,
            access_class="official",
            requires_opt_in=False,
        )

        def search(self, query: str, *, gateway: Gateway) -> list[SearchResult]:
            del gateway
            return [SearchResult("https://jobs.example.org/1", "Data Analyst", query, 1)]

    lock = KeywordLock(
        cv_hash=sha256_bytes(b"cv"),
        preferences_hash=sha256_bytes(b"prefs"),
        entries=(
            KeywordEntry(term="Data Analyst", kind="title", weight=1, origin="manual"),
            KeywordEntry(term="Berlin", kind="location", weight=1, origin="manual"),
        ),
    )
    prefs = Preferences(titles=("Data Analyst",))
    context = RunContext.create(
        as_of=datetime(2026, 1, 1, tzinfo=UTC),
        mode="offline",
        config=CareerSeerConfig(),
    )
    output = tmp_path / "search"
    output.mkdir()

    class FakeGateway:
        def degraded_providers(self) -> dict[str, str]:
            return {}

    stage_context = StageContext(
        run=context,
        out_dir=output,
        inputs={},
        gateway=cast(Gateway, FakeGateway()),
    )
    web_search = WebSearchSource((FailingProvider(), WorkingProvider()))
    result = WebSearchRun(web_search, lock, prefs).run(stage_context)
    rows = (output / "candidate_urls.jsonl").read_text(encoding="utf-8").splitlines()
    assert result.degraded
    assert result.warnings == ("web_search: brave: BudgetExhaustedError",)
    assert len(rows) == 1
    assert '"provider":"firecrawl"' in rows[0]
    assert '"url":"https://jobs.example.org/1"' in rows[0]


def test_gateway_factory_applies_search_auth_and_host_policies(tmp_path: Path) -> None:
    config = CareerSeerConfig()
    context = RunContext.create(
        as_of=datetime(2026, 1, 1, tzinfo=UTC), mode="offline", config=config
    )
    workspace = Workspace.at(tmp_path / "workspace")
    workspace.ensure()
    policy = SourcePolicy(
        terms_url="https://example.org/terms",
        request_hosts=("search.example.org",),
        auth="api_key",
        min_interval_s=4.0,
        cost_per_request=0,
        access_class="official",
        requires_opt_in=False,
    )
    gateway = gateway_for_sources(
        context=context,
        workspace=workspace,
        sources=(),
        secrets=Secrets(),
        clock=FakeClock(),
        additional_auth={"brave": (AuthSpec("header", "X-Key", "brave_api_key"),)},
        additional_policies=(policy,),
    )
    assert gateway._limiter.interval("search.example.org") == 4.0
