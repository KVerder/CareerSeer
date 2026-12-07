"""The HTTP gateway: the only network client (design section 6.2)."""

from __future__ import annotations

from careerseer.gateway.core import ROBOTS_PROVIDER, Gateway
from careerseer.gateway.http import (
    USER_AGENT,
    AuthSpec,
    HttpRequest,
    HttpxTransport,
    PreparedRequest,
    RawResponse,
    Response,
    Transport,
    TransportFailureError,
)

__all__ = [
    "ROBOTS_PROVIDER",
    "USER_AGENT",
    "AuthSpec",
    "Gateway",
    "HttpRequest",
    "HttpxTransport",
    "PreparedRequest",
    "RawResponse",
    "Response",
    "Transport",
    "TransportFailureError",
]
