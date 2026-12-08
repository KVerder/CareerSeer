"""Contracts shared by CareerSeer source adapters (docs/contracts.md, C2)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from careerseer.gateway import AuthSpec, Gateway, Response
from careerseer.urls import normalize_host

SourceKind = Literal["ats", "board", "aggregator", "search", "unofficial", "enrichment"]
AccessClass = Literal["official", "aggregator", "unofficial"]


@dataclass(frozen=True, slots=True)
class SourcePolicy:
    """Access, rate, and cost terms declared by every source."""

    terms_url: str
    request_hosts: tuple[str, ...]
    auth: Literal["none", "api_key", "basic", "oauth"]
    min_interval_s: float
    cost_per_request: float
    access_class: AccessClass
    requires_opt_in: bool

    def __post_init__(self) -> None:
        if not self.terms_url.startswith(("https://", "http://")):
            raise ValueError("terms_url must be an HTTP(S) URL")
        hosts = tuple(normalize_host(host) for host in self.request_hosts)
        if not hosts:
            raise ValueError("request_hosts must contain at least one request host")
        if len(hosts) != len(set(hosts)):
            raise ValueError("request_hosts must not contain duplicates")
        object.__setattr__(self, "request_hosts", tuple(sorted(hosts)))
        if self.min_interval_s < 0:
            raise ValueError("min_interval_s must be non-negative")
        if self.cost_per_request < 0:
            raise ValueError("cost_per_request must be non-negative")
        if self.access_class == "unofficial" and not self.requires_opt_in:
            raise ValueError("every unofficial source must require opt-in")


@dataclass(frozen=True, slots=True)
class Query:
    """A planned provider request with canonical, sorted parameters."""

    source: str
    params: tuple[tuple[str, str], ...]
    label: str

    def __post_init__(self) -> None:
        if not self.source or not self.label:
            raise ValueError("query source and label must be non-empty")
        if self.params != tuple(sorted(self.params)):
            raise ValueError("query params must be sorted")
        if len({key for key, _ in self.params}) != len(self.params):
            raise ValueError("query params must have unique names")


@dataclass(frozen=True, slots=True)
class RawPosting:
    """A provider-shaped posting before normalization into the shared Posting model."""

    source: str
    source_ref: str | None
    url: str
    title: str
    company_name: str
    company_website: str | None
    locations: tuple[str, ...]
    remote_text: str | None
    employment_type: str | None
    description: str
    posted_at: str | None
    valid_through: str | None
    salary_text: str | None
    apply_url: str | None
    doc_id: str
    publisher: str | None = None


class KeywordLock(Protocol):
    """Read-only view of the locked terms needed by provider query planners."""

    @property
    def entries(self) -> Sequence[object]:
        """Return locked keyword entries in stable order."""


class Preferences(Protocol):
    """Read-only view of search preferences used by provider query planners."""

    @property
    def titles(self) -> Sequence[str]:
        """Return preferred job titles."""

    @property
    def locations(self) -> Sequence[object]:
        """Return preferred location values."""

    @property
    def languages(self) -> Sequence[str] | Mapping[str, object]:
        """Return preferred language codes."""


class Source(Protocol):
    """One registered adapter that plans, fetches, and parses provider records."""

    @property
    def name(self) -> str:
        """Return the stable source name."""

    @property
    def kind(self) -> SourceKind:
        """Return the source kind used in ledgers and reporting."""

    @property
    def policy(self) -> SourcePolicy:
        """Return the network and terms policy for the source."""

    @property
    def auth(self) -> tuple[AuthSpec, ...]:
        """Return gateway-managed credential injection specifications."""

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]:
        """Plan deterministic provider queries."""

    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Response]:
        """Fetch recorded responses through the shared Gateway."""

    def parse(self, response: Response) -> Iterator[RawPosting]:
        """Convert one response into raw postings."""
