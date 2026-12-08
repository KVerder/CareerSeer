"""Strict profile preferences (design sections 8.1 and 17)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from careerseer.errors import ConfigError
from careerseer.models import UnitScore
from careerseer.yamlio import format_validation_error, load_yaml_file

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class ProfileModel(BaseModel):
    """Frozen profile model with strict unknown-key handling."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", allow_inf_nan=False, validate_default=True
    )


class LocationPreference(ProfileModel):
    """A desired location and its relative query priority."""

    place: NonEmpty
    tier: UnitScore = 1.0


class Exclusions(ProfileModel):
    """Sectors and organisation types excluded by the user."""

    sectors: tuple[NonEmpty, ...] = ()
    org_types: tuple[NonEmpty, ...] = ()


class SalaryFloor(ProfileModel):
    """Minimum salary and its currency and period."""

    amount: Annotated[float, Field(gt=0)]
    currency: Currency
    period: Annotated[str, StringConstraints(pattern=r"^(hour|day|week|month|year)$")]


class Preferences(ProfileModel):
    """The user's target roles, locations, languages and constraints."""

    titles: tuple[NonEmpty, ...] = ()
    seniority: tuple[NonEmpty, ...] = ()
    locations: tuple[LocationPreference, ...] = ()
    remote: tuple[NonEmpty, ...] = ()
    work_authorisation: tuple[NonEmpty, ...] = ()
    languages: dict[NonEmpty, NonEmpty] = Field(default_factory=dict)
    domains: dict[NonEmpty, UnitScore] = Field(default_factory=dict)
    exclude: Exclusions = Field(default_factory=Exclusions)
    salary_floor: SalaryFloor | None = None

    @field_validator("languages")
    @classmethod
    def _language_codes_are_normalised(cls, value: dict[str, str]) -> dict[str, str]:
        normalised: dict[str, str] = {}
        for code, level in value.items():
            key = code.strip().lower()
            if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", key):
                raise ValueError(f"invalid language code {code!r}")
            if key in normalised:
                raise ValueError(f"language {key!r} is listed twice")
            normalised[key] = level.strip()
        return dict(sorted(normalised.items()))

    @field_validator("domains")
    @classmethod
    def _domain_names_are_normalised(cls, value: dict[str, float]) -> dict[str, float]:
        normalised: dict[str, float] = {}
        for name, weight in value.items():
            key = name.strip().casefold()
            if not key:
                raise ValueError("domain names cannot be empty")
            if key in normalised:
                raise ValueError(f"domain {key!r} is listed twice")
            normalised[key] = weight
        return dict(sorted(normalised.items()))

    @model_validator(mode="after")
    def _locations_are_unique(self) -> Self:
        places = [item.place.casefold() for item in self.locations]
        if len(places) != len(set(places)):
            raise ValueError("locations must be unique")
        return self


def load_preferences(path: Path) -> Preferences:
    """Load and validate the profile preferences YAML file."""
    raw = load_yaml_file(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"{path.name}: the top level must be a mapping")
    try:
        return Preferences.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(format_validation_error(exc, path.name)) from exc
