"""Deterministic C1.2 workbook projection and user-column reader."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict, cast

from openpyxl import Workbook, load_workbook  # type: ignore[import-untyped]
from openpyxl.styles import Alignment, Font, PatternFill  # type: ignore[import-untyped]

LEADS_HEADERS = (
    "posting_id",
    "new",
    "status",
    "first_seen",
    "last_seen",
    "title",
    "company",
    "company_id",
    "location",
    "remote",
    "url",
    "cluster_id",
    "cluster_name",
    "cluster_slot",
    "base_score",
    "network_adjustment",
    "final_score",
    "bridge_beta",
    "rank",
    "x",
    "y",
    "pinned",
    "my_score",
    "my_status",
    "notes",
)
EDGE_HEADERS = ("a", "b", "computed_strength", "my_strength", "strength", "kind", "edited")
CLUSTER_HEADERS = (
    "cluster_id",
    "name",
    "slot",
    "size",
    "median_final_score",
    "new_count",
    "remote_share",
    "top_companies",
)
BREAKDOWN_HEADERS = ("posting_id", "kind", "name", "value", "weight", "contribution", "detail")
COMPANY_HEADERS = ("company_id", "name", "open_roles", "best_final_score", "watchlist", "claims")
RUN_HEADERS = (
    "run_id",
    "as_of",
    "mode",
    "status",
    "new",
    "closed",
    "sources",
    "budget_spent",
    "parent_run_id",
)
META_HEADERS = ("key", "value")
SHEETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Leads", LEADS_HEADERS),
    ("Edges", EDGE_HEADERS),
    ("Clusters", CLUSTER_HEADERS),
    ("Breakdown", BREAKDOWN_HEADERS),
    ("Companies", COMPANY_HEADERS),
    ("Runs", RUN_HEADERS),
    ("Meta", META_HEADERS),
)
USER_COLUMNS = {"my_score": "rescore", "my_status": "status", "notes": "notes"}


class LeadBookModel(TypedDict, total=False):
    """Rows for C1.2 sheets, keyed by the exact contract headers."""

    leads: list[dict[str, object]]
    edges: list[dict[str, object]]
    clusters: list[dict[str, object]]
    breakdown: list[dict[str, object]]
    companies: list[dict[str, object]]
    runs: list[dict[str, object]]
    meta: dict[str, object]
    how_to_use: str


@dataclass(frozen=True, slots=True)
class WriteResult:
    """Outcome of writing a lead book without overwriting an Excel-locked file."""

    locked: bool


def write_workbook(path: Path, model: LeadBookModel) -> WriteResult:
    """Write exact C1.2 sheets in stable row order and atomically replace the target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    workbook.remove(workbook.active)
    try:
        rows_by_sheet = {
            "Leads": sorted(
                model.get("leads", []),
                key=lambda row: (
                    int(cast(int, row.get("rank", 0))),
                    str(row.get("posting_id", "")),
                ),
            ),
            "Edges": sorted(
                [
                    {
                        **row,
                        "a": min(str(row.get("a", "")), str(row.get("b", ""))),
                        "b": max(str(row.get("a", "")), str(row.get("b", ""))),
                    }
                    for row in model.get("edges", [])
                ],
                key=lambda row: (str(row.get("a", "")), str(row.get("b", ""))),
            ),
            "Clusters": sorted(
                model.get("clusters", []), key=lambda row: str(row.get("cluster_id", ""))
            ),
            "Breakdown": sorted(
                model.get("breakdown", []),
                key=lambda row: (
                    str(row.get("posting_id", "")),
                    str(row.get("kind", "")),
                    str(row.get("name", "")),
                ),
            ),
            "Companies": sorted(
                model.get("companies", []), key=lambda row: str(row.get("company_id", ""))
            ),
            "Runs": sorted(model.get("runs", []), key=lambda row: str(row.get("run_id", ""))),
        }
        for sheet_name, headers in SHEETS:
            sheet = workbook.create_sheet(sheet_name)
            _write_rows(sheet, headers, rows_by_sheet.get(sheet_name, []))
            _format_sheet(sheet, headers)
        meta_sheet = workbook["Meta"]
        metadata = {
            "generated_at": "",
            "run_id": "",
            "workspace_id": "",
            **model.get("meta", {}),
            "schema_version": 1,
        }
        for key, value in sorted(metadata.items()):
            meta_sheet.append([key, _cell_value("value", value)])
        how_to_use = workbook.create_sheet("How to use")
        how_to_use.cell(
            1,
            1,
            model.get("how_to_use", "Edit only the user columns: my_score, my_status, and notes."),
        )
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=f".{path.stem}-", suffix=path.suffix, dir=path.parent, delete=False
            ) as handle:
                temp_path = Path(handle.name)
            workbook.save(temp_path)
        finally:
            workbook.close()
        try:
            assert temp_path is not None
            temp_path.replace(path)
            return WriteResult(locked=False)
        except PermissionError:
            return WriteResult(locked=True)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
    finally:
        if workbook:
            workbook.close()


def read_user_columns(path: Path) -> list[dict[str, object]]:
    """Read user columns by posting ID as C4 edit-shaped dictionaries."""
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook["Leads"]
        header = next(sheet.iter_rows(min_row=1, max_row=1))
        columns = {str(cell.value): int(cell.column) for cell in header if cell.value is not None}
        required = {"posting_id", *USER_COLUMNS}
        if missing := required - columns.keys():
            raise ValueError(f"lead book missing user columns: {', '.join(sorted(missing))}")
        edits: list[dict[str, object]] = []
        for row in range(2, sheet.max_row + 1):
            posting_id = sheet.cell(row, columns["posting_id"]).value
            if not isinstance(posting_id, str) or not posting_id:
                continue
            for column, kind in USER_COLUMNS.items():
                value = sheet.cell(row, columns[column]).value
                if value == "":
                    value = None
                if kind == "notes" and value is None:
                    value = ""
                field = "score" if kind == "rescore" else "status" if kind == "status" else "notes"
                edits.append({"kind": kind, "posting_id": posting_id, field: value})
        return edits
    finally:
        workbook.close()


def _write_rows(sheet: Any, headers: tuple[str, ...], rows: list[dict[str, object]]) -> None:
    sheet.append(list(headers))
    for row in rows:
        values = [_cell_value(key, row.get(key)) for key in headers]
        sheet.append(values)


def _cell_value(key: str, value: object) -> object:
    if isinstance(value, float):
        digits = 2 if key in {"x", "y"} else 6
        return round(value, digits)
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, (tuple, list, dict)):
        return ", ".join(str(item) for item in value) if not isinstance(value, dict) else str(value)
    return str(value)


def _format_sheet(sheet: Any, headers: tuple[str, ...]) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="243746")
        cell.alignment = Alignment(vertical="center")
    for index, header in enumerate(headers, start=1):
        letter = sheet.cell(1, index).column_letter
        sheet.column_dimensions[letter].width = min(max(len(header) + 3, 12), 36)
    if "posting_id" in headers:
        sheet.column_dimensions[
            sheet.cell(1, headers.index("posting_id") + 1).column_letter
        ].hidden = True
    if "company_id" in headers:
        sheet.column_dimensions[
            sheet.cell(1, headers.index("company_id") + 1).column_letter
        ].hidden = True
