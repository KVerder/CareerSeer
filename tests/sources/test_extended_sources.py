"""Offline contract tests for extended-source parsers, planning, privacy, and grounding."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from careerseer.config import BudgetConfig, ProviderConfig
from careerseer.errors import BudgetExhaustedError, ProviderUnavailableError
from careerseer.extract.llm import ExtractedField, GatewayChatClient, extract_grounded
from careerseer.gateway import Gateway, Response
from careerseer.models import Document
from careerseer.profile.keywords import KeywordEntry as ProfileKeywordEntry
from careerseer.profile.keywords import KeywordLock as ProfileKeywordLock
from careerseer.profile.planner import build_query_plan
from careerseer.profile.preferences import LocationPreference
from careerseer.profile.preferences import Preferences as ProfilePreferences
from careerseer.sources.aggregators.jsearch import JSearchSource
from careerseer.sources.aggregators.serpapi import SerpApiJobs
from careerseer.sources.base import KeywordLock, Preferences, SourcePolicy
from careerseer.sources.enrichment.companies_house import CompaniesHouse
from careerseer.sources.enrichment.registry import register_enrichment_builtins
from careerseer.sources.registry import clear_registry_for_tests, register_builtins
from careerseer.sources.search.base import SearchProvider, SearchResult, WebSearchSource
from careerseer.sources.search.brave import BraveSearch
from careerseer.sources.search.firecrawl import FirecrawlSearch
from careerseer.sources.search.registry import register_search_builtins
from careerseer.sources.unofficial.linkedin import BrightDataLinkedIn, HarvestApiLinkedIn

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sources"


class FakeGateway:
    def __init__(self, responses: list[Response]) -> None:
        self.responses = responses
        self.requests: list[Any] = []
        self.wait_calls: list[float] = []

    def fetch(self, request: Any) -> Response:
        self.requests.append(request)
        return self.responses.pop(0)

    def wait(self, delay_s: float) -> None:
        self.wait_calls.append(delay_s)


def lock_input() -> KeywordLock:
    """Cast the compact fixture lock to the read-only planning contract."""
    return cast(KeywordLock, Lock())


def prefs_input() -> Preferences:
    """Cast the compact fixture preferences to the planner contract."""
    return cast(Preferences, Prefs())


def response(
    body: bytes, url: str = "https://api.example.test/data", status: int = 200
) -> Response:
    digest = hashlib.sha256(body).hexdigest()
    doc = Document(
        doc_id=digest,
        blob=digest,
        request_key=hashlib.sha256((url + digest).encode()).hexdigest(),
        url=url,
        final_url=url,
        status=status,
        fetched_at=datetime(2026, 12, 8, tzinfo=UTC),
        content_type="application/json",
    )
    return Response(document=doc, body=body)


class Lock:
    entries = ("data engineer", "security analyst")


class Prefs:
    titles = ("data engineer",)
    locations = ("Basel", "Zürich")
    languages = ("en",)


def fixture(name: str, path: str) -> bytes:
    return (FIXTURES / name / path).read_bytes()


def test_jsearch_query_plan_and_publisher_parse() -> None:
    adapter = JSearchSource(country="gb")
    queries = adapter.plan(lock_input(), prefs_input())
    assert len(queries) == 4
    assert queries == sorted(queries, key=lambda q: (q.label.casefold(), q.params))
    parsed = list(adapter.parse(response(fixture("jsearch", "page-1.json"))))
    assert parsed[0].publisher == "LinkedIn"
    assert parsed[0].company_name == "Northstar Systems"
    assert parsed[0].salary_text == "64000-72000"
    assert adapter.estimated_requests_per_query == 10
    assert adapter.estimated_cost_per_query == 0.05


def test_jsearch_uses_only_positive_searchable_lock_terms() -> None:
    class Entry:
        def __init__(self, term: str, kind: str) -> None:
            self.term = term
            self.kind = kind

    class TypedLock:
        entries = (
            Entry("data engineer", "title"),
            Entry("Python", "skill"),
            Entry("finance", "negative"),
            Entry("London", "location"),
        )

    queries = JSearchSource().plan(cast(KeywordLock, TypedLock()), prefs_input())
    terms = {dict(query.params)["query"] for query in queries}
    assert len(terms) == 4
    assert all("finance" not in term and "London" not in term for term in terms)
    assert all(term.startswith(("data engineer", "Python")) for term in terms)


def test_core_planner_reserves_jsearch_page_cap_in_request_and_credit_budgets() -> None:
    lock = ProfileKeywordLock(
        cv_hash="a" * 64,
        preferences_hash="b" * 64,
        entries=(
            ProfileKeywordEntry(term="data engineer", kind="title", weight=1, origin="preferences"),
        ),
    )
    prefs = ProfilePreferences(
        titles=("data engineer",),
        locations=(LocationPreference(place="Basel", tier=1),),
    )
    source = JSearchSource(max_pages=2)
    planned = build_query_plan(
        (source,),
        lock,
        prefs,
        {"jsearch": ProviderConfig(enabled=True, budget=BudgetConfig(requests=3))},
    )
    assert len(planned.queries) == 1
    assert planned.queries[0].estimated_requests == 2
    assert planned.queries[0].estimated_cost == 0.01
    assert planned.costs == (("jsearch", 1, 2, 0.01),)
    no_full_query_budget = build_query_plan(
        (source,),
        lock,
        prefs,
        {"jsearch": ProviderConfig(enabled=True, budget=BudgetConfig(credits=0.009))},
    )
    assert no_full_query_budget.queries == ()


def test_jsearch_paginates_cursor_and_stops_at_empty_page() -> None:
    first = response(fixture("jsearch", "page-1.json"))
    empty = response(b'{"data":{"jobs":[],"cursor":""}}')
    gateway = FakeGateway([first, empty])
    query = JSearchSource(max_pages=3).plan(lock_input(), prefs_input())[0]
    assert len(list(JSearchSource(max_pages=3).fetch(query, cast(Gateway, gateway)))) == 2
    assert (
        gateway.requests[1].params[-1] == ("num_pages", "1")
        or dict(gateway.requests[1].params)["cursor"]
    )


def test_jsearch_malformed_payload_is_empty() -> None:
    assert list(JSearchSource().parse(response(b"not-json"))) == []
    assert list(JSearchSource().parse(response(b'{"data":null}'))) == []


def test_jsearch_deduplicates_pages_by_provider_reference() -> None:
    one = response(fixture("jsearch", "page-1.json"))
    two = response(fixture("jsearch", "page-1.json"))
    assert len(list(JSearchSource().parse_pages(iter((one, two))))) == 1


def test_serpapi_parser_uses_google_jobs_shape() -> None:
    adapter = SerpApiJobs()
    parsed = list(adapter.parse(response(fixture("serpapi", "page-1.json"))))
    assert parsed[0].publisher == "LinkedIn"
    assert parsed[0].posted_at == "3 days ago"
    assert adapter.estimated_requests_per_query == 10
    assert adapter.estimated_cost_per_query == 0.25


def test_serpapi_follows_next_page_token_until_empty_page() -> None:
    first = response(
        b'{"jobs_results":[{"title":"Engineer","company_name":"Example Corp",'
        b'"share_link":"https://jobs.example/1"}],"serpapi_pagination":'
        b'{"next_page_token":"next-token"}}'
    )
    last = response(b'{"jobs_results":[]}')
    gateway = FakeGateway([first, last])
    query = SerpApiJobs().plan(lock_input(), prefs_input())[0]
    results = list(SerpApiJobs().fetch(query, cast(Gateway, gateway)))
    assert len(results) == 2
    assert dict(gateway.requests[1].params)["next_page_token"] == "next-token"


def test_unofficial_sources_plan_nothing_without_opt_in() -> None:
    assert BrightDataLinkedIn("fake-dataset").plan(lock_input(), prefs_input()) == []
    assert BrightDataLinkedIn("", allow_unofficial=True).plan(lock_input(), prefs_input()) == []
    assert HarvestApiLinkedIn().plan(lock_input(), prefs_input()) == []
    with pytest.raises(ValidationError):
        ProviderConfig.model_validate({"session_cookie": "must-not-be-accepted"})


def test_unofficial_parsers_keep_source_provenance() -> None:
    bright = list(
        BrightDataLinkedIn("synthetic", allow_unofficial=True).parse(
            response(fixture("linkedin", "brightdata.json"))
        )
    )
    harvested = list(
        HarvestApiLinkedIn(allow_unofficial=True).parse(
            response(fixture("linkedin", "harvestapi.json"))
        )
    )
    assert bright[0].source == "linkedin_brightdata"
    assert harvested[0].source == "linkedin_harvestapi"


def test_companies_house_claims_have_verbatim_evidence_quotes() -> None:
    profile_body = fixture("companies-house", "profile.json")
    profile = response(
        profile_body, "https://api.company-information.service.gov.uk/company/00999991"
    )
    officers = response(b'{"total_results":3}')
    gateway = FakeGateway([profile, officers])
    claims = CompaniesHouse().enrich("00999991", gateway=cast(Gateway, gateway))
    assert {claim.field for claim in claims} == {
        "incorporation_date",
        "status",
        "sic_codes",
        "officers_count",
    }
    assert all(claim.evidence[0].quote.encode() in profile_body for claim in claims[:3])
    assert claims[-1].evidence[0].quote == "3"


def test_companies_house_search_maps_api_items() -> None:
    body = json.dumps(
        {
            "items": [
                {
                    "company_number": "00999991",
                    "company_status": "active",
                    "title": "Fictional Alpine Research Ltd",
                }
            ]
        }
    ).encode()
    matches = CompaniesHouse().search(
        "Fictional Alpine", gateway=cast(Gateway, FakeGateway([response(body)]))
    )
    assert matches[0].company_number == "00999991"
    assert matches[0].company_status == "active"


def test_companies_house_bad_json_and_nonmatching_evidence_are_dropped() -> None:
    assert (
        CompaniesHouse().search("x", gateway=cast(Gateway, FakeGateway([response(b"bad")]))) == ()
    )
    profile = response(b'{"company_status": "active"}')
    officers = response(b"bad")
    claims = CompaniesHouse().enrich("1", gateway=cast(Gateway, FakeGateway([profile, officers])))
    assert [claim.field for claim in claims] == ["status"]


def test_search_adapters_parse_offline_fixtures() -> None:
    brave_body = fixture("brave", "search.json")
    firecrawl_body = fixture("firecrawl", "search.json")
    brave = BraveSearch().search(
        "engineer Basel", gateway=cast(Gateway, FakeGateway([response(brave_body)]))
    )
    firecrawl = FirecrawlSearch().search(
        "engineer Basel", gateway=cast(Gateway, FakeGateway([response(firecrawl_body)]))
    )
    assert brave[0].rank == firecrawl[0].rank == 1


def test_search_adapters_return_empty_for_errors_and_bad_json() -> None:
    not_ok = response(b"{}", status=503)
    malformed = response(b"not-json")
    assert BraveSearch().search("x", gateway=cast(Gateway, FakeGateway([not_ok]))) == []
    assert FirecrawlSearch().search("x", gateway=cast(Gateway, FakeGateway([malformed]))) == []


@pytest.mark.parametrize("web", [None, "bad", [], {"results": "bad"}])
def test_brave_rejects_malformed_web_shapes(web: object) -> None:
    body = json.dumps({"web": web}).encode()
    assert BraveSearch().search("x", gateway=cast(Gateway, FakeGateway([response(body)]))) == []


def test_vendor_workflows_are_bounded_and_gateway_only() -> None:
    trigger = response(b'{"snapshot_id":"synthetic-snapshot"}')
    running = response(b'{"status":"running"}')
    bright = BrightDataLinkedIn("synthetic-dataset", allow_unofficial=True, max_polls=1)
    fake_gateway = FakeGateway([trigger, running])
    results = list(
        bright.fetch(bright.plan(lock_input(), prefs_input())[0], cast(Gateway, fake_gateway))
    )
    assert len(results) == 2
    assert fake_gateway.wait_calls == [5.0]
    assert fake_gateway.requests[0].cost == 0.25
    assert bright.policy.cost_per_request == 0.25
    assert bright.estimated_requests_per_query == 3
    assert bright.estimated_cost_per_query == 0.25
    apify = HarvestApiLinkedIn(allow_unofficial=True)
    gateway = FakeGateway([response(fixture("linkedin", "harvestapi.json"))])
    list(apify.fetch(apify.plan(lock_input(), prefs_input())[0], cast(Gateway, gateway)))
    assert "run-sync-get-dataset-items" in gateway.requests[0].url
    assert b"cookie" not in gateway.requests[0].body.lower()
    assert apify.estimated_requests_per_query == 1
    assert apify.estimated_cost_per_query == 0.1


def test_brightdata_stops_on_vendor_failure_or_bad_trigger() -> None:
    failed = response(b'{"status":"failed"}')
    trigger = response(b'{"snapshot_id":"snapshot"}')
    bad_trigger = response(b"not-json")
    adapter = BrightDataLinkedIn("dataset", allow_unofficial=True, max_polls=2)
    query = adapter.plan(lock_input(), prefs_input())[0]
    assert len(list(adapter.fetch(query, cast(Gateway, FakeGateway([bad_trigger]))))) == 1
    assert len(list(adapter.fetch(query, cast(Gateway, FakeGateway([trigger, failed]))))) == 2
    with pytest.raises(ValueError, match="max_polls"):
        BrightDataLinkedIn("dataset", max_polls=0)


def test_registry_enumerates_adapters_with_policies() -> None:
    sources = register_builtins()
    searches = register_search_builtins()
    enrichment = register_enrichment_builtins()
    assert {source.name for source in sources} == {
        "jsearch",
        "serpapi_google_jobs",
        "linkedin_brightdata",
        "linkedin_harvestapi",
    }
    assert {provider.name for provider in searches} == {"brave", "firecrawl"}
    assert {adapter.name for adapter in enrichment} == {"companies_house", "zefix"}
    assert all(source.policy.terms_url.startswith("https://") for source in sources)
    assert all(source.policy.request_hosts for source in sources)


def test_source_registry_rejects_silent_config_reuse() -> None:
    clear_registry_for_tests()
    try:
        first = register_builtins(via="openwebninja", allow_unofficial=False)
        assert register_builtins(via="openwebninja", allow_unofficial=False) == first
        with pytest.raises(ValueError, match="different settings"):
            register_builtins(via="rapidapi", allow_unofficial=False)
    finally:
        clear_registry_for_tests()


def test_source_policy_normalizes_and_validates_request_hosts() -> None:
    policy = SourcePolicy(
        terms_url="https://example.test/terms",
        request_hosts=("API.Example.Test.",),
        auth="none",
        min_interval_s=0,
        cost_per_request=0,
        access_class="official",
        requires_opt_in=False,
    )
    assert policy.request_hosts == ("api.example.test",)
    with pytest.raises(ValueError, match="duplicates"):
        SourcePolicy(
            terms_url="https://example.test/terms",
            request_hosts=("api.example.test", "API.EXAMPLE.TEST"),
            auth="none",
            min_interval_s=0,
            cost_per_request=0,
            access_class="official",
            requires_opt_in=False,
        )


def test_gateway_chat_client_sends_model_and_only_given_text() -> None:
    gateway = FakeGateway([response(b'{"choices":[{"message":{"content":"{\\"fields\\":[]}"}}]}')])
    client = GatewayChatClient(
        endpoint="https://llm.example/v1/chat/completions",
        provider="llm_fake",
        api_key_secret="fake_secret_name",
    )
    assert (
        client.complete(model="pinned-2026-01", text="Source body", gateway=cast(Gateway, gateway))
        == '{"fields":[]}'
    )
    assert b"pinned-2026-01" in gateway.requests[0].body
    assert b"Source body" in gateway.requests[0].body


def test_web_search_falls_back_and_records_provider() -> None:
    class Down:
        name = "brave"
        policy = None

        def search(self, query: str, *, gateway: Any) -> list[SearchResult]:
            raise ProviderUnavailableError("brave", "breaker open")

    class Up:
        name = "firecrawl"
        policy = None

        def search(self, query: str, *, gateway: Any) -> list[SearchResult]:
            return [SearchResult("https://jobs.example/role", "Role", "Snippet", 1)]

    providers = cast(tuple[SearchProvider, ...], (Down(), Up()))
    outcome = WebSearchSource(providers).search("engineer Basel", gateway=cast(Gateway, object()))
    assert outcome.candidates[0].provider == "firecrawl"
    assert outcome.degraded
    assert (
        WebSearchSource(cast(tuple[SearchProvider, ...], (Down(),)))
        .search("none", gateway=cast(Gateway, object()))
        .degraded
    )


def test_web_search_budget_exhaustion_falls_back_as_degraded() -> None:
    class BudgetedOut:
        name = "brave"
        policy = None

        def search(self, query: str, *, gateway: Any) -> list[SearchResult]:
            raise BudgetExhaustedError("brave", "request limit reached")

    class Available:
        name = "firecrawl"
        policy = None

        def search(self, query: str, *, gateway: Any) -> list[SearchResult]:
            return [SearchResult("https://jobs.example/role", "Role", "Snippet", 1)]

    providers = cast(tuple[SearchProvider, ...], (BudgetedOut(), Available()))
    outcome = WebSearchSource(providers).search("engineer Basel", gateway=cast(Gateway, object()))
    assert outcome.candidates[0].provider == "firecrawl"
    assert outcome.degraded
    assert outcome.errors == ("brave: BudgetExhaustedError",)


def test_llm_quote_check_and_cv_privacy() -> None:
    class Client:
        text = ""

        def complete(self, *, model: str, text: str, gateway: Any) -> str:
            self.text = text
            return json.dumps(
                {
                    "fields": [
                        {"field": "title", "value": "Architect", "quote": "Lead architect"},
                        {"field": "salary", "value": "high", "quote": "not in source"},
                    ]
                }
            )

    client = Client()
    extracted = extract_grounded(
        client=client,
        gateway=cast(Gateway, object()),
        model="pinned-model",
        document_text="Lead architect",
        cv_text="PRIVATE CV STRING",
    )
    assert [field.field for field in extracted] == ["title"]
    assert "PRIVATE CV STRING" not in client.text
    assert ExtractedField(field="a", value="b", quote="c").quote == "c"
    with_cv = extract_grounded(
        client=client,
        gateway=cast(Gateway, object()),
        model="pinned-model",
        document_text="Lead architect",
        cv_text="PRIVATE CV STRING",
        send_cv=True,
    )
    assert with_cv
    assert "PRIVATE CV STRING" in client.text
    assert (
        extract_grounded(
            client=type("Broken", (), {"complete": lambda *_args, **_kwargs: "[]"})(),
            gateway=cast(Gateway, object()),
            model="model",
            document_text="text",
        )
        == ()
    )
