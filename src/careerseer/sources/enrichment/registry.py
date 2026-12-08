"""Registry for company enrichment adapters."""

from typing import Protocol

from careerseer.sources.base import SourcePolicy


class EnrichmentAdapter(Protocol):
    """Company adapter carrying a policy and enrichment operations."""

    name: str
    policy: SourcePolicy


_ADAPTERS: dict[str, EnrichmentAdapter] = {}


def register_enrichment(adapter: EnrichmentAdapter) -> EnrichmentAdapter:
    """Register one enrichment adapter by stable name."""
    if not adapter.name or adapter.name in _ADAPTERS:
        raise ValueError(f"duplicate or empty enrichment name: {adapter.name!r}")
    _ADAPTERS[adapter.name] = adapter
    return adapter


def enrichment_adapters() -> tuple[EnrichmentAdapter, ...]:
    """Return registered enrichers in stable name order."""
    return tuple(_ADAPTERS[key] for key in sorted(_ADAPTERS))


def clear_enrichment_registry_for_tests() -> None:
    """Clear enrichers for isolated registry tests."""
    _ADAPTERS.clear()


def register_enrichment_builtins() -> tuple[EnrichmentAdapter, ...]:
    """Register official Companies House and policy-only Zefix adapters."""
    from careerseer.sources.enrichment.companies_house import CompaniesHouse
    from careerseer.sources.enrichment.zefix import Zefix

    if _ADAPTERS:
        return enrichment_adapters()
    register_enrichment(CompaniesHouse())
    register_enrichment(Zefix())
    return enrichment_adapters()
