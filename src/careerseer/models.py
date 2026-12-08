"""The data model (design section 7).

Every model is a frozen pydantic v2 model with `extra="forbid"`: unknown fields are errors and
instances cannot be changed after validation. Sequences are tuples. Timestamps are UTC and
serialise with a `Z` suffix. Scores and metrics are rounded to six decimals when validated, so
the stored value is exactly the serialised value.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

from careerseer.clock import ensure_utc, isoformat_utc
from careerseer.urls import canonical_url


class FrozenModel(BaseModel):
    """Base class: frozen, unknown fields forbidden, no NaN or infinity."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
        validate_default=True,
        populate_by_name=True,
    )


def rounded(places: int) -> Callable[[float], float]:
    """Return a validator that rounds a float to `places` decimals and drops negative zero."""

    def _round(value: float) -> float:
        result = round(value, places)
        return 0.0 if result == 0 else result

    return _round


UtcDatetime = Annotated[
    datetime,
    AfterValidator(ensure_utc),
    PlainSerializer(isoformat_utc, return_type=str, when_used="json"),
]
"""A timezone-aware datetime, normalised to UTC; naive values are rejected."""

Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
"""A lower-case hex SHA-256 digest."""

PostingId = Annotated[str, StringConstraints(pattern=r"^p_[a-z2-7]{16}$")]
"""`"p_"` + 16 lower-case base32 characters (design section 7.1)."""

Score = Annotated[float, AfterValidator(rounded(6))]
"""A float rounded to six decimals."""

UnitScore = Annotated[float, Field(ge=0.0, le=1.0), AfterValidator(rounded(6))]
"""A float in [0, 1] rounded to six decimals."""

NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]

Origin = Literal["api", "jsonld", "rule", "llm", "manual"]
ClaimStatus = Literal["verified", "corroborated", "unsupported", "conflicted", "stale"]
LivenessState = Literal["open", "closed", "unknown"]
RunMode = Literal["live", "offline"]
RunStatus = Literal["ok", "degraded", "failed"]
RemoteMode = Literal["onsite", "hybrid", "remote"]
SalaryPeriod = Literal["hour", "day", "week", "month", "year"]


class Document(FrozenModel):
    """Any fetched response. `doc_id` is the SHA-256 of the body and names its blob."""

    doc_id: Sha256Hex
    request_key: Sha256Hex
    url: NonEmptyStr
    final_url: NonEmptyStr
    status: Annotated[int, Field(ge=100, le=599)]
    fetched_at: UtcDatetime
    content_type: str
    blob: Sha256Hex

    @model_validator(mode="after")
    def _blob_is_body_hash(self) -> Document:
        if self.blob != self.doc_id:
            raise ValueError("blob must equal doc_id: both are the SHA-256 of the body")
        return self


class Evidence(FrozenModel):
    """A pointer into a stored `Document`: the quote that supports a claim."""

    doc_id: Sha256Hex
    url: NonEmptyStr
    quote: NonEmptyStr
    fetched_at: UtcDatetime


class Claim(FrozenModel):
    """A fact about a posting or company, with its evidence and verification status."""

    claim_id: NonEmptyStr
    subject_id: NonEmptyStr
    field: NonEmptyStr
    value: JsonValue
    evidence: tuple[Evidence, ...] = ()
    origin: Origin
    status: ClaimStatus


class Salary(FrozenModel):
    """A stated salary range in an ISO 4217 currency."""

    minimum: Annotated[float, Field(ge=0)] | None = None
    maximum: Annotated[float, Field(ge=0)] | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    period: SalaryPeriod

    @model_validator(mode="after")
    def _range_is_ordered(self) -> Salary:
        if self.minimum is None and self.maximum is None:
            raise ValueError("a salary needs a minimum, a maximum or both")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("salary minimum exceeds maximum")
        return self


class RemotePolicy(FrozenModel):
    """Where the work happens: onsite, hybrid or remote, plus the regions remote work allows."""

    mode: RemoteMode
    regions: tuple[str, ...] = ()


CanonicalUrl = Annotated[str, AfterValidator(canonical_url)]
"""An http(s) URL, stored in canonical form (design section 7.1)."""


class Posting(FrozenModel):
    """A job posting, normalised to one schema whatever its source (design section 9.1)."""

    posting_id: PostingId
    source: NonEmptyStr
    publisher: str | None = None
    source_ref: str | None = None
    canonical_url: CanonicalUrl
    apply_url: str | None = None
    title: NonEmptyStr
    company_id: str | None = None
    locations: tuple[str, ...] = ()
    remote: RemotePolicy | None = None
    employment_type: str | None = None
    seniority: str | None = None
    language: str | None = None
    description: str = ""
    skills: tuple[str, ...] = ()
    posted_at: UtcDatetime | None = None
    valid_through: UtcDatetime | None = None
    salary: Salary | None = None
    doc_ids: tuple[Sha256Hex, ...] = ()


class AtsRef(FrozenModel):
    """An employer's applicant-tracking-system board."""

    provider: NonEmptyStr
    board_token: NonEmptyStr


class Company(FrozenModel):
    """A company, identified by its registrable domain (design section 7.1)."""

    company_id: NonEmptyStr
    name: NonEmptyStr
    aliases: tuple[str, ...] = ()
    org_type: str | None = None
    ats: AtsRef | None = None
    claims: tuple[Claim, ...] = ()


class Liveness(FrozenModel):
    """Whether a posting is still open, with when and how that was checked."""

    state: LivenessState
    checked_at: UtcDatetime
    method: NonEmptyStr


class ClaimResult(FrozenModel):
    """The outcome of verifying one claim."""

    claim_id: NonEmptyStr
    status: ClaimStatus
    reason: str = ""


class AppliedOverride(FrozenModel):
    """An override from `overrides.yaml`, as applied (design section 10.7)."""

    target: NonEmptyStr
    field: NonEmptyStr
    value: JsonValue
    reason: NonEmptyStr
    date: NonEmptyStr


class Verification(FrozenModel):
    """Stage 2 result for one posting."""

    posting_id: PostingId
    liveness: Liveness
    duplicate_of: PostingId | None = None
    issues: tuple[str, ...] = ()
    claim_results: tuple[ClaimResult, ...] = ()
    overrides_applied: tuple[AppliedOverride, ...] = ()


class FilterResult(FrozenModel):
    """Hard-filter outcome: passed, or the reasons it failed (design section 11.1)."""

    passed: bool
    reasons: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _reasons_match(self) -> FilterResult:
        if self.passed == bool(self.reasons):
            raise ValueError("a passed filter has no reasons; a failed filter needs reasons")
        return self


class FeatureValue(FrozenModel):
    """One feature's value, and whether it was imputed with the neutral value."""

    value: UnitScore
    imputed: bool = False


class Contribution(FrozenModel):
    """`weight * value` for one feature (design section 11.4)."""

    feature: NonEmptyStr
    value: UnitScore
    weight: UnitScore
    contribution: Score


class Adjustment(FrozenModel):
    """A declarative rule that fired (design section 11.3)."""

    rule_id: NonEmptyStr
    label: NonEmptyStr
    delta: Score


class ScoreCard(FrozenModel):
    """Stage 3 result: the score of one posting and its exact breakdown."""

    posting_id: PostingId
    filters: FilterResult
    features: dict[str, FeatureValue] = Field(default_factory=dict)
    contributions: tuple[Contribution, ...] = ()
    adjustments: tuple[Adjustment, ...] = ()
    total: Score
    rank: Annotated[int, Field(ge=1)]

    @model_validator(mode="after")
    def _breakdown_adds_up(self) -> ScoreCard:
        if not self.filters.passed:
            if self.total != 0:
                raise ValueError("a posting that fails a hard filter scores 0")
            return self
        parts = [c.contribution for c in self.contributions] + [a.delta for a in self.adjustments]
        if rounded(6)(math.fsum(parts)) != self.total:
            raise ValueError("contributions and adjustments must add up to the total")
        return self


class Cluster(FrozenModel):
    """Stage 4 result: one family of related postings."""

    cluster_id: NonEmptyStr
    members: tuple[PostingId, ...]
    label_terms: tuple[str, ...] = ()
    size: Annotated[int, Field(ge=0)]
    stability: UnitScore | None = None

    @model_validator(mode="after")
    def _size_matches(self) -> Cluster:
        if self.size != len(self.members):
            raise ValueError("size must equal the number of members")
        return self


class BridgePair(FrozenModel):
    """The share of shortest paths between two skill areas that pass through a node."""

    area_a: NonEmptyStr
    area_b: NonEmptyStr
    value: Score


class NodeMetrics(FrozenModel):
    """Stage 5 result for one posting node (design section 13.3)."""

    node_id: NonEmptyStr
    betweenness_market: Score
    bridge_personal: Score
    bridge_pairs: tuple[BridgePair, ...] = ()
    participation: Score
    pareto_front: Annotated[int, Field(ge=1)] | None = None


class BudgetSpend(FrozenModel):
    """Requests sent and credits spent for one provider in one run."""

    requests: Annotated[int, Field(ge=0)] = 0
    credits: Annotated[float, Field(ge=0)] = 0.0


class RunManifest(FrozenModel):
    """Everything needed to reproduce a run (design sections 7 and 16).

    `responses_used` maps each request key to the index entry (and through it the blob) that
    the run used; `--offline` replays exactly those.
    """

    run_id: NonEmptyStr
    as_of: UtcDatetime
    mode: RunMode
    code_version: NonEmptyStr
    config_hash: Sha256Hex
    lock_hash: Sha256Hex | None = None
    stage_fingerprints: dict[str, Sha256Hex] = Field(default_factory=dict)
    artifact_hashes: dict[str, Sha256Hex] = Field(default_factory=dict)
    responses_used: dict[Sha256Hex, Sha256Hex] = Field(default_factory=dict)
    budget_spent: dict[str, BudgetSpend] = Field(default_factory=dict)
    status: RunStatus
    warnings: tuple[str, ...] = ()
