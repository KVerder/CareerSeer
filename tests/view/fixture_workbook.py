"""Generate the deterministic, fictional C1.2 workbook used by view tests."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, cast

from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.styles import Alignment, Font, PatternFill  # type: ignore[import-untyped]
from openpyxl.utils import get_column_letter  # type: ignore[import-untyped]

LEADS_HEADERS = [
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
]
EDGE_HEADERS = ["a", "b", "computed_strength", "my_strength", "strength", "kind", "edited"]
CLUSTER_HEADERS = [
    "cluster_id",
    "name",
    "slot",
    "size",
    "median_final_score",
    "new_count",
    "remote_share",
    "top_companies",
]
BREAKDOWN_HEADERS = ["posting_id", "kind", "name", "value", "weight", "contribution", "detail"]
COMPANY_HEADERS = ["company_id", "name", "open_roles", "best_final_score", "watchlist", "claims"]
RUN_HEADERS = [
    "run_id",
    "as_of",
    "mode",
    "status",
    "new",
    "closed",
    "sources",
    "budget_spent",
    "parent_run_id",
]
META_HEADERS = ["key", "value"]


def write_fixture(path: Path) -> Path:
    """Write 60 fictional leads, five clusters, links, ratings, and a new pinned lead."""
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    leads_sheet = book.active
    leads_sheet.title = "Leads"
    _header(leads_sheet, LEADS_HEADERS)
    leads: list[dict[str, object]] = []
    for index in range(60):
        rank = index + 1
        slot = index // 12 + 1
        group_index = index % 12
        cluster_id = f"cluster-{slot}"
        score = round(0.96 - index * 0.011, 6)
        network = round((5 - slot) * 0.008, 6)
        final = round(score + network, 6)
        center_x, center_y = _cluster_center(slot)
        x = round(center_x + (group_index % 4) * 34 - 51, 2)
        y = round(center_y + (group_index // 4) * 34 - 34, 2)
        posting_id = f"p_{index + 1:016x}"
        company_index = index // 3
        lead = {
            "posting_id": posting_id,
            "new": rank == 1,
            "status": "open",
            "first_seen": "2026-12-08",
            "last_seen": "2026-12-08",
            "title": f"{_titles[slot - 1]} {group_index + 1:02d}",
            "company": _companies[company_index % len(_companies)],
            "company_id": f"co_{company_index:03d}",
            "location": ("Zurich" if group_index % 2 == 0 else "Remote, Europe"),
            "remote": group_index % 3 == 0,
            "url": f"https://example.test/careers/role-{index + 1:03d}",
            "cluster_id": cluster_id,
            "cluster_name": _clusters[slot - 1],
            "cluster_slot": slot,
            "base_score": score,
            "network_adjustment": network,
            "final_score": final,
            "bridge_beta": round((index % 7) / 10, 6),
            "rank": rank,
            "x": x,
            "y": y,
            "pinned": rank == 2,
            "my_score": 0.82 if rank == 1 else None,
            "my_status": "interested" if rank == 1 else None,
            "notes": "Fictional example note" if rank == 1 else None,
        }
        leads.append(lead)
        leads_sheet.append([lead[key] for key in LEADS_HEADERS])
    leads_sheet.column_dimensions["A"].hidden = True
    leads_sheet.column_dimensions["H"].hidden = True
    leads_sheet.freeze_panes = "A2"
    leads_sheet.auto_filter.ref = leads_sheet.dimensions

    edge_sheet = book.create_sheet("Edges")
    _header(edge_sheet, EDGE_HEADERS)
    edges: list[dict[str, object]] = []
    for index in range(59):
        left, right = leads[index], leads[index + 1]
        computed = round(0.82 - (index % 9) * 0.06, 2)
        edited = index in {0, 13}
        my_strength = 0.91 if index == 0 else 0.33 if index == 13 else None
        strength = my_strength if my_strength is not None else computed
        edge = {
            "a": left["posting_id"],
            "b": right["posting_id"],
            "computed_strength": computed,
            "my_strength": my_strength,
            "strength": strength,
            "kind": "intra" if left["cluster_id"] == right["cluster_id"] else "bridge",
            "edited": edited,
        }
        edges.append(edge)
        edge_sheet.append([edge[key] for key in EDGE_HEADERS])
    for slot in range(1, 5):
        left, right = leads[slot * 12 - 1], leads[slot * 12]
        edge_sheet.append(
            [left["posting_id"], right["posting_id"], 0.48, None, 0.48, "bridge", False]
        )
    edge_sheet.freeze_panes = "A2"
    edge_sheet.auto_filter.ref = edge_sheet.dimensions

    cluster_sheet = book.create_sheet("Clusters")
    _header(cluster_sheet, CLUSTER_HEADERS)
    for slot in range(1, 6):
        members = leads[(slot - 1) * 12 : slot * 12]
        median = sorted(float(cast(float, lead["final_score"])) for lead in members)[
            len(members) // 2
        ]
        companies = ", ".join(sorted({str(lead["company"]) for lead in members})[:3])
        cluster_sheet.append(
            [
                f"cluster-{slot}",
                _clusters[slot - 1],
                slot,
                12,
                median,
                int(slot == 1),
                0.5,
                companies,
            ]
        )

    breakdown_sheet = book.create_sheet("Breakdown")
    _header(breakdown_sheet, BREAKDOWN_HEADERS)
    for lead in leads:
        breakdown_sheet.append(
            [
                lead["posting_id"],
                "feature",
                "Relevant skills",
                0.6,
                0.3,
                0.18,
                "Fictional skill match",
            ]
        )
        breakdown_sheet.append(
            [lead["posting_id"], "rule", "Preferred location", 1, 0.1, 0.04, "Fictional preference"]
        )
        breakdown_sheet.append(
            [
                lead["posting_id"],
                "bridge",
                "Systems x Product",
                0.7,
                None,
                0.05,
                "Fictional bridge contribution",
            ]
        )
        breakdown_sheet.append(
            [lead["posting_id"], "evidence", "Liveness", 1, None, None, "Open · checked 2026-12-08"]
        )

    companies_sheet = book.create_sheet("Companies")
    _header(companies_sheet, COMPANY_HEADERS)
    for index, company in enumerate(_companies):
        matches = [lead for lead in leads if lead["company"] == company]
        companies_sheet.append(
            [
                f"co_{index:03d}",
                company,
                len(matches),
                max(float(cast(float, item["final_score"])) for item in matches),
                False,
                "Fictional company claim",
            ]
        )

    runs_sheet = book.create_sheet("Runs")
    _header(runs_sheet, RUN_HEADERS)
    runs_sheet.append(
        [
            "20261208T070200Z-offline-fixture",
            "2026-12-08T07:02:00Z",
            "offline",
            "ok",
            1,
            0,
            "fixture",
            0,
            None,
        ]
    )

    meta_sheet = book.create_sheet("Meta")
    _header(meta_sheet, META_HEADERS)
    for key, value in [
        ("schema_version", 1),
        ("generated_at", "2026-12-08T07:02:00Z"),
        ("run_id", "20261208T070200Z-offline-fixture"),
        ("workspace_id", "ws-fictional-fixture"),
    ]:
        meta_sheet.append([key, value])

    how_to = book.create_sheet("How to use")
    how_to.append(["Fictional view fixture. User columns: my_score, my_status and notes."])

    for sheet in book.worksheets:
        sheet.sheet_view.showGridLines = False
        for column in range(1, sheet.max_column + 1):
            letter = get_column_letter(column)
            sheet.column_dimensions[letter].width = min(
                40, max(12, max(len(str(cell.value or "")) for cell in sheet[letter]) + 2)
            )
    book.properties.creator = "CareerSeer test fixture"
    book.properties.title = "CareerSeer fictional leads"
    book.save(path)
    return path


def _header(sheet: Any, names: list[str]) -> None:
    worksheet = sheet
    worksheet.append(names)
    for cell in worksheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="333333")
        cell.alignment = Alignment(vertical="center")


def _cluster_center(slot: int) -> tuple[float, float]:
    return ((slot - 1) % 3 * 360 + 180, (slot - 1) // 3 * 310 + 220)


_clusters = [
    "Applied systems",
    "Data craft",
    "Product engineering",
    "Reliable platforms",
    "Research tools",
]
_titles = [
    "Applied Systems Engineer",
    "Data Platform Engineer",
    "Product Engineer",
    "Reliability Engineer",
    "Research Software Engineer",
]
_companies = [
    "Alpine Lantern",
    "Copper Finch",
    "Quiet Orchard",
    "Northstar Loom",
    "Juniper Signal",
    "Paper Comet",
    "Silver Acorn",
    "Harbor Map",
    "Blue Kestrel",
    "Tandem Meadow",
    "Fable Circuit",
    "Bright Survey",
    "Mossy Vector",
    "Cloudberry Works",
    "Cedar Current",
    "Small Atlas",
    "Amber Relay",
    "Open Meadow",
    "Stonebridge Lab",
    "Linden Array",
]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m tests.view.fixture_workbook PATH")
    write_fixture(Path(sys.argv[1]))
