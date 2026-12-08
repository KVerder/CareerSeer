from __future__ import annotations

from openpyxl import load_workbook  # type: ignore[import-untyped]

from careerseer.view.server import WORKBOOK_FILENAME
from careerseer.workspace import Workspace
from tests.view.fake_service import FakeService
from tests.view.fixture_workbook import write_fixture


def test_edge_result_moves_only_local_unpinned_nodes(workspace: Workspace) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    service = FakeService()
    result = service.apply_edits(
        workspace,
        [
            {
                "kind": "edge",
                "a": "p_0000000000000001",
                "b": "p_0000000000000002",
                "op": "set",
                "strength": 0.95,
            }
        ],
        source="view",
    )
    moved_ids = {posting_id for posting_id, _, _ in result["moved"]}
    assert "p_0000000000000001" in moved_ids
    assert "p_0000000000000003" in moved_ids
    assert "p_0000000000000002" not in moved_ids  # pinned nodes never move
    assert moved_ids <= {"p_0000000000000001", "p_0000000000000002", "p_0000000000000003"}
    assert all(old != new for _, old, new in result["moved"])


def test_inverse_edge_edit_restores_original_positions(workspace: Workspace) -> None:
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    service = FakeService()
    edge = {"a": "p_0000000000000001", "b": "p_0000000000000002"}
    before_book = load_workbook(workspace.leads / WORKBOOK_FILENAME, read_only=True, data_only=True)
    before = {
        before_book["Leads"].cell(row, 1).value: (
            before_book["Leads"].cell(row, 20).value,
            before_book["Leads"].cell(row, 21).value,
        )
        for row in range(2, 62)
    }
    before_book.close()
    service.apply_edits(
        workspace, [{"kind": "edge", **edge, "op": "set", "strength": 0.55}], source="view"
    )
    inverse = service.apply_edits(
        workspace, [{"kind": "edge", **edge, "op": "set", "strength": 0.91}], source="view"
    )
    after_book = load_workbook(workspace.leads / WORKBOOK_FILENAME, read_only=True, data_only=True)
    after = {
        after_book["Leads"].cell(row, 1).value: (
            after_book["Leads"].cell(row, 20).value,
            after_book["Leads"].cell(row, 21).value,
        )
        for row in range(2, 62)
    }
    after_book.close()
    assert after == before
    assert inverse["moved"]
