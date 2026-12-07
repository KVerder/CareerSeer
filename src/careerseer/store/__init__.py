"""Storage: content-addressed blobs, the append-only request index, run manifests."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from careerseer.store.blobs import BlobStore
from careerseer.store.index import IndexEntry, RequestIndex
from careerseer.workspace import Workspace

__all__ = ["BlobStore", "IndexEntry", "RequestIndex", "Store", "StoreStats"]


@dataclass(frozen=True, slots=True)
class StoreStats:
    """Counts for `careerseer status`."""

    blobs: int
    index_entries: int


class Store:
    """The response store under `<workspace>/store`."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.blobs = BlobStore(root / "blobs")
        self.index = RequestIndex(root / "index.jsonl")

    @classmethod
    def for_workspace(cls, workspace: Workspace) -> Store:
        """Open the store of `workspace`."""
        return cls(workspace.store)

    def record(self, entry: IndexEntry, body: bytes) -> str:
        """Store `body` and append `entry` (whose `blob` must be the body's hash).

        Returns:
            The entry's `entry_id`.
        """
        digest = self.blobs.put(body)
        if digest != entry.blob:
            raise ValueError("entry.blob must be the SHA-256 of the body")
        return self.index.append(entry)

    def read(self, entry: IndexEntry) -> bytes:
        """Return the body recorded by `entry`."""
        return self.blobs.get(entry.blob)

    def stats(self) -> StoreStats:
        """Return blob and index-entry counts."""
        return StoreStats(blobs=len(self.blobs.digests()), index_entries=len(self.index))
