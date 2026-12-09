"""Workbook-backed edit service and append-only feedback/edge/layout ledgers."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from openpyxl import load_workbook  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from careerseer.canonical import canonical_dumps
from careerseer.clock import isoformat_utc
from careerseer.errors import ConfigError
from careerseer.layout import LayoutEdge, LayoutNode, LayoutParams, Point, relax_local
from careerseer.system import SystemClock
from careerseer.workspace import Workspace

MyStatus = Literal["interested", "applied", "interviewing", "rejected", "not_for_me"]
EditSource = Literal["view", "cli", "excel"]


class _EditModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Rescore(_EditModel):
    """Set or clear a user's score for one posting."""

    kind: Literal["rescore"]
    posting_id: str
    score: Annotated[float, Field(ge=0, le=1)] | None


class SetStatus(_EditModel):
    """Set or clear a user's application status."""

    kind: Literal["status"]
    posting_id: str
    status: MyStatus | None


class SetNotes(_EditModel):
    """Replace a user's notes for one posting."""

    kind: Literal["notes"]
    posting_id: str
    notes: str


class EdgeEdit(_EditModel):
    """Change the user strength of one posting relationship."""

    kind: Literal["edge"]
    a: str
    b: str
    op: Literal["set", "add", "remove", "reset"]
    strength: Annotated[float, Field(ge=0, le=1)] | None = None


class Pin(_EditModel):
    """Pin a posting at coordinates or clear its pin."""

    kind: Literal["pin"]
    posting_id: str
    x: float | None
    y: float | None


type Edit = Annotated[Rescore | SetStatus | SetNotes | EdgeEdit | Pin, Field(discriminator="kind")]


class EditResult(BaseModel):
    """Summary returned to the view after edits are written."""

    model_config = ConfigDict(frozen=True)

    derived_run_id: str
    workbook_written: bool
    locked: bool
    adjusted: list[tuple[str, float]] = Field(default_factory=list)
    moved: list[tuple[str, Point, Point]] = Field(default_factory=list)
    ledger_seqs: dict[str, list[int]] = Field(default_factory=dict)


_EDGE_UNDO: dict[tuple[Path, str, str], tuple[str, float | None, dict[str, Point]]] = {}
_EDGE_UNDO_EXPIRY: dict[tuple[Path, str, str], float] = {}
_EDGE_UNDO_LOCK = threading.RLock()
_SERVICE_LOCK = threading.RLock()
_EDGE_UNDO_TTL_S = 30.0
_FEEDBACK_LEDGER = "feedback.jsonl"
_EDGE_LEDGER = "edges.jsonl"
_LAYOUT_LEDGER = "layout.jsonl"
WORKBOOK_FILENAME = "CareerSeer-leads.xlsx"
_PENDING_WORKBOOK = ".workbook-sync-pending"


@contextmanager
def _ledger_lock(path: Path) -> Iterator[None]:
    """Take the cross-platform advisory lock required for all ledger appends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        # sys.platform (not os.name) lets mypy check each branch only on its own platform.
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            if not handle.read(1):
                handle.seek(0)
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def apply_edits(
    workspace: Workspace,
    edits: Sequence[Edit | Mapping[str, object]],
    *,
    source: EditSource,
    _timestamp: str | None = None,
) -> EditResult:
    """Append edits to ledgers and atomically refresh user columns in the workbook."""
    with _SERVICE_LOCK, _ledger_lock(workspace.ledgers / ".service.lock"):
        return _apply_edits(workspace, edits, source=source, _timestamp=_timestamp)


def _apply_edits(
    workspace: Workspace,
    edits: Sequence[Edit | Mapping[str, object]],
    *,
    source: EditSource,
    _timestamp: str | None,
) -> EditResult:
    workbook_path = workspace.leads / WORKBOOK_FILENAME
    if not workbook_path.is_file():
        raise ConfigError(f"lead book not found: {workbook_path}")
    parsed = [_parse_edit(edit) for edit in edits]
    if not parsed:
        raise ValueError("at least one edit is required")
    events: dict[str, list[dict[str, object]]] = {
        _FEEDBACK_LEDGER: [],
        _EDGE_LEDGER: [],
        _LAYOUT_LEDGER: [],
    }
    adjusted: list[tuple[str, float]] = []
    moved: list[tuple[str, Point, Point]] = []
    timestamp = _timestamp or isoformat_utc(SystemClock().now())
    workbook = load_workbook(workbook_path)
    try:
        if (workspace.ledgers / _PENDING_WORKBOOK).exists():
            # The file on disk is missing edits made while it was locked. Bring the
            # in-memory copy up to date first, or this edit's derived values (layout,
            # "add" strengths, propagation) are computed from stale state.
            _project_ledgers(workspace, workbook)
        leads = workbook["Leads"]
        lead_columns = _columns(leads)
        rows = {
            str(leads.cell(row, lead_columns["posting_id"]).value): row
            for row in range(2, leads.max_row + 1)
            if leads.cell(row, lead_columns["posting_id"]).value is not None
        }
        edge_sheet = workbook["Edges"]
        edge_columns = _columns(edge_sheet)
        for edit in parsed:
            if edit["kind"] == "edge":
                _apply_edge(
                    workspace,
                    edit,
                    source,
                    timestamp,
                    leads,
                    lead_columns,
                    rows,
                    edge_sheet,
                    edge_columns,
                    events,
                    moved,
                )
                continue
            posting_id = str(edit["posting_id"])
            row = rows.get(posting_id)
            if row is None:
                raise ValueError(f"unknown posting_id {posting_id!r}")
            kind = str(edit["kind"])
            if kind == "rescore":
                score = edit["score"]
                _write(leads, row, lead_columns["my_score"], score)
                _event(
                    events[_FEEDBACK_LEDGER],
                    timestamp,
                    source,
                    posting_id=posting_id,
                    field="my_score",
                    value=score,
                )
            elif kind == "status":
                _write(leads, row, lead_columns["my_status"], edit["status"])
                _event(
                    events[_FEEDBACK_LEDGER],
                    timestamp,
                    source,
                    posting_id=posting_id,
                    field="my_status",
                    value=edit["status"],
                )
            elif kind == "notes":
                _write(leads, row, lead_columns["notes"], edit["notes"])
                _event(
                    events[_FEEDBACK_LEDGER],
                    timestamp,
                    source,
                    posting_id=posting_id,
                    field="notes",
                    value=edit["notes"],
                )
            else:
                _apply_pin(
                    edit, leads, lead_columns, row, timestamp, source, events[_LAYOUT_LEDGER], moved
                )
        if any(edit["kind"] in {"rescore", "edge"} for edit in parsed):
            _recompute_scores(leads, lead_columns, edge_sheet, edge_columns, adjusted)
        ledger_seqs = _append_ledgers(workspace, events)
    except BaseException:
        workbook.close()
        raise
    workbook.close()

    locked = not _save_workbook(workbook_path, workbook)
    pending = workspace.ledgers / _PENDING_WORKBOOK
    if locked:
        pending.write_text("ledger projection pending\n", encoding="utf-8")
    else:
        pending.unlink(missing_ok=True)
    seqs = [seq for values in ledger_seqs.values() for seq in values]
    return EditResult(
        derived_run_id=f"derived-edit-{max(seqs, default=0):08d}",
        workbook_written=not locked,
        locked=locked,
        adjusted=sorted(adjusted),
        moved=sorted(moved),
        ledger_seqs=ledger_seqs,
    )


def import_workbook_edits(workspace: Workspace) -> EditResult | None:
    """Import changed user columns from Excel, writing them through the feedback ledgers."""
    with _SERVICE_LOCK, _ledger_lock(workspace.ledgers / ".service.lock"):
        pending = workspace.ledgers / _PENDING_WORKBOOK
        if pending.exists():
            if not _replay_ledgers_to_workbook(workspace):
                return EditResult(
                    derived_run_id="derived-workbook-sync-pending",
                    workbook_written=False,
                    locked=True,
                )
            pending.unlink(missing_ok=True)
            # The ledgers are authoritative after a failed projection. Do not
            # reinterpret the stale Excel file as a new user edit on this poll.
            return None
        return _import_workbook_edits_locked(workspace)


def workbook_sync_pending(workspace: Workspace) -> bool:
    """Return whether the view watcher should retry projecting service ledgers."""
    return (workspace.ledgers / _PENDING_WORKBOOK).is_file()


def _import_workbook_edits_locked(workspace: Workspace) -> EditResult | None:
    path = workspace.leads / WORKBOOK_FILENAME
    if not path.is_file():
        return None
    modified_at = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook["Leads"]
        columns = _columns(sheet)
        states = _ledger_state(workspace.ledgers / _FEEDBACK_LEDGER)
        edits: list[dict[str, object]] = []
        for row in range(2, sheet.max_row + 1):
            posting_id = sheet.cell(row, columns["posting_id"]).value
            if not isinstance(posting_id, str):
                continue
            for column, field, kind in (
                ("my_score", "my_score", "rescore"),
                ("my_status", "my_status", "status"),
                ("notes", "notes", "notes"),
            ):
                value = _excel_user_value(kind, sheet.cell(row, columns[column]).value)
                state_key = (posting_id, field)
                previous = states.get(state_key, "" if kind == "notes" else None)
                if state_key not in states and value in {None, "", "interested"}:
                    continue
                if previous == value:
                    continue
                edit: dict[str, object] = {
                    "kind": kind,
                    "posting_id": posting_id,
                    "score" if kind == "rescore" else "status" if kind == "status" else "notes": (
                        value
                    ),
                }
                try:
                    _parse_edit(edit)
                except ValueError:
                    # One mistyped cell (a score of 7, a misspelt status) must not block every
                    # other edit in the workbook. The cell keeps its value until it is fixed.
                    continue
                edits.append(edit)
    finally:
        workbook.close()
    if not edits:
        return None
    return _apply_edits(workspace, edits, source="excel", _timestamp=isoformat_utc(modified_at))


def _excel_user_value(kind: str, value: object) -> object:
    """Normalise a user cell as Excel stores it into the value an edit would carry."""
    if kind == "notes":
        # A cleared notes cell reads back as None; notes are always strings in the ledger.
        return "" if value is None else str(value)
    if isinstance(value, str):
        value = value.strip()
    if value == "":
        return None
    if kind == "status" and isinstance(value, str):
        return value.casefold().replace(" ", "_")
    return value


def _replay_ledgers_to_workbook(workspace: Workspace) -> bool:
    """Project authoritative feedback, edge, and layout events to the workbook file."""
    path = workspace.leads / WORKBOOK_FILENAME
    if not path.is_file():
        return False
    workbook = load_workbook(path)
    try:
        _project_ledgers(workspace, workbook)
        return _save_workbook(path, workbook)
    finally:
        workbook.close()


def _project_ledgers(workspace: Workspace, workbook: Any) -> None:
    """Apply every ledger event to an open workbook, then recompute derived scores."""
    leads = workbook["Leads"]
    columns = _columns(leads)
    rows = {
        str(leads.cell(row, columns["posting_id"]).value): row
        for row in range(2, leads.max_row + 1)
        if leads.cell(row, columns["posting_id"]).value is not None
    }
    for (posting_id, field), value in _ledger_state(workspace.ledgers / _FEEDBACK_LEDGER).items():
        if posting_id in rows and field in {"my_score", "my_status", "notes"}:
            _write(leads, rows[posting_id], columns[field], value)
    edge_sheet = workbook["Edges"]
    edge_columns = _columns(edge_sheet)
    edge_rows = {
        (
            str(edge_sheet.cell(row, edge_columns["a"]).value),
            str(edge_sheet.cell(row, edge_columns["b"]).value),
        ): row
        for row in range(2, edge_sheet.max_row + 1)
    }
    edge_events = _read_events(workspace.ledgers / _EDGE_LEDGER)
    for event in edge_events:
        a, b = sorted((str(event["a"]), str(event["b"])))
        row = edge_rows.get((a, b))
        if row is None:
            row = edge_sheet.max_row + 1
            edge_rows[(a, b)] = row
            _write(edge_sheet, row, edge_columns["a"], a)
            _write(edge_sheet, row, edge_columns["b"], b)
            _write(edge_sheet, row, edge_columns["computed_strength"], 0.5)
            _write(edge_sheet, row, edge_columns["kind"], "intra")
        op = event.get("op")
        if op == "reset":
            strength = float(edge_sheet.cell(row, edge_columns["computed_strength"]).value or 0)
            user_strength = None
            edited = False
        elif op == "remove":
            strength, user_strength, edited = 0.0, 0.0, True
        else:
            strength = float(cast(float, event.get("strength") or 0))
            user_strength, edited = strength, True
        _write(edge_sheet, row, edge_columns["strength"], strength)
        _write(edge_sheet, row, edge_columns["my_strength"], user_strength)
        _write(edge_sheet, row, edge_columns["edited"], edited)
    for event in _read_events(workspace.ledgers / _LAYOUT_LEDGER):
        posting_id = str(event.get("posting_id"))
        if posting_id not in rows:
            continue
        row = rows[str(posting_id)]
        kind = str(event.get("kind"))
        if kind == "pin":
            _write(leads, row, columns["pinned"], value=True)
        elif kind == "unpin":
            _write(leads, row, columns["pinned"], value=False)
        if kind in {"pin", "derived"} and event.get("x") is not None:
            _write(leads, row, columns["x"], event["x"])
            _write(leads, row, columns["y"], event["y"])
    _recompute_scores(leads, columns, edge_sheet, edge_columns, [])


def _read_events(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _parse_edit(edit: Edit | Mapping[str, object]) -> dict[str, object]:
    if isinstance(edit, BaseModel):
        return edit.model_dump()
    kind = edit.get("kind")
    model: type[BaseModel]
    models: dict[str, type[BaseModel]] = {
        "rescore": Rescore,
        "status": SetStatus,
        "notes": SetNotes,
        "edge": EdgeEdit,
        "pin": Pin,
    }
    try:
        model = models[str(kind)]
        return model.model_validate(edit).model_dump()
    except (KeyError, ValidationError) as exc:
        raise ValueError(f"invalid edit: {exc}") from exc


def _write(sheet: Any, row: int, column: int, value: object) -> None:
    """Set one cell, including to None.

    openpyxl's ``sheet.cell(row, column, value)`` silently ignores ``value=None``, so it can
    never clear a cell; assigning ``.value`` can.
    """
    sheet.cell(row, column).value = value


def _columns(sheet: object) -> dict[str, int]:
    header = next(sheet.iter_rows(min_row=1, max_row=1))  # type: ignore[attr-defined]
    return {str(cell.value): int(cell.column) for cell in header if cell.value is not None}


def _event(events: list[dict[str, object]], at: str, source: EditSource, **values: object) -> None:
    events.append({"at": at, "source": source, **values})


def _apply_pin(
    edit: Mapping[str, object],
    leads: object,
    columns: Mapping[str, int],
    row: int,
    at: str,
    source: EditSource,
    events: list[dict[str, object]],
    moved: list[tuple[str, Point, Point]],
) -> None:
    posting_id = str(edit["posting_id"])
    x, y = edit.get("x"), edit.get("y")
    old: Point = (
        float(leads.cell(row, columns["x"]).value or 0),  # type: ignore[attr-defined]
        float(leads.cell(row, columns["y"]).value or 0),  # type: ignore[attr-defined]
    )
    if x is None or y is None:
        _write(leads, row, columns["pinned"], value=False)
        kind: Literal["unpin", "pin"] = "unpin"
        new = old
        x_value = y_value = None
    else:
        new = (round(float(cast(float, x)), 2), round(float(cast(float, y)), 2))
        _write(leads, row, columns["x"], new[0])
        _write(leads, row, columns["y"], new[1])
        _write(leads, row, columns["pinned"], value=True)
        kind = "pin"
        x_value, y_value = new
    if old != new:
        moved.append((posting_id, old, new))
    _event(
        events,
        at,
        source,
        posting_id=posting_id,
        kind=kind,
        x=x_value,
        y=y_value,
        edit_seq=None,
    )


def _recompute_scores(
    leads: object,
    lead_columns: Mapping[str, int],
    edge_sheet: object,
    edge_columns: Mapping[str, int],
    adjusted: list[tuple[str, float]],
    *,
    hops: int = 2,
    kappa: float = 1.0,
) -> None:
    """Recompute self scores and design §11.7 strongest-path propagation."""
    rows: dict[str, int] = {}
    titles: dict[str, str] = {}
    base: dict[str, float] = {}
    rated: dict[str, float] = {}
    old_final: dict[str, float] = {}
    for row in range(2, leads.max_row + 1):  # type: ignore[attr-defined]
        posting_id = leads.cell(row, lead_columns["posting_id"]).value  # type: ignore[attr-defined]
        if not isinstance(posting_id, str):
            continue
        rows[posting_id] = row
        titles[posting_id] = str(leads.cell(row, lead_columns["title"]).value or posting_id)  # type: ignore[attr-defined]
        base[posting_id] = float(leads.cell(row, lead_columns["base_score"]).value or 0)  # type: ignore[attr-defined]
        old_final[posting_id] = float(leads.cell(row, lead_columns["final_score"]).value or 0)  # type: ignore[attr-defined]
        score = leads.cell(row, lead_columns["my_score"]).value  # type: ignore[attr-defined]
        if score is not None:
            rated[posting_id] = float(score)

    graph: dict[str, list[tuple[str, float]]] = {posting_id: [] for posting_id in rows}
    for row in range(2, edge_sheet.max_row + 1):  # type: ignore[attr-defined]
        a = str(edge_sheet.cell(row, edge_columns["a"]).value)  # type: ignore[attr-defined]
        b = str(edge_sheet.cell(row, edge_columns["b"]).value)  # type: ignore[attr-defined]
        strength = float(edge_sheet.cell(row, edge_columns["strength"]).value or 0)  # type: ignore[attr-defined]
        if strength > 0 and a in graph and b in graph:
            graph[a].append((b, strength))
            graph[b].append((a, strength))
    for neighbors in graph.values():
        neighbors.sort()

    propagation: dict[str, list[tuple[str, float]]] = {}
    for start in sorted(rows):
        best: dict[str, float] = {}
        frontier = {start: 1.0}
        for _ in range(hops):
            next_frontier: dict[str, float] = {}
            for node, path_strength in sorted(frontier.items()):
                for neighbor, strength in graph[node]:
                    if neighbor == start:
                        continue
                    candidate = path_strength * strength
                    if candidate > next_frontier.get(neighbor, 0.0):
                        next_frontier[neighbor] = candidate
                    if candidate > best.get(neighbor, 0.0):
                        best[neighbor] = candidate
            frontier = next_frontier
        propagation[start] = sorted(best.items())

    contributions: dict[str, list[tuple[str, float, float]]] = {
        posting_id: [] for posting_id in rows
    }
    for rated_id, score in sorted(rated.items()):
        correction = score - base[rated_id]
        for target, influence in propagation[rated_id]:
            if target in rated:
                continue
            contributions[target].append((rated_id, influence, correction))

    for posting_id, row in rows.items():
        if posting_id in rated:
            network_adjustment = 0.0
            final = rated[posting_id]
        else:
            effects = contributions[posting_id]
            total_influence = sum(influence for _, influence, _ in effects)
            network_adjustment = (
                sum(influence * correction for _, influence, correction in effects)
                / (kappa + total_influence)
                if effects
                else 0.0
            )
            final = base[posting_id] + network_adjustment
        final = round(final, 6)
        network_adjustment = round(network_adjustment, 6)
        _write(leads, row, lead_columns["network_adjustment"], network_adjustment)
        _write(leads, row, lead_columns["final_score"], final)
        delta = round(final - old_final[posting_id], 6)
        if delta:
            adjusted.append((posting_id, delta))

    if "Breakdown" not in leads.parent.sheetnames:  # type: ignore[attr-defined]
        return
    breakdown = leads.parent["Breakdown"]  # type: ignore[attr-defined]
    breakdown_columns = _columns(breakdown)
    for row in range(breakdown.max_row, 1, -1):
        if breakdown.cell(row, breakdown_columns["kind"]).value == "propagation":
            breakdown.delete_rows(row, 1)
    for posting_id in sorted(rows):
        if posting_id in rated:
            continue
        effects = contributions[posting_id]
        denominator = kappa + sum(influence for _, influence, _ in effects)
        for rated_id, influence, correction in effects:
            contribution = round(influence * correction / denominator, 6)
            breakdown.append(
                [
                    posting_id,
                    "propagation",
                    f"Rating of {titles[rated_id]}",
                    round(influence, 6),
                    None,
                    contribution,
                    f"Strongest path from {rated_id}; correction {correction:+.6f}",
                ]
            )


def _apply_edge(
    workspace: Workspace,
    edit: Mapping[str, object],
    source: EditSource,
    at: str,
    leads: object,
    lead_columns: Mapping[str, int],
    lead_rows: Mapping[str, int],
    edge_sheet: Any,
    edge_columns: Mapping[str, int],
    events: dict[str, list[dict[str, object]]],
    moved: list[tuple[str, Point, Point]],
) -> None:
    a, b = sorted((str(edit["a"]), str(edit["b"])))
    if a == b or a not in lead_rows or b not in lead_rows:
        raise ValueError("edge edit needs two distinct known posting IDs")
    edge_row = next(
        (
            row
            for row in range(2, edge_sheet.max_row + 1)
            if (
                edge_sheet.cell(row, edge_columns["a"]).value,
                edge_sheet.cell(row, edge_columns["b"]).value,
            )
            == (a, b)
        ),
        None,
    )
    op = str(edit["op"])
    if edge_row is None:
        edge_row = edge_sheet.max_row + 1
        computed = 0.5
        previous_strength = 0.0
        previous_user = None
        _write(edge_sheet, edge_row, edge_columns["a"], a)
        _write(edge_sheet, edge_row, edge_columns["b"], b)
        _write(edge_sheet, edge_row, edge_columns["computed_strength"], computed)
        _write(edge_sheet, edge_row, edge_columns["kind"], "intra")
    else:
        computed = float(edge_sheet.cell(edge_row, edge_columns["computed_strength"]).value or 0)
        previous_strength = float(edge_sheet.cell(edge_row, edge_columns["strength"]).value or 0)
        previous_user = edge_sheet.cell(edge_row, edge_columns["my_strength"]).value
    strength = edit.get("strength")
    if op == "reset":
        effective = computed
        user_strength = None
        edited = False
        ledger_op = "reset"
        ledger_strength = None
    elif op == "remove" or strength == 0:
        effective = 0.0
        user_strength = 0.0
        edited = True
        ledger_op = "remove"
        ledger_strength = None
    elif op == "add":
        effective = min(1.0, previous_strength + float(cast(float, strength or 0)))
        user_strength = effective
        edited = True
        ledger_op = "add"
        ledger_strength = effective
    else:
        effective = float(cast(float, strength)) if strength is not None else previous_strength
        if not 0 < effective <= 1:
            raise ValueError("edge strength must be in (0, 1]")
        user_strength = effective
        edited = True
        ledger_op = "set"
        ledger_strength = effective
    _write(edge_sheet, edge_row, edge_columns["my_strength"], user_strength)
    _write(edge_sheet, edge_row, edge_columns["strength"], effective)
    _write(edge_sheet, edge_row, edge_columns["edited"], edited)

    edge_events = events[_EDGE_LEDGER]
    edge_seq = _next_seq(workspace.ledgers / _EDGE_LEDGER) + len(edge_events)
    _event(
        edge_events,
        at,
        source,
        seq=edge_seq,
        a=a,
        b=b,
        op=ledger_op,
        strength=ledger_strength,
    )
    key = (workspace.root.resolve(), a, b)
    now = SystemClock().monotonic()
    with _EDGE_UNDO_LOCK:
        undo = _EDGE_UNDO.get(key)
        if undo is not None and now > _EDGE_UNDO_EXPIRY.get(key, 0.0):
            _EDGE_UNDO.pop(key, None)
            _EDGE_UNDO_EXPIRY.pop(key, None)
            undo = None
        is_inverse = undo is not None and undo[0] == ledger_op and undo[1] == ledger_strength
    prior_op = "remove" if previous_strength == 0 else "reset" if previous_user is None else "set"
    prior_strength = previous_user if prior_op == "set" else None

    positions: dict[str, Point] = {}
    pins: dict[str, Point] = {}
    nodes: list[LayoutNode] = []
    for posting_id, row in lead_rows.items():
        x = float(leads.cell(row, lead_columns["x"]).value or 0)  # type: ignore[attr-defined]
        y = float(leads.cell(row, lead_columns["y"]).value or 0)  # type: ignore[attr-defined]
        positions[posting_id] = (x, y)
        if leads.cell(row, lead_columns["pinned"]).value:  # type: ignore[attr-defined]
            pins[posting_id] = (x, y)
        cluster = leads.cell(row, lead_columns["cluster_id"]).value  # type: ignore[attr-defined]
        final_score = float(leads.cell(row, lead_columns["final_score"]).value or 0)  # type: ignore[attr-defined]
        radius = 4 + 10 * math.sqrt(max(0.0, min(1.0, final_score)))
        nodes.append(LayoutNode(posting_id, radius, str(cluster) if cluster is not None else None))
    edge_graph_by_pair: dict[tuple[str, str], float] = {}
    for row in range(2, edge_sheet.max_row + 1):
        left = str(edge_sheet.cell(row, edge_columns["a"]).value)
        right = str(edge_sheet.cell(row, edge_columns["b"]).value)
        value = float(edge_sheet.cell(row, edge_columns["strength"]).value or 0)
        if left in positions and right in positions and value > 0:
            pair = (min(left, right), max(left, right))
            edge_graph_by_pair[pair] = value
    edge_graph = [
        LayoutEdge(left, right, value)
        for (left, right), value in sorted(edge_graph_by_pair.items())
    ]
    if is_inverse:
        assert undo is not None
        next_positions = undo[2]
        with _EDGE_UNDO_LOCK:
            _EDGE_UNDO.pop(key, None)
            _EDGE_UNDO_EXPIRY.pop(key, None)
    else:
        next_positions = relax_local(
            nodes,
            edge_graph,
            positions=positions,
            pins=pins,
            changed=((a, b),),
            params=LayoutParams(),
            seed=edge_seq,
        )
        with _EDGE_UNDO_LOCK:
            _EDGE_UNDO[key] = (prior_op, prior_strength, positions)
            _EDGE_UNDO_EXPIRY[key] = now + _EDGE_UNDO_TTL_S
    layout_events = events[_LAYOUT_LEDGER]
    for posting_id in sorted(next_positions):
        old, new = positions[posting_id], next_positions[posting_id]
        if old == new or posting_id in pins:
            continue
        row = lead_rows[posting_id]
        _write(leads, row, lead_columns["x"], new[0])
        _write(leads, row, lead_columns["y"], new[1])
        moved.append((posting_id, old, new))
        _event(
            layout_events,
            at,
            source,
            posting_id=posting_id,
            kind="derived",
            x=new[0],
            y=new[1],
            edit_seq=edge_seq,
        )


def _append_ledgers(
    workspace: Workspace, events: dict[str, list[dict[str, object]]]
) -> dict[str, list[int]]:
    ledger_seqs: dict[str, list[int]] = {}
    edge_seq_map: dict[int, int] = {}
    with _ledger_lock(workspace.ledgers / ".lock"):
        for filename, rows in events.items():
            if not rows:
                continue
            path = workspace.ledgers / filename
            seq = _next_seq(path)
            seqs: list[int] = []
            for row in rows:
                requested_seq = int(cast(int, row.get("seq", seq)))
                if filename == _EDGE_LEDGER:
                    edge_seq_map[requested_seq] = seq
                row["seq"] = seq
                seqs.append(seq)
                seq += 1
            ledger_seqs[filename.removesuffix(".jsonl")] = seqs
        for row in events.get(_LAYOUT_LEDGER, []):
            if row.get("edit_seq") is None:
                continue
            old_seq = int(cast(int, row["edit_seq"]))
            row["edit_seq"] = edge_seq_map.get(old_seq, old_seq)
        for filename, rows in events.items():
            if not rows:
                continue
            path = workspace.ledgers / filename
            encoded = [canonical_dumps(row) + "\n" for row in rows]
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.writelines(encoded)
                handle.flush()
                os.fsync(handle.fileno())
    return ledger_seqs


def _next_seq(path: Path) -> int:
    if not path.is_file():
        return 1
    last = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last = int(json.loads(line)["seq"])
    return last + 1


def _ledger_state(path: Path) -> dict[tuple[str, str], object]:
    state: dict[tuple[str, str], object] = {}
    if not path.is_file():
        return state
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            item = json.loads(line)
            state[(str(item["posting_id"]), str(item["field"]))] = item.get("value")
    return state


def _save_workbook(path: Path, workbook: object) -> bool:
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{path.stem}-", suffix=path.suffix, dir=path.parent, delete=False
        ) as temporary:
            temp_name = temporary.name
        workbook.save(temp_name)  # type: ignore[attr-defined]
        Path(temp_name).replace(path)
        return True
    except PermissionError:
        return False
    finally:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)
