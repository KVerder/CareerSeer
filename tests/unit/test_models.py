"""Pydantic models: frozen, extra=forbid, UTC timestamps, rounding, invariants (section 7)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from careerseer.canonical import canonical_dumps
from careerseer.models import (
    Adjustment,
    Claim,
    Cluster,
    Company,
    Contribution,
    Document,
    Evidence,
    FeatureValue,
    FilterResult,
    Liveness,
    NodeMetrics,
    Posting,
    RunManifest,
    Salary,
    ScoreCard,
    Verification,
    rounded,
)

WHEN = datetime(2026, 12, 7, 7, tzinfo=UTC)
H = "a" * 64


def _document(**overrides: Any) -> Document:
    data: dict[str, Any] = {
        "doc_id": H,
        "request_key": "b" * 64,
        "url": "https://x.example/",
        "final_url": "https://x.example/",
        "status": 200,
        "fetched_at": WHEN,
        "content_type": "text/html",
        "blob": H,
    }
    data.update(overrides)
    return Document(**data)


def test_models_are_frozen_and_forbid_extra_fields() -> None:
    doc = _document()
    with pytest.raises(ValidationError):
        doc.status = 404  # type: ignore[misc]
    with pytest.raises(ValidationError, match="Extra inputs"):
        Document.model_validate({**doc.model_dump(), "surprise": 1})


def test_document_blob_must_be_body_hash() -> None:
    with pytest.raises(ValidationError, match="blob must equal doc_id"):
        _document(blob="c" * 64)


def test_timestamps_are_utc_with_z_suffix() -> None:
    cet = timezone(timedelta(hours=1))
    doc = _document(fetched_at=datetime(2026, 12, 7, 8, tzinfo=cet))
    assert doc.fetched_at == WHEN
    assert '"fetched_at":"2026-12-07T07:00:00Z"' in canonical_dumps(doc)
    assert Document.model_validate_json(doc.model_dump_json()) == doc
    with pytest.raises(ValidationError, match="naive"):
        _document(fetched_at=datetime(2026, 12, 7))  # noqa: DTZ001


def test_rounding_drops_negative_zero() -> None:
    assert rounded(6)(-1e-9) == 0.0
    assert str(rounded(6)(-1e-9)) == "0.0"
    assert rounded(2)(0.125) == 0.12


def test_salary_validation() -> None:
    assert Salary(minimum=50000, maximum=60000, currency="EUR", period="year").maximum == 60000
    with pytest.raises(ValidationError, match="minimum exceeds maximum"):
        Salary(minimum=2, maximum=1, currency="EUR", period="year")
    with pytest.raises(ValidationError, match="needs a minimum"):
        Salary(currency="EUR", period="year")
    with pytest.raises(ValidationError):
        Salary(minimum=1, currency="eur", period="year")


def test_posting_stores_canonical_url() -> None:
    posting = Posting(
        posting_id="p_abcdefghijklmnop",
        source="greenhouse",
        publisher="LinkedIn",
        canonical_url="HTTPS://Jobs.Example.org/a?utm_source=x&b=2#frag",
        title="Data Analyst",
    )
    assert posting.canonical_url == "https://jobs.example.org/a?b=2"
    assert posting.publisher == "LinkedIn"
    with pytest.raises(ValidationError, match="posting_id"):
        Posting(posting_id="bad", source="s", canonical_url="https://x.example/", title="t")


def test_filter_result_reasons_must_match_outcome() -> None:
    assert FilterResult(passed=False, reasons=("closed",)).reasons == ("closed",)
    with pytest.raises(ValidationError):
        FilterResult(passed=True, reasons=("closed",))
    with pytest.raises(ValidationError):
        FilterResult(passed=False)


def _card(total: float, passed: bool = True) -> ScoreCard:
    contributions = (
        Contribution(feature="skill", value=0.5, weight=0.3, contribution=0.15),
        Contribution(feature="title", value=1.0, weight=0.7, contribution=0.7),
    )
    return ScoreCard(
        posting_id="p_abcdefghijklmnop",
        filters=FilterResult(passed=True) if passed else FilterResult(passed=False, reasons=("x",)),
        features={"skill": FeatureValue(value=0.5), "title": FeatureValue(value=1.0)},
        contributions=contributions if passed else (),
        adjustments=(Adjustment(rule_id="early", label="Early stage", delta=0.05),)
        if passed
        else (),
        total=total,
        rank=1,
    )


def test_scorecard_contributions_add_up_to_total() -> None:
    assert _card(0.9).total == 0.9
    with pytest.raises(ValidationError, match="add up"):
        _card(0.91)
    assert _card(0.0, passed=False).total == 0.0
    with pytest.raises(ValidationError, match="scores 0"):
        _card(0.5, passed=False)


def test_cluster_size_matches_members() -> None:
    members = ("p_abcdefghijklmnop",)
    assert Cluster(cluster_id="c1", members=members, size=1).size == 1
    with pytest.raises(ValidationError, match="size"):
        Cluster(cluster_id="c1", members=members, size=2)


def test_other_models_validate() -> None:
    evidence = Evidence(doc_id=H, url="https://x.example/", quote="quote", fetched_at=WHEN)
    claim = Claim(
        claim_id="c1",
        subject_id="example.com",
        field="company.stage",
        value="seed",
        evidence=(evidence,),
        origin="api",
        status="verified",
    )
    company = Company(company_id="example.com", name="Example", claims=(claim,))
    assert company.claims[0].evidence[0].quote == "quote"
    verification = Verification(
        posting_id="p_abcdefghijklmnop",
        liveness=Liveness(state="open", checked_at=WHEN, method="ats"),
    )
    assert verification.duplicate_of is None
    metrics = NodeMetrics(
        node_id="p_abcdefghijklmnop",
        betweenness_market=0.1234567,
        bridge_personal=0,
        participation=0,
    )
    assert metrics.betweenness_market == 0.123457
    with pytest.raises(ValidationError):
        Claim(
            claim_id="c",
            subject_id="s",
            field="f",
            value=1,
            origin="guess",  # type: ignore[arg-type]
            status="verified",
        )


def test_run_manifest_round_trips() -> None:
    manifest = RunManifest(
        run_id="r1",
        as_of=WHEN,
        mode="offline",
        code_version="0.0.1",
        config_hash=H,
        stage_fingerprints={"score": H},
        artifact_hashes={"03_score/scorecards.jsonl": H},
        responses_used={H: H},
        status="ok",
    )
    assert RunManifest.model_validate_json(manifest.model_dump_json()) == manifest
    with pytest.raises(ValidationError):
        RunManifest(
            run_id="r1", as_of=WHEN, mode="live", code_version="x", config_hash="short", status="ok"
        )
