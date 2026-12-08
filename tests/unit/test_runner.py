"""Stage runner: ordering, fingerprints, memoisation, resume and manifests (section 16)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

from careerseer.canonical import write_jsonl
from careerseer.config import CareerSeerConfig
from careerseer.context import RunContext
from careerseer.errors import ExitCode, RunnerError
from careerseer.gateway import Gateway, HttpRequest
from careerseer.runner import Runner, Stage, StageContext, StageResult, stage_fingerprint
from careerseer.store import Store
from careerseer.store.manifest import read_manifest
from careerseer.testing import FakeClock, Reply, ScriptedTransport
from careerseer.testing.clock import DEFAULT_START
from careerseer.workspace import Workspace

Calls = list[str]


def _stages(calls: Calls, *, fail_in: str | None = None) -> list[Stage]:
    def make(name: str) -> Callable[[StageContext], StageResult | None]:
        def run(stage: StageContext) -> StageResult | None:
            calls.append(name)
            if name == fail_in:
                raise RuntimeError("boom")
            inputs = sorted(
                stage.input_path(dep, "out.jsonl").read_text(encoding="utf-8")
                for dep in stage.inputs
            )
            value = {"stage": name, "inputs": inputs, "draw": float(stage.run.rng(name).random())}
            write_jsonl(stage.output_path("out.jsonl"), [value])
            if name == "c":
                return StageResult(warnings=("thin data",))
            return None

        return run

    return [
        Stage("a", "01_a", "1", make("a"), uses_clock=False),
        Stage("b", "02_b", "1", make("b"), ("a",), ("scoring",)),
        Stage("c", "03_c", "1", make("c"), ("b",), uses_clock=False),
    ]


def _ctx(config: CareerSeerConfig, days: int = 0, run_id: str | None = None) -> RunContext:
    return RunContext.create(
        as_of=DEFAULT_START + timedelta(days=days), mode="offline", config=config, run_id=run_id
    )


def test_runs_stages_in_order_and_writes_manifest(
    workspace: Workspace, config: CareerSeerConfig
) -> None:
    calls: Calls = []
    ctx = _ctx(config)
    outcome = Runner(workspace, _stages(calls)).run(ctx)
    assert calls == ["a", "b", "c"]
    assert outcome.computed == ("a", "b", "c")
    assert outcome.exit_code == ExitCode.OK
    manifest = read_manifest(workspace.manifest_path(ctx.run_id))
    assert manifest == outcome.manifest
    assert list(manifest.artifact_hashes) == ["01_a/out.jsonl", "02_b/out.jsonl", "03_c/out.jsonl"]
    assert manifest.warnings == ("c: thin data",)
    assert manifest.status == "ok"
    assert manifest.config_hash == ctx.config_hash


def test_unchanged_stages_are_memoised_across_runs(
    workspace: Workspace, config: CareerSeerConfig
) -> None:
    calls: Calls = []
    runner = Runner(workspace, _stages(calls))
    first = runner.run(_ctx(config))
    calls.clear()
    second = runner.run(_ctx(config, days=1))
    # a and c ignore the run clock; b reads it, so b reruns and c's input is unchanged.
    assert calls == ["b"]
    assert second.reused == {"a": first.manifest.run_id, "c": first.manifest.run_id}
    assert second.manifest.artifact_hashes == first.manifest.artifact_hashes


def test_config_changes_invalidate_dependent_stages(
    workspace: Workspace, config: CareerSeerConfig
) -> None:
    calls: Calls = []
    runner = Runner(workspace, _stages(calls))
    runner.run(_ctx(config))
    calls.clear()
    weights = dict(config.scoring.weights, skill=0.25, semantic=0.25)
    changed = config.model_copy(
        update={"scoring": config.scoring.model_copy(update={"weights": weights})}
    )
    runner.run(_ctx(changed))
    assert calls == ["b"]


def test_tampered_artifacts_are_not_reused(workspace: Workspace, config: CareerSeerConfig) -> None:
    calls: Calls = []
    runner = Runner(workspace, _stages(calls))
    first = runner.run(_ctx(config))
    (workspace.run_dir(first.manifest.run_id) / "01_a" / "out.jsonl").write_text("x", "utf-8")
    calls.clear()
    runner.run(_ctx(config, days=1))
    assert calls[0] == "a"


def test_from_and_to_stage(workspace: Workspace, config: CareerSeerConfig) -> None:
    calls: Calls = []
    runner = Runner(workspace, _stages(calls))
    with pytest.raises(RunnerError, match="no reusable result"):
        runner.run(_ctx(config), from_stage="b")
    calls.clear()
    partial = runner.run(_ctx(config, run_id="partial"), to_stage="a")
    assert calls == ["a"]
    assert list(partial.manifest.stage_fingerprints) == ["a"]
    calls.clear()
    runner.run(_ctx(config, run_id="forced"), from_stage="b")
    assert calls == ["b", "c"]
    with pytest.raises(RunnerError, match="comes after"):
        runner.run(_ctx(config), from_stage="c", to_stage="a")
    with pytest.raises(RunnerError, match="unknown stage"):
        runner.run(_ctx(config), to_stage="z")
    assert runner.stage_names == ("a", "b", "c")


def test_failed_run_writes_manifest_and_resumes(
    workspace: Workspace, config: CareerSeerConfig
) -> None:
    calls: Calls = []
    ctx = _ctx(config)
    with pytest.raises(RuntimeError, match="boom"):
        Runner(workspace, _stages(calls, fail_in="b")).run(ctx)
    failed = read_manifest(workspace.manifest_path(ctx.run_id))
    assert failed.status == "failed"
    assert list(failed.stage_fingerprints) == ["a"]
    assert failed.warnings == ("run failed: RuntimeError",)
    calls.clear()
    (workspace.run_dir(ctx.run_id) / "01_a" / "stray.txt").write_text("x", encoding="utf-8")
    resumed = Runner(workspace, _stages(calls)).run(ctx)
    assert calls == ["b", "c"]
    assert resumed.reused == {"a": ctx.run_id}
    assert not (workspace.run_dir(ctx.run_id) / "01_a" / "stray.txt").exists()
    assert resumed.manifest.status == "ok"


def test_failure_from_careerseer_error_is_described(
    workspace: Workspace, config: CareerSeerConfig
) -> None:
    def explode(stage: StageContext) -> None:
        raise RunnerError("bad input")

    ctx = _ctx(config)
    with pytest.raises(RunnerError):
        Runner(workspace, [Stage("a", "01_a", "1", explode)]).run(ctx)
    manifest = read_manifest(workspace.manifest_path(ctx.run_id))
    assert manifest.warnings == ("run failed: RunnerError: bad input",)


def test_degraded_stage_marks_the_run(workspace: Workspace, config: CareerSeerConfig) -> None:
    stage = Stage("a", "01_a", "1", lambda stage: StageResult(degraded=True))
    outcome = Runner(workspace, [stage]).run(_ctx(config))
    assert outcome.manifest.status == "degraded"
    assert outcome.exit_code == ExitCode.DEGRADED


def test_network_stages_get_the_gateway_and_are_not_memoised(
    workspace: Workspace, make_ctx: Callable[..., RunContext]
) -> None:
    url = "https://api.example.org/jobs"
    calls: Calls = []

    def research(stage: StageContext) -> None:
        calls.append("research")
        body = stage.require_gateway().fetch(HttpRequest(url=url, provider="board")).body
        stage.output_path("raw.txt").write_bytes(body)

    stages = [Stage("research", "01_research", "1", research, uses_network=True)]
    for _ in range(2):
        ctx = make_ctx("live")
        transport = ScriptedTransport().add(url, Reply(status=503))
        gateway = Gateway(
            ctx=ctx, store=Store.for_workspace(workspace), clock=FakeClock(), transport=transport
        )
        outcome = Runner(workspace, stages).run(ctx, gateway=gateway)
    assert calls == ["research", "research"]
    assert outcome.manifest.status == "degraded"
    assert outcome.manifest.warnings == ("provider board: failing: HTTP 503",)
    assert outcome.manifest.responses_used == gateway.responses_used
    with pytest.raises(RunnerError, match="needs the gateway"):
        Runner(workspace, stages).run(make_ctx("offline"))


def test_stage_graph_validation(workspace: Workspace) -> None:
    def noop(stage: StageContext) -> None:
        return None

    with pytest.raises(RunnerError, match="duplicate stage 'a'"):
        Runner(workspace, [Stage("a", "01_a", "1", noop), Stage("a", "02_a", "1", noop)])
    with pytest.raises(RunnerError, match="duplicate stage directory"):
        Runner(workspace, [Stage("a", "01_a", "1", noop), Stage("b", "01_a", "1", noop)])
    with pytest.raises(RunnerError, match="must come earlier"):
        Runner(workspace, [Stage("a", "01_a", "1", noop, ("b",)), Stage("b", "02_b", "1", noop)])
    for bad in [("A", "01_a", "1"), ("a", "a", "1"), ("a", "01_a", "")]:
        with pytest.raises(ValueError, match=r"invalid|version"):
            Stage(bad[0], bad[1], bad[2], noop)


def test_stage_context_guards(tmp_path: Path, make_ctx: Callable[..., RunContext]) -> None:
    stage = StageContext(run=make_ctx(), out_dir=tmp_path, inputs={"a": tmp_path / "a"})
    assert stage.input_path("a", "x.jsonl") == tmp_path / "a" / "x.jsonl"
    with pytest.raises(KeyError):
        stage.input_path("b", "x.jsonl")
    for bad in ["", "/abs", "../up", "a/../../b"]:
        with pytest.raises(ValueError, match="invalid artifact"):
            stage.output_path(bad)
    with pytest.raises(RuntimeError, match="gateway"):
        stage.require_gateway()


def test_fingerprint_covers_version_inputs_config_seed_and_clock(
    config: CareerSeerConfig,
) -> None:
    def noop(stage: StageContext) -> None:
        return None

    stage = Stage("b", "02_b", "1", noop, ("a",), ("scoring",))
    base = stage_fingerprint(stage, _ctx(config), {"01_a/x": "0" * 64})
    assert base == stage_fingerprint(stage, _ctx(config), {"01_a/x": "0" * 64})
    assert base != stage_fingerprint(stage, _ctx(config), {"01_a/x": "1" * 64})
    assert base != stage_fingerprint(stage, _ctx(config, days=1), {"01_a/x": "0" * 64})
    bumped = Stage("b", "02_b", "2", noop, ("a",), ("scoring",))
    assert base != stage_fingerprint(bumped, _ctx(config), {"01_a/x": "0" * 64})
    reseeded = config.model_copy(update={"seed": 4})
    assert base != stage_fingerprint(stage, _ctx(reseeded), {"01_a/x": "0" * 64})
    clockless = Stage("b", "02_b", "1", noop, ("a",), ("scoring",), uses_clock=False)
    assert stage_fingerprint(clockless, _ctx(config), {}) == stage_fingerprint(
        clockless, _ctx(config, days=3), {}
    )


def test_corrupt_manifests_are_skipped_when_memoising(
    workspace: Workspace, config: CareerSeerConfig
) -> None:
    calls: Calls = []
    runner = Runner(workspace, _stages(calls))
    runner.run(_ctx(config, run_id="good"))
    bad = workspace.run_dir("zzz-corrupt")
    bad.mkdir()
    (bad / "manifest.json").write_text("{", encoding="utf-8")
    calls.clear()
    outcome = runner.run(_ctx(config, run_id="next"))
    assert calls == []
    assert set(outcome.reused.values()) == {"good"}
    calls.clear()
    again = runner.run(_ctx(config, run_id="next"))
    assert calls == []
    assert again.manifest.artifact_hashes == outcome.manifest.artifact_hashes


def test_network_stages_are_reused_when_the_run_starts_after_them(
    workspace: Workspace, make_ctx: Callable[..., RunContext]
) -> None:
    url = "https://api.example.org/jobs"
    calls: Calls = []

    def research(stage: StageContext) -> None:
        calls.append("research")
        stage.output_path("raw.txt").write_bytes(
            stage.require_gateway().fetch(HttpRequest(url=url, provider="board")).body
        )

    def parse(stage: StageContext) -> None:
        calls.append("parse")
        text = stage.input_path("research", "raw.txt").read_text(encoding="utf-8")
        stage.output_path("parsed.txt").write_text(text.upper(), encoding="utf-8")

    stages = [
        Stage("research", "01_research", "1", research, uses_network=True),
        Stage("parse", "02_parse", "1", parse, ("research",)),
    ]
    ctx = make_ctx("live")
    transport = ScriptedTransport().add(url, Reply(body=b"jobs"))
    gateway = Gateway(
        ctx=ctx, store=Store.for_workspace(workspace), clock=FakeClock(), transport=transport
    )
    Runner(workspace, stages).run(ctx, gateway=gateway)
    calls.clear()
    rerun = Runner(workspace, stages).run(make_ctx("live", run_id="rerun"), from_stage="parse")
    assert calls == ["parse"]
    assert rerun.reused == {"research": ctx.run_id}
