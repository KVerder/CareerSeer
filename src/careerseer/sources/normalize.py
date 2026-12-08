"""Normalize source records into the shared posting model."""

from __future__ import annotations

import re
from contextlib import suppress
from datetime import UTC, datetime

from careerseer.ids import company_id, posting_id
from careerseer.models import Posting, RemoteMode, RemotePolicy
from careerseer.sources.base import RawPosting
from careerseer.urls import canonical_url

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def normalize_raw_posting(raw: RawPosting) -> Posting:
    """Convert a provider record to a stable, validated Posting.

    Invalid optional URLs, company domains, and dates are dropped. The required posting URL
    and title remain strict: an invalid record raises `ValueError`/Pydantic validation errors
    for the caller to report as a degraded source result.
    """
    cid: str | None = None
    if raw.company_website:
        with suppress(ValueError):
            cid = company_id(raw.company_website)
    remote = _remote_policy(raw.remote_text)
    apply_url = _optional_url(raw.apply_url)
    doc_ids = (raw.doc_id,) if _SHA256.fullmatch(raw.doc_id) else ()
    return Posting(
        posting_id=posting_id(raw.source, raw.source_ref, url=raw.url),
        source=raw.source,
        publisher=_optional_text(raw.publisher),
        source_ref=_optional_text(raw.source_ref),
        canonical_url=canonical_url(raw.url),
        apply_url=apply_url,
        title=raw.title.strip(),
        company_id=cid,
        locations=tuple(sorted({text.strip() for text in raw.locations if text.strip()})),
        remote=remote,
        employment_type=_optional_text(raw.employment_type),
        description=raw.description,
        posted_at=_parse_datetime(raw.posted_at),
        valid_through=_parse_datetime(raw.valid_through),
        doc_ids=doc_ids,
    )


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def _optional_url(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return canonical_url(value)
    except ValueError:
        return None


def _parse_datetime(value: str | None) -> datetime | None:
    if value is None or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _remote_policy(value: str | None) -> RemotePolicy | None:
    text = (value or "").casefold()
    if text in {"true", "yes", "1"} or "remote" in text:
        mode: RemoteMode | None = "remote"
    elif "hybrid" in text:
        mode = "hybrid"
    elif any(word in text for word in ("on-site", "onsite", "office")):
        mode = "onsite"
    else:
        mode = None
    if mode is None:
        return None
    return RemotePolicy(mode=mode)
