"""C4 fake that round-trips view edits through the deterministic fixture workbook."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from openpyxl import load_workbook  # type: ignore[import-untyped]

from careerseer.workspace import Workspace


class FakeService:
    """Fixture-backed service test double with the C4 call surface."""

    def __init__(self) -> None:
        self.apply_calls: list[tuple[list[dict[str, Any]], str]] = []
        self.import_calls = 0
        self.derived_seq = 0
        self.edge_undo: dict[str, dict[str, Any]] = {}

    def apply_edits(
        self,
        workspace: Workspace,
        edits: Sequence[Mapping[str, Any]],
        *,
        source: Literal["view"],
    ) -> dict[str, Any]:
        self.derived_seq += 1
        self.apply_calls.append(([dict(edit) for edit in edits], source))
        path = workspace.leads / "CareerSeer-leads.xlsx"
        workbook = load_workbook(path)
        leads = workbook["Leads"]
        lead_columns = {str(cell.value): cell.column for cell in leads[1]}
        edge_sheet = workbook["Edges"]
        edge_columns = {str(cell.value): cell.column for cell in edge_sheet[1]}
        adjusted: list[tuple[str, float]] = []
        moved: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
        ledger_seqs: dict[str, list[int]] = {"feedback": [], "edges": [], "layout": []}
        for edit in edits:
            kind = edit["kind"]
            if kind == "edge":
                edge_before = None
                edge_key = f"{edit['a']}|{edit['b']}"
                undo_state = self.edge_undo.get(edge_key)
                is_inverse = bool(
                    undo_state
                    and edit["op"] == undo_state["op"]
                    and edit.get("strength") == undo_state["strength"]
                )
                saved_positions: dict[str, tuple[float, float]] = {}
                for row in range(2, leads.max_row + 1):
                    posting_id = str(leads.cell(row, lead_columns["posting_id"]).value)
                    if posting_id in (undo_state or {}).get("positions", {}):
                        saved_positions[posting_id] = (
                            float(leads.cell(row, lead_columns["x"]).value),
                            float(leads.cell(row, lead_columns["y"]).value),
                        )
                positions_to_restore = (undo_state or {}).get("positions", {}) if is_inverse else {}
                self.edge_undo.pop(edge_key, None)
                for row in range(2, edge_sheet.max_row + 1):
                    a = edge_sheet.cell(row, edge_columns["a"]).value
                    b = edge_sheet.cell(row, edge_columns["b"]).value
                    if (a, b) != (edit["a"], edit["b"]):
                        continue
                    computed = edge_sheet.cell(row, edge_columns["computed_strength"]).value
                    prior_strength = float(
                        edge_sheet.cell(row, edge_columns["strength"]).value or 0
                    )
                    prior_user_strength = edge_sheet.cell(row, edge_columns["my_strength"]).value
                    prior_edited = edge_sheet.cell(row, edge_columns["edited"]).value
                    edge_before = (prior_strength, prior_user_strength)
                    op = edit["op"]
                    if op == "reset":
                        edge_sheet.cell(row, edge_columns["my_strength"], None)
                        edge_sheet.cell(row, edge_columns["strength"], computed)
                        edge_sheet.cell(row, edge_columns["edited"], value=False)
                    elif op == "remove" or edit.get("strength") == 0:
                        edge_sheet.cell(row, edge_columns["my_strength"], 0)
                        edge_sheet.cell(row, edge_columns["strength"], 0)
                        edge_sheet.cell(row, edge_columns["edited"], value=True)
                    else:
                        edge_sheet.cell(row, edge_columns["my_strength"], edit["strength"])
                        edge_sheet.cell(row, edge_columns["strength"], edit["strength"])
                        edge_sheet.cell(row, edge_columns["edited"], value=True)
                    ledger_seqs["edges"].append(self.derived_seq)
                    break
                if edge_before is not None:
                    if not is_inverse:
                        prior_op = (
                            "remove"
                            if edge_before[0] == 0
                            else "reset"
                            if edge_before[1] is None
                            else "set"
                        )
                        prior_strength_value = edge_before[1] if prior_op == "set" else None
                        self.edge_undo[edge_key] = {
                            "op": prior_op,
                            "strength": prior_strength_value,
                            "edited": prior_edited,
                            "positions": {},
                        }
                    edge_graph: dict[str, set[str]] = {}
                    for row in range(2, edge_sheet.max_row + 1):
                        left = str(edge_sheet.cell(row, edge_columns["a"]).value)
                        right = str(edge_sheet.cell(row, edge_columns["b"]).value)
                        edge_graph.setdefault(left, set()).add(right)
                        edge_graph.setdefault(right, set()).add(left)
                    endpoints = {str(edit["a"]), str(edit["b"])}
                    affected = (
                        endpoints
                        | edge_graph.get(str(edit["a"]), set())
                        | edge_graph.get(str(edit["b"]), set())
                    )
                    next_strength = (
                        0.0 if edit["op"] == "remove" else float(edit.get("strength") or 0)
                    )
                    shift = round(next_strength - edge_before[0], 2)
                    for row in range(2, leads.max_row + 1):
                        posting_id = str(leads.cell(row, lead_columns["posting_id"]).value)
                        if (
                            posting_id not in affected
                            or leads.cell(row, lead_columns["pinned"]).value
                        ):
                            continue
                        old = (
                            float(leads.cell(row, lead_columns["x"]).value),
                            float(leads.cell(row, lead_columns["y"]).value),
                        )
                        if is_inverse and posting_id in positions_to_restore:
                            new = positions_to_restore[posting_id]
                        else:
                            new = (round(old[0] + shift, 2), round(old[1] + shift, 2))
                        if old != new:
                            leads.cell(row, lead_columns["x"], new[0])
                            leads.cell(row, lead_columns["y"], new[1])
                            moved.append((posting_id, old, new))
                            ledger_seqs["layout"].append(self.derived_seq)
                        if not is_inverse:
                            self.edge_undo[edge_key]["positions"][posting_id] = old
            elif kind in {"rescore", "status", "notes", "pin"}:
                for row in range(2, leads.max_row + 1):
                    posting_id = leads.cell(row, lead_columns["posting_id"]).value
                    if posting_id != edit["posting_id"]:
                        continue
                    if kind == "rescore":
                        leads.cell(row, lead_columns["my_score"], edit.get("score"))
                        ledger_seqs["feedback"].append(self.derived_seq)
                        if edit.get("score") is not None:
                            adjusted.append(
                                (
                                    posting_id,
                                    round(
                                        float(edit["score"])
                                        - float(leads.cell(row, lead_columns["base_score"]).value),
                                        6,
                                    ),
                                )
                            )
                    elif kind == "status":
                        leads.cell(row, lead_columns["my_status"], edit.get("status"))
                        ledger_seqs["feedback"].append(self.derived_seq)
                    elif kind == "notes":
                        leads.cell(row, lead_columns["notes"], edit["notes"])
                        ledger_seqs["feedback"].append(self.derived_seq)
                    else:
                        old = (
                            float(leads.cell(row, lead_columns["x"]).value),
                            float(leads.cell(row, lead_columns["y"]).value),
                        )
                        if edit.get("x") is None:
                            leads.cell(row, lead_columns["pinned"], value=False)
                            new = old
                        else:
                            leads.cell(row, lead_columns["pinned"], value=True)
                            leads.cell(row, lead_columns["x"], edit["x"])
                            leads.cell(row, lead_columns["y"], edit["y"])
                            new = (float(edit["x"]), float(edit["y"]))
                        if old != new:
                            moved.append((posting_id, old, new))
                        ledger_seqs["layout"].append(self.derived_seq)
                    break
        workbook.save(path)
        return {
            "derived_run_id": f"derived-fixture-{self.derived_seq:04d}",
            "workbook_written": True,
            "locked": False,
            "adjusted": sorted(adjusted),
            "moved": sorted(moved),
            "ledger_seqs": {key: value for key, value in ledger_seqs.items() if value},
        }

    def import_workbook_edits(self, workspace: Workspace) -> dict[str, Any] | None:
        self.import_calls += 1
        if not (workspace.leads / "CareerSeer-leads.xlsx").is_file():
            return None
        return {"imported": True}

    def workbook_sync_pending(self, workspace: Workspace) -> bool:
        return (workspace.ledgers / ".workbook-sync-pending").is_file()
