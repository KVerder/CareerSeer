"""Deterministic keyword extraction, review and lock files (design section 8.2)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from careerseer.errors import ConfigError
from careerseer.hashing import sha256_file
from careerseer.profile.esco import EscoMatcher
from careerseer.profile.preferences import Preferences, load_preferences

KeywordKind = Literal["title", "skill", "domain", "negative", "location"]
KeywordOrigin = Literal["cv", "preferences", "esco", "yake", "llm", "manual"]
NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "the",
        "their",
        "this",
        "to",
        "we",
        "with",
        "you",
        "your",
    ]
)


class KeywordModel(BaseModel):
    """Frozen keyword model with strict fields."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class KeywordEntry(KeywordModel):
    """One term in the locked search vocabulary."""

    term: NonEmpty
    kind: KeywordKind
    area: str | None = None
    weight: Annotated[float, Field(gt=0.0, le=1.0)] = 0.5
    lang: str = "en"
    esco_uri: str | None = None
    origin: KeywordOrigin


class KeywordLock(KeywordModel):
    """Reviewed vocabulary tied to the exact CV and preferences bytes."""

    schema_version: Literal[1] = 1
    cv_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    preferences_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    esco_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None
    entries: tuple[KeywordEntry, ...]

    @classmethod
    def build(
        cls,
        cv_text: str,
        preferences: Preferences,
        *,
        cv_hash: str,
        preferences_hash: str,
        esco_matcher: EscoMatcher | None = None,
    ) -> KeywordLock:
        """Build a stable lock from profile text and preferences."""
        entries: dict[tuple[str, str, str | None], KeywordEntry] = {}

        def add(entry: KeywordEntry) -> None:
            key = (entry.kind, entry.term.casefold(), entry.area)
            existing = entries.get(key)
            if existing is None or entry.weight > existing.weight:
                entries[key] = entry

        for title in preferences.titles:
            add(KeywordEntry(term=title, kind="title", weight=1.0, origin="preferences"))
        for domain in preferences.domains:
            add(
                KeywordEntry(
                    term=domain, kind="domain", weight=1.0, area=domain, origin="preferences"
                )
            )
        for value in preferences.exclude.sectors + preferences.exclude.org_types:
            add(KeywordEntry(term=value, kind="negative", weight=1.0, origin="preferences"))
        for location in preferences.locations:
            if location.tier == 0:
                continue
            add(
                KeywordEntry(
                    term=location.place,
                    kind="location",
                    weight=location.tier,
                    origin="preferences",
                )
            )

        if esco_matcher is not None:
            for match in esco_matcher.match(cv_text, languages=tuple(preferences.languages)):
                kind: KeywordKind = "title" if match.kind == "occupation" else "skill"
                add(
                    KeywordEntry(
                        term=match.term,
                        kind=kind,
                        area=match.area,
                        weight=0.9,
                        lang=match.lang,
                        esco_uri=match.uri,
                        origin="esco",
                    )
                )

        skill_lines = _skills_section(cv_text)
        skill_terms = {term.casefold() for line in skill_lines for term in _split_terms(line)}
        for term in (term for line in skill_lines for term in _split_terms(line)):
            add(KeywordEntry(term=term, kind="skill", area="skills", weight=0.8, origin="cv"))
        esco_skill_terms = {
            item.term.casefold() for item in entries.values() if item.kind == "skill"
        }
        for term, weight, origin in _extract_terms(
            cv_text, lang=next(iter(preferences.languages), "en")
        ):
            if term.casefold() in skill_terms or term.casefold() in esco_skill_terms:
                continue
            add(KeywordEntry(term=term, kind="skill", area="profile", weight=weight, origin=origin))

        ordered = tuple(
            sorted(
                entries.values(),
                key=lambda item: (item.kind, item.term.casefold(), item.area or "", item.lang),
            )
        )
        if not ordered:
            raise ConfigError("profile has no searchable terms")
        return cls(
            cv_hash=cv_hash,
            preferences_hash=preferences_hash,
            esco_sha256=esco_matcher.checksum if esco_matcher is not None else None,
            entries=ordered,
        )


def _skills_section(text: str) -> list[str]:
    lines = text.splitlines()
    in_skills = False
    collected: list[str] = []
    for line in lines:
        heading = line.strip().lstrip("#").strip().casefold()
        if heading in {"skills", "skill", "expertise", "competencies"}:
            in_skills = True
            continue
        if in_skills and line.lstrip().startswith("#"):
            break
        if in_skills and line.strip():
            language_label = re.search(r"\blanguages\s*:", line, flags=re.IGNORECASE)
            content = line[: language_label.start()].strip() if language_label else line.strip()
            if content:
                collected.append(content)
            if language_label:
                break
    return collected


def _split_terms(line: str) -> list[str]:
    cleaned = line.strip().lstrip("-* \u2022").strip().rstrip(".")
    pieces = re.split(r"[,;|\u2022]", cleaned)
    return [piece.strip() for piece in pieces if len(piece.strip()) >= 2]


def _extract_terms(text: str, *, lang: str = "en") -> list[tuple[str, float, KeywordOrigin]]:
    try:
        from importlib import import_module

        yake: Any = import_module("yake")
    except ImportError:
        yake = None
    if yake is not None:
        extractor = yake.KeywordExtractor(lan=lang, n=3, dedupLim=0.9, top=40)
        candidates = extractor.extract_keywords(text)
        return [
            (term, round(1.0 / (1.0 + max(0.0, score)), 6), "yake")
            for term, score in sorted(candidates, key=lambda item: (item[1], item[0].casefold()))
            if term.strip()
        ]
    tokens = [word.casefold() for word in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*", text)]
    tokens = [
        word.strip(".-") for word in tokens if len(word.strip(".-")) >= 3 and word not in STOPWORDS
    ]
    counts = Counter(tokens)
    total = max(1, sum(counts.values()))
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:40]
    return [(term, min(1.0, round(count / total + 0.25, 6)), "cv") for term, count in ranked]


def build_keyword_lock(
    cv_path: Path,
    preferences_path: Path,
    *,
    esco_matcher: EscoMatcher | None = None,
) -> KeywordLock:
    """Build a lock and retain hashes of the original input bytes."""
    from careerseer.profile.cv import extract_cv_text

    return KeywordLock.build(
        extract_cv_text(cv_path),
        load_preferences(preferences_path),
        cv_hash=sha256_file(cv_path),
        preferences_hash=sha256_file(preferences_path),
        esco_matcher=esco_matcher,
    )


def keyword_lock_is_stale(lock: KeywordLock, cv_path: Path, preferences_path: Path) -> bool:
    """Return true when either profile input differs from the locked bytes."""
    return lock.cv_hash != sha256_file(cv_path) or lock.preferences_hash != sha256_file(
        preferences_path
    )


def write_keyword_lock(path: Path, lock: KeywordLock) -> None:
    """Write a deterministic YAML lock file atomically."""
    from io import StringIO

    from ruamel.yaml import YAML

    yaml = YAML(typ="safe")
    yaml.default_flow_style = False
    stream = StringIO()
    yaml.dump(lock.model_dump(mode="json"), stream)

    from careerseer.fsutil import atomic_write_text

    atomic_write_text(path, stream.getvalue())


def load_keyword_lock(path: Path) -> KeywordLock:
    """Read and validate a lock file."""
    from careerseer.yamlio import format_validation_error, load_yaml_file

    raw = load_yaml_file(path)
    try:
        return KeywordLock.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(format_validation_error(exc, path.name)) from exc
