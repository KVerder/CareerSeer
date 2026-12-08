"""The stage runner: ordered execution, fingerprints, memoisation and manifests (section 16).

For each stage the runner computes a fingerprint. If an earlier run (or an earlier attempt of
this run) recorded the same fingerprint and its artifacts are intact, they are copied instead
of recomputed. Every run ends with a manifest, also when a stage fails, so a rerun resumes
from the stages that completed.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from careerseer import __version__
from careerseer.context import RunContext
from careerseer.errors import CareerSeerError, ExitCode, RunnerError, StoreError
from careerseer.gateway import Gateway
from careerseer.hashing import hash_tree, sha256_file
from careerseer.models import RunManifest, RunStatus
from careerseer.runner.fingerprint import stage_fingerprint
from careerseer.runner.stage import Stage, StageContext, StageResult
from careerseer.store.manifest import read_manifest, write_manifest
from careerseer.workspace import Workspace


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """The result of `Runner.run`."""

    manifest: RunManifest
    computed: tuple[str, ...]
    reused: Mapping[str, str] = field(default_factory=dict)

    @property
    def exit_code(self) -> ExitCode:
        """`OK` for an ok run, `DEGRADED` for a degraded one."""
        return ExitCode.DEGRADED if self.manifest.status == "degraded" else ExitCode.OK


@dataclass(slots=True)
class _Progress:
    fingerprints: dict[str, str] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    computed: list[str] = field(default_factory=list)
    reused: dict[str, str] = field(default_factory=dict)
    degraded: bool = False


class Runner:
    """Runs a fixed, ordered stage graph inside one workspace."""

    def __init__(self, workspace: Workspace, stages: Sequence[Stage]) -> None:
        self._workspace = workspace
        self._stages = tuple(stages)
        self._validate()

    def _validate(self) -> None:
        seen: set[str] = set()
        directories: set[str] = set()
        for stage in self._stages:
            if stage.name in seen:
                raise RunnerError(f"duplicate stage {stage.name!r}")
            if stage.directory in directories:
                raise RunnerError(f"duplicate stage directory {stage.directory!r}")
            missing = [dep for dep in stage.depends_on if dep not in seen]
            if missing:
                raise RunnerError(
                    f"stage {stage.name!r} depends on {', '.join(missing)}, which must come earlier"
                )
            seen.add(stage.name)
            directories.add(stage.directory)

    @property
    def stage_names(self) -> tuple[str, ...]:
        """Stage names in execution order."""
        return tuple(stage.name for stage in self._stages)

    def _index(self, name: str) -> int:
        try:
            return self.stage_names.index(name)
        except ValueError:
            raise RunnerError(
                f"unknown stage {name!r}; stages are: {', '.join(self.stage_names)}"
            ) from None

    def run(
        self,
        ctx: RunContext,
        *,
        gateway: Gateway | None = None,
        from_stage: str | None = None,
        to_stage: str | None = None,
        lock_hash: str | None = None,
    ) -> RunOutcome:
        """Run the stages from the first (or `from_stage`) to the last (or `to_stage`).

        Stages before `from_stage` must be reusable from an earlier run (network stages
        included); `from_stage` and later stages are recomputed. Without `from_stage`, every
        stage except network stages is memoised when possible.

        Raises:
            RunnerError: on an invalid stage range or a missing reusable result.
            CareerSeerError: whatever a stage raised (the manifest is written first).
        """
        start = self._index(from_stage) if from_stage is not None else 0
        stop = self._index(to_stage) if to_stage is not None else len(self._stages) - 1
        if start > stop:
            raise RunnerError(f"--from {from_stage} comes after --to {to_stage}")
        run_dir = self._workspace.run_dir(ctx.run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        progress = _Progress()
        status: RunStatus = "failed"
        try:
            for position, stage in enumerate(self._stages[: stop + 1]):
                self._run_stage(
                    stage,
                    ctx,
                    gateway,
                    progress,
                    reuse_only=position < start,
                    force=from_stage is not None and position >= start,
                )
            status = "degraded" if progress.degraded else "ok"
        except BaseException as exc:
            progress.warnings.append(f"run failed: {_describe(exc)}")
            raise
        finally:
            manifest = self._manifest(ctx, gateway, progress, status, lock_hash)
            write_manifest(self._workspace.manifest_path(ctx.run_id), manifest)
        return RunOutcome(
            manifest=manifest, computed=tuple(progress.computed), reused=dict(progress.reused)
        )

    def _run_stage(
        self,
        stage: Stage,
        ctx: RunContext,
        gateway: Gateway | None,
        progress: _Progress,
        *,
        reuse_only: bool,
        force: bool,
    ) -> None:
        inputs = self._inputs(stage, progress)
        fingerprint = stage_fingerprint(stage, ctx, inputs)
        out_dir = self._workspace.run_dir(ctx.run_id) / stage.directory
        memoisable = not force and (reuse_only or not stage.uses_network)
        source = self._find_memo(stage, fingerprint) if memoisable else None
        if source is not None:
            self._reuse(stage, source, ctx.run_id, out_dir)
            progress.reused[stage.name] = source.run_id
        elif reuse_only:
            raise RunnerError(f"stage {stage.name!r} has no reusable result; run it first")
        else:
            if stage.uses_network and gateway is None:
                raise RunnerError(f"stage {stage.name!r} needs the gateway")
            if out_dir.exists():
                shutil.rmtree(out_dir)
            out_dir.mkdir(parents=True)
            context = StageContext(
                run=ctx,
                out_dir=out_dir,
                inputs={dep: self._dir_of(dep, ctx.run_id) for dep in stage.depends_on},
                gateway=gateway if stage.uses_network else None,
            )
            result = stage.run(context) or StageResult()
            progress.warnings.extend(f"{stage.name}: {text}" for text in result.warnings)
            progress.degraded = progress.degraded or result.degraded
            progress.computed.append(stage.name)
        progress.fingerprints[stage.name] = fingerprint
        progress.artifacts.update(
            {f"{stage.directory}/{name}": digest for name, digest in hash_tree(out_dir).items()}
        )

    def _dir_of(self, stage_name: str, run_id: str) -> Path:
        stage = self._stages[self._index(stage_name)]
        return self._workspace.run_dir(run_id) / stage.directory

    def _inputs(self, stage: Stage, progress: _Progress) -> dict[str, str]:
        prefixes = tuple(f"{self._stages[self._index(dep)].directory}/" for dep in stage.depends_on)
        return {
            path: digest for path, digest in progress.artifacts.items() if path.startswith(prefixes)
        }

    def _find_memo(self, stage: Stage, fingerprint: str) -> RunManifest | None:
        for run_id in reversed(self._workspace.run_ids()):
            try:
                manifest = read_manifest(self._workspace.manifest_path(run_id))
            except StoreError:
                continue
            if manifest.stage_fingerprints.get(stage.name) != fingerprint:
                continue
            if self._artifacts_intact(stage, manifest):
                return manifest
        return None

    def _artifacts_intact(self, stage: Stage, manifest: RunManifest) -> bool:
        run_dir = self._workspace.run_dir(manifest.run_id)
        for path, digest in _stage_artifacts(stage, manifest).items():
            file = run_dir / path
            if not file.is_file() or sha256_file(file) != digest:
                return False
        return True

    def _reuse(self, stage: Stage, source: RunManifest, run_id: str, out_dir: Path) -> None:
        if source.run_id == run_id:
            extra = set(hash_tree(out_dir)) - {
                path.removeprefix(f"{stage.directory}/") for path in _stage_artifacts(stage, source)
            }
            for name in sorted(extra):
                (out_dir / name).unlink()
            return
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        source_dir = self._workspace.run_dir(source.run_id)
        for path in sorted(_stage_artifacts(stage, source)):
            target = self._workspace.run_dir(run_id) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_dir / path, target)

    def _manifest(
        self,
        ctx: RunContext,
        gateway: Gateway | None,
        progress: _Progress,
        status: RunStatus,
        lock_hash: str | None,
    ) -> RunManifest:
        warnings = list(progress.warnings)
        responses: dict[str, str] = {}
        if gateway is not None:
            degraded = gateway.degraded_providers()
            warnings.extend(f"provider {name}: {why}" for name, why in degraded.items())
            if degraded and status == "ok":
                status = "degraded"
            responses = gateway.responses_used
        return RunManifest(
            run_id=ctx.run_id,
            as_of=ctx.as_of,
            mode=ctx.mode,
            code_version=__version__,
            config_hash=ctx.config_hash,
            lock_hash=lock_hash,
            stage_fingerprints=dict(sorted(progress.fingerprints.items())),
            artifact_hashes=dict(sorted(progress.artifacts.items())),
            responses_used=responses,
            budget_spent=ctx.budget.spent(),
            status=status,
            warnings=tuple(warnings),
        )


def _stage_artifacts(stage: Stage, manifest: RunManifest) -> dict[str, str]:
    prefix = f"{stage.directory}/"
    return {
        path: digest for path, digest in manifest.artifact_hashes.items() if path.startswith(prefix)
    }


def _describe(exc: BaseException) -> str:
    if isinstance(exc, CareerSeerError):
        return f"{type(exc).__name__}: {exc}"
    return type(exc).__name__
