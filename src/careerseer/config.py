"""`careerseer.yaml`: strict configuration (design section 17).

Each of these is an error: an unknown key, a duplicate YAML key, feature weights that do not
sum to 1 (within 1e-9), a rule that references a field that is not verified, and a
non-positive budget. Secrets never live here (see `careerseer.credentials`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from careerseer.budget import BudgetLimit
from careerseer.canonical import JsonValue, hash_canonical
from careerseer.errors import ConfigError
from careerseer.urls import normalize_host
from careerseer.yamlio import format_validation_error, load_yaml_file

CONFIG_FILENAME = "careerseer.yaml"
CONFIG_ENV_VAR = "CAREERSEER_CONFIG"

FEATURES: tuple[str, ...] = (
    "skill",
    "semantic",
    "title",
    "domain",
    "location",
    "seniority",
    "recency",
)
"""Scoring features (design section 11.2)."""

DEFAULT_WEIGHTS: dict[str, float] = {
    "skill": 0.30,
    "semantic": 0.20,
    "title": 0.15,
    "domain": 0.15,
    "location": 0.10,
    "seniority": 0.05,
    "recency": 0.05,
}

WEIGHT_TOLERANCE = 1e-9

VERIFIED_RULE_FIELDS: frozenset[str] = frozenset(
    {
        "company.stage",
        "company.sectors",
        "company.org_type",
        "company.headcount",
        "company.funding_total",
        "company.funding_last_round",
        "posting.remote",
        "posting.employment_type",
        "posting.seniority",
        "posting.language",
        "posting.source",
    }
)
"""Fields a scoring rule may reference: verified company claims and validated posting fields
(design section 11.3). Later stages extend this registry when they verify new fields."""

ProviderName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$")]
RuleId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$")]
_SCHEDULE_EVERY = re.compile(r"^[1-9][0-9]*[hd]$")
_SCHEDULE_AT = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class StrictModel(BaseModel):
    """Base for configuration: frozen, unknown keys are errors, no NaN or infinity."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
        validate_default=True,
        populate_by_name=True,
    )


class BudgetConfig(StrictModel):
    """Per-run limits for one provider. At least one axis must be set; both must be > 0."""

    requests: PositiveInt | None = None
    credits: PositiveFloat | None = None

    @model_validator(mode="after")
    def _one_axis(self) -> Self:
        if self.requests is None and self.credits is None:
            raise ValueError("a budget needs `requests`, `credits` or both")
        return self


class ProviderConfig(StrictModel):
    """Settings for one source provider."""

    enabled: bool = False
    budget: BudgetConfig | None = None
    cost_per_request: NonNegativeFloat = 0.0
    allow_unofficial: bool = False


class JSearchSourceConfig(StrictModel):
    """Route selection for JSearch (design section 9.2)."""

    via: Literal["openwebninja", "rapidapi"] = "openwebninja"


class BrightDataSourceConfig(StrictModel):
    """Non-secret dataset selection for the opt-in Bright Data jobs API."""

    dataset_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None = None


class SourcesConfig(StrictModel):
    """Non-secret source controls shared by registry and source planners."""

    allow_unofficial: bool = False
    jsearch: JSearchSourceConfig = Field(default_factory=JSearchSourceConfig)
    linkedin_brightdata: BrightDataSourceConfig = Field(default_factory=BrightDataSourceConfig)
    web_search: tuple[Literal["brave", "firecrawl"], ...] = ()
    esco_reference: Path | None = None
    esco_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None

    @field_validator("web_search")
    @classmethod
    def _web_search_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError("web_search providers must be unique")
        return value

    @model_validator(mode="after")
    def _esco_reference_is_pinned(self) -> Self:
        if (self.esco_reference is None) != (self.esco_sha256 is None):
            raise ValueError("esco_reference and esco_sha256 must be set together")
        return self


class GatewayConfig(StrictModel):
    """HTTP gateway behaviour (design sections 6.2 and 20)."""

    timeout_s: PositiveFloat = 30.0
    max_attempts: Annotated[int, Field(ge=1, le=10)] = 5
    backoff_base_s: PositiveFloat = 1.0
    backoff_cap_s: PositiveFloat = 60.0
    max_retry_after_s: PositiveFloat = 120.0
    default_min_interval_s: NonNegativeFloat = 1.0
    host_min_interval_s: dict[str, NonNegativeFloat] = Field(default_factory=dict)
    max_body_bytes: PositiveInt = 20_000_000

    @field_validator("host_min_interval_s")
    @classmethod
    def _hosts_are_normalised(cls, value: dict[str, float]) -> dict[str, float]:
        normalised: dict[str, float] = {}
        for host, interval in value.items():
            name = normalize_host(host)
            if name in normalised:
                raise ValueError(f"host {name!r} is listed twice")
            normalised[name] = interval
        return dict(sorted(normalised.items()))


class RuleCondition(StrictModel):
    """When a rule fires. Exactly one of `in`, `contains` or `equals` is set."""

    field: str
    in_: tuple[str | int | float | bool, ...] | None = Field(default=None, alias="in")
    contains: str | int | float | bool | None = None
    equals: str | int | float | bool | None = None

    @field_validator("field")
    @classmethod
    def _field_is_verified(cls, value: str) -> str:
        if value not in VERIFIED_RULE_FIELDS:
            allowed = ", ".join(sorted(VERIFIED_RULE_FIELDS))
            raise ValueError(f"{value!r} is not a verified field; use one of: {allowed}")
        return value

    @model_validator(mode="after")
    def _one_operator(self) -> Self:
        given = [op for op in (self.in_, self.contains, self.equals) if op is not None]
        if len(given) != 1:
            raise ValueError("a condition needs exactly one of `in`, `contains` or `equals`")
        return self


class Rule(StrictModel):
    """A declarative score adjustment (design section 11.3)."""

    id: RuleId
    when: RuleCondition
    delta: Annotated[float, Field(ge=-1.0, le=1.0)]
    label: Annotated[str, StringConstraints(min_length=1)]


class ScoringConfig(StrictModel):
    """Scoring weights and rules (design section 11)."""

    weights: dict[str, Annotated[float, Field(ge=0.0, le=1.0)]] = Field(
        default_factory=lambda: dict(DEFAULT_WEIGHTS)
    )
    rules: tuple[Rule, ...] = ()

    @field_validator("weights")
    @classmethod
    def _weights_are_complete(cls, value: dict[str, float]) -> dict[str, float]:
        unknown = sorted(set(value) - set(FEATURES))
        missing = sorted(set(FEATURES) - set(value))
        if unknown:
            raise ValueError(f"unknown features: {', '.join(unknown)}")
        if missing:
            raise ValueError(f"missing features: {', '.join(missing)}")
        total = math.fsum(value.values())
        if abs(total - 1.0) > WEIGHT_TOLERANCE:
            raise ValueError(f"weights must sum to 1 (within 1e-9), got {total!r}")
        return {name: value[name] for name in FEATURES}

    @field_validator("rules")
    @classmethod
    def _rule_ids_unique(cls, value: tuple[Rule, ...]) -> tuple[Rule, ...]:
        ids = [rule.id for rule in value]
        duplicates = sorted({rule_id for rule_id in ids if ids.count(rule_id) > 1})
        if duplicates:
            raise ValueError(f"duplicate rule ids: {', '.join(duplicates)}")
        return value


class ClusteringConfig(StrictModel):
    """Stage 4 parameters (design section 12)."""

    unit: Literal["filtered", "open"] = "filtered"
    k: PositiveInt = 10
    min_cosine: Annotated[float, Field(ge=0.0, le=1.0)] = 0.3
    resolution: PositiveFloat = 1.0
    stability_seeds: PositiveInt = 10


class IdentificationConfig(StrictModel):
    """Stage 5 parameters (design section 13)."""

    shortlist_size: PositiveInt = 25
    exact_betweenness_max_nodes: PositiveInt = 20_000


class PropagationConfig(StrictModel):
    """Rescore propagation (design section 11.7): hops h and prior strength kappa."""

    hops: PositiveInt = 2
    kappa: PositiveFloat = 1.0


class ScheduleConfig(StrictModel):
    """Recurring runs (design section 14.4): every `<n>h` or `<n>d`, at `HH:MM` local time."""

    every: str = "1d"
    at: str = "07:00"

    @field_validator("every")
    @classmethod
    def _every_format(cls, value: str) -> str:
        if _SCHEDULE_EVERY.fullmatch(value) is None:
            raise ValueError("use a positive number of hours or days, for example 12h or 1d")
        return value

    @field_validator("at")
    @classmethod
    def _at_format(cls, value: str) -> str:
        if _SCHEDULE_AT.fullmatch(value) is None:
            raise ValueError("use 24-hour HH:MM, for example 07:00")
        return value


class CareerSeerConfig(StrictModel):
    """The whole of `careerseer.yaml`."""

    version: Literal[1] = 1
    workspace: Path = Path("careerseer-data")
    leads_dir: Path | None = None
    seed: NonNegativeInt = 0
    providers: dict[ProviderName, ProviderConfig] = Field(default_factory=dict)
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    fallbacks: dict[ProviderName, tuple[ProviderName, ...]] = Field(default_factory=dict)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)
    clustering: ClusteringConfig = Field(default_factory=ClusteringConfig)
    identification: IdentificationConfig = Field(default_factory=IdentificationConfig)
    propagation: PropagationConfig = Field(default_factory=PropagationConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)

    @model_validator(mode="after")
    def _fallbacks_reference_providers(self) -> Self:
        for capability, chain in sorted(self.fallbacks.items()):
            unknown = sorted(set(chain) - set(self.providers))
            if unknown:
                raise ValueError(
                    f"fallbacks.{capability} names providers that are not configured: "
                    + ", ".join(unknown)
                )
            if len(set(chain)) != len(chain):
                raise ValueError(f"fallbacks.{capability} lists a provider twice")
        return self

    def budget_limits(self) -> dict[str, BudgetLimit]:
        """Return the per-run budget of every provider that has one."""
        return {
            name: BudgetLimit(requests=cfg.budget.requests, credits=cfg.budget.credits)
            for name, cfg in sorted(self.providers.items())
            if cfg.budget is not None
        }

    def hash_payload(self) -> dict[str, JsonValue]:
        """Return the configuration that determines results, without machine paths."""
        data = self.model_dump(mode="json", by_alias=True, exclude={"workspace", "leads_dir"})
        return {str(key): value for key, value in data.items()}

    def config_hash(self) -> str:
        """Return the SHA-256 of the canonical JSON of `hash_payload()`."""
        return hash_canonical(self.hash_payload())

    def section_hash(self, section: str) -> str:
        """Return the SHA-256 of one top-level section (for stage fingerprints)."""
        payload = self.hash_payload()
        if section not in payload:
            raise KeyError(f"unknown config section {section!r}")
        return hash_canonical(payload[section])


@dataclass(frozen=True, slots=True)
class LoadedConfig:
    """A validated configuration and the file it came from."""

    path: Path
    config: CareerSeerConfig

    @property
    def base_dir(self) -> Path:
        """The directory relative paths in the configuration are resolved against."""
        return self.path.parent

    @property
    def workspace_dir(self) -> Path:
        """The absolute workspace directory."""
        return (self.base_dir / self.config.workspace).resolve()

    @property
    def leads_dir(self) -> Path:
        """The absolute lead-book directory (default: `<workspace>/leads`)."""
        if self.config.leads_dir is None:
            return self.workspace_dir / "leads"
        return (self.base_dir / self.config.leads_dir).resolve()


def validate_config(data: Any, source: str) -> CareerSeerConfig:
    """Validate parsed YAML as a `CareerSeerConfig`.

    Raises:
        ConfigError: listing every problem as `source: location: message`.
    """
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise ConfigError(f"{source}: the top level must be a mapping of keys to values")
    try:
        return CareerSeerConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(format_validation_error(exc, source)) from exc


def load_config(path: Path) -> LoadedConfig:
    """Load and validate a `careerseer.yaml` file.

    Raises:
        ConfigError: if the file is missing, has duplicate keys, or is invalid.
    """
    if not path.is_file():
        raise ConfigError(f"config file not found: {path} (run `careerseer init` to create one)")
    data = load_yaml_file(path)
    return LoadedConfig(path=path.resolve(), config=validate_config(data, path.name))
