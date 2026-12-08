"""Opt-in LinkedIn job vendors. Neither implementation accepts login credentials."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from careerseer.errors import (
    BudgetExhaustedError,
    FetchFailedError,
    OfflineCacheMissError,
    ProviderUnavailableError,
    RobotsDisallowedError,
)
from careerseer.gateway import AuthSpec, Gateway, HttpRequest, Response
from careerseer.sources.base import (
    KeywordLock,
    Preferences,
    Query,
    RawPosting,
    SourceKind,
    SourcePolicy,
)

_BD_TRIGGER = "https://api.brightdata.com/datasets/v3/trigger"
_BD_PROGRESS = "https://api.brightdata.com/datasets/v3/progress/"
_BD_SNAPSHOT = "https://api.brightdata.com/datasets/v3/snapshot/"
_APIFY_ACTOR = "harvestapi~linkedin-job-search"
_BRIGHTDATA_RECORD_COST = 0.0025
_HARVEST_RECORD_COST = 0.001


class LinkedInJobsVendor(Protocol):
    """Common protocol for explicitly enabled third-party LinkedIn data vendors."""

    @property
    def name(self) -> str:
        """Return the registered provider name."""

    @property
    def policy(self) -> SourcePolicy:
        """Return provider policy and conservative cost limits."""

    @property
    def auth(self) -> tuple[AuthSpec, ...]:
        """Return gateway-managed authentication declarations."""

    @property
    def allow_unofficial(self) -> bool:
        """Return whether the user opted into unofficial access."""

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Plan queries only when the user opted in to unofficial access."""

    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Response]:
        """Call the vendor through the shared Gateway."""

    def parse(self, response: Response) -> Iterator[RawPosting]:
        """Parse public job records with the unofficial source identifier."""


@dataclass(frozen=True, slots=True)
class LinkedInFallbackResult:
    """Vendor result, provenance, and degraded errors from a fallback attempt."""

    postings: tuple[RawPosting, ...]
    provider: str | None
    degraded: bool
    errors: tuple[str, ...] = ()


class LinkedInVendorFallback:
    """Try Bright Data first, then HarvestAPI, without propagating provider failures."""

    def __init__(self, vendors: tuple[LinkedInJobsVendor, ...]) -> None:
        """Store vendors in the configured primary-to-fallback order."""
        self.vendors = vendors

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Plan using the first opted-in vendor; return no queries when none is enabled."""
        for vendor in self.vendors:
            planned = vendor.plan(lock, prefs)
            if planned:
                return [Query(self.name, query.params, query.label) for query in planned]
        return []

    def fetch_postings(self, query: Query, gateway: Gateway) -> LinkedInFallbackResult:
        """Fetch and parse from the first vendor that returns postings."""
        errors: list[str] = []
        for vendor in self.vendors:
            if not vendor.allow_unofficial:
                continue
            vendor_query = Query(vendor.name, query.params, query.label)
            try:
                responses = tuple(vendor.fetch(vendor_query, gateway))
            except (
                BudgetExhaustedError,
                FetchFailedError,
                OfflineCacheMissError,
                ProviderUnavailableError,
                RobotsDisallowedError,
            ) as exc:
                errors.append(f"{vendor.name}: {type(exc).__name__}")
                continue
            postings = tuple(
                posting for response in responses for posting in vendor.parse(response)
            )
            if postings:
                unique: dict[str, RawPosting] = {}
                for posting in postings:
                    unique.setdefault(posting.source_ref or posting.url, posting)
                return LinkedInFallbackResult(
                    tuple(unique[key] for key in sorted(unique)),
                    vendor.name,
                    degraded=bool(errors),
                    errors=tuple(errors),
                )
        return LinkedInFallbackResult((), None, degraded=True, errors=tuple(errors))

    @property
    def name(self) -> str:
        """Return the stable name for combined LinkedIn vendor search."""
        return "linkedin_vendor_fallback"


def _query_pairs(lock: KeywordLock, prefs: Preferences) -> tuple[tuple[str, str], ...]:
    entries = getattr(lock, "entries", ()) or getattr(prefs, "titles", ())
    terms = [
        item if isinstance(item, str) else getattr(item, "text", getattr(item, "term", ""))
        for item in entries
    ]
    locations = [
        item if isinstance(item, str) else getattr(item, "place", getattr(item, "name", ""))
        for item in getattr(prefs, "locations", ())
    ] or [""]
    return tuple(
        sorted(
            {
                (str(term).strip(), str(location).strip())
                for term in terms
                for location in locations
                if str(term).strip()
            }
        )
    )


def _rows(response: Response) -> list[dict[str, object]]:
    try:
        payload = response.json()
    except ValueError:
        return []
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        rows = payload.get("data", payload.get("jobs", []))
        if isinstance(rows, dict):
            rows = rows.get("jobs", [])
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def _posting(source: str, row: dict[str, object], response: Response) -> RawPosting | None:
    def val(*keys: str) -> str | None:
        for key in keys:
            item = row.get(key)
            if item is not None and str(item).strip():
                return str(item).strip()
        return None

    url = val("job_url", "url", "job_link", "apply_url")
    title = val("job_title", "title")
    company = val("company_name", "company", "employer_name")
    if not url or not title or not company:
        return None
    location = val("location", "job_location")
    return RawPosting(
        source=source,
        source_ref=val("job_id", "id"),
        url=url,
        title=title,
        company_name=company,
        company_website=val("company_url", "company_website", "company_linkedin_url"),
        locations=(location,) if location else (),
        remote_text=val("workplace_type", "remote"),
        employment_type=val("job_type", "employment_type"),
        description=val("job_description", "description") or "",
        posted_at=val("date_posted", "posted_at", "posted_date"),
        valid_through=val("valid_through"),
        salary_text=val("salary", "salary_text"),
        apply_url=val("apply_url", "job_url", "url"),
        doc_id=response.document.doc_id,
        publisher=source,
    )


@dataclass(frozen=True, slots=True)
class BrightDataLinkedIn:
    """Bright Data async dataset workflow with bounded injected polling."""

    dataset_id: str
    allow_unofficial: bool = False
    record_cap: int = 100
    country: str = ""
    max_polls: int = 12
    poll_interval_s: float = 5.0
    name: str = "linkedin_brightdata"
    kind: SourceKind = "unofficial"
    auth: tuple[AuthSpec, ...] = (
        AuthSpec("header", "Authorization", "brightdata_api_token", prefix="Bearer "),
    )

    @property
    def policy(self) -> SourcePolicy:
        """Reserve the configured maximum record charge per trigger."""
        return SourcePolicy(
            terms_url="https://brightdata.com/terms-of-service",
            request_hosts=("api.brightdata.com",),
            auth="oauth",
            min_interval_s=1.0,
            cost_per_request=self.record_cap * _BRIGHTDATA_RECORD_COST,
            access_class="unofficial",
            requires_opt_in=True,
        )

    def __post_init__(self) -> None:
        if self.max_polls < 1:
            raise ValueError("max_polls must be positive")
        if self.poll_interval_s <= 0:
            raise ValueError("poll_interval_s must be positive")
        if self.record_cap < 1:
            raise ValueError("record_cap must be positive")

    @property
    def estimated_requests_per_query(self) -> int:
        """Return trigger, maximum polling, and possible snapshot requests."""
        return self.max_polls + 2

    @property
    def estimated_cost_per_query(self) -> float:
        """Return the capped record reservation charged on the trigger."""
        return self.policy.cost_per_request

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Return no work unless unofficial vendor access was explicitly enabled."""
        if not self.allow_unofficial or not self.dataset_id:
            return []
        return [
            Query(
                self.name,
                tuple(sorted((("location", location), ("query", term)))),
                f"{term} in {location}".strip(),
            )
            for term, location in _query_pairs(lock, prefs)
        ]

    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Response]:
        """Trigger, poll, and download one bounded asynchronous dataset run."""
        if not self.allow_unofficial or not self.dataset_id:
            return
        body = json.dumps(
            {
                "input": [{"search_keyword": query.label, "country": self.country}],
                "limit_per_input": self.record_cap,
            },
            sort_keys=True,
        ).encode()
        trigger = gateway.fetch(
            HttpRequest(
                url=_BD_TRIGGER,
                provider=self.name,
                method="POST",
                params=(("dataset_id", self.dataset_id),),
                headers=(("Content-Type", "application/json"),),
                body=body,
                cost=self.record_cap * _BRIGHTDATA_RECORD_COST,
            )
        )
        yield trigger
        if not trigger.ok:
            return
        try:
            payload = trigger.json()
            snapshot = payload.get("snapshot_id") if isinstance(payload, dict) else None
        except ValueError:
            return
        if not isinstance(snapshot, str) or not snapshot:
            return
        for _ in range(self.max_polls):
            gateway.wait(self.poll_interval_s)
            status = gateway.fetch(
                HttpRequest(url=f"{_BD_PROGRESS}{snapshot}", provider=self.name, cost=0.0)
            )
            yield status
            if not status.ok:
                return
            try:
                info = status.json()
            except ValueError:
                return
            if isinstance(info, dict) and info.get("status") in {"ready", "completed"}:
                result = gateway.fetch(
                    HttpRequest(
                        url=f"{_BD_SNAPSHOT}{snapshot}",
                        provider=self.name,
                        params=(("format", "json"),),
                        cost=0.0,
                    )
                )
                yield result
                return
            if isinstance(info, dict) and info.get("status") in {"failed", "error"}:
                return

    def parse(self, response: Response) -> Iterator[RawPosting]:
        """Convert a Bright Data record response into raw postings."""
        for row in _rows(response):
            posting = _posting(self.name, row, response)
            if posting:
                yield posting


@dataclass(frozen=True, slots=True)
class HarvestApiLinkedIn:
    """Apify's synchronous run-and-get-items API for the LinkedIn jobs Actor."""

    allow_unofficial: bool = False
    actor_id: str = _APIFY_ACTOR
    record_cap: int = 100
    name: str = "linkedin_harvestapi"
    kind: SourceKind = "unofficial"
    auth: tuple[AuthSpec, ...] = (
        AuthSpec("header", "Authorization", "apify_api_token", prefix="Bearer "),
    )

    @property
    def policy(self) -> SourcePolicy:
        """Reserve the configured maximum number of paid Actor results."""
        return SourcePolicy(
            terms_url="https://apify.com/terms",
            request_hosts=("api.apify.com",),
            auth="oauth",
            min_interval_s=1.0,
            cost_per_request=self.record_cap * _HARVEST_RECORD_COST,
            access_class="unofficial",
            requires_opt_in=True,
        )

    def __post_init__(self) -> None:
        if self.record_cap < 1:
            raise ValueError("record_cap must be positive")

    @property
    def estimated_requests_per_query(self) -> int:
        """Return the single synchronous Actor request."""
        return 1

    @property
    def estimated_cost_per_query(self) -> float:
        """Return the capped record reservation charged on the Actor request."""
        return self.policy.cost_per_request

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Return no work unless unofficial vendor access was explicitly enabled."""
        if not self.allow_unofficial:
            return []
        return [
            Query(
                self.name,
                tuple(sorted((("location", location), ("query", term)))),
                f"{term} in {location}".strip(),
            )
            for term, location in _query_pairs(lock, prefs)
        ]

    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Response]:
        """Run the configured Apify Actor synchronously and return its dataset items."""
        if not self.allow_unofficial:
            return
        params = dict(query.params)
        body = json.dumps(
            {
                "searchQueries": [params.get("query", query.label)],
                "locations": [params.get("location", "")],
                "postedLimit": "week",
            },
            sort_keys=True,
        ).encode()
        response = gateway.fetch(
            HttpRequest(
                url=f"https://api.apify.com/v2/actors/{self.actor_id}/run-sync-get-dataset-items",
                provider=self.name,
                method="POST",
                params=(
                    ("maxItems", str(self.record_cap)),
                    ("timeout", "300"),
                ),
                headers=(("Content-Type", "application/json"),),
                body=body,
                cost=self.record_cap * _HARVEST_RECORD_COST,
            )
        )
        yield response

    def parse(self, response: Response) -> Iterator[RawPosting]:
        """Convert HarvestAPI dataset rows into raw postings."""
        for row in _rows(response):
            posting = _posting(self.name, row, response)
            if posting:
                yield posting
