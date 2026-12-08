"""Profile input validation and deterministic keyword locks (design section 8)."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from careerseer.config import BudgetConfig, ProviderConfig
from careerseer.errors import ConfigError
from careerseer.hashing import sha256_bytes
from careerseer.profile import (
    EscoMatcher,
    EscoRecord,
    KeywordLock,
    Preferences,
    SearchPlanSource,
    build_keyword_lock,
    build_query_plan,
    extract_cv_text,
    keyword_lock_is_stale,
    load_keyword_lock,
    load_preferences,
    source_host_intervals,
    write_keyword_lock,
)

PREFERENCES = """\
titles: [Product Analyst, Data Analyst]
seniority: [mid]
locations:
  - { place: Berlin, tier: 1.0 }
  - { place: Amsterdam, tier: 0.8 }
work_authorisation: [EU]
languages: { de: native, en: fluent }
domains: { logistics: 1.0 }
exclude:
  sectors: [gambling]
  org_types: [university]
salary_floor: { amount: 50000, currency: EUR, period: year }
"""


@dataclass(frozen=True)
class _Query:
    source: str
    params: tuple[tuple[str, str], ...]
    label: str


@dataclass(frozen=True)
class _Policy:
    access_class: str = "aggregator"
    cost_per_request: float = 0.005
    terms_url: str = "https://api.example.org/terms"
    min_interval_s: float = 0.5
    request_hosts: tuple[str, ...] = ("api.example.org",)


@dataclass(frozen=True)
class _Source:
    name: str
    policy: _Policy
    queries: tuple[_Query, ...]
    max_pages: int = 1

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[_Query]:
        del lock, prefs
        return list(self.queries)


def test_preferences_are_strict_and_normalized(tmp_path: Path) -> None:
    path = tmp_path / "preferences.yaml"
    path.write_text(PREFERENCES, encoding="utf-8")
    prefs = load_preferences(path)
    assert prefs.languages == {"de": "native", "en": "fluent"}
    assert prefs.domains == {"logistics": 1.0}
    path.write_text(PREFERENCES + "unknown: true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown key"):
        load_preferences(path)
    path.write_text("titles: [a]\ntitles: [b]\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="duplicate key"):
        load_preferences(path)


@pytest.mark.parametrize("suffix", [".md", ".txt"])
def test_extract_plain_text_normalizes_newlines(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / f"cv{suffix}"
    path.write_bytes(b"# CV\r\nPython  \r\nSQL\r")
    assert extract_cv_text(path) == "# CV\nPython\nSQL\n"


def test_extract_docx_text(tmp_path: Path) -> None:
    path = tmp_path / "cv.docx"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Data Analyst</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Python</w:t></w:r><w:r><w:tab/>"
        "<w:t>SQL</w:t></w:r></w:p></w:body></w:document>"
    )
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    assert extract_cv_text(path) == "Data Analyst\nPython\tSQL\n"


def test_keyword_lock_is_deterministic_and_stale_aware(tmp_path: Path) -> None:
    cv = tmp_path / "cv.md"
    prefs = tmp_path / "preferences.yaml"
    cv.write_text("# Alex\n\n## Skills\nPython, SQL; Tableau\n", encoding="utf-8")
    prefs.write_text(PREFERENCES, encoding="utf-8")
    first = build_keyword_lock(cv, prefs)
    second = build_keyword_lock(cv, prefs)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    terms = {(entry.term, entry.kind) for entry in first.entries}
    assert ("Data Analyst", "title") in terms
    assert ("Python", "skill") in terms
    assert ("gambling", "negative") in terms
    assert not keyword_lock_is_stale(first, cv, prefs)
    out_a, out_b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    write_keyword_lock(out_a, first)
    write_keyword_lock(out_b, second)
    assert out_a.read_bytes() == out_b.read_bytes()
    assert load_keyword_lock(out_a) == first
    cv.write_text("updated cv\n", encoding="utf-8")
    assert keyword_lock_is_stale(first, cv, prefs)


def test_esco_matcher_is_word_bounded_and_checksum_pinned(tmp_path: Path) -> None:
    records = (
        EscoRecord(
            uri="https://data.europa.eu/esco/occupation/123",
            kind="occupation",
            area="analytics",
            labels={"en": ("Data Analyst", "Analyst"), "de": ("Datenanalyst",)},
        ),
        EscoRecord(
            uri="https://data.europa.eu/esco/skill/456",
            kind="skill",
            area="data",
            labels={"en": ("Python",)},
        ),
    )
    text = (
        '{"release":"1.2","records":'
        + json.dumps([record.model_dump(mode="json") for record in records], separators=(",", ":"))
        + "}"
    )
    path = tmp_path / "esco.json"
    path.write_text(text, encoding="utf-8")
    checksum = sha256_bytes(text.encode())
    matcher = EscoMatcher.load(path, expected_sha256=checksum)
    matches = matcher.match("A Data Analyst uses Python. databaseAnalyst is not a match.")
    assert [(match.term, match.kind) for match in matches] == [
        ("Data Analyst", "occupation"),
        ("Analyst", "occupation"),
        ("Python", "skill"),
    ]
    with pytest.raises(ConfigError, match="checksum mismatch"):
        EscoMatcher.load(path, expected_sha256="0" * 64)


def test_esco_offsets_map_casefold_expansions_to_original_text() -> None:
    matcher = EscoMatcher(
        (
            EscoRecord(
                uri="https://data.europa.eu/esco/skill/strasse",
                kind="skill",
                area="language",
                labels={"de": ("Strasse",)},
            ),
        ),
        "a" * 64,
    )
    text = "x Straße y"
    (match,) = matcher.match(text)
    assert text[match.start : match.end] == "Straße"
    assert (match.start, match.end) == (2, 8)


def test_keyword_lock_uses_esco_area_and_uri(tmp_path: Path) -> None:
    cv = tmp_path / "cv.md"
    prefs = tmp_path / "preferences.yaml"
    cv.write_text("Python analyst with SQL experience\n", encoding="utf-8")
    prefs.write_text(PREFERENCES, encoding="utf-8")
    matcher = EscoMatcher(
        (
            EscoRecord(
                uri="https://data.europa.eu/esco/skill/python",
                kind="skill",
                area="programming",
                labels={"en": ("Python",)},
            ),
        ),
        "a" * 64,
    )
    lock = build_keyword_lock(cv, prefs, esco_matcher=matcher)
    python = next(item for item in lock.entries if item.term == "Python")
    assert python.area == "programming"
    assert python.esco_uri == "https://data.europa.eu/esco/skill/python"
    assert python.origin == "esco"


def test_yake_supplements_skills_section_terms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Extractor:
        def __init__(self, **kwargs: object) -> None:
            del kwargs

        def extract_keywords(self, text: str) -> list[tuple[str, float]]:
            assert "Python" in text
            return [("transfer entropy", 0.2), ("Python", 0.1)]

    module = ModuleType("yake")
    monkeypatch.setattr(module, "KeywordExtractor", Extractor, raising=False)
    monkeypatch.setitem(sys.modules, "yake", module)
    cv = tmp_path / "cv.md"
    preferences_path = tmp_path / "preferences.yaml"
    cv.write_text("## Skills\nPython, SQL\n\n## Languages\nGerman\n", encoding="utf-8")
    preferences_path.write_text(PREFERENCES, encoding="utf-8")
    lock = build_keyword_lock(cv, preferences_path)
    terms = {entry.term.casefold() for entry in lock.entries if entry.kind == "skill"}
    assert {"python", "sql", "transfer entropy"} <= terms
    assert "german" not in terms
    assert sum(entry.term == "Python" for entry in lock.entries) == 1


def test_search_planner_attributes_queries_to_configured_provider() -> None:
    class Delegate:
        def plan(self, lock: KeywordLock, prefs: Preferences) -> tuple[_Query, ...]:
            del lock, prefs
            return (_Query("web_search", (("query", "data analyst"),), "data analyst"),)

    search = SearchPlanSource(name="brave", policy=_Policy(), delegate=Delegate())
    (query,) = search.plan(
        KeywordLock(
            cv_hash="a" * 64,
            preferences_hash="b" * 64,
            entries=(),
        ),
        Preferences(),
    )
    assert query.source == "brave"


def test_keyword_extraction_uses_yake_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    class Extractor:
        def __init__(self, **kwargs: object) -> None:
            assert kwargs == {"lan": "en", "n": 3, "dedupLim": 0.9, "top": 40}

        def extract_keywords(self, text: str) -> list[tuple[str, float]]:
            assert text == "transfer entropy"
            return [("transfer entropy", 0.2)]

    yake_module = ModuleType("yake")
    monkeypatch.setattr(yake_module, "KeywordExtractor", Extractor, raising=False)
    monkeypatch.setitem(sys.modules, "yake", yake_module)
    from careerseer.profile.keywords import _extract_terms

    assert _extract_terms("transfer entropy") == [("transfer entropy", 0.833333, "yake")]


def test_query_planner_respects_budget_priority_and_opt_in(tmp_path: Path) -> None:
    cv = tmp_path / "cv.md"
    prefs_path = tmp_path / "preferences.yaml"
    cv.write_text("Python\n", encoding="utf-8")
    prefs_path.write_text(PREFERENCES, encoding="utf-8")
    lock = build_keyword_lock(cv, prefs_path)
    prefs = load_preferences(prefs_path)
    source = _Source(
        "jsearch",
        _Policy(),
        (
            _Query("jsearch", (("query", "Python in Amsterdam"),), "Python in Amsterdam"),
            _Query("jsearch", (("query", "Data Analyst in Berlin"),), "Data Analyst in Berlin"),
            _Query("jsearch", (("query", "Python in Berlin"),), "Python in Berlin"),
        ),
    )
    config = ProviderConfig(
        enabled=True,
        budget=BudgetConfig(requests=3, credits=0.005),
        cost_per_request=0.005,
    )
    plan = build_query_plan([source], lock, prefs, {"jsearch": config})
    assert [query.label for query in plan.queries] == ["Data Analyst in Berlin"]
    assert plan.costs == (("jsearch", 1, 1, 0.005),)
    paginated = _Source("jsearch", _Policy(), source.queries, max_pages=10)
    pagination_config = ProviderConfig(
        enabled=True,
        budget=BudgetConfig(requests=19, credits=0.1),
        cost_per_request=0.005,
    )
    paginated_plan = build_query_plan([paginated], lock, prefs, {"jsearch": pagination_config})
    assert len(paginated_plan.queries) == 1
    assert paginated_plan.queries[0].estimated_requests == 10
    assert paginated_plan.queries[0].estimated_cost == 0.05
    unofficial = _Source("private", _Policy(access_class="unofficial"), source.queries)
    assert (
        build_query_plan(
            [unofficial], lock, prefs, {"private": config}, allow_unofficial=False
        ).queries
        == ()
    )
    stricter = _Source(
        "other",
        _Policy(
            terms_url="https://provider.example/legal",
            request_hosts=("api.example.org",),
            min_interval_s=2.0,
        ),
        (),
    )
    assert source_host_intervals([source, stricter]) == {"api.example.org": 2.0}
    for invalid_host in ("API.example.org", "https://api.example.org", "api.example.org:443"):
        invalid = _Source("bad", _Policy(request_hosts=(invalid_host,)), ())
        with pytest.raises(ValueError, match=r"invalid|canonical"):
            source_host_intervals([invalid])


def test_keyword_cli_build_review_lock(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from careerseer.cli import app

    runner = CliRunner()
    result = runner.invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 0, result.output
    config = str(tmp_path / "careerseer.yaml")
    result = runner.invoke(app, ["--config", config, "keywords", "build"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["--config", config, "keywords", "review"])
    assert result.exit_code == 0, result.output
    assert "KIND\tWEIGHT\tAREA" in result.output
    result = runner.invoke(app, ["--config", config, "keywords", "lock"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "careerseer-data" / "profile" / "keywords.lock.yaml").is_file()
    result = runner.invoke(app, ["--config", config, "run", "--offline"])
    assert result.exit_code == 0, result.output
    assert "Run " in result.output
    assert ": ok" in result.output
    cv = tmp_path / "careerseer-data" / "profile" / "cv.md"
    cv.write_text(cv.read_text(encoding="utf-8") + "updated\n", encoding="utf-8")
    result = runner.invoke(app, ["--config", config, "keywords", "review"])
    assert result.exit_code == 0, result.output
    assert "stale" in result.stderr


def test_plan_cli_writes_dry_run_query_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from careerseer import cli

    runner = CliRunner()
    result = runner.invoke(cli.app, ["init", str(tmp_path)])
    assert result.exit_code == 0, result.output
    config_path = tmp_path / "careerseer.yaml"
    config_text = config_path.read_text(encoding="utf-8")
    config_path.write_text(
        config_text.replace("jsearch: { enabled: false,", "jsearch: { enabled: true,"),
        encoding="utf-8",
    )
    config = str(config_path)
    assert runner.invoke(cli.app, ["--config", config, "keywords", "build"]).exit_code == 0
    assert runner.invoke(cli.app, ["--config", config, "keywords", "lock"]).exit_code == 0
    source = _Source(
        "jsearch",
        _Policy(),
        (_Query("jsearch", (("query", "Data Analyst in Berlin"),), "Data Analyst in Berlin"),),
    )
    registry = SimpleNamespace(
        register_builtins=lambda **kwargs: None,
        sources=lambda: (source,),
    )
    monkeypatch.setattr(cli, "import_module", lambda name: registry)
    result = runner.invoke(cli.app, ["--config", config, "plan"])
    assert result.exit_code == 0, result.output
    assert "jsearch\t1\t1\t0.005000" in result.output
    plan_path = tmp_path / "careerseer-data" / "runs" / "plan" / "00_profile" / "query_plan.jsonl"
    row = json.loads(plan_path.read_text(encoding="utf-8"))
    assert row["label"] == "Data Analyst in Berlin"
    assert row["estimated_cost"] == 0.005
    assert row["estimated_requests"] == 1
