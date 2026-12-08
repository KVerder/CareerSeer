"""Deterministic, budget-aware query planning (design section 8.3)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from careerseer.config import ProviderConfig
from careerseer.profile.keywords import KeywordLock
from careerseer.profile.preferences import Preferences
from careerseer.urls import normalize_host


class QueryLike(Protocol):
    """The stable part of a source query needed by the planner."""

    @property
    def source(self) -> str:
        """Return the source identifier."""
        ...

    @property
    def params(self) -> tuple[tuple[str, str], ...]:
        """Return canonical query parameters."""
        ...

    @property
    def label(self) -> str:
        """Return a user-readable query label."""
        ...


class PolicyLike(Protocol):
    """The policy values used to gate and budget a source."""

    @property
    def cost_per_request(self) -> float:
        """Return the source's per-request credit cost."""
        ...

    @property
    def access_class(self) -> str:
        """Return the source access class."""
        ...

    @property
    def min_interval_s(self) -> float:
        """Return the source's minimum request interval."""
        ...

    @property
    def request_hosts(self) -> Sequence[str]:
        """Return actual API hosts covered by this policy."""
        ...


class SourceLike(Protocol):
    """Structural source interface for the shared planner."""

    @property
    def name(self) -> str:
        """Return the stable source name."""
        ...

    @property
    def policy(self) -> PolicyLike:
        """Return the source's access policy."""
        ...

    def plan(self, lock: KeywordLock, prefs: Preferences) -> Sequence[QueryLike]:
        """Return deterministic queries for the profile."""


class QueryPlanner(Protocol):
    """A planner that returns provider-independent query objects."""

    def plan(self, lock: KeywordLock, prefs: Preferences) -> Sequence[QueryLike]:
        """Return deterministic queries for the profile."""


@dataclass(frozen=True, slots=True)
class ProviderQuery:
    """Provider-attributed view of a query from a fallback search planner."""

    source: str
    params: tuple[tuple[str, str], ...]
    label: str


@dataclass(frozen=True, slots=True)
class SearchPlanSource:
    """Expose one configured fallback search provider to the budgeted plan."""

    name: str
    policy: PolicyLike
    delegate: QueryPlanner

    def plan(self, lock: KeywordLock, prefs: Preferences) -> tuple[ProviderQuery, ...]:
        """Return the delegated queries attributed to this concrete provider."""
        return tuple(
            ProviderQuery(self.name, query.params, query.label)
            for query in self.delegate.plan(lock, prefs)
        )


@dataclass(frozen=True, slots=True)
class PlannedQuery:
    """One selected query and its estimate."""

    source: str
    params: tuple[tuple[str, str], ...]
    label: str
    priority: float
    estimated_requests: int
    estimated_cost: float


@dataclass(frozen=True, slots=True)
class QueryPlan:
    """The sorted query plan and provider cost totals."""

    queries: tuple[PlannedQuery, ...]
    costs: tuple[tuple[str, int, int, float], ...]


def build_query_plan(
    sources: Sequence[SourceLike],
    lock: KeywordLock,
    prefs: Preferences,
    providers: Mapping[str, ProviderConfig],
    *,
    allow_unofficial: bool = False,
) -> QueryPlan:
    """Build a stable plan, enforcing provider enablement and request/credit budgets."""
    all_queries: list[PlannedQuery] = []
    for source in sorted(sources, key=lambda item: item.name):
        config = providers.get(source.name)
        if config is None or not config.enabled:
            continue
        if source.policy.access_class == "unofficial" and not allow_unofficial:
            continue
        eligible_entries = tuple(
            entry for entry in lock.entries if entry.kind in {"title", "skill", "domain"}
        )
        query_lock = lock.model_copy(update={"entries": eligible_entries})
        rate = source.policy.cost_per_request or config.cost_per_request
        requests_per_query, cost_per_query = _estimate_source_query(source, rate)
        scored = [
            PlannedQuery(
                source=source.name,
                params=query.params,
                label=query.label,
                priority=_priority(query.label, query_lock, prefs),
                estimated_requests=requests_per_query,
                estimated_cost=cost_per_query,
            )
            for query in source.plan(query_lock, prefs)
        ]
        ordered = sorted(
            scored,
            key=lambda row: (-row.priority, row.label.casefold(), row.params),
        )
        limit = config.budget.requests if config.budget is not None else None
        credit_budget = config.budget.credits if config.budget is not None else None
        if limit is not None:
            limit = limit // requests_per_query
        if credit_budget is not None and cost_per_query > 0:
            credit_limit = int(Decimal(str(credit_budget)) // Decimal(str(cost_per_query)))
            limit = credit_limit if limit is None else min(limit, credit_limit)
        if limit is not None:
            ordered = ordered[:limit]
        all_queries.extend(ordered)
    plan = tuple(
        sorted(
            all_queries,
            key=lambda row: (
                -row.priority,
                row.label.casefold(),
                row.source,
                row.params,
            ),
        )
    )
    costs = tuple(
        (
            source.name,
            sum(row.source == source.name for row in plan),
            sum(row.estimated_requests for row in plan if row.source == source.name),
            round(sum(row.estimated_cost for row in plan if row.source == source.name), 6),
        )
        for source in sorted(sources, key=lambda item: item.name)
        if any(row.source == source.name for row in plan)
    )
    return QueryPlan(queries=plan, costs=costs)


def _priority(label: str, lock: KeywordLock, prefs: Preferences) -> float:
    text = label.casefold()
    term_weight = max(
        (
            entry.weight
            for entry in lock.entries
            if entry.kind in {"title", "skill"} and entry.term.casefold() in text
        ),
        default=0.0,
    )
    location_tier = max(
        (location.tier for location in prefs.locations if location.place.casefold() in text),
        default=1.0,
    )
    return round(term_weight * location_tier, 6)


def source_host_intervals(sources: Sequence[SourceLike]) -> dict[str, float]:
    """Merge source policies by request host, keeping the strictest interval."""
    intervals: dict[str, float] = {}
    for source in sources:
        request_hosts = getattr(source.policy, "request_hosts", ())
        if not request_hosts:
            raise ValueError(f"source {source.name!r} policy has no request_hosts")
        for request_host in request_hosts:
            host = normalize_host(request_host)
            if (
                host != request_host
                or re.fullmatch(
                    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*",
                    request_host,
                )
                is None
            ):
                raise ValueError(
                    f"source {source.name!r} request host {request_host!r} is not canonical"
                )
            intervals[host] = max(intervals.get(host, 0.0), source.policy.min_interval_s)
    return dict(sorted(intervals.items()))


def _estimate_source_query(source: SourceLike, default_cost: float) -> tuple[int, float]:
    """Return conservative max requests and cost for one planned query."""
    explicit_requests = getattr(source, "estimated_requests_per_query", None)
    explicit_cost = getattr(source, "estimated_cost_per_query", None)
    if explicit_requests is not None and explicit_cost is not None:
        if not isinstance(explicit_requests, int) or explicit_requests < 1:
            raise ValueError(f"source {source.name!r} has an invalid request estimate")
        if not isinstance(explicit_cost, (int, float)) or explicit_cost < 0:
            raise ValueError(f"source {source.name!r} has an invalid cost estimate")
        return explicit_requests, float(explicit_cost)
    max_polls = getattr(source, "max_polls", None)
    if isinstance(max_polls, int) and max_polls > 0:
        # Trigger plus bounded polls and a final snapshot download; only the trigger is charged.
        return max_polls + 2, default_cost
    max_pages = getattr(source, "max_pages", None)
    if isinstance(max_pages, int) and max_pages > 0:
        return max_pages, default_cost * max_pages
    return 1, default_cost
