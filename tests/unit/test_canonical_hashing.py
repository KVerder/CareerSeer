"""Canonical JSON, JSONL and hashing (design sections 7 and 15)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import Enum
from pathlib import Path

import pytest

from careerseer.canonical import (
    canonical_bytes,
    canonical_dumps,
    hash_canonical,
    iter_jsonl,
    jsonl_bytes,
    pretty_dumps,
    read_jsonl,
    to_jsonable,
    write_json,
    write_jsonl,
)
from careerseer.fsutil import atomic_write_bytes, atomic_write_text
from careerseer.hashing import (
    base32_digest,
    hash_tree,
    is_sha256_hex,
    sha256_bytes,
    sha256_file,
    sha256_text,
)
from careerseer.models import Evidence


class Colour(Enum):
    RED = "red"


def test_canonical_dumps_sorts_keys_and_keeps_unicode() -> None:
    assert canonical_dumps({"b": 1, "a": "Zürich ok"}) == '{"a":"Zürich ok","b":1}'
    assert canonical_bytes({"a": "é"}) == '{"a":"é"}'.encode()


def test_to_jsonable_handles_supported_types() -> None:
    value = {
        "when": datetime(2026, 12, 7, 7, tzinfo=UTC),
        "day": date(2026, 12, 7),
        "colour": Colour.RED,
        "set": {3, 1, 2},
        "tuple": (1, 2.5),
        "neg_zero": -0.0,
        "flag": True,
        "none": None,
    }
    assert to_jsonable(value) == {
        "when": "2026-12-07T07:00:00Z",
        "day": "2026-12-07",
        "colour": "red",
        "set": [1, 2, 3],
        "tuple": [1, 2.5],
        "neg_zero": 0.0,
        "flag": True,
        "none": None,
    }


def test_to_jsonable_dumps_models_in_json_mode() -> None:
    evidence = Evidence(
        doc_id="a" * 64,
        url="https://x.example/",
        quote="q",
        fetched_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert to_jsonable(evidence) == {
        "doc_id": "a" * 64,
        "fetched_at": "2026-01-01T00:00:00Z",
        "quote": "q",
        "url": "https://x.example/",
    }


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (float("nan"), ValueError),
        (float("inf"), ValueError),
        (Path("x"), TypeError),
        (b"bytes", TypeError),
        ({1: "non-string key"}, TypeError),
        (datetime(2026, 1, 1), ValueError),  # noqa: DTZ001
    ],
)
def test_to_jsonable_rejects_values_without_canonical_form(
    value: object, error: type[Exception]
) -> None:
    with pytest.raises(error):
        to_jsonable(value)


def test_hash_canonical_ignores_key_order() -> None:
    assert hash_canonical({"a": 1, "b": 2}) == hash_canonical({"b": 2, "a": 1})


def test_pretty_dumps_is_indented_and_ends_with_lf() -> None:
    assert pretty_dumps({"b": 1, "a": [1]}) == '{\n  "a": [\n    1\n  ],\n  "b": 1\n}\n'


def test_jsonl_is_sorted_and_lf_terminated() -> None:
    assert jsonl_bytes([{"id": "b"}, {"id": "a"}]) == b'{"id":"a"}\n{"id":"b"}\n'
    by_rank = jsonl_bytes([{"r": 2, "x": 1}, {"r": 1, "x": 9}], key=lambda r: r["r"])
    assert by_rank == b'{"r":1,"x":9}\n{"r":2,"x":1}\n'
    assert jsonl_bytes([]) == b""


def test_write_and_read_jsonl_round_trip(tmp_path: Path) -> None:
    when = datetime(2026, 1, 1, tzinfo=UTC)
    records = [
        Evidence(doc_id=c * 64, url="https://x.example/", quote="q", fetched_at=when) for c in "ba"
    ]
    path = tmp_path / "sub" / "evidence.jsonl"
    digest = write_jsonl(path, records, key=lambda e: e.doc_id)
    assert digest == sha256_file(path)
    assert read_jsonl(path, Evidence) == sorted(records, key=lambda e: e.doc_id)
    first = next(iter_jsonl(path))
    assert isinstance(first, dict)
    assert first["doc_id"] == "a" * 64


def test_iter_jsonl_rejects_blank_lines(tmp_path: Path) -> None:
    path = tmp_path / "x.jsonl"
    path.write_bytes(b'{"a":1}\n\n')
    with pytest.raises(ValueError, match="blank line"):
        list(iter_jsonl(path))


def test_write_json_returns_file_hash(tmp_path: Path) -> None:
    path = tmp_path / "m.json"
    assert write_json(path, {"a": 1}) == sha256_file(path)
    assert path.read_bytes() == b'{\n  "a": 1\n}\n'


def test_atomic_writes_replace_and_leave_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "deep" / "file.txt"
    atomic_write_text(target, "one\n")
    atomic_write_bytes(target, b"two\n")
    assert target.read_bytes() == b"two\n"
    assert [p.name for p in target.parent.iterdir()] == ["file.txt"]


def test_atomic_write_cleans_up_on_failure(tmp_path: Path) -> None:
    directory = tmp_path / "is-a-dir"
    directory.mkdir()
    (directory / "child").write_text("x", encoding="utf-8")
    with pytest.raises(OSError):  # noqa: PT011 - replacing a non-empty directory fails
        atomic_write_bytes(directory, b"data")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["is-a-dir"]


def test_hash_helpers(tmp_path: Path) -> None:
    assert sha256_text("abc") == sha256_bytes(b"abc")
    assert is_sha256_hex(sha256_text("abc"))
    assert not is_sha256_hex("ABC")
    assert base32_digest("x", 16) == base32_digest("x", 16)
    assert len(base32_digest("x", 52)) == 52
    with pytest.raises(ValueError, match="length"):
        base32_digest("x", 0)
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "y.txt").write_bytes(b"y")
    (tmp_path / "a.txt").write_bytes(b"a")
    assert list(hash_tree(tmp_path)) == ["a.txt", "b/y.txt"]
