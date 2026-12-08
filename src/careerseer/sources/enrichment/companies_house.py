"""UK Companies House company lookup and evidence-backed claims."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from careerseer.gateway import AuthSpec, Gateway, HttpRequest, Response
from careerseer.models import Claim, Evidence
from careerseer.sources.base import SourcePolicy


@dataclass(frozen=True, slots=True)
class CompanyMatch:
    """A Companies House search hit."""

    company_number: str
    name: str
    company_status: str | None


class CompaniesHouse:
    """Company search, profile, and officer-count enrichment using the official API."""

    name = "companies_house"
    policy = SourcePolicy(
        terms_url="https://developer.company-information.service.gov.uk/developer-guidelines/",
        request_hosts=("api.company-information.service.gov.uk",),
        auth="basic",
        min_interval_s=0.5,
        cost_per_request=0.0,
        access_class="official",
        requires_opt_in=False,
    )
    auth = (
        AuthSpec(
            "header",
            "Authorization",
            "companies_house_api_key",
            prefix="Basic ",
            encoding="basic_username",
        ),
    )
    _base = "https://api.company-information.service.gov.uk"

    def search(self, name: str, *, gateway: Gateway) -> tuple[CompanyMatch, ...]:
        """Search public register records by company name."""
        response = gateway.fetch(
            HttpRequest(
                url=f"{self._base}/search/companies",
                provider=self.name,
                params=(("items_per_page", "20"), ("q", name)),
            )
        )
        if not response.ok:
            return ()
        try:
            payload = response.json()
        except ValueError:
            return ()
        rows = payload.get("items", []) if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            return ()
        matches = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            number, company_name = row.get("company_number"), row.get("title")
            if isinstance(number, str) and isinstance(company_name, str):
                status = row.get("company_status")
                matches.append(
                    CompanyMatch(number, company_name, status if isinstance(status, str) else None)
                )
        return tuple(matches)

    def enrich(self, company_number: str, *, gateway: Gateway) -> tuple[Claim, ...]:
        """Fetch a company profile and officers count with source-backed evidence."""
        encoded = quote(company_number, safe="")
        profile = gateway.fetch(
            HttpRequest(url=f"{self._base}/company/{encoded}", provider=self.name)
        )
        if not profile.ok:
            return ()
        try:
            data = profile.json()
        except ValueError:
            return ()
        if not isinstance(data, dict):
            return ()
        values: list[tuple[str, Any, Response, str]] = [
            ("incorporation_date", data.get("date_of_creation"), profile, "date_of_creation"),
            ("status", data.get("company_status"), profile, "company_status"),
            ("sic_codes", data.get("sic_codes"), profile, "sic_codes"),
        ]
        officers = gateway.fetch(
            HttpRequest(
                url=f"{self._base}/company/{encoded}/officers",
                provider=self.name,
                params=(("items_per_page", "1"),),
            )
        )
        if officers.ok:
            try:
                officer_data = officers.json()
                total = (
                    officer_data.get("total_results") if isinstance(officer_data, dict) else None
                )
                if isinstance(total, int):
                    values.append(("officers_count", total, officers, "total_results"))
            except ValueError:
                pass
        claims = []
        for field, value, source_response, response_key in values:
            if value is None:
                continue
            quote_text = _verbatim_member(source_response.body, response_key, value)
            if quote_text is None:
                continue
            evidence = Evidence(
                doc_id=source_response.document.doc_id,
                url=source_response.document.final_url,
                quote=quote_text,
                fetched_at=source_response.document.fetched_at,
            )
            claims.append(
                Claim(
                    claim_id=f"companies-house:{company_number}:{field}",
                    subject_id=company_number,
                    field=field,
                    value=value,
                    evidence=(evidence,),
                    origin="api",
                    status="verified",
                )
            )
        return tuple(claims)


def _verbatim_member(body: bytes, key: str, expected: Any) -> str | None:
    """Return the exact JSON value bytes for a top-level key if it matches expected."""
    text = body.decode("utf-8", errors="replace")
    match = re.search(rf'"{re.escape(key)}"\s*:', text)
    if match is None:
        return None
    start = match.end()
    while start < len(text) and text[start].isspace():
        start += 1
    decoder = json.JSONDecoder()
    try:
        parsed, end = decoder.raw_decode(text, start)
    except json.JSONDecodeError:
        return None
    if parsed != expected:
        return None
    return text[start:end].strip()
