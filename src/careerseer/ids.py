"""Stable identifiers (design section 7.1).

- `posting_id` = `"p_"` + base32(sha256(`source:source_ref`))[:16] when the source has a
  stable ID, otherwise derived from the canonical URL.
- `company_id` = the registrable domain of the company website, from tldextract's bundled
  public-suffix snapshot. Live suffix-list fetching is disabled; the snapshot is pinned by
  `uv.lock` and its checksum is asserted in the test suite (`PSL_SNAPSHOT_SHA256`).
"""

from __future__ import annotations

import functools
import pkgutil
import re
from urllib.parse import urlsplit

import tldextract

from careerseer.hashing import base32_digest, sha256_bytes
from careerseer.urls import canonical_url, normalize_host

POSTING_ID_LENGTH = 16
PSL_SNAPSHOT_SHA256 = "b69315c085d53972724b8f2df111ffc329b0c84fe0a47d62c8c91655cc774a38"
"""SHA-256 of the public-suffix snapshot bundled with the locked tldextract version."""

_SOURCE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def posting_id(source: str, source_ref: str | None = None, *, url: str | None = None) -> str:
    """Return the stable ID of a posting.

    Args:
        source: Source name, for example `"greenhouse"`.
        source_ref: The source's own stable job ID, when it has one.
        url: The posting URL, used when there is no `source_ref`.

    Raises:
        ValueError: if neither a non-blank `source_ref` nor a valid `url` is given.
    """
    if _SOURCE.fullmatch(source) is None:
        raise ValueError(f"invalid source name {source!r}")
    ref = (source_ref or "").strip()
    if ref:
        basis = f"{source}:{ref}"
    elif url is not None:
        basis = f"url:{canonical_url(url)}"
    else:
        raise ValueError("a posting ID needs a source_ref or a URL")
    return "p_" + base32_digest(basis, POSTING_ID_LENGTH)


@functools.cache
def _extractor() -> tldextract.TLDExtract:
    return tldextract.TLDExtract(
        cache_dir=None,
        suffix_list_urls=(),
        fallback_to_snapshot=True,
        include_psl_private_domains=False,
    )


def company_id(website: str) -> str:
    """Return the registrable domain of a company website (URL or bare host name).

    Raises:
        ValueError: for IP addresses, hosts without a public suffix, and invalid input.
    """
    text = website.strip()
    if not text:
        raise ValueError("empty website")
    host = urlsplit(text if "://" in text else f"//{text}").hostname
    if not host:
        raise ValueError(f"no host in {website!r}")
    name = normalize_host(host)
    if ":" in name:
        raise ValueError(f"{website!r} is an IP address, not a company domain")
    result = _extractor()(name)
    domain = result.top_domain_under_public_suffix
    if not domain or not result.suffix:
        raise ValueError(f"{website!r} has no registrable domain")
    return domain


def psl_snapshot_sha256() -> str:
    """Return the SHA-256 of the public-suffix snapshot tldextract will use."""
    data = pkgutil.get_data("tldextract", ".tld_set_snapshot")
    if data is None:  # pragma: no cover - the snapshot ships with tldextract
        raise RuntimeError("tldextract's public-suffix snapshot is missing")
    return sha256_bytes(data)
