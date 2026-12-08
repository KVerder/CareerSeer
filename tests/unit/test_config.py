"""Strict configuration (design section 17)."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from careerseer.budget import BudgetLimit
from careerseer.config import (
    DEFAULT_WEIGHTS,
    CareerSeerConfig,
    load_config,
    validate_config,
)
from careerseer.errors import ConfigError
from careerseer.yamlio import load_yaml_file, parse_yaml


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "careerseer.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _error(tmp_path: Path, text: str) -> str:
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    return str(info.value)


def test_packaged_template_is_valid_and_matches_defaults(tmp_path: Path) -> None:
    template = resources.files("careerseer.resources").joinpath("careerseer.yaml")
    loaded = load_config(_write(tmp_path, template.read_text(encoding="utf-8")))
    assert loaded.config.scoring.weights == DEFAULT_WEIGHTS
    assert loaded.config.providers["jsearch"].cost_per_request == 0.005
    assert loaded.workspace_dir == (tmp_path / "careerseer-data").resolve()
    assert loaded.leads_dir == loaded.workspace_dir / "leads"


def test_empty_file_gives_defaults(tmp_path: Path) -> None:
    config = load_config(_write(tmp_path, "")).config
    assert config == CareerSeerConfig()


def test_source_settings_are_strict_and_typed(tmp_path: Path) -> None:
    config = load_config(
        _write(
            tmp_path,
            "sources:\n  allow_unofficial: true\n  jsearch: {via: rapidapi}\n"
            "  linkedin_brightdata: {dataset_id: dataset-123}\n"
            "  web_search: [brave, firecrawl]\n",
        )
    ).config
    assert config.sources.allow_unofficial
    assert config.sources.jsearch.via == "rapidapi"
    assert config.sources.linkedin_brightdata.dataset_id == "dataset-123"
    assert config.sources.web_search == ("brave", "firecrawl")
    assert "sources.jsearch.session_cookie: unknown key" in _error(
        tmp_path, "sources:\n  jsearch: {session_cookie: forbidden}\n"
    )
    assert "must be unique" in _error(tmp_path, "sources: {web_search: [brave, brave]}\n")
    digest = "0" * 64
    assert "must be set together" in _error(tmp_path, f'sources: {{esco_sha256: "{digest}"}}\n')


def test_leads_dir_is_resolved_against_the_config_folder(tmp_path: Path) -> None:
    loaded = load_config(_write(tmp_path, "leads_dir: vault/jobs\n"))
    assert loaded.leads_dir == (tmp_path / "vault" / "jobs").resolve()


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="careerseer init"):
        load_config(tmp_path / "nope.yaml")


def test_duplicate_keys_are_errors(tmp_path: Path) -> None:
    message = _error(tmp_path, "seed: 1\nseed: 2\n")
    assert "careerseer.yaml:2:1" in message
    assert "duplicate key" in message


def test_nested_duplicate_keys_are_errors(tmp_path: Path) -> None:
    text = "providers:\n  lever: {enabled: true}\n  lever: {enabled: false}\n"
    assert "duplicate key" in _error(tmp_path, text)


def test_syntax_errors_name_the_line(tmp_path: Path) -> None:
    assert "careerseer.yaml:2" in _error(tmp_path, "seed: [1\nversion: 1\n")


def test_unknown_keys_are_errors(tmp_path: Path) -> None:
    message = _error(tmp_path, "seed: 1\napi_key: x\ngateway: {timeout: 3}\n")
    assert "careerseer.yaml: api_key: unknown key" in message
    assert "careerseer.yaml: gateway.timeout: unknown key" in message


def test_top_level_must_be_a_mapping(tmp_path: Path) -> None:
    assert "mapping" in _error(tmp_path, "- 1\n- 2\n")


def test_weights_must_sum_to_one(tmp_path: Path) -> None:
    weights = dict(DEFAULT_WEIGHTS, skill=0.31)
    text = "scoring:\n  weights:\n" + "".join(f"    {k}: {v}\n" for k, v in weights.items())
    assert "sum to 1" in _error(tmp_path, text)


def test_weights_within_tolerance_are_accepted() -> None:
    weights = dict(DEFAULT_WEIGHTS, skill=0.30 + 5e-10)
    config = validate_config({"scoring": {"weights": weights}}, "x")
    assert list(config.scoring.weights) == list(DEFAULT_WEIGHTS)


@pytest.mark.parametrize(
    ("weights", "message"),
    [
        ({**DEFAULT_WEIGHTS, "vibes": 0.0}, "unknown features: vibes"),
        ({k: v for k, v in DEFAULT_WEIGHTS.items() if k != "recency"}, "missing features: recency"),
        ({**DEFAULT_WEIGHTS, "skill": float("nan")}, "finite"),
    ],
)
def test_weights_must_name_every_feature(weights: dict[str, float], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        validate_config({"scoring": {"weights": weights}}, "x")


def test_rules_reference_verified_fields_only() -> None:
    good = {
        "id": "early",
        "when": {"field": "company.stage", "in": ["seed"]},
        "delta": 0.05,
        "label": "Early-stage company",
    }
    config = validate_config({"scoring": {"rules": [good]}}, "x")
    assert config.scoring.rules[0].when.in_ == ("seed",)
    assert config.hash_payload()["scoring"]["rules"][0]["when"]["in"] == ["seed"]  # type: ignore[index, call-overload]
    bad = {**good, "when": {"field": "company.vibe", "equals": "great"}}
    with pytest.raises(ConfigError, match="not a verified field"):
        validate_config({"scoring": {"rules": [bad]}}, "x")


@pytest.mark.parametrize(
    "when",
    [
        {"field": "company.stage"},
        {"field": "company.stage", "in": ["seed"], "equals": "seed"},
    ],
)
def test_rule_needs_exactly_one_operator(when: dict[str, object]) -> None:
    rule = {"id": "r", "when": when, "delta": 0.1, "label": "R"}
    with pytest.raises(ConfigError, match="exactly one"):
        validate_config({"scoring": {"rules": [rule]}}, "x")


def test_rule_ids_are_unique() -> None:
    rule = {
        "id": "r",
        "when": {"field": "company.stage", "equals": "seed"},
        "delta": 0.1,
        "label": "R",
    }
    with pytest.raises(ConfigError, match="duplicate rule ids: r"):
        validate_config({"scoring": {"rules": [rule, rule]}}, "x")


@pytest.mark.parametrize(
    "budget", [{"requests": 0}, {"requests": -5}, {"credits": 0}, {"credits": -1.5}, {}]
)
def test_budgets_must_be_positive(budget: dict[str, float]) -> None:
    with pytest.raises(ConfigError):
        validate_config({"providers": {"adzuna": {"budget": budget}}}, "x")


def test_budget_limits() -> None:
    config = validate_config(
        {"providers": {"a": {"budget": {"requests": 3}}, "b": {"enabled": True}}}, "x"
    )
    assert config.budget_limits() == {"a": BudgetLimit(requests=3)}


def test_fallbacks_must_name_configured_providers() -> None:
    providers: dict[str, dict[str, object]] = {"brave": {}, "exa": {}}
    config = validate_config(
        {"providers": providers, "fallbacks": {"web_search": ["brave", "exa"]}}, "x"
    )
    assert config.fallbacks["web_search"] == ("brave", "exa")
    with pytest.raises(ConfigError, match="not configured: tavily"):
        validate_config({"providers": providers, "fallbacks": {"web_search": ["tavily"]}}, "x")
    with pytest.raises(ConfigError, match="twice"):
        validate_config({"providers": providers, "fallbacks": {"web_search": ["exa", "exa"]}}, "x")


def test_provider_names_are_slugs() -> None:
    with pytest.raises(ConfigError):
        validate_config({"providers": {"Bad Name": {}}}, "x")


def test_host_intervals_are_normalised() -> None:
    config = validate_config({"gateway": {"host_min_interval_s": {"API.Example.com.": 0.5}}}, "x")
    assert config.gateway.host_min_interval_s == {"api.example.com": 0.5}
    with pytest.raises(ConfigError, match="twice"):
        validate_config({"gateway": {"host_min_interval_s": {"a.example": 1, "A.example": 2}}}, "x")


@pytest.mark.parametrize(("every", "at"), [("0d", "07:00"), ("1w", "07:00"), ("1d", "24:00")])
def test_schedule_format(every: str, at: str) -> None:
    with pytest.raises(ConfigError):
        validate_config({"schedule": {"every": every, "at": at}}, "x")
    assert (
        validate_config({"schedule": {"every": "12h", "at": "23:59"}}, "x").schedule.every == "12h"
    )


def test_config_hash_ignores_machine_paths() -> None:
    a = validate_config({"workspace": "/one/place", "seed": 1}, "x")
    b = validate_config({"workspace": "elsewhere", "leads_dir": "x", "seed": 1}, "x")
    assert a.config_hash() == b.config_hash()
    assert a.config_hash() != validate_config({"seed": 2}, "x").config_hash()
    assert a.section_hash("scoring") == b.section_hash("scoring")
    with pytest.raises(KeyError):
        a.section_hash("workspace")


def test_yaml_one_two_semantics(tmp_path: Path) -> None:
    assert parse_yaml("a: yes\nb: no\n", "x") == {"a": "yes", "b": "no"}
    path = tmp_path / "f.yaml"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ConfigError, match="not UTF-8"):
        load_yaml_file(path)
    with pytest.raises(ConfigError, match="not found"):
        load_yaml_file(tmp_path / "missing.yaml")
