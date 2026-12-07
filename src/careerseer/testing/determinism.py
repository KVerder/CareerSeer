"""The determinism harness (design section 15).

Runs a pipeline repeatedly, in fresh processes with different hash seeds, and compares artifact
hashes. CI runs it on Ubuntu and Windows against the committed golden hashes, so an output
that differs by platform fails the build.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from careerseer.hashing import hash_tree


def diff_hashes(expected: Mapping[str, str], actual: Mapping[str, str]) -> list[str]:
    """Return human-readable differences between two `{path: hash}` maps, sorted."""
    problems = [f"missing: {path}" for path in sorted(set(expected) - set(actual))]
    problems += [f"unexpected: {path}" for path in sorted(set(actual) - set(expected))]
    problems += [
        f"changed: {path}"
        for path in sorted(set(expected) & set(actual))
        if expected[path] != actual[path]
    ]
    return problems


def diff_trees(first: Path, second: Path) -> list[str]:
    """Compare every file under two directories by hash."""
    return diff_hashes(hash_tree(first), hash_tree(second))


def run_module(
    module: str, args: Sequence[str], *, hash_seed: int, cwd: Path | None = None
) -> dict[str, Any]:
    """Run `python -m module args...` with `PYTHONHASHSEED=hash_seed`; parse its JSON stdout.

    Raises:
        AssertionError: if the process fails or prints anything but one JSON object.
    """
    env = {**os.environ, "PYTHONHASHSEED": str(hash_seed), "PYTHONUTF8": "1"}
    completed = subprocess.run(
        [sys.executable, "-m", module, *args],
        capture_output=True,
        check=False,
        cwd=cwd,
        encoding="utf-8",
        env=env,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"{module} exited with {completed.returncode}:\n{completed.stderr.strip()}"
        )
    result = json.loads(completed.stdout)
    if not isinstance(result, dict):
        raise AssertionError(f"{module} did not print a JSON object")
    return result


def assert_all_equal(results: Sequence[Mapping[str, Any]]) -> None:
    """Raise `AssertionError` naming the differences if `results` are not all equal."""
    if not results:
        return
    first = results[0]
    for index, other in enumerate(results[1:], start=1):
        if other != first:
            hashes = diff_hashes(first.get("artifact_hashes", {}), other.get("artifact_hashes", {}))
            raise AssertionError(f"run {index} differs from run 0: {hashes or 'manifest differs'}")
