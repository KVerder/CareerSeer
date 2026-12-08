"""SHA-256 helpers for content addressing and artifact hashing (design sections 7 and 16)."""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

_CHUNK = 1 << 20
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def sha256_bytes(data: bytes) -> str:
    """Return the lower-case hex SHA-256 of `data`."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Return the hex SHA-256 of `text` encoded as UTF-8."""
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file's bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha256_hex(value: str) -> bool:
    """Return True if `value` is a 64-character lower-case hex digest."""
    return SHA256_HEX.fullmatch(value) is not None


def base32_digest(text: str, length: int) -> str:
    """Return the first `length` characters of lower-case base32(sha256(text)).

    Base32 is RFC 4648 without padding, lower-cased for readability in file names and URLs.
    """
    if not 1 <= length <= 52:
        raise ValueError(f"length must be between 1 and 52, got {length}")
    raw = hashlib.sha256(text.encode("utf-8")).digest()
    return base64.b32encode(raw).decode("ascii").lower()[:length]


def hash_tree(root: Path) -> dict[str, str]:
    """Return `{relative POSIX path: sha256}` for every file under `root`, sorted by path."""
    hashes = {
        path.relative_to(root).as_posix(): sha256_file(path)
        for path in root.rglob("*")
        if path.is_file()
    }
    return dict(sorted(hashes.items()))
