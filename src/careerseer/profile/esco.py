"""Checksum-pinned ESCO labels and a word-boundary Aho-Corasick matcher."""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from careerseer.errors import ConfigError
from careerseer.hashing import sha256_bytes

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
EscoKind = Literal["skill", "occupation"]


class EscoRecord(BaseModel):
    """One ESCO skill or occupation and its labels for supported languages."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    uri: Annotated[str, StringConstraints(pattern=r"^https://data\.europa\.eu/esco/.*")]
    kind: EscoKind
    area: NonEmpty
    labels: dict[str, tuple[NonEmpty, ...]]


class EscoFile(BaseModel):
    """Normalized reference export; its exact bytes are pinned by SHA-256."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    release: Literal["1.2"]
    records: tuple[EscoRecord, ...]


@dataclass(frozen=True, slots=True)
class EscoMatch:
    """A taxonomy label found in text, retaining its taxonomy ID and skill area."""

    term: str
    uri: str
    kind: EscoKind
    area: str
    lang: str
    start: int
    end: int


@dataclass(slots=True)
class _Node:
    transitions: dict[str, int] = field(default_factory=dict)
    fail: int = 0
    outputs: list[tuple[str, str, EscoRecord, int]] = field(default_factory=list)


class EscoMatcher:
    """Match pinned ESCO preferred/alternative labels in linear time."""

    def __init__(self, records: tuple[EscoRecord, ...], checksum: str) -> None:
        self.records = records
        self.checksum = checksum
        self._nodes = [_Node()]
        for record in records:
            for lang, labels in sorted(record.labels.items()):
                for label in sorted(set(labels), key=str.casefold):
                    self._insert(label, lang, record)
        self._build_failures()

    @classmethod
    def load(cls, path: Path, *, expected_sha256: str) -> EscoMatcher:
        """Load only an exact, checksum-pinned normalized ESCO v1.2 export."""
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ConfigError(f"ESCO reference file unavailable: {path}") from exc
        actual = sha256_bytes(data)
        if actual != expected_sha256:
            raise ConfigError(
                f"ESCO reference checksum mismatch: expected {expected_sha256}, got {actual}"
            )
        try:
            raw = json.loads(data)
            reference = EscoFile.model_validate(raw)
        except (json.JSONDecodeError, ValidationError) as exc:
            raise ConfigError(f"{path.name}: invalid normalized ESCO v1.2 reference") from exc
        return cls(reference.records, actual)

    def match(self, text: str, *, languages: tuple[str, ...] = ()) -> tuple[EscoMatch, ...]:
        """Return deterministic word-bounded matches, preferring requested languages."""
        folded_parts: list[str] = []
        original_positions: list[int] = []
        for original_index, character in enumerate(text):
            folded_character = character.casefold()
            folded_parts.append(folded_character)
            original_positions.extend([original_index] * len(folded_character))
        folded = "".join(folded_parts)
        language_rank = {lang.casefold(): index for index, lang in enumerate(languages)}
        found: dict[tuple[str, str, int, int], EscoMatch] = {}
        state = 0
        for index, char in enumerate(folded):
            while state and char not in self._nodes[state].transitions:
                state = self._nodes[state].fail
            state = self._nodes[state].transitions.get(char, 0)
            for term, lang, record, term_length in self._nodes[state].outputs:
                start = index - term_length + 1
                end = index + 1
                if start > 0 and _word_char(folded[start - 1]):
                    continue
                if end < len(folded) and _word_char(folded[end]):
                    continue
                original_start = original_positions[start]
                original_end = original_positions[end - 1] + 1
                key = (record.uri, term.casefold(), original_start, original_end)
                candidate = EscoMatch(
                    term,
                    record.uri,
                    record.kind,
                    record.area,
                    lang,
                    original_start,
                    original_end,
                )
                current = found.get(key)
                candidate_rank = language_rank.get(lang.casefold(), len(language_rank))
                current_rank = (
                    language_rank.get(current.lang.casefold(), len(language_rank))
                    if current is not None
                    else len(language_rank) + 1
                )
                if current is None or candidate_rank < current_rank:
                    found[key] = candidate
        return tuple(
            sorted(
                found.values(),
                key=lambda item: (item.start, -(item.end - item.start), item.uri, item.lang),
            )
        )

    def _insert(self, label: str, lang: str, record: EscoRecord) -> None:
        state = 0
        folded = label.casefold()
        for char in folded:
            next_state = self._nodes[state].transitions.get(char)
            if next_state is None:
                next_state = len(self._nodes)
                self._nodes[state].transitions[char] = next_state
                self._nodes.append(_Node())
            state = next_state
        self._nodes[state].outputs.append((label, lang, record, len(folded)))

    def _build_failures(self) -> None:
        queue: deque[int] = deque()
        for child in self._nodes[0].transitions.values():
            queue.append(child)
        while queue:
            state = queue.popleft()
            for char, child in self._nodes[state].transitions.items():
                queue.append(child)
                fallback = self._nodes[state].fail
                while fallback and char not in self._nodes[fallback].transitions:
                    fallback = self._nodes[fallback].fail
                self._nodes[child].fail = self._nodes[fallback].transitions.get(char, 0)
                self._nodes[child].outputs.extend(self._nodes[self._nodes[child].fail].outputs)


def _word_char(char: str) -> bool:
    return char == "_" or char.isalnum()
