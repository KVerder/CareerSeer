"""Registry for optional web search providers."""

from careerseer.sources.search.base import SearchProvider

_PROVIDERS: dict[str, SearchProvider] = {}


def register_search(provider: SearchProvider) -> SearchProvider:
    """Register one provider by stable name."""
    if not provider.name or provider.name in _PROVIDERS:
        raise ValueError(f"duplicate or empty search provider name: {provider.name!r}")
    _PROVIDERS[provider.name] = provider
    return provider


def get_search_provider(name: str) -> SearchProvider:
    """Return a search provider by exact name."""
    return _PROVIDERS[name]


def search_providers() -> tuple[SearchProvider, ...]:
    """Return all search providers in stable name order."""
    return tuple(_PROVIDERS[name] for name in sorted(_PROVIDERS))


def clear_search_registry_for_tests() -> None:
    """Clear providers for isolated registration tests."""
    _PROVIDERS.clear()


def register_search_builtins() -> tuple[SearchProvider, ...]:
    """Register Brave and Firecrawl adapters once, in stable fallback order."""
    from careerseer.sources.search.brave import BraveSearch
    from careerseer.sources.search.firecrawl import FirecrawlSearch

    if _PROVIDERS:
        return search_providers()
    register_search(BraveSearch())
    register_search(FirecrawlSearch())
    return search_providers()
