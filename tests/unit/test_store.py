"""Content-addressed blobs, the append-only index and manifests (design section 16)."""

from __future__ import annotations

import gzip
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from careerseer.errors import StoreError
from careerseer.hashing import sha256_bytes
from careerseer.models import RunManifest
from careerseer.store import BlobStore, IndexEntry, RequestIndex, Store
from careerseer.store.manifest import load_manifests, read_manifest, write_manifest
from careerseer.workspace import Workspace

WHEN = datetime(2026, 12, 7, 7, tzinfo=UTC)


def _entry(
    body: bytes = b"body", *, key: str = "a" * 64, offset: int = 0, **extra: object
) -> IndexEntry:
    data: dict[str, object] = {
        "request_key": key,
        "provider": "board",
        "method": "GET",
        "url": "https://x.example/",
        "final_url": "https://x.example/",
        "status": 200,
        "fetched_at": WHEN + timedelta(seconds=offset),
        "content_type": "text/plain",
        "blob": sha256_bytes(body),
    }
    data.update(extra)
    return IndexEntry.model_validate(data)


def test_blobs_are_content_addressed_and_deduplicated(tmp_path: Path) -> None:
    blobs = BlobStore(tmp_path / "blobs")
    digest = blobs.put(b"hello")
    assert digest == sha256_bytes(b"hello")
    assert blobs.put(b"hello") == digest
    path = blobs.path_for(digest)
    assert path.relative_to(tmp_path / "blobs").as_posix() == f"{digest[:2]}/{digest[2:]}.gz"
    assert gzip.decompress(path.read_bytes()) == b"hello"
    assert path.read_bytes()[4:8] == b"\0\0\0\0"  # gzip mtime is zero
    assert blobs.get(digest) == b"hello"
    assert blobs.has(digest)
    assert blobs.digests() == [digest]


def test_blob_errors(tmp_path: Path) -> None:
    blobs = BlobStore(tmp_path / "blobs")
    assert blobs.digests() == []
    with pytest.raises(ValueError, match="SHA-256"):
        blobs.path_for("nothex")
    with pytest.raises(StoreError, match="missing"):
        blobs.get("0" * 64)
    digest = blobs.put(b"original")
    blobs.path_for(digest).write_bytes(gzip.compress(b"tampered", mtime=0))
    with pytest.raises(StoreError, match="corrupt"):
        blobs.get(digest)
    blobs.path_for(digest).write_bytes(b"not gzip")
    with pytest.raises(StoreError, match="unreadable"):
        blobs.get(digest)


def test_index_appends_and_reloads(tmp_path: Path) -> None:
    path = tmp_path / "index.jsonl"
    index = RequestIndex(path)
    first = _entry(b"one")
    second = _entry(b"two", offset=60)
    first_id = index.append(first)
    assert index.append(first) == first_id  # identical entries are stored once
    index.append(second)
    reloaded = RequestIndex(path)
    assert len(reloaded) == 2
    assert reloaded.get(first_id) == first
    assert reloaded.latest("a" * 64) == second
    assert reloaded.latest("b" * 64) is None
    assert reloaded.entries() == [first, second]
    assert path.read_bytes().count(b"\n") == 2


def test_index_repairs_a_torn_final_line(tmp_path: Path) -> None:
    path = tmp_path / "index.jsonl"
    RequestIndex(path).append(_entry(b"one"))
    with path.open("ab") as handle:
        handle.write(b'{"request_key": "tor')
    index = RequestIndex(path)
    assert len(index) == 1
    index.append(_entry(b"two"))
    assert len(RequestIndex(path)) == 2


def test_index_accepts_a_final_line_without_newline(tmp_path: Path) -> None:
    path = tmp_path / "index.jsonl"
    from careerseer.canonical import canonical_dumps

    path.write_text(canonical_dumps(_entry(b"one")), encoding="utf-8")
    index = RequestIndex(path)
    assert len(index) == 1
    index.append(_entry(b"two"))
    assert len(RequestIndex(path)) == 2


def test_index_rejects_corrupt_lines(tmp_path: Path) -> None:
    path = tmp_path / "index.jsonl"
    path.write_bytes(b"garbage\n")
    with pytest.raises(StoreError, match=r"index\.jsonl:1"):
        RequestIndex(path)


def test_failure_entries_have_no_document() -> None:
    failure = _entry(b"", status=0, error="ConnectTimeout")
    assert failure.is_failure
    with pytest.raises(StoreError, match="failure"):
        failure.to_document()
    document = _entry(b"x").to_document()
    assert document.doc_id == document.blob == sha256_bytes(b"x")


def test_store_records_and_reads(tmp_path: Path) -> None:
    store = Store(tmp_path / "store")
    entry = _entry(b"payload")
    entry_id = store.record(entry, b"payload")
    assert store.index.get(entry_id) == entry
    assert store.read(entry) == b"payload"
    assert store.stats().blobs == 1
    assert store.stats().index_entries == 1
    with pytest.raises(ValueError, match="SHA-256 of the body"):
        store.record(_entry(b"other"), b"different")


def _manifest(run_id: str) -> RunManifest:
    return RunManifest(
        run_id=run_id,
        as_of=WHEN,
        mode="offline",
        code_version="0.0.1",
        config_hash="c" * 64,
        status="ok",
    )


def test_manifests_round_trip_and_list(tmp_path: Path) -> None:
    ws = Workspace.at(tmp_path)
    for run_id in ("r2", "r1"):
        write_manifest(ws.manifest_path(run_id), _manifest(run_id))
    assert [m.run_id for m in load_manifests(ws)] == ["r1", "r2"]
    assert read_manifest(ws.manifest_path("r1")) == _manifest("r1")
    with pytest.raises(StoreError, match="not found"):
        read_manifest(ws.manifest_path("r3"))
    ws.manifest_path("r1").write_text("{}", encoding="utf-8")
    with pytest.raises(StoreError, match="invalid manifest"):
        read_manifest(ws.manifest_path("r1"))


def test_blob_put_tolerates_a_concurrent_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import careerseer.store.blobs as blobs_module
    from careerseer.fsutil import atomic_write_bytes as original

    blobs = BlobStore(tmp_path / "blobs")

    def racing_write(path: Path, data: bytes) -> None:
        original(path, data)
        raise PermissionError("file in use")

    monkeypatch.setattr(blobs_module, "atomic_write_bytes", racing_write)
    digest = blobs.put(b"raced")
    assert blobs.get(digest) == b"raced"

    def failing_write(path: Path, data: bytes) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(blobs_module, "atomic_write_bytes", failing_write)
    with pytest.raises(PermissionError):
        blobs.put(b"never stored")
