"""The workspace layout (design section 16).

```
careerseer-data/
├── profile/   ledgers/   leads/
├── store/     blobs/, index.jsonl, reference/
└── runs/<run_id>/manifest.json and one directory per stage
```
The workspace holds personal data. It is git-ignored, and `init` drops a `.gitignore` inside
it as well.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from careerseer.config import LoadedConfig

MANIFEST_NAME = "manifest.json"


@dataclass(frozen=True, slots=True)
class Workspace:
    """Paths inside one workspace directory."""

    root: Path
    leads: Path

    @classmethod
    def at(cls, root: Path, leads: Path | None = None) -> Workspace:
        """Return the workspace at `root`; the lead book defaults to `root/leads`."""
        return cls(root=root, leads=leads if leads is not None else root / "leads")

    @classmethod
    def from_config(cls, loaded: LoadedConfig) -> Workspace:
        """Return the workspace a loaded configuration points at."""
        return cls(root=loaded.workspace_dir, leads=loaded.leads_dir)

    @property
    def profile(self) -> Path:
        """CV, preferences, keyword lock, watchlist, overrides and labels."""
        return self.root / "profile"

    @property
    def ledgers(self) -> Path:
        """Append-only ledgers: leads, feedback and edges (design section 14.2)."""
        return self.root / "ledgers"

    @property
    def store(self) -> Path:
        """The content-addressed response store."""
        return self.root / "store"

    @property
    def runs(self) -> Path:
        """One directory per run."""
        return self.root / "runs"

    def run_dir(self, run_id: str) -> Path:
        """The directory of run `run_id`."""
        if not run_id or "/" in run_id or "\\" in run_id or run_id in {".", ".."}:
            raise ValueError(f"invalid run id {run_id!r}")
        return self.runs / run_id

    def manifest_path(self, run_id: str) -> Path:
        """The manifest of run `run_id`."""
        return self.run_dir(run_id) / MANIFEST_NAME

    def run_ids(self) -> list[str]:
        """IDs of runs that have a manifest, sorted ascending."""
        if not self.runs.is_dir():
            return []
        return sorted(path.name for path in self.runs.iterdir() if (path / MANIFEST_NAME).is_file())

    def ensure(self) -> None:
        """Create the directory skeleton (idempotent)."""
        for path in (self.profile, self.ledgers, self.leads, self.store, self.runs):
            path.mkdir(parents=True, exist_ok=True)
