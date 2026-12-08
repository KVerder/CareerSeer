"""Request keys (design section 16).

`request_key` = SHA-256 over the method, the normalised URL with secrets removed (including the
sorted query parameters), the body hash and `Accept-Language`. Rotating an API key never
changes a request key, and a request key never reveals one.
"""

from __future__ import annotations

from urllib.parse import urlencode, urlsplit, urlunsplit

from careerseer.canonical import hash_canonical
from careerseer.hashing import sha256_bytes

KEY_VERSION = 1


def merge_params(url: str, params: tuple[tuple[str, str], ...]) -> str:
    """Append `params` to the query of `url`."""
    if not params:
        return url
    parts = urlsplit(url)
    extra = urlencode(list(params))
    query = f"{parts.query}&{extra}" if parts.query else extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def request_key(method: str, key_url: str, body: bytes, accept_language: str | None) -> str:
    """Return the request key for an already redacted, normalised URL."""
    return hash_canonical(
        {
            "v": KEY_VERSION,
            "method": method.upper(),
            "url": key_url,
            "body_sha256": sha256_bytes(body),
            "accept_language": accept_language or "",
        }
    )
