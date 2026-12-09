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


def _set_user_cells(path: Path, cells: dict[tuple[int, int], object]) -> None:
    workbook = load_workbook(path)
    for (row, column), value in cells.items():
        workbook["Leads"].cell(row, column).value = value
    workbook.save(path)
    workbook.close()


def _feedback_rows(workspace: Workspace, *, skip: str | None = None) -> list[dict[str, Any]]:
    path = workspace.ledgers / "feedback.jsonl"
    if not path.is_file():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return [row for row in rows if row["posting_id"] != skip]


# Fixture row 2 already carries user values (score 0.82, a note); the first import records them.
_FIXTURE_RATED = "p_0000000000000001"


def test_one_invalid_excel_cell_does_not_block_the_other_edits(tmp_path: Path) -> None:
    workspace = Workspace.at(tmp_path / "workspace")
    workspace.ensure()
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    # Row 3: score out of range and an unknown status; row 4: a valid score.
    _set_user_cells(path, {(3, 23): 7, (3, 24): "maybe", (4, 23): 0.4})

    result = import_workbook_edits(workspace)

    assert result is not None
    assert [
        (row["field"], row["value"]) for row in _feedback_rows(workspace, skip=_FIXTURE_RATED)
    ] == [("my_score", 0.4)]


def test_excel_status_is_normalised_and_numeric_notes_become_text(tmp_path: Path) -> None:
    workspace = Workspace.at(tmp_path / "workspace")
    workspace.ensure()
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    _set_user_cells(path, {(3, 24): " Not for me ", (3, 25): 42})

    assert import_workbook_edits(workspace) is not None

    assert [
        (row["field"], row["value"]) for row in _feedback_rows(workspace, skip=_FIXTURE_RATED)
    ] == [
        ("my_status", "not_for_me"),
        ("notes", "42"),
    ]


def test_clearing_notes_in_excel_is_imported_once(tmp_path: Path) -> None:
    workspace = Workspace.at(tmp_path / "workspace")
    workspace.ensure()
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    _set_user_cells(path, {(3, 25): "Call the recruiter"})
    assert import_workbook_edits(workspace) is not None

    _set_user_cells(path, {(3, 25): None})
    cleared = import_workbook_edits(workspace)

    assert cleared is not None
    assert [
        (row["field"], row["value"]) for row in _feedback_rows(workspace, skip=_FIXTURE_RATED)
    ] == [
        ("notes", "Call the recruiter"),
        ("notes", ""),
    ]
    # The cleared cell now matches the ledger, so the next poll finds nothing to import.
    assert import_workbook_edits(workspace) is None


def test_blank_lines_in_the_feedback_ledger_are_ignored(tmp_path: Path) -> None:
    workspace = Workspace.at(tmp_path / "workspace")
    workspace.ensure()
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    _set_user_cells(path, {(3, 23): 0.6})
    assert import_workbook_edits(workspace) is not None
    with (workspace.ledgers / "feedback.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("\n\n")

    assert import_workbook_edits(workspace) is None


def test_unknown_posting_is_rejected_without_writing_ledgers(workspace: Workspace) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)

    with pytest.raises(ValueError, match="unknown posting_id"):
        apply_edits(
            workspace,
            [{"kind": "rescore", "posting_id": "p_missing", "score": 0.5}],
            source="view",
        )

    assert _feedback_rows(workspace) == []


def _lead_row(path: Path, posting_id: str) -> dict[str, Any]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(workbook["Leads"].iter_rows(values_only=True))
    finally:
        workbook.close()
    header = [str(value) for value in rows[0]]
    for values in rows[1:]:
        row = dict(zip(header, values, strict=False))
        if row["posting_id"] == posting_id:
            return row
    raise AssertionError(posting_id)


def _edge_row(path: Path, a: str, b: str) -> dict[str, Any]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(workbook["Edges"].iter_rows(values_only=True))
    finally:
        workbook.close()
    header = [str(value) for value in rows[0]]
    for values in rows[1:]:
        row = dict(zip(header, values, strict=False))
        if (row["a"], row["b"]) == (a, b):
            return row
    raise AssertionError((a, b))


def test_clearing_score_and_status_from_the_view_empties_the_cells(workspace: Workspace) -> None:
    """openpyxl's cell(row, col, None) is a no-op; clearing must still clear."""
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    posting = "p_0000000000000001"
    assert _lead_row(path, posting)["my_score"] == 0.82

    apply_edits(
        workspace,
        [
            {"kind": "rescore", "posting_id": posting, "score": None},
            {"kind": "status", "posting_id": posting, "status": None},
        ],
        source="view",
    )

    row = _lead_row(path, posting)
    assert row["my_score"] is None
    assert row["my_status"] is None
    # No longer self-scored: the final score falls back to the base score plus propagation.
    assert row["final_score"] == pytest.approx(row["base_score"] + row["network_adjustment"])


def test_resetting_an_edge_clears_the_user_strength(workspace: Workspace) -> None:
    path = write_fixture(workspace.leads / WORKBOOK_FILENAME)
    a, b = "p_0000000000000001", "p_0000000000000002"
    apply_edits(
        workspace, [{"kind": "edge", "a": a, "b": b, "op": "set", "strength": 0.9}], source="view"
    )
    assert _edge_row(path, a, b)["my_strength"] == 0.9

    apply_edits(workspace, [{"kind": "edge", "a": a, "b": b, "op": "reset"}], source="view")

    edge = _edge_row(path, a, b)
    assert edge["my_strength"] is None
    assert edge["strength"] == edge["computed_strength"]
    assert edge["edited"] is False


def _sheet_values(path: Path, sheet: str) -> list[tuple[object, ...]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        return [tuple(row) for row in workbook[sheet].iter_rows(values_only=True)]
    finally:
        workbook.close()


_REPLAY_EDITS: list[dict[str, object]] = [
    {"kind": "rescore", "posting_id": "p_0000000000000001", "score": None},
    {"kind": "rescore", "posting_id": "p_0000000000000003", "score": 0.95},
    {"kind": "status", "posting_id": "p_0000000000000003", "status": "applied"},
    {"kind": "notes", "posting_id": "p_0000000000000003", "notes": "Recruiter call"},
    {
        "kind": "edge",
        "a": "p_0000000000000001",
        "b": "p_0000000000000002",
        "op": "set",
        "strength": 0.9,
    },
    {"kind": "edge", "a": "p_0000000000000001", "b": "p_0000000000000002", "op": "reset"},
    {
        "kind": "edge",
        "a": "p_0000000000000004",
        "b": "p_000000000000003b",
        "op": "add",
        "strength": 0.6,
    },
    {"kind": "edge", "a": "p_0000000000000002", "b": "p_0000000000000003", "op": "remove"},
    {"kind": "pin", "posting_id": "p_0000000000000005", "x": 12.5, "y": -3.25},
    {"kind": "pin", "posting_id": "p_0000000000000002", "x": None, "y": None},
]


def test_replay_after_unlock_matches_applying_the_edits_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ledgers are authoritative: projecting them later must give the same workbook."""
    direct = Workspace.at(tmp_path / "direct")
    replayed = Workspace.at(tmp_path / "replayed")
    for workspace in (direct, replayed):
        workspace.ensure()
        write_fixture(workspace.leads / WORKBOOK_FILENAME)

    for edit in _REPLAY_EDITS:
        apply_edits(direct, [edit], source="view", _timestamp="2026-12-09T08:00:00Z")

    replace = Path.replace

    def locked_replace(source: Path, target: str | Path) -> Path:
        raise PermissionError("workbook held open in Excel")

    monkeypatch.setattr(Path, "replace", locked_replace)
    for edit in _REPLAY_EDITS:
        result = apply_edits(replayed, [edit], source="view", _timestamp="2026-12-09T08:00:00Z")
        assert result.locked
    monkeypatch.setattr(Path, "replace", replace)
    assert import_workbook_edits(replayed) is None
    assert not service.workbook_sync_pending(replayed)

    for sheet in ("Leads", "Edges"):
        assert _sheet_values(replayed.leads / WORKBOOK_FILENAME, sheet) == _sheet_values(
            direct.leads / WORKBOOK_FILENAME, sheet
        ), sheet
