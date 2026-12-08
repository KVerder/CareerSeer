"""A scripted `Transport`: canned replies per URL, recorded requests, no network."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from careerseer.gateway.http import PreparedRequest, RawResponse, TransportFailureError


@dataclass(frozen=True, slots=True)
class Reply:
    """A canned response. `final_url` defaults to the requested URL."""

    status: int = 200
    body: bytes = b""
    content_type: str = "application/json"
    headers: tuple[tuple[str, str], ...] = ()
    final_url: str | None = None

    def to_raw(self, url: str) -> RawResponse:
        """Return the `RawResponse` for a request to `url`."""
        headers = (("content-type", self.content_type), *self.headers)
        return RawResponse(
            status=self.status, body=self.body, final_url=self.final_url or url, headers=headers
        )


type Outcome = Reply | TransportFailureError


class ScriptedTransport:
    """Serves outcomes per exact URL, in order; the last outcome repeats.

    Unknown URLs get `fallback` (404 by default). Every request is kept in `sent`.
    """

    def __init__(self, fallback: Reply | None = None) -> None:
        self._routes: dict[str, list[Outcome]] = {}
        self._fallback = fallback or Reply(status=404, body=b"not found", content_type="text/plain")
        self.sent: list[PreparedRequest] = []

    def add(self, url: str, *outcomes: Outcome) -> ScriptedTransport:
        """Queue `outcomes` for requests to exactly `url` (returns self for chaining)."""
        if not outcomes:
            raise ValueError("add at least one outcome")
        self._routes.setdefault(url, []).extend(outcomes)
        return self

    def add_all(self, routes: Sequence[tuple[str, Outcome]]) -> ScriptedTransport:
        """Queue one outcome per `(url, outcome)` pair."""
        for url, outcome in routes:
            self.add(url, outcome)
        return self

    def send(self, request: PreparedRequest, timeout_s: float) -> RawResponse:
        """Return (or raise) the next outcome for `request.url`."""
        del timeout_s
        self.sent.append(request)
        queue = self._routes.get(request.url)
        if not queue:
            return self._fallback.to_raw(request.url)
        outcome = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(outcome, TransportFailureError):
            raise outcome
        return outcome.to_raw(request.url)

    def urls(self) -> list[str]:
        """Return the URLs sent, in order."""
        return [request.url for request in self.sent]
