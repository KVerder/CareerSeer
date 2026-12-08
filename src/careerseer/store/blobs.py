"""Content-addressed blob store (design section 16).

A blob's name is the SHA-256 of its uncompressed bytes; it is stored gzip-compressed with
`mtime=0` at `blobs/ab/cdef….gz`. Reads verify the hash, so a corrupt blob is never served.
Compressed bytes may differ between zlib builds; identity is always the uncompressed hash.
"""

from __future__ import annotations

import gzip
import zlib
from pathlib import Path

from careerseer.errors import StoreError
from careerseer.fsutil import atomic_write_bytes
from careerseer.hashing import is_sha256_hex, sha256_bytes

_SUFFIX = ".gz"


class BlobStore:
    """Immutable, deduplicated storage for response bodies."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path_for(self, digest: str) -> Path:
        """Return where the blob `digest` lives (whether or not it exists)."""
        if not is_sha256_hex(digest):
            raise ValueError(f"not a SHA-256 digest: {digest!r}")
        return self.root / digest[:2] / f"{digest[2:]}{_SUFFIX}"

    def has(self, digest: str) -> bool:
        """Return True if the blob is stored."""
        return self.path_for(digest).is_file()

    def put(self, data: bytes) -> str:
        """Store `data` (if new) and return its SHA-256."""
        digest = sha256_bytes(data)
        path = self.path_for(digest)
        if path.is_file():
            return digest
        try:
            atomic_write_bytes(path, gzip.compress(data, compresslevel=9, mtime=0))
        except PermissionError:
            # Windows refuses to replace a file another thread is reading; same content.
            if not path.is_file():
                raise
        return digest

    def get(self, digest: str) -> bytes:
        """Return the bytes of blob `digest`.

        Raises:
            StoreError: if the blob is missing, unreadable, or does not match its hash.
        """
        path = self.path_for(digest)
        try:
            data = gzip.decompress(path.read_bytes())
        except FileNotFoundError as exc:
            raise StoreError(f"blob {digest} is missing from the store") from exc
        except (OSError, EOFError, zlib.error) as exc:
            raise StoreError(f"blob {digest} is unreadable: {exc}") from exc
        if sha256_bytes(data) != digest:
            raise StoreError(f"blob {digest} is corrupt: its content hash does not match")
        return data

    def digests(self) -> list[str]:
        """Return every stored digest, sorted."""
        if not self.root.is_dir():
            return []
        found = (
            path.parent.name + path.name.removesuffix(_SUFFIX)
            for path in self.root.glob(f"??/*{_SUFFIX}")
        )
        return sorted(name for name in found if is_sha256_hex(name))
