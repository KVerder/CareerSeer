"""Provider credentials from environment variables (design section 17).

Secrets never live in YAML, are never logged, and are stripped from stored URLs and request
keys. They come from `CAREERSEER_*` environment variables or a git-ignored `.env` file.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX = "CAREERSEER_"


class Secrets(BaseSettings):
    """API keys and tokens. Every field is optional; providers that need one say so."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        extra="ignore",
        frozen=True,
        env_ignore_empty=True,
    )

    adzuna_app_id: SecretStr | None = None
    adzuna_app_key: SecretStr | None = None
    reed_api_key: SecretStr | None = None
    jooble_api_key: SecretStr | None = None
    jsearch_api_key: SecretStr | None = None
    serpapi_api_key: SecretStr | None = None
    brightdata_api_token: SecretStr | None = None
    apify_api_token: SecretStr | None = None
    brave_api_key: SecretStr | None = None
    exa_api_key: SecretStr | None = None
    tavily_api_key: SecretStr | None = None
    firecrawl_api_key: SecretStr | None = None
    companies_house_api_key: SecretStr | None = None

    def get(self, name: str) -> str | None:
        """Return the secret called `name`, or None when it is not set.

        Raises:
            KeyError: if `name` is not a known secret.
        """
        if name not in type(self).model_fields:
            raise KeyError(f"unknown secret {name!r}")
        value = getattr(self, name)
        return value.get_secret_value() if isinstance(value, SecretStr) else None

    def status(self) -> dict[str, bool]:
        """Return `{secret name: is set}`, sorted by name. Never returns values."""
        return {name: self.get(name) is not None for name in sorted(type(self).model_fields)}

    def values(self) -> frozenset[str]:
        """Return every secret value that is set (for redaction)."""
        return frozenset(
            value for name in type(self).model_fields if (value := self.get(name)) is not None
        )

    @staticmethod
    def env_var(name: str) -> str:
        """Return the environment variable that holds secret `name`."""
        return ENV_PREFIX + name.upper()


def load_secrets(env_file: Path | None = None) -> Secrets:
    """Load secrets from the environment and, if it exists, `env_file`."""
    if env_file is not None and env_file.is_file():
        return Secrets(_env_file=env_file, _env_file_encoding="utf-8")
    return Secrets(_env_file=None)
