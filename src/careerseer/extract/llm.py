"""Optional, provider-agnostic LLM extraction with quote grounding and CV privacy."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from careerseer.gateway import AuthSpec, Gateway, HttpRequest


class ExtractedField(BaseModel):
    """A schema-validated extracted value and its verbatim support quote."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    field: str = Field(min_length=1)
    value: str
    quote: str = Field(min_length=1)


class LLMResponse(BaseModel):
    """Expected structured response from the configured model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fields: tuple[ExtractedField, ...]


class LLMClient(Protocol):
    """A client that submits one extraction request through a Gateway."""

    def complete(self, *, model: str, text: str, gateway: Gateway) -> str:
        """Return raw response content for one pinned-model request."""


class GatewayChatClient:
    """OpenAI-compatible chat completions transport, without an SDK dependency."""

    def __init__(
        self,
        *,
        endpoint: str,
        provider: str,
        api_key_secret: str,
        auth_header: str = "Authorization",
    ) -> None:
        self.endpoint = endpoint
        self.provider = provider
        self.auth = (AuthSpec("header", auth_header, api_key_secret, prefix="Bearer "),)

    def complete(self, *, model: str, text: str, gateway: Gateway) -> str:
        """Submit the pinned-model request through the Gateway and return completion text."""
        body = json.dumps(
            {
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Extract only fields supported by verbatim quotes. "
                            "Return JSON with a fields array."
                        ),
                    },
                    {"role": "user", "content": text},
                ],
                "response_format": {"type": "json_object"},
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        response = gateway.fetch(
            HttpRequest(
                url=self.endpoint,
                provider=self.provider,
                method="POST",
                headers=(("Content-Type", "application/json"),),
                body=body,
            )
        )
        if not response.ok:
            raise RuntimeError(f"LLM provider returned HTTP {response.status}")
        payload = response.json()
        try:
            return str(payload["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("LLM response did not contain a completion") from exc


def extract_grounded(
    *,
    client: LLMClient,
    gateway: Gateway,
    model: str,
    document_text: str,
    cv_text: str | None = None,
    send_cv: bool = False,
) -> tuple[ExtractedField, ...]:
    """Extract supported facts; absent quotes are dropped before returning data.

    The candidate CV is never placed into the prompt unless `send_cv=True`. The source
    document text remains included because grounding is checked against this exact text.
    """
    prompt = document_text
    if send_cv and cv_text:
        prompt = (
            f"SOURCE DOCUMENT:\n{document_text}\n\n"
            f"CANDIDATE CV (permitted by configuration):\n{cv_text}"
        )
    raw = client.complete(model=model, text=prompt, gateway=gateway)
    try:
        parsed = LLMResponse.model_validate_json(raw)
    except ValidationError:
        return ()
    return tuple(field for field in parsed.fields if field.quote in document_text)


def fields_as_mapping(fields: Sequence[ExtractedField]) -> Mapping[str, str]:
    """Convert unique extracted fields to a stable mapping, keeping first occurrence."""
    values: dict[str, str] = {}
    for item in fields:
        values.setdefault(item.field, item.value)
    return dict(sorted(values.items()))
