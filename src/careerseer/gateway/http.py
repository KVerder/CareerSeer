"""Request and response types, and the transport that performs HTTP (design section 6.2)."""

from __future__ import annotations

import json
from base64 import b64encode
from dataclasses import dataclass, field
from email.message import Message
from typing import Any, Literal, Protocol

import httpx

from careerseer import __version__
from careerseer.models import Document

Method = Literal["GET", "POST", "HEAD"]
Access = Literal["api", "web"]

USER_AGENT = f"CareerSeer/{__version__} (+https://github.com/KVerder/CareerSeer)"
"""How CareerSeer identifies itself (design section 19)."""

ROBOTS_TOKEN = "careerseer"
"""The product token matched against robots.txt user-agent lines."""

FORBIDDEN_HEADERS = frozenset(
    {"authorization", "cookie", "proxy-authorization", "x-api-key", "x-rapidapi-key"}
)
"""Headers that carry credentials. Declare them as `AuthSpec`s so the gateway injects them."""


@dataclass(frozen=True, slots=True)
class AuthSpec:
    """How a provider's secret is sent: as a query parameter or a header.

    A secret can also sit in the URL path as the placeholder `{secret:<name>}`.
    """

    location: Literal["query", "header"]
    name: str
    secret: str
    prefix: str = ""
    encoding: Literal["raw", "basic_username"] = "raw"

    def __post_init__(self) -> None:
        if self.encoding == "basic_username" and self.location != "header":
            raise ValueError("basic_username encoding is only valid for headers")

    def encode(self, value: str) -> str:
        """Encode the configured secret for its header or query parameter."""
        encoded = value
        if self.encoding == "basic_username":
            encoded = b64encode(f"{value}:".encode()).decode("ascii")
        return f"{self.prefix}{encoded}"


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """A request as adapters describe it, without credentials.

    Attributes:
        url: Absolute http(s) URL. May contain `{secret:<name>}` placeholders.
        provider: Budget, circuit-breaker and auth key (for example `"greenhouse"`).
        method: HTTP method.
        params: Query parameters, appended to any already in `url`.
        headers: Extra non-secret headers.
        body: Request body (for POST).
        accept_language: `Accept-Language` header; part of the request key.
        access: `"web"` for generic web fetches, which must obey robots.txt.
        cost: Credits this request costs; `None` uses the provider's `cost_per_request`.
    """

    url: str
    provider: str
    method: Method = "GET"
    params: tuple[tuple[str, str], ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes = b""
    accept_language: str | None = None
    access: Access = "api"
    cost: float | None = None

    def __post_init__(self) -> None:
        if not self.provider:
            raise ValueError("a request needs a provider")
        for name, _ in self.headers:
            if name.lower() in FORBIDDEN_HEADERS:
                raise ValueError(f"header {name!r} carries credentials; declare an AuthSpec")
        if self.cost is not None and self.cost < 0:
            raise ValueError("cost must be non-negative")


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    """What the transport sends. Holds credentials: never log or store it."""

    method: Method
    url: str
    headers: tuple[tuple[str, str], ...]
    body: bytes = b""

    def __repr__(self) -> str:
        return f"PreparedRequest(method={self.method!r}, url=<hidden>, headers=<hidden>)"


@dataclass(frozen=True, slots=True)
class RawResponse:
    """What came back over the wire."""

    status: int
    body: bytes
    final_url: str
    headers: tuple[tuple[str, str], ...] = ()

    def header(self, name: str) -> str | None:
        """Return the first header called `name` (case-insensitive), if any."""
        wanted = name.lower()
        return next((value for key, value in self.headers if key.lower() == wanted), None)


class TransportFailureError(Exception):
    """A request got no HTTP response (DNS, connection, timeout, oversized body)."""

    def __init__(self, message: str, *, transient: bool = True) -> None:
        super().__init__(message)
        self.transient = transient


class Transport(Protocol):
    """Sends one prepared request. Raises `TransportFailureError` when there is no response."""

    def send(self, request: PreparedRequest, timeout_s: float) -> RawResponse:
        """Send `request` and return the response."""
        ...


@dataclass(frozen=True, slots=True)
class Response:
    """A response as the gateway returns it: the stored document and its body."""

    document: Document
    body: bytes
    replayed: bool = field(default=False)

    @property
    def status(self) -> int:
        """The HTTP status."""
        return self.document.status

    @property
    def ok(self) -> bool:
        """True for a 2xx status."""
        return 200 <= self.status < 300

    def text(self) -> str:
        """Decode the body using the content-type charset (default UTF-8, errors replaced)."""
        message = Message()
        message["content-type"] = self.document.content_type or "application/octet-stream"
        charset = message.get_content_charset() or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        """Parse the body as JSON."""
        return json.loads(self.text())


class HttpxTransport:
    """A `Transport` backed by `httpx.Client`, following redirects and capping body size."""

    def __init__(
        self,
        *,
        max_body_bytes: int,
        client: httpx.Client | None = None,
    ) -> None:
        self._max_body_bytes = max_body_bytes
        self._client = client or httpx.Client(follow_redirects=True, max_redirects=10)

    def send(self, request: PreparedRequest, timeout_s: float) -> RawResponse:
        """Send `request`; map httpx errors to `TransportFailureError`."""
        try:
            with self._client.stream(
                request.method,
                request.url,
                headers=list(request.headers),
                content=request.body or None,
                timeout=timeout_s,
            ) as response:
                body = self._read_capped(response)
                return RawResponse(
                    status=response.status_code,
                    body=body,
                    final_url=str(response.url),
                    headers=tuple((key.lower(), value) for key, value in response.headers.items()),
                )
        except httpx.TooManyRedirects as exc:
            raise TransportFailureError("too many redirects", transient=False) from exc
        except httpx.InvalidURL as exc:
            raise TransportFailureError("invalid URL", transient=False) from exc
        except httpx.TransportError as exc:
            raise TransportFailureError(type(exc).__name__) from exc

    def _read_capped(self, response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > self._max_body_bytes:
                raise TransportFailureError(
                    f"response larger than {self._max_body_bytes} bytes", transient=False
                )
            chunks.append(chunk)
        return b"".join(chunks)

    def close(self) -> None:
        """Close the underlying client."""
        self._client.close()
