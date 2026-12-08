"""Brave Search API adapter."""

from __future__ import annotations

from careerseer.gateway import AuthSpec, Gateway, HttpRequest
from careerseer.sources.base import SourcePolicy
from careerseer.sources.search.base import SearchResult


class BraveSearch:
    """Web search via Brave's documented `/res/v1/web/search` endpoint."""

    name = "brave"
    policy = SourcePolicy(
        terms_url="https://api-dashboard.search.brave.com/terms-of-service",
        request_hosts=("api.search.brave.com",),
        auth="api_key",
        min_interval_s=0.02,
        cost_per_request=0.005,
        access_class="official",
        requires_opt_in=False,
    )
    auth = (AuthSpec("header", "X-Subscription-Token", "brave_api_key"),)

    def search(self, query: str, *, gateway: Gateway) -> list[SearchResult]:
        """Return Brave web results in provider rank order."""
        response = gateway.fetch(
            HttpRequest(
                url="https://api.search.brave.com/res/v1/web/search",
                provider=self.name,
                params=(("count", "20"), ("q", query)),
                headers=(("Accept", "application/json"),),
                cost=0.005,
            )
        )
        if not response.ok:
            return []
        try:
            payload = response.json()
        except ValueError:
            return []
        web = payload.get("web") if isinstance(payload, dict) else None
        rows = web.get("results", []) if isinstance(web, dict) else []
        if not isinstance(rows, list):
            return []
        return [
            SearchResult(row["url"], row.get("title", ""), row.get("description", ""), index)
            for index, row in enumerate(rows, 1)
            if isinstance(row, dict) and isinstance(row.get("url"), str)
        ]
