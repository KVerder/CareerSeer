"""Contract tests for C4 workbook edits and append-only ledgers."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook  # type: ignore[import-untyped]

from careerseer import service
from careerseer.service import apply_edits, import_workbook_edits
from careerseer.view.server import WORKBOOK_FILENAME
from careerseer.workspace import Workspace
from tests.view.fixture_workbook import write_fixture


def test_apply_feedback_pin_and_edge_edits(workspace: Workspace) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    result = apply_edits(
        workspace,
        [
            {"kind": "rescore", "posting_id": "p_0000000000000001", "score": 0.95},
            {"kind": "status", "posting_id": "p_0000000000000001", "status": "applied"},
            {"kind": "notes", "posting_id": "p_0000000000000001", "notes": "review Friday"},
            {"kind": "pin", "posting_id": "p_0000000000000003", "x": 17.25, "y": 23.5},
            {
                "kind": "edge",
                "a": "p_0000000000000001",
                "b": "p_0000000000000002",
                "op": "set",
                "strength": 0.55,
            },
        ],
        source="view",
    )
    assert result.workbook_written
    assert not result.locked
    assert result.ledger_seqs["feedback"] == [1, 2, 3]
    assert result.ledger_seqs["edges"] == [1]
    assert result.ledger_seqs["layout"]
    assert ("p_0000000000000001", -0.042) in result.adjusted
    assert result.moved
    workbook = load_workbook(workspace.leads / WORKBOOK_FILENAME, read_only=True, data_only=True)
    leads = workbook["Leads"]
    row = next(row for row in range(2, 62) if leads.cell(row, 1).value == "p_0000000000000001")
    assert leads.cell(row, 23).value == 0.95
    assert leads.cell(row, 24).value == "applied"
    assert leads.cell(row, 25).value == "review Friday"
    assert leads.cell(4, 22).value is True
    assert leads.cell(4, 20).value == 17.25
    workbook.close()
    feedback = [
        json.loads(line)
        for line in (workspace.ledgers / "feedback.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [item["seq"] for item in feedback] == [1, 2, 3]


def test_inverse_edge_edit_restores_positions(workspace: Workspace) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    path = workspace.leads / WORKBOOK_FILENAME
    before_book = load_workbook(path, read_only=True, data_only=True)
    before = {
        before_book["Leads"].cell(row, 1).value: (
            before_book["Leads"].cell(row, 20).value,
            before_book["Leads"].cell(row, 21).value,
        )
        for row in range(2, 62)
    }
    before_book.close()
    edge = {
        "a": "p_0000000000000001",
        "b": "p_0000000000000002",
    }
    apply_edits(workspace, [{"kind": "edge", **edge, "op": "set", "strength": 0.55}], source="view")
    inverse = apply_edits(
        workspace, [{"kind": "edge", **edge, "op": "set", "strength": 0.91}], source="view"
    )
    after_book = load_workbook(path, read_only=True, data_only=True)
    after = {
        after_book["Leads"].cell(row, 1).value: (
            after_book["Leads"].cell(row, 20).value,
            after_book["Leads"].cell(row, 21).value,
        )
        for row in range(2, 62)
    }
    after_book.close()
    assert after == before
    assert inverse.moved


def test_excel_user_column_changes_are_imported(tmp_path: Path) -> None:
    workspace = Workspace.at(tmp_path / "workspace")
    workspace.ensure()
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    workbook = load_workbook(path)
    leads = workbook["Leads"]
    leads.cell(2, 23, 0.73)
    leads.cell(2, 25, "Changed in Excel")
    workbook.save(path)
    workbook.close()

    result = import_workbook_edits(workspace)
    assert result is not None
    assert result.workbook_written
    rows = [
        json.loads(line)
        for line in (workspace.ledgers / "feedback.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [(row["field"], row["value"]) for row in rows] == [
        ("my_score", 0.73),
        ("notes", "Changed in Excel"),
    ]
    assert all(row["source"] == "excel" for row in rows)


def test_locked_workbook_replays_ledger_projection_after_unlock(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    initial = load_workbook(path, read_only=True, data_only=True)
    initial_score = initial["Leads"].cell(2, 23).value
    initial.close()

    replace = Path.replace

    def locked_replace(source: Path, target: str | Path) -> Path:
        raise PermissionError("workbook held open in Excel")

    monkeypatch.setattr(Path, "replace", locked_replace)
    result = apply_edits(
        workspace,
        [{"kind": "rescore", "posting_id": "p_0000000000000001", "score": 0.91}],
        source="view",
    )
    assert result.locked
    assert not result.workbook_written
    marker = workspace.ledgers / service._PENDING_WORKBOOK
    assert marker.is_file()
    ledger = workspace.ledgers / "feedback.jsonl"
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == 1
    stale = load_workbook(path, read_only=True, data_only=True)
    assert stale["Leads"].cell(2, 23).value == initial_score
    stale.close()

    monkeypatch.setattr(Path, "replace", replace)
    retry = import_workbook_edits(workspace)
    assert retry is None
    assert not marker.exists()
    projected = load_workbook(path, read_only=True, data_only=True)
    assert projected["Leads"].cell(2, 23).value == 0.91
    projected.close()
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == 1


def test_rescore_updates_propagated_neighbors_and_breakdown(workspace: Workspace) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    result = apply_edits(
        workspace,
        [{"kind": "rescore", "posting_id": "p_0000000000000001", "score": 0.99}],
        source="view",
    )
    assert any(posting_id != "p_0000000000000001" for posting_id, _ in result.adjusted)
    workbook = load_workbook(workspace.leads / WORKBOOK_FILENAME, read_only=True, data_only=True)
    breakdown = workbook["Breakdown"]
    kinds = [breakdown.cell(row, 2).value for row in range(2, breakdown.max_row + 1)]
    assert "propagation" in kinds
    workbook.close()


def test_concurrent_edits_allocate_unique_ledger_sequences(workspace: Workspace) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    edits = [
        [{"kind": "notes", "posting_id": f"p_{index:016x}", "notes": f"note-{index}"}]
        for index in (1, 2)
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: apply_edits(workspace, item, source="view"), edits))
    seqs = [seq for result in results for seq in result.ledger_seqs["feedback"]]
    assert sorted(seqs) == [1, 2]
    events = [
        json.loads(line)
        for line in (workspace.ledgers / "feedback.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(event["seq"] for event in events) == [1, 2]


def test_edge_layout_uses_score_derived_radii(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    seen: dict[str, float] = {}

    def capture(
        nodes: list[Any],
        edges: object,
        *,
        positions: dict[str, Any],
        pins: object,
        changed: object,
        params: object,
        seed: object,
    ) -> dict[str, Any]:
        del edges, pins, changed, params, seed
        seen.update({node.id: node.radius for node in nodes})
        return positions

    monkeypatch.setattr(service, "relax_local", capture)
    initial = load_workbook(workspace.leads / WORKBOOK_FILENAME, read_only=True, data_only=True)
    score = initial["Leads"].cell(2, 17).value
    initial.close()
    apply_edits(
        workspace,
        [
            {
                "kind": "edge",
                "a": "p_0000000000000001",
                "b": "p_0000000000000002",
                "op": "set",
                "strength": 0.6,
            }
        ],
        source="view",
    )
    assert seen["p_0000000000000001"] == pytest.approx(4 + 10 * float(score) ** 0.5)
