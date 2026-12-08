"""Firecrawl Search API adapter."""

from __future__ import annotations

import json

from careerseer.gateway import AuthSpec, Gateway, HttpRequest
from careerseer.sources.base import SourcePolicy
from careerseer.sources.search.base import SearchResult


class FirecrawlSearch:
    """Firecrawl v2 search, with authorization in a gateway-injected header."""

    name = "firecrawl"
    policy = SourcePolicy(
        terms_url="https://www.firecrawl.dev/terms-of-service",
        request_hosts=("api.firecrawl.dev",),
        auth="oauth",
        min_interval_s=12.0,
        cost_per_request=0.01,
        access_class="official",
        requires_opt_in=False,
    )
    auth = (AuthSpec("header", "Authorization", "firecrawl_api_key", prefix="Bearer "),)

    def search(self, query: str, *, gateway: Gateway) -> list[SearchResult]:
        """Return Firecrawl web results in provider rank order."""
        response = gateway.fetch(
            HttpRequest(
                url="https://api.firecrawl.dev/v2/search",
                provider=self.name,
                method="POST",
                headers=(("Content-Type", "application/json"),),
                body=json.dumps({"query": query, "limit": 10}, sort_keys=True).encode(),
                cost=0.01,
            )
        )
        if not response.ok:
            return []
        try:
            payload = response.json()
        except ValueError:
            return []
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        rows = data.get("web", []) if isinstance(data, dict) else []
        if not isinstance(rows, list):
            return []
        return [
            SearchResult(row["url"], row.get("title", ""), row.get("description", ""), index)
            for index, row in enumerate(rows, 1)
            if isinstance(row, dict) and isinstance(row.get("url"), str)
        ]
