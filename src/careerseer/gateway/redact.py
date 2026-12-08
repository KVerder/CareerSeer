"""Secret redaction for URLs, request keys and messages (design sections 6.2 and 17).

Secrets never reach the store, a request key or a log line:
- secret query parameters (by name) are removed from stored URLs and request keys;
- `{secret:<name>}` path placeholders are stored as `REDACTED`;
- any known secret value is replaced by `REDACTED` in any text, as a last line of defence.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from urllib.parse import quote, quote_plus

from careerseer.urls import normalize_url

REDACTED = "REDACTED"

SECRET_PARAM_NAMES: frozenset[str] = frozenset(
    {
        "access_token",
        "api-key",
        "api_key",
        "apikey",
        "app_id",
        "app_key",
        "auth",
        "client_secret",
        "key",
        "password",
        "secret",
        "sig",
        "signature",
        "token",
        "x-api-key",
    }
)
"""Query parameter names treated as secrets wherever they appear (case-insensitive)."""

PLACEHOLDER = re.compile(r"\{secret:([a-z0-9_]+)\}")
_MIN_SECRET_LENGTH = 6


def is_secret_param(name: str, extra: Collection[str] = ()) -> bool:
    """Return True if a query parameter called `name` holds a secret."""
    key = name.strip().lower()
    return key in SECRET_PARAM_NAMES or key in {item.lower() for item in extra}


class Redactor:
    """Removes secrets from URLs and text."""

    def __init__(self, secret_values: Iterable[str] = ()) -> None:
        forms: set[str] = set()
        for value in secret_values:
            if len(value) >= _MIN_SECRET_LENGTH:
                forms.update({value, quote(value, safe=""), quote_plus(value, safe="")})
        self._forms = sorted(forms, key=lambda form: (-len(form), form))

    def text(self, text: str) -> str:
        """Replace every known secret value (and its URL-encoded forms) with `REDACTED`."""
        for form in self._forms:
            text = text.replace(form, REDACTED)
        return text

    def url(self, url: str, secret_params: Collection[str] = (), *, strict: bool = False) -> str:
        """Return `url` normalised, without secret parameters and with placeholders redacted.

        Raises:
            ValueError: if `strict` and `url` is not a valid http(s) URL. Without `strict`,
                such a URL falls back to plain-text redaction.
        """
        filled = PLACEHOLDER.sub(REDACTED, url)
        try:
            names = {*SECRET_PARAM_NAMES, *(name.lower() for name in secret_params)}
            normalised = normalize_url(filled, remove_params=names)
        except ValueError:
            if strict:
                raise
            return self.text(filled)
        return self.text(normalised)
