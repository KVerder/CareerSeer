"""Budgeted execution and normalization for configured posting sources."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from careerseer.canonical import write_jsonl
from careerseer.clock import Clock
from careerseer.context import RunContext
from careerseer.credentials import Secrets
from careerseer.errors import (
    BudgetExhaustedError,
    FetchFailedError,
    OfflineCacheMissError,
    ProviderUnavailableError,
    RobotsDisallowedError,
)
from careerseer.gateway import AuthSpec, Gateway, HttpxTransport
from careerseer.models import Posting
from careerseer.profile.keywords import KeywordLock
from careerseer.profile.planner import build_query_plan
from careerseer.profile.preferences import Preferences
from careerseer.runner.stage import Stage, StageContext, StageResult
from careerseer.sources.base import Query, Source, SourcePolicy
from careerseer.sources.normalize import normalize_raw_posting
from careerseer.sources.search.base import WebSearchSource
from careerseer.store import Store
from careerseer.workspace import Workspace

_SOURCE_ERRORS = (
    BudgetExhaustedError,
    FetchFailedError,
    OfflineCacheMissError,
    ProviderUnavailableError,
    RobotsDisallowedError,
    ValueError,
)


@dataclass(frozen=True, slots=True)
class SourceRun:
    """Concrete dependencies for one deterministic research stage."""

    sources: tuple[Source, ...]
    lock: KeywordLock
    preferences: Preferences

    def stage(self) -> Stage:
        """Return the network stage that queries and normalizes selected sources."""
        return Stage(
            name="research",
            directory="01_research",
            version="2",
            run=self.run,
            config_sections=("providers", "sources"),
            uses_network=True,
        )

    def run(self, context: StageContext) -> StageResult:
        """Fetch planned provider pages, normalize records, and report degraded sources."""
        gateway = context.require_gateway()
        providers = context.run.config.providers
        query_plan = build_query_plan(
            self.sources,
            self.lock,
            self.preferences,
            providers,
            allow_unofficial=context.run.config.sources.allow_unofficial,
        )
        by_name = {source.name: source for source in self.sources}
        postings: dict[str, Posting] = {}
        warnings: list[str] = []
        for planned in query_plan.queries:
            source = by_name[planned.source]
            query = Query(planned.source, planned.params, planned.label)
            try:
                for response in source.fetch(query, gateway):
                    if not response.ok:
                        warnings.append(f"{source.name}: HTTP {response.status}")
                        continue
                    for raw in source.parse(response):
                        try:
                            posting = normalize_raw_posting(raw)
                        except (ValueError, TypeError) as exc:
                            warnings.append(
                                f"{source.name}: discarded invalid posting ({type(exc).__name__})"
                            )
                            continue
                        postings[posting.posting_id] = posting
            except _SOURCE_ERRORS as exc:
                warnings.append(f"{source.name}: {type(exc).__name__}")
        degraded = bool(warnings or gateway.degraded_providers())
        warnings.extend(
            f"{name}: {reason}"
            for name, reason in gateway.degraded_providers().items()
            if not any(warning.startswith(f"{name}:") for warning in warnings)
        )
        write_jsonl(
            context.output_path("postings.jsonl"),
            postings.values(),
            key=lambda posting: posting.posting_id,
        )
        return StageResult(warnings=tuple(sorted(set(warnings))), degraded=degraded)


@dataclass(frozen=True, slots=True)
class WebSearchRun:
    """Configured keyword-search fallback chain, kept separate from posting adapters."""

    search: WebSearchSource
    lock: KeywordLock
    preferences: Preferences

    def stage(self) -> Stage:
        """Return the stage that records candidate URLs and their serving provider."""
        return Stage(
            name="web_search",
            directory="02_web_search",
            version="1",
            run=self.run,
            config_sections=("providers", "sources"),
            uses_network=True,
        )

    def run(self, context: StageContext) -> StageResult:
        """Run each planned keyword query through the configured provider fallback chain."""
        gateway = context.require_gateway()
        rows: dict[tuple[str, str], dict[str, object]] = {}
        warnings: list[str] = []
        degraded = False
        eligible_entries = tuple(
            entry
            for entry in self.lock.entries
            if getattr(entry, "kind", None) in {"title", "skill", "domain"}
        )
        query_lock = self.lock.model_copy(update={"entries": eligible_entries})
        for query in self.search.plan(query_lock, self.preferences):
            outcome = self.search.search(
                dict(query.params).get("query", query.label), gateway=gateway
            )
            degraded = degraded or outcome.degraded
            warnings.extend(f"web_search: {error}" for error in outcome.errors)
            for candidate in outcome.candidates:
                result = candidate.result
                rows[(candidate.provider, result.url)] = {
                    "provider": candidate.provider,
                    "query": candidate.query,
                    "rank": result.rank,
                    "snippet": result.snippet,
                    "title": result.title,
                    "url": result.url,
                }
        write_jsonl(
            context.output_path("candidate_urls.jsonl"),
            rows.values(),
            key=lambda row: (str(row["provider"]), str(row["url"])),
        )
        return StageResult(warnings=tuple(sorted(set(warnings))), degraded=degraded)


def gateway_for_sources(
    *,
    context: RunContext,
    workspace: Workspace,
    sources: Sequence[Source],
    secrets: Secrets,
    clock: Clock,
    additional_auth: Mapping[str, Sequence[AuthSpec]] | None = None,
    additional_policies: Sequence[SourcePolicy] = (),
) -> Gateway:
    """Build a gateway with each source's credentials and API-host rate policy."""
    auth: dict[str, Sequence[AuthSpec]] = {source.name: source.auth for source in sources}
    auth.update(additional_auth or {})
    policies = tuple(source.policy for source in sources) + tuple(additional_policies)
    return Gateway(
        ctx=context,
        store=Store.for_workspace(workspace),
        clock=clock,
        transport=(
            HttpxTransport(max_body_bytes=context.config.gateway.max_body_bytes)
            if context.mode == "live"
            else None
        ),
        secrets=secrets,
        auth=auth,
        source_policies=policies,
    )
