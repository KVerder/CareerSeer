"""OpenWeb Ninja JSearch adapter (including the RapidAPI access route)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urlparse

from careerseer.errors import BudgetExhaustedError
from careerseer.gateway import AuthSpec, Gateway, HttpRequest, Response
from careerseer.sources.base import (
    KeywordLock,
    Preferences,
    Query,
    RawPosting,
    SourceKind,
    SourcePolicy,
)

_PORTAL = "https://api.openwebninja.com/jsearch/search-v2"
_RAPID = "https://jsearch.p.rapidapi.com/search-v2"


def _texts(values: object) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    result: list[str] = []
    for value in values:
        if isinstance(value, str) and value.strip():
            result.append(value.strip())
        elif isinstance(value, dict):
            text = (
                value.get("text")
                or value.get("term")
                or value.get("name")
                or value.get("place")
                or value.get("value")
            )
            if isinstance(text, str) and text.strip():
                result.append(text.strip())
        else:
            text = (
                getattr(value, "text", None)
                or getattr(value, "term", None)
                or getattr(value, "place", None)
                or getattr(value, "name", None)
            )
            if isinstance(text, str) and text.strip():
                result.append(text.strip())
    return tuple(dict.fromkeys(result))


def _entries(lock: KeywordLock) -> tuple[str, ...]:
    entries = getattr(lock, "entries", ())
    if not isinstance(entries, (list, tuple)):
        return ()
    terms: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            terms.append(entry)
            continue
        kind = getattr(entry, "kind", None)
        if kind is not None and kind not in {"title", "skill", "domain"}:
            continue
        term = getattr(entry, "term", None) or getattr(entry, "text", None)
        if isinstance(term, str) and term.strip():
            terms.append(term.strip())
    return tuple(dict.fromkeys(terms))


def _language_codes(prefs: Preferences) -> tuple[str, ...]:
    """Normalize preference language codes from either mapping or sequence shape."""
    languages = getattr(prefs, "languages", ())
    if isinstance(languages, dict):
        return tuple(sorted(str(code) for code in languages))
    return _texts(languages)


@dataclass(frozen=True, slots=True)
class JSearchSource:
    """Google Jobs aggregator with explicitly selectable portal or RapidAPI route."""

    via: str = "openwebninja"
    country: str = "gb"
    date_posted: str = "week"
    max_pages: int = 10
    name: str = "jsearch"
    kind: SourceKind = "aggregator"

    @property
    def policy(self) -> SourcePolicy:
        """Return terms and host policy for the selected JSearch access route."""
        if self.via == "rapidapi":
            terms_url = "https://rapidapi.com/terms"
            request_hosts = ("jsearch.p.rapidapi.com",)
        else:
            terms_url = "https://www.openwebninja.com/terms"
            request_hosts = ("api.openwebninja.com",)
        return SourcePolicy(
            terms_url=terms_url,
            request_hosts=request_hosts,
            auth="api_key",
            min_interval_s=0.2,
            cost_per_request=0.005,
            access_class="aggregator",
            requires_opt_in=False,
        )

    @property
    def auth(self) -> tuple[AuthSpec, ...]:
        """Return the credential header required by the configured access route."""
        if self.via == "rapidapi":
            return (AuthSpec("header", "X-RapidAPI-Key", "jsearch_api_key"),)
        return (AuthSpec("header", "x-api-key", "jsearch_api_key"),)

    def __post_init__(self) -> None:
        if self.via not in {"openwebninja", "rapidapi"}:
            raise ValueError("via must be 'openwebninja' or 'rapidapi'")
        if not 1 <= self.max_pages <= 20:
            raise ValueError("max_pages must be between 1 and 20")

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Build stable title/location queries from locked terms and preferences."""
        terms = _entries(lock) or _texts(getattr(prefs, "titles", ()))
        locations = _texts(getattr(prefs, "locations", ())) or ("",)
        languages = _language_codes(prefs) or ("",)
        queries: list[Query] = []
        for term in terms:
            for location in locations:
                for language in languages:
                    params = {
                        "country": self.country.lower(),
                        "date_posted": self.date_posted,
                        "location": location,
                        "query": f"{term} {location}".strip(),
                    }
                    if language:
                        params["language"] = language
                    queries.append(
                        Query(
                            self.name,
                            tuple(sorted(params.items())),
                            f"{term} in {location}".strip(),
                        )
                    )
        return sorted(queries, key=lambda query: (query.label.casefold(), query.params))

    @property
    def estimated_requests_per_query(self) -> int:
        """Return the conservative pagination request cap for one planned query."""
        return self.max_pages

    @property
    def estimated_cost_per_query(self) -> float:
        """Return the conservative page-cap cost for one planned query."""
        return self.policy.cost_per_request * self.max_pages

    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Response]:
        """Fetch cursor pages through the gateway, charging each request."""
        params = dict(query.params)
        url = _PORTAL if self.via == "openwebninja" else _RAPID
        headers: tuple[tuple[str, str], ...] = ()
        if self.via == "rapidapi":
            headers = (("X-RapidAPI-Host", "jsearch.p.rapidapi.com"),)
        cursor: str | None = None
        seen: set[str] = set()
        for page in range(1, self.max_pages + 1):
            request_params = {
                "query": params.get("query", query.label),
                "num_pages": "1",
                "date_posted": params.get("date_posted", self.date_posted),
                "country": params.get("country", self.country),
            }
            if params.get("language"):
                request_params["language"] = params["language"]
            if page > 1 and cursor:
                request_params["cursor"] = cursor
            request = HttpRequest(
                url=url,
                provider=self.name,
                params=tuple(sorted(request_params.items())),
                headers=headers,
                cost=0.005,
            )
            try:
                response = gateway.fetch(request)
            except BudgetExhaustedError:
                return
            yield response
            if not response.ok:
                break
            try:
                payload = response.json()
            except (ValueError, json.JSONDecodeError):
                break
            data = payload.get("data") if isinstance(payload, dict) else None
            jobs = data.get("jobs", []) if isinstance(data, dict) else data
            if not isinstance(jobs, list) or not jobs:
                break
            next_cursor = data.get("cursor") if isinstance(data, dict) else payload.get("cursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen:
                break
            seen.add(next_cursor)
            cursor = next_cursor

    def parse(self, response: Response) -> Iterator[RawPosting]:
        """Parse JSearch job records while preserving the original publisher."""
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict):
            return
        data = payload.get("data", [])
        rows = data.get("jobs", []) if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = _first(row, "job_google_link", "job_url", "job_apply_link")
            title = _first(row, "job_title", "title")
            company = _first(row, "employer_name", "company_name")
            if not url or not title or not company:
                continue
            host = urlparse(url).hostname
            locations = tuple(
                part
                for part in (
                    _first(row, "job_city"),
                    _first(row, "job_state"),
                    _first(row, "job_country"),
                )
                if part
            )
            yield RawPosting(
                source=self.name,
                source_ref=_first(row, "job_id"),
                url=url,
                title=title,
                company_name=company,
                company_website=_first(row, "employer_website"),
                locations=locations,
                remote_text=_first(row, "job_is_remote"),
                employment_type=_first(row, "job_employment_type"),
                description=_first(row, "job_description") or "",
                posted_at=_first(row, "job_posted_at_datetime_utc"),
                valid_through=_first(row, "job_offer_expiration_datetime_utc"),
                salary_text=_salary(row),
                apply_url=_first(row, "job_apply_link"),
                doc_id=response.document.doc_id,
                publisher=_first(row, "job_publisher") or host,
            )

    def parse_pages(self, responses: Iterator[Response]) -> Iterator[RawPosting]:
        """Parse multiple pages and remove duplicates by provider reference or URL."""
        seen: set[str] = set()
        for response in responses:
            for posting in self.parse(response):
                key = posting.source_ref or posting.url
                if key not in seen:
                    seen.add(key)
                    yield posting


def _first(row: dict[str, object], *keys: str) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _salary(row: dict[str, object]) -> str | None:
    minimum = _first(row, "job_min_salary")
    maximum = _first(row, "job_max_salary")
    currency = _first(row, "job_salary_currency")
    if minimum or maximum:
        return f"{minimum or '?'}-{maximum or '?'} {currency or ''}".strip()
    return None
