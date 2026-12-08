"""Pre-commit hook: keep personal data and machine paths out of the repository.

Design section 19: the workspace is git-ignored, and a hook blocks files under `profile/` and
common secret patterns. This guard checks the files it is given for
- personal-data paths: `profile/`, `careerseer-data/`, `.env` files, LinkedIn exports,
  contact lists, and keyword locks outside `examples/`;
- machine-specific absolute paths (user home folders, synced folders) and private keys.

A line containing `privacy-guard: allow` is skipped. Usage:
`python -m careerseer.devtools.privacy_guard FILE...` (exit 1 when anything is found).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

ALLOW_MARKER = "privacy-guard: allow"
_MAX_BYTES = 2_000_000

_CONTENT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Windows user folder", re.compile(r"\b[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s]+", re.I)),
    ("macOS user folder", re.compile(r"(?<![\w.])/Users/[A-Za-z0-9._-]+/")),
    ("Linux home folder", re.compile(r"(?<![\w.])/home/[A-Za-z0-9._-]+/")),
    ("synced-folder path", re.compile(r"OneDrive[\\/]|Dropbox[\\/]|iCloud Drive[\\/]", re.I)),
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
)


def path_problem(path: str) -> str | None:
    """Return why `path` (repository-relative) must not be committed, or None."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    name = parts[-1] if parts else ""
    lowered = name.lower()
    if parts and parts[0] == "profile":
        return "personal profile folder"
    if "careerseer-data" in parts:
        return "CareerSeer workspace (personal data)"
    if lowered == ".env" or (lowered.startswith(".env.") and lowered != ".env.example"):
        return "environment file (secrets)"
    if lowered == "connections.csv" or (
        lowered.startswith("contacts") and lowered.endswith(".csv")
    ):
        return "contacts export (personal data)"
    if lowered.endswith(".lock.yaml") and "examples" not in parts:
        return "keyword lock (personal data); only examples/ may hold one"
    return None


def content_problems(text: str) -> list[str]:
    """Return `line N: reason` for each line of `text` that looks private."""
    problems: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        problems.extend(
            f"line {number}: {label}" for label, rule in _CONTENT_RULES if rule.search(line)
        )
    return problems


def check_file(path: Path, display: str) -> list[str]:
    """Return every problem with one file."""
    problems: list[str] = []
    reason = path_problem(display)
    if reason is not None:
        problems.append(f"{display}: {reason}")
    if path.is_file() and path.stat().st_size <= _MAX_BYTES:
        data = path.read_bytes()
        if b"\0" not in data[:8192]:
            text = data.decode("utf-8", errors="replace")
            problems.extend(f"{display}: {problem}" for problem in content_problems(text))
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    """Check each file named in `argv`; print problems; return 1 if there are any."""
    files = list(sys.argv[1:] if argv is None else argv)
    problems = [problem for name in files for problem in check_file(Path(name), name)]
    for problem in problems:
        sys.stdout.write(problem + "\n")
    if problems:
        sys.stdout.write("privacy guard: remove personal data or machine paths before committing\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
