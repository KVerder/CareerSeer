import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { edgeLevelOfDetail } from "../../src/careerseer/view/static/edge-lod.mjs";
import { safeExternalUrl } from "../../src/careerseer/view/static/external-url.mjs";
import { filterLeads } from "../../src/careerseer/view/static/filters.mjs";
import { placeLabels } from "../../src/careerseer/view/static/labels.mjs";
import { scheduleRipple } from "../../src/careerseer/view/static/ripple.mjs";
import { semanticZoom } from "../../src/careerseer/view/static/zoom.mjs";
import { tooltipText } from "../../src/careerseer/view/static/tooltips.mjs";
import { readCareerSeerWorkbook } from "../../src/careerseer/view/static/xlsx.mjs";

test("label placement avoids every collision and honors priority", () => {
  const nodes = Array.from({ length: 30 }, (_, index) => ({
    posting_id: `p${index}`, title: `Role ${index}`, final_score: 1 - index / 40,
    x: (index % 6) * 130 + 20, y: Math.floor(index / 6) * 70 + 20, radius: 8,
  }));
  nodes[29].selected = true;
  const placed = placeLabels(nodes, { width: 800, height: 500, zoom: 2 });
  for (let i = 0; i < placed.length; i += 1) {
    for (let j = i + 1; j < placed.length; j += 1) {
      const a = placed[i], b = placed[j];
      assert.ok(a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y);
    }
  }
  assert.equal(placed[0]?.posting_id, "p29");
  assert.equal(semanticZoom(0.59).labels, false);
  assert.equal(semanticZoom(1.51).level, "detail");
});

test("ripple orders the rated node, first hop, and second hop", () => {
  const edges = [{ a: "rated", b: "one" }, { a: "one", b: "two" }, { a: "rated", b: "outside" }];
  const scheduled = scheduleRipple("rated", [["two", 0.2], ["one", -0.1], ["rated", 0.3], ["far", 0.1]], edges);
  assert.deepEqual(scheduled.map(({ posting_id, hop, at_ms }) => [posting_id, hop, at_ms]), [
    ["rated", 0, 0], ["one", 1, 150], ["two", 2, 300],
  ]);
});

test("filters preserve coordinates and tooltip puts score first", () => {
  const leads = [
    { posting_id: "a", title: "Systems role", company: "North", status: "open", new: true, final_score: 0.8, x: 11, y: 12, cluster_id: "c1" },
    { posting_id: "b", title: "Data role", company: "South", status: "closed", new: false, final_score: 0.9, x: 21, y: 22, cluster_id: "c2" },
  ];
  const before = leads.map(({ x, y }) => [x, y]);
  assert.deepEqual(filterLeads(leads, { clusterIds: ["c1"], newOnly: true }).map((lead) => lead.posting_id), ["a"]);
  assert.deepEqual(leads.map(({ x, y }) => [x, y]), before);
  assert.match(tooltipText({ final_score: 0.74, title: "Systems role", company: "North" }), /^0\.74/);
  assert.equal(safeExternalUrl("javascript:alert(1)"), "");
  assert.equal(safeExternalUrl("data:text/html,unsafe"), "");
  assert.equal(safeExternalUrl("https://example.test/job"), "https://example.test/job");
});

test("edge LOD hides weak edges only for dense overview", () => {
  const edges = [{ strength: 0.2 }, { strength: 0.3 }, { strength: 0.8 }];
  assert.deepEqual(edgeLevelOfDetail(edges, 1, 1300).hidden, 1);
  assert.deepEqual(edgeLevelOfDetail(edges, 2, 1300).hidden, 0);
});

test("xlsx reader parses every C1 fixture cell with shared and inline strings", async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), "careerseer-view-"));
  const workbookPath = path.join(directory, "fixture.xlsx");
  try {
    const python = process.env.PYTHON || "python";
    const generated = spawnSync(python, ["-m", "tests.view.fixture_workbook", workbookPath], { encoding: "utf8" });
    assert.equal(generated.status, 0, generated.stderr || generated.stdout);
    const bytes = await readFile(workbookPath);
    const workbook = await readCareerSeerWorkbook(bytes);
    const script = [
      "import json, sys",
      "from openpyxl import load_workbook",
      "book = load_workbook(sys.argv[1], read_only=True, data_only=True)",
      "print(json.dumps({sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)] for sheet in book.worksheets}, ensure_ascii=True))",
    ].join("\n");
    const expected = spawnSync(python, ["-c", script, workbookPath], { encoding: "utf8" });
    assert.equal(expected.status, 0, expected.stderr || expected.stdout);
    const expectedSheets = JSON.parse(expected.stdout);
    assert.deepEqual(workbook.sheets, expectedSheets);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});
