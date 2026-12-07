"""URL normalisation and canonicalisation (design sections 7.1 and 16).

`canonical_url` gives the identity of a posting or company page: lower-case scheme and host,
no fragment, no credentials, no default port, no tracking parameters, normalised
percent-encoding, and sorted query parameters. `normalize_url` does the same without dropping
tracking parameters; the gateway uses it for request keys, where every parameter may matter.

Both functions are idempotent (property-tested).
"""

from __future__ import annotations

import re
import string
from collections.abc import Collection
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        "_hsenc",
        "_hsmi",
        "dclid",
        "fbclid",
        "gbraid",
        "gclid",
        "gh_src",
        "igshid",
        "lever-origin",
        "lever-source",
        "li_fat_id",
        "mc_cid",
        "mc_eid",
        "mkt_tok",
        "msclkid",
        "ref",
        "referer",
        "referrer",
        "refid",
        "sc_cid",
        "source",
        "src",
        "trackingid",
        "trk",
        "trkinfo",
        "twclid",
        "wbraid",
        "yclid",
    }
)
"""Query parameters that track a click rather than identify a resource (case-insensitive)."""

TRACKING_PREFIXES: tuple[str, ...] = ("utm_",)

_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
_PATH_SAFE = "/:@!$&'()*+,;=-._~"
_PERCENT_TOKEN = re.compile(r"%([0-9A-Fa-f]{2})|(%)|([^%]+)")
_HOST = re.compile(r"^[a-z0-9_-]+(\.[a-z0-9_-]+)*$")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_percent(text: str, safe: str = _PATH_SAFE) -> str:
    """Normalise percent-encoding (RFC 3986 section 6.2.2).

    Escapes of unreserved characters are decoded, other escapes are upper-cased, a stray `%`
    becomes `%25`, and characters outside `safe` and the unreserved set are encoded as UTF-8.
    """
    out: list[str] = []
    for match in _PERCENT_TOKEN.finditer(text):
        hex_pair, stray, plain = match.groups()
        if hex_pair is not None:
            char = chr(int(hex_pair, 16))
            out.append(char if char in _UNRESERVED else f"%{hex_pair.upper()}")
        elif stray is not None:
            out.append("%25")
        else:
            out.append(quote(plain, safe=safe))
    return "".join(out)


def is_tracking_param(name: str) -> bool:
    """Return True if a query parameter name is a known tracking parameter."""
    key = name.strip().lower().removesuffix("[]")
    return key in TRACKING_PARAMS or key.startswith(TRACKING_PREFIXES)


def normalize_host(host: str) -> str:
    """Return a lower-case ASCII host name without a trailing dot.

    Internationalised names are converted to IDNA ("xn--") form. IPv6 literals are returned
    without brackets.

    Raises:
        ValueError: if the host is empty or contains characters a host name cannot hold.
    """
    name = host.strip().lower().rstrip(".")
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    if ":" in name:
        if re.fullmatch(r"[0-9a-f:.]+", name) is None:
            raise ValueError(f"invalid IPv6 host {host!r}")
        return name
    if not name.isascii():
        try:
            name = name.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError(f"invalid internationalised host {host!r}") from exc
    if _HOST.fullmatch(name) is None:
        raise ValueError(f"invalid host {host!r}")
    return name


def normalize_url(
    url: str, *, drop_tracking: bool = False, remove_params: Collection[str] = ()
) -> str:
    """Return a normalised absolute http(s) URL.

    Args:
        url: An absolute http or https URL.
        drop_tracking: Also drop tracking parameters (see `TRACKING_PARAMS`).
        remove_params: Further parameter names to drop, case-insensitively (for example the
            names of secret parameters).

    Raises:
        ValueError: if `url` is not an absolute http(s) URL with a valid host and port.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"invalid URL {url!r}: {exc}") from exc
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise ValueError(f"not an http(s) URL: {url!r}")
    if not parts.hostname:
        raise ValueError(f"URL has no host: {url!r}")
    host = normalize_host(parts.hostname)
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        netloc = f"{netloc}:{port}"
    removed = {name.lower() for name in remove_params}
    try:
        path = normalize_percent(parts.path or "/")
        query = _normalize_query(parts.query, drop_tracking=drop_tracking, removed=removed)
    except UnicodeError as exc:
        raise ValueError(f"URL is not valid Unicode: {url!r}") from exc
    return urlunsplit((scheme, netloc, path, query, ""))


def canonical_url(url: str) -> str:
    """Return the canonical form of a posting or company URL (design section 7.1)."""
    return normalize_url(url, drop_tracking=True)


def _normalize_query(query: str, *, drop_tracking: bool, removed: set[str]) -> str:
    pairs = [
        (name, value)
        for name, value in parse_qsl(query, keep_blank_values=True)
        if name.lower() not in removed and not (drop_tracking and is_tracking_param(name))
    ]
    pairs.sort()
    return urlencode(pairs, quote_via=quote)


def url_host(url: str) -> str:
    """Return the normalised host of an absolute http(s) URL."""
    return urlsplit(normalize_url(url)).hostname or ""


def url_origin(url: str) -> str:
    """Return `scheme://host[:port]` of an absolute http(s) URL."""
    parts = urlsplit(normalize_url(url))
    return f"{parts.scheme}://{parts.netloc}"
