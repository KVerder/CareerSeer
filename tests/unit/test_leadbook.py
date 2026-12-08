"""C1.2 lead book writer and user-column reader tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import load_workbook  # type: ignore[import-untyped]

from careerseer.leadbook import SHEETS, read_user_columns, write_workbook


def test_writer_uses_contract_headers_sorting_and_rounding(tmp_path: Path) -> None:
    path = tmp_path / "CareerSeer-leads.xlsx"
    result = write_workbook(
        path,
        {
            "leads": [
                {"posting_id": "p2", "rank": 2, "x": 2.345, "final_score": 0.12345678},
                {"posting_id": "p1", "rank": 1, "x": 1.236, "final_score": 0.98765432},
            ],
            "edges": [{"a": "p2", "b": "p1", "computed_strength": 0.5, "strength": 0.5}],
            "meta": {"run_id": "r1", "generated_at": "2026-12-08T00:00:00Z", "workspace_id": "w1"},
        },
    )
    assert not result.locked
    workbook = load_workbook(path, data_only=True)
    assert tuple(workbook.sheetnames) == (*[name for name, _ in SHEETS], "How to use")
    leads = workbook["Leads"]
    assert tuple(cell.value for cell in leads[1]) == SHEETS[0][1]
    assert leads.cell(2, 1).value == "p1"
    assert leads.cell(2, 20).value == 1.24
    assert leads.cell(2, 17).value == 0.987654
    assert leads.column_dimensions["A"].hidden
    assert workbook["Edges"].cell(2, 1).value == "p1"
    assert workbook["Edges"].cell(2, 2).value == "p2"
    assert workbook["Meta"].cell(2, 1).value == "generated_at"
    workbook.close()


def test_reader_returns_user_edits_for_each_posting(tmp_path: Path) -> None:
    path = tmp_path / "CareerSeer-leads.xlsx"
    write_workbook(
        path,
        {
            "leads": [
                {
                    "posting_id": "p1",
                    "rank": 1,
                    "my_score": 0.8,
                    "my_status": "applied",
                    "notes": "keep",
                }
            ]
        },
    )
    edits = read_user_columns(path)
    assert edits == [
        {"kind": "rescore", "posting_id": "p1", "score": 0.8},
        {"kind": "status", "posting_id": "p1", "status": "applied"},
        {"kind": "notes", "posting_id": "p1", "notes": "keep"},
    ]


def test_writer_reports_locked_target_without_replacing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "CareerSeer-leads.xlsx"
    path.write_bytes(b"existing")

    def locked_replace(self: Path, target: str | Path) -> Path:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "replace", locked_replace)
    result = write_workbook(path, {"leads": []})
    assert result.locked
    assert path.read_bytes() == b"existing"
