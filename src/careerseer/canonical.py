"""Canonical JSON and JSONL (design sections 7 and 15).

Canonical JSON has sorted keys, UTF-8 without escapes, no NaN or infinity, no negative zero,
compact separators and LF line endings. JSONL files hold one canonical record per line, sorted
before writing, so the same records always give the same bytes and the same hash.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from careerseer.clock import isoformat_utc
from careerseer.fsutil import atomic_write_bytes
from careerseer.hashing import sha256_bytes

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None


def to_jsonable(value: object) -> JsonValue:
    """Convert `value` to plain JSON types, rejecting anything without a canonical form.

    Pydantic models are dumped in JSON mode with aliases. Sets are sorted by their canonical
    text. Paths and bytes are rejected: artifacts must not carry machine paths or raw bytes.

    Raises:
        TypeError: for unsupported types.
        ValueError: for NaN or infinite floats, or naive datetimes.
    """
    if isinstance(value, BaseModel):
        return to_jsonable(value.model_dump(mode="json", by_alias=True))
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return _canonical_float(value)
    if isinstance(value, datetime):
        return isoformat_utc(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return _mapping(value)
    if isinstance(value, set | frozenset):
        items = [to_jsonable(item) for item in value]
        return sorted(items, key=canonical_dumps)
    if isinstance(value, list | tuple):
        return [to_jsonable(item) for item in value]
    raise TypeError(f"no canonical JSON form for {type(value).__name__}")


def _canonical_float(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"canonical JSON forbids non-finite floats, got {value!r}")
    return 0.0 if value == 0 else value


def _mapping(value: Mapping[Any, Any]) -> dict[str, JsonValue]:
    out: dict[str, JsonValue] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise TypeError(f"canonical JSON keys must be strings, got {type(key).__name__}")
        out[key] = to_jsonable(item)
    return out


def canonical_dumps(value: object) -> str:
    """Return the canonical, compact JSON text of `value` (no trailing newline)."""
    return json.dumps(
        to_jsonable(value),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def canonical_bytes(value: object) -> bytes:
    """Return the canonical JSON of `value` encoded as UTF-8."""
    return canonical_dumps(value).encode("utf-8")


def hash_canonical(value: object) -> str:
    """Return the SHA-256 of the canonical JSON of `value`."""
    return sha256_bytes(canonical_bytes(value))


def pretty_dumps(value: object) -> str:
    """Return canonical JSON indented by two spaces, with a trailing LF (for manifests)."""
    text = json.dumps(
        to_jsonable(value),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
    )
    return text + "\n"


def jsonl_bytes[T](records: Iterable[T], key: Callable[[T], Any] | None = None) -> bytes:
    """Serialise `records` as sorted canonical JSONL.

    Records are sorted by `key` when given, with the canonical line as the tie-breaker, and
    otherwise by the canonical line itself. Every line ends with LF.
    """
    rows: list[tuple[Any, str]] = []
    for record in records:
        line = canonical_dumps(record)
        rows.append(((key(record), line) if key is not None else (line,), line))
    rows.sort(key=lambda row: row[0])
    return "".join(line + "\n" for _, line in rows).encode("utf-8")


def write_jsonl[T](path: Path, records: Iterable[T], key: Callable[[T], Any] | None = None) -> str:
    """Write sorted canonical JSONL to `path` atomically and return its SHA-256."""
    data = jsonl_bytes(records, key)
    atomic_write_bytes(path, data)
    return sha256_bytes(data)


def write_json(path: Path, value: object) -> str:
    """Write indented canonical JSON to `path` atomically and return its SHA-256."""
    data = pretty_dumps(value).encode("utf-8")
    atomic_write_bytes(path, data)
    return sha256_bytes(data)


def iter_jsonl(path: Path) -> Iterator[JsonValue]:
    """Yield the parsed records of a JSONL file; blank lines are not allowed."""
    with path.open("r", encoding="utf-8", newline="\n") as handle:
        for number, line in enumerate(handle, start=1):
            text = line.removesuffix("\n")
            if not text.strip():
                raise ValueError(f"{path.name}:{number}: blank line in JSONL")
            yield json.loads(text)


def read_jsonl[M: BaseModel](path: Path, model: type[M]) -> list[M]:
    """Read a JSONL file into validated, frozen models."""
    with path.open("r", encoding="utf-8", newline="\n") as handle:
        return [model.model_validate_json(line) for line in handle if line.strip()]
