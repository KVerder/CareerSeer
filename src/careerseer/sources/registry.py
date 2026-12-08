"""Deterministic registry for source adapters."""

from __future__ import annotations

from careerseer.sources.base import Source

_SOURCES: dict[str, Source] = {}
_BUILTIN_SETTINGS: tuple[str, bool, str | None] | None = None


def register(source: Source) -> Source:
    """Register and return a source, rejecting duplicate names."""
    if not source.name or source.name != source.name.lower():
        raise ValueError("source names must be non-empty lowercase identifiers")
    if source.name in _SOURCES:
        raise ValueError(f"source {source.name!r} is already registered")
    _SOURCES[source.name] = source
    return source


def get_source(name: str) -> Source:
    """Return one registered source by exact name."""
    try:
        return _SOURCES[name]
    except KeyError as exc:
        raise KeyError(f"unknown source {name!r}") from exc


def sources() -> tuple[Source, ...]:
    """Return registered sources in stable name order."""
    return tuple(_SOURCES[name] for name in sorted(_SOURCES))


def clear_registry_for_tests() -> None:
    """Clear the registry so isolated tests can verify registration behavior."""
    global _BUILTIN_SETTINGS
    _SOURCES.clear()
    _BUILTIN_SETTINGS = None


def register_builtins(
    *,
    via: str = "openwebninja",
    allow_unofficial: bool = False,
    brightdata_dataset_id: str | None = None,
) -> tuple[Source, ...]:
    """Register built-ins once and reject later attempts to reuse another config."""
    global _BUILTIN_SETTINGS
    from careerseer.sources.aggregators.jsearch import JSearchSource
    from careerseer.sources.aggregators.serpapi import SerpApiJobs
    from careerseer.sources.unofficial.linkedin import BrightDataLinkedIn, HarvestApiLinkedIn

    settings = (via, allow_unofficial, brightdata_dataset_id)
    if _SOURCES:
        if _BUILTIN_SETTINGS is None:
            raise RuntimeError("source registry was populated before built-ins were configured")
        if settings != _BUILTIN_SETTINGS:
            raise ValueError(
                "built-in source registry is already configured with different settings"
            )
        return sources()
    register(JSearchSource(via=via))
    register(SerpApiJobs())
    register(
        BrightDataLinkedIn(
            dataset_id=brightdata_dataset_id or "", allow_unofficial=allow_unofficial
        )
    )
    register(HarvestApiLinkedIn(allow_unofficial=allow_unofficial))
    _BUILTIN_SETTINGS = settings
    return sources()
