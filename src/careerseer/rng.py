"""Namespaced, seeded random number generators (design section 15).

Randomness comes only from `RunContext.rng(namespace)`: a PCG64 generator seeded from the
configured seed plus a hash of the namespace. Namespaces are independent, so adding a random
draw in one place never changes the stream another place sees.
"""

from __future__ import annotations

import hashlib

import numpy as np

Rng = np.random.Generator
"""The generator type handed out by `RunContext.rng`."""

_WORDS = 8


def namespace_words(namespace: str) -> tuple[int, ...]:
    """Return the SHA-256 of `namespace` as eight 32-bit words."""
    if not namespace:
        raise ValueError("an RNG namespace must be a non-empty string")
    digest = hashlib.sha256(namespace.encode("utf-8")).digest()
    return tuple(int.from_bytes(digest[i * 4 : i * 4 + 4], "big") for i in range(_WORDS))


def make_rng(seed: int, namespace: str) -> Rng:
    """Return a fresh PCG64 generator for `(seed, namespace)`.

    Every call returns a generator at the namespace's initial state. Derive sub-namespaces
    (for example `"gateway.retry/<request_key>"`) for independent streams.
    """
    if seed < 0:
        raise ValueError(f"seed must be non-negative, got {seed}")
    sequence = np.random.SeedSequence(entropy=seed, spawn_key=namespace_words(namespace))
    return np.random.Generator(np.random.PCG64(sequence))
