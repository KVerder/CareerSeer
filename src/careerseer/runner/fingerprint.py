"""Stage fingerprints (design section 16).

A fingerprint covers the stage's name and logic version, the hashes of the config sections it
reads, the hashes of its input artifacts, the seed, and the run clock if the stage reads it.
Two runs with the same fingerprint for a stage produce the same artifacts for it.
"""

from __future__ import annotations

from collections.abc import Mapping

from careerseer.canonical import hash_canonical
from careerseer.clock import isoformat_utc
from careerseer.context import RunContext
from careerseer.runner.stage import Stage

FINGERPRINT_VERSION = 1


def stage_fingerprint(stage: Stage, ctx: RunContext, input_hashes: Mapping[str, str]) -> str:
    """Return the fingerprint of `stage` for this run and these input artifacts."""
    payload = {
        "v": FINGERPRINT_VERSION,
        "stage": stage.name,
        "version": stage.version,
        "config": {
            section: ctx.config.section_hash(section) for section in sorted(stage.config_sections)
        },
        "inputs": dict(sorted(input_hashes.items())),
        "seed": ctx.seed,
        "as_of": isoformat_utc(ctx.as_of) if stage.uses_clock else None,
    }
    return hash_canonical(payload)
