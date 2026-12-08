"""Common interfaces for search providers and candidate URL discovery."""

from __future__ import annotations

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
from careerseer.gateway import Gateway
from careerseer.sources.base import KeywordLock, Preferences, Query, SourcePolicy


@dataclass(frozen=True, slots=True)
class SearchResult:
    """A ranked web result with the source's untrusted title and snippet."""

    url: str
    title: str
    snippet: str
    rank: int


class SearchProvider(Protocol):
    """One provider capable of searching the web for a query."""

    name: str
    policy: SourcePolicy

    def search(self, query: str, *, gateway: Gateway) -> list[SearchResult]:
        """Return ranked public results for the query."""


@dataclass(frozen=True, slots=True)
class CandidateUrl:
    """A discovered URL to pass to a downstream extractor or ATS pivot."""

    query: str
    provider: str
    result: SearchResult


@dataclass(frozen=True, slots=True)
class SearchOutcome:
    """Search response including degradation when no configured provider serves."""

    candidates: tuple[CandidateUrl, ...]
    degraded: bool
    errors: tuple[str, ...] = ()


class UrlExtractor(Protocol):
    """Downstream contract for extraction and ATS pivoting (pending core entry point)."""

    def extract_url(self, url: str, *, gateway: Gateway) -> Iterator[object]:
        """Extract an individual candidate URL, including any ATS pivot."""


class WebSearchSource:
    """Query configured providers in order and retain the provider per candidate."""

    def __init__(self, providers: tuple[SearchProvider, ...]) -> None:
        """Store providers in configured fallback order."""
        self.providers = providers

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Create one deterministic web-search query per locked term and location."""
        terms = getattr(lock, "entries", ())
        titles = getattr(prefs, "titles", ())
        terms = terms or titles
        queries: list[Query] = []
        for entry in terms:
            text = (
                entry
                if isinstance(entry, str)
                else getattr(entry, "text", getattr(entry, "term", None))
            )
            if not isinstance(text, str) or not text.strip():
                continue
            for location in getattr(prefs, "locations", ()) or ("",):
                loc = (
                    location
                    if isinstance(location, str)
                    else getattr(location, "place", getattr(location, "name", ""))
                )
                query = " ".join(part for part in (text.strip(), str(loc).strip()) if part)
                queries.append(Query("web_search", (("query", query),), query))
        return sorted(queries, key=lambda q: q.label.casefold())

    def search(self, query: str, *, gateway: Gateway) -> SearchOutcome:
        """Try providers in order and report a degraded outcome if none serves."""
        errors: list[str] = []
        for provider in self.providers:
            try:
                results = provider.search(query, gateway=gateway)
            except (
                BudgetExhaustedError,
                FetchFailedError,
                OfflineCacheMissError,
                ProviderUnavailableError,
                RobotsDisallowedError,
                ValueError,
            ) as exc:
                errors.append(f"{provider.name}: {type(exc).__name__}")
                continue
            if results:
                return SearchOutcome(
                    tuple(CandidateUrl(query, provider.name, result) for result in results),
                    degraded=bool(errors),
                    errors=tuple(errors),
                )
        return SearchOutcome((), degraded=True, errors=tuple(errors))


__all__ = [
    "CandidateUrl",
    "SearchOutcome",
    "SearchProvider",
    "SearchResult",
    "UrlExtractor",
    "WebSearchSource",
]
