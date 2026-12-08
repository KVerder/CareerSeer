"""Optional SerpApi Google Jobs adapter."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass

from careerseer.errors import BudgetExhaustedError
from careerseer.gateway import AuthSpec, Gateway, HttpRequest, Response
from careerseer.sources.aggregators.jsearch import _first
from careerseer.sources.base import (
    KeywordLock,
    Preferences,
    Query,
    RawPosting,
    SourceKind,
    SourcePolicy,
)

_POLICY = SourcePolicy(
    terms_url="https://serpapi.com/terms",
    request_hosts=("serpapi.com",),
    auth="api_key",
    min_interval_s=72.0,
    cost_per_request=0.025,
    access_class="aggregator",
    requires_opt_in=False,
)


@dataclass(frozen=True, slots=True)
class SerpApiJobs:
    """Google Jobs through SerpApi, with next-page-token pagination."""

    max_pages: int = 10
    name: str = "serpapi_google_jobs"
    kind: SourceKind = "aggregator"
    policy: SourcePolicy = _POLICY
    auth: tuple[AuthSpec, ...] = (AuthSpec("query", "api_key", "serpapi_api_key"),)

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Plan sorted Google Jobs searches for locked titles and locations."""
        from careerseer.sources.aggregators.jsearch import _entries, _texts

        terms = _entries(lock) or _texts(getattr(prefs, "titles", ()))
        locations = _texts(getattr(prefs, "locations", ())) or ("",)
        return sorted(
            (
                Query(
                    self.name,
                    tuple(sorted((("location", location), ("q", f"{term} {location}".strip())))),
                    f"{term} in {location}".strip(),
                )
                for term in terms
                for location in locations
            ),
            key=lambda query: (query.label.casefold(), query.params),
        )

    @property
    def estimated_requests_per_query(self) -> int:
        """Return the conservative pagination request cap for one planned query."""
        return self.max_pages

    @property
    def estimated_cost_per_query(self) -> float:
        """Return the conservative page-cap cost for one planned query."""
        return self.policy.cost_per_request * self.max_pages

    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Response]:
        """Fetch pages until the next-page token is absent or repeated."""
        params = dict(query.params)
        token: str | None = None
        seen: set[str] = set()
        for _ in range(self.max_pages):
            request_params = {"engine": "google_jobs", "q": params.get("q", query.label)}
            if params.get("location"):
                request_params["location"] = params["location"]
            if token:
                request_params["next_page_token"] = token
            try:
                response = gateway.fetch(
                    HttpRequest(
                        url="https://serpapi.com/search",
                        provider=self.name,
                        params=tuple(sorted(request_params.items())),
                        cost=0.025,
                    )
                )
            except BudgetExhaustedError:
                return
            yield response
            if not response.ok:
                return
            try:
                payload = response.json()
            except ValueError:
                return
            if not isinstance(payload, dict) or not payload.get("jobs_results"):
                return
            pagination = payload.get("serpapi_pagination", {})
            next_token = pagination.get("next_page_token") if isinstance(pagination, dict) else None
            if not isinstance(next_token, str) or not next_token or next_token in seen:
                return
            seen.add(next_token)
            token = next_token

    def parse(self, response: Response) -> Iterator[RawPosting]:
        """Convert Google Jobs results into common raw postings."""
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError):
            return
        rows = payload.get("jobs_results", []) if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = _first(row, "title")
            company = _first(row, "company_name")
            url = _first(row, "share_link", "apply_link")
            if not title or not company or not url:
                continue
            location = _first(row, "location")
            yield RawPosting(
                source=self.name,
                source_ref=_first(row, "job_id"),
                url=url,
                title=title,
                company_name=company,
                company_website=None,
                locations=(location,) if location else (),
                remote_text=None,
                employment_type=_first(row, "schedule_type"),
                description=_first(row, "description") or "",
                posted_at=(
                    str(row.get("detected_extensions", {}).get("posted_at"))
                    if isinstance(row.get("detected_extensions"), dict)
                    and row["detected_extensions"].get("posted_at")
                    else None
                ),
                valid_through=None,
                salary_text=_first(row, "salary"),
                apply_url=_first(row, "share_link", "apply_link"),
                doc_id=response.document.doc_id,
                publisher=_first(row, "via"),
            )
