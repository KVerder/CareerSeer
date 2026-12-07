"""The append-only request index (design section 16).

`store/index.jsonl` maps each request key to what came back: when, which blob, which status.
Lines are only ever appended. Several entries may share a request key (a request fetched on
different days); a run manifest pins the exact entry each run used, by `entry_id`.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Annotated

from pydantic import Field, ValidationError

from careerseer.canonical import canonical_dumps, hash_canonical
from careerseer.errors import StoreError
from careerseer.models import Document, FrozenModel, NonEmptyStr, Sha256Hex, UtcDatetime

NETWORK_FAILURE_STATUS = 0
"""`status` of an entry that records a request that failed without an HTTP response."""


class IndexEntry(FrozenModel):
    """One recorded response (or recorded network failure, with status 0)."""

    request_key: Sha256Hex
    provider: NonEmptyStr
    method: NonEmptyStr
    url: NonEmptyStr
    final_url: NonEmptyStr
    status: Annotated[int, Field(ge=0, le=599)]
    fetched_at: UtcDatetime
    content_type: str = ""
    blob: Sha256Hex
    attempts: Annotated[int, Field(ge=1)] = 1
    error: str | None = None

    @property
    def entry_id(self) -> str:
        """SHA-256 of the canonical entry: the identity a run manifest pins."""
        return hash_canonical(self)

    @property
    def is_failure(self) -> bool:
        """True for a recorded network failure."""
        return self.status == NETWORK_FAILURE_STATUS

    def to_document(self) -> Document:
        """Return the `Document` for this response.

        Raises:
            StoreError: for a recorded network failure, which has no document.
        """
        if self.is_failure:
            raise StoreError(f"entry {self.entry_id} records a failure, not a response")
        return Document(
            doc_id=self.blob,
            request_key=self.request_key,
            url=self.url,
            final_url=self.final_url,
            status=self.status,
            fetched_at=self.fetched_at,
            content_type=self.content_type,
            blob=self.blob,
        )


class RequestIndex:
    """Thread-safe reader and appender for `index.jsonl`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._by_id: dict[str, IndexEntry] = {}
        self._by_key: dict[str, list[IndexEntry]] = {}
        self._torn_offset: int | None = None
        self._needs_newline = False
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        data = self.path.read_bytes()
        lines = data.split(b"\n")
        tail = lines.pop()  # empty when the file ends with a newline
        for number, raw in enumerate(lines, start=1):
            try:
                self._remember(IndexEntry.model_validate_json(raw))
            except ValidationError as exc:
                raise StoreError(f"{self.path.name}:{number}: corrupt index line") from exc
        if tail:
            try:
                self._remember(IndexEntry.model_validate_json(tail))
                self._needs_newline = True
            except ValidationError:
                # A write torn by a crash; it is cut off before the next append.
                self._torn_offset = len(data) - len(tail)

    def _remember(self, entry: IndexEntry) -> None:
        entry_id = entry.entry_id
        if entry_id in self._by_id:
            return
        self._by_id[entry_id] = entry
        self._by_key.setdefault(entry.request_key, []).append(entry)

    def append(self, entry: IndexEntry) -> str:
        """Append `entry` (unless an identical entry exists) and return its `entry_id`."""
        line = (canonical_dumps(entry) + "\n").encode("utf-8")
        with self._lock:
            entry_id = entry.entry_id
            if entry_id in self._by_id:
                return entry_id
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self._torn_offset is not None:
                with self.path.open("r+b") as handle:
                    handle.truncate(self._torn_offset)
                self._torn_offset = None
            prefix = b"\n" if self._needs_newline else b""
            with self.path.open("ab") as handle:
                handle.write(prefix + line)
                handle.flush()
                os.fsync(handle.fileno())
            self._needs_newline = False
            self._remember(entry)
            return entry_id

    def get(self, entry_id: str) -> IndexEntry | None:
        """Return the entry with `entry_id`, if any."""
        with self._lock:
            return self._by_id.get(entry_id)

    def latest(self, request_key: str) -> IndexEntry | None:
        """Return the most recent entry for `request_key` (ties broken by `entry_id`)."""
        with self._lock:
            entries = list(self._by_key.get(request_key, ()))
        if not entries:
            return None
        return max(entries, key=lambda entry: (entry.fetched_at, entry.entry_id))

    def entries(self) -> list[IndexEntry]:
        """Return all entries, sorted by `(fetched_at, entry_id)`."""
        with self._lock:
            entries = list(self._by_id.values())
        return sorted(entries, key=lambda entry: (entry.fetched_at, entry.entry_id))

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_id)
