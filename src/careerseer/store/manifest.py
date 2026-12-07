"""Run manifests: write, read and list (design section 16)."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from careerseer.canonical import write_json
from careerseer.errors import StoreError
from careerseer.models import RunManifest
from careerseer.workspace import Workspace


def write_manifest(path: Path, manifest: RunManifest) -> str:
    """Write `manifest` as indented canonical JSON and return the file's SHA-256."""
    return write_json(path, manifest)


def read_manifest(path: Path) -> RunManifest:
    """Read and validate a manifest.

    Raises:
        StoreError: if the file is missing or invalid.
    """
    try:
        return RunManifest.model_validate_json(path.read_bytes())
    except FileNotFoundError as exc:
        raise StoreError(f"manifest not found: {path}") from exc
    except ValidationError as exc:
        raise StoreError(f"invalid manifest {path}: {exc.error_count()} errors") from exc


def load_manifests(workspace: Workspace) -> list[RunManifest]:
    """Return every run manifest in the workspace, sorted by run ID."""
    return [read_manifest(workspace.manifest_path(run_id)) for run_id in workspace.run_ids()]
