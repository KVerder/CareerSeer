"""The determinism contract (design section 15).

The demo pipeline is recorded once, then replayed offline:
- twice in-process, in separate workspaces;
- in fresh interpreters with different hash seeds;
- against golden hashes committed to the repository, which CI checks on Ubuntu and Windows.

When a change legitimately alters the demo's outputs (or the package version, which the
manifest records), regenerate `tests/golden/demo_replay.json` and review the diff.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from careerseer.canonical import pretty_dumps
from careerseer.errors import OfflineCacheMissError
from careerseer.testing.demo import main as demo_main
from careerseer.testing.demo import record, replay, summary
from careerseer.testing.determinism import (
    assert_all_equal,
    diff_hashes,
    diff_trees,
    run_module,
)

GOLDEN = Path(__file__).parent.parent / "golden" / "demo_replay.json"


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("recorded") / "ws"
    assert record(root).status == "ok"
    return root


def _copy_store(recorded: Path, target: Path) -> Path:
    shutil.copytree(recorded / "store", target / "store")
    return target


def test_live_and_offline_runs_produce_identical_artifacts(recorded: Path, tmp_path: Path) -> None:
    live_dir = next((recorded / "runs").glob("*-live-*"))
    workspace = _copy_store(recorded, tmp_path / "replay")
    offline = replay(workspace)
    offline_dir = workspace / "runs" / offline.run_id
    assert diff_trees(live_dir / "01_research", offline_dir / "01_research") == []
    assert diff_trees(live_dir / "03_score", offline_dir / "03_score") == []


def test_two_replays_are_byte_identical(recorded: Path, tmp_path: Path) -> None:
    first = replay(_copy_store(recorded, tmp_path / "a"))
    second = replay(_copy_store(recorded, tmp_path / "b"))
    assert summary(first) == summary(second)
    assert diff_trees(tmp_path / "a" / "runs", tmp_path / "b" / "runs") == []


def test_pinned_replay_matches_latest_replay(recorded: Path, tmp_path: Path) -> None:
    live_manifest = next((recorded / "runs").glob("*-live-*")) / "manifest.json"
    pins = json.loads(live_manifest.read_text(encoding="utf-8"))["responses_used"]
    pinned = replay(_copy_store(recorded, tmp_path / "pinned"), pins)
    latest = replay(_copy_store(recorded, tmp_path / "latest"))
    assert summary(pinned) == summary(latest)


def test_replay_without_recorded_responses_is_a_cache_miss(tmp_path: Path) -> None:
    with pytest.raises(OfflineCacheMissError):
        replay(tmp_path / "empty")


def test_replay_matches_golden_hashes(recorded: Path, tmp_path: Path) -> None:
    result = summary(replay(_copy_store(recorded, tmp_path / "golden")))
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert diff_hashes(expected["artifact_hashes"], result["artifact_hashes"]) == []
    assert pretty_dumps(result) == GOLDEN.read_text(encoding="utf-8")


@pytest.mark.slow
def test_replays_in_fresh_interpreters_with_different_hash_seeds(
    recorded: Path, tmp_path: Path
) -> None:
    results = []
    for seed in (0, 1, 4242):
        workspace = _copy_store(recorded, tmp_path / f"seed-{seed}")
        results.append(
            run_module("careerseer.testing.demo", ["replay", str(workspace)], hash_seed=seed)
        )
    assert_all_equal(results)
    assert results[0] == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_harness_reports_differences() -> None:
    assert diff_hashes({"a": "1", "b": "2"}, {"b": "3", "c": "4"}) == [
        "missing: a",
        "unexpected: c",
        "changed: b",
    ]
    assert_all_equal([])
    with pytest.raises(AssertionError, match="changed: x"):
        assert_all_equal([{"artifact_hashes": {"x": "1"}}, {"artifact_hashes": {"x": "2"}}])
    with pytest.raises(AssertionError, match="manifest differs"):
        assert_all_equal([{"manifest_sha256": "1"}, {"manifest_sha256": "2"}])


def test_run_module_reports_failures(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="exited with 2"):
        run_module("careerseer.testing.demo", ["bogus"], hash_seed=0)


def test_demo_main(recorded: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert demo_main(["bogus"]) == 2
    workspace = _copy_store(recorded, tmp_path / "main")
    assert demo_main(["replay", str(workspace)]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(GOLDEN.read_text(encoding="utf-8"))
