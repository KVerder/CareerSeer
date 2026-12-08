"""Deterministic generator for the self-contained network view page."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

STATIC_DIR = Path(__file__).with_name("static")
PAGE_FILENAME = "CareerSeer-network.html"
_SCRIPT_RE = re.compile(r'<script id="app-script">(.*?)</script>', re.DOTALL)
_STYLE_RE = re.compile(r'<style id="page-style">(.*?)</style>', re.DOTALL)
_EXPORT_RE = re.compile(r"^export\s+", re.MULTILINE)
_IMPORT_RE = re.compile(r"^import\s+.*?;\s*$", re.MULTILINE)


def _json_value(value: Any) -> Any:
    """Convert workbook values into stable JSON-safe primitives."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {
            str(key): _json_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _script_bundle() -> str:
    """Inline the reviewed ES modules into one classic script for `file://` use."""
    modules = sorted(STATIC_DIR.glob("*.mjs"), key=lambda path: (path.name == "app.mjs", path.name))
    pieces: list[str] = []
    for path in modules:
        source = path.read_text(encoding="utf-8")
        source = _IMPORT_RE.sub("", source)
        source = _EXPORT_RE.sub("", source)
        pieces.append(f"// {path.name}\n{source.rstrip()}\n")
    return "\n".join(pieces)


def csp_value(script: str, style: str) -> str:
    """Return the exact allowlist for the two inline assets."""
    script_hash = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    style_hash = base64.b64encode(hashlib.sha256(style.encode("utf-8")).digest()).decode("ascii")
    return (
        "default-src 'none'; "
        f"script-src 'sha256-{script_hash}'; "
        f"style-src 'sha256-{style_hash}'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    )


def response_security_headers(html: str) -> dict[str, str]:
    """Extract and hash the exact inline script and style from a rendered page."""
    script_match = _SCRIPT_RE.search(html)
    style_match = _STYLE_RE.search(html)
    if script_match is None or style_match is None:
        raise ValueError("rendered page is missing its inline script or style")
    return {
        "Content-Security-Policy": csp_value(script_match.group(1), style_match.group(1)),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


def render(model: Mapping[str, Any]) -> str:
    """Render deterministic HTML from a plain data model.

    The caller writes the returned bytes beside the lead book. All user data is placed in an
    application/json data block and escaped so it cannot terminate its script element.
    """
    snapshot = json.dumps(
        _json_value(model),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    # Escape every "<", ">" and "&" (they only occur inside JSON strings). Escaping just "</"
    # is not enough: a scraped title containing "<!--<script>" puts the HTML tokenizer into
    # its double-escaped state, the closing </script> no longer ends the data block, and
    # the page script is swallowed.
    snapshot = snapshot.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    script = _script_bundle()
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CareerSeer network</title>
<style id="page-style">{style}</style>
</head>
<body>
<div class="app-shell" id="app">
  <header class="topbar">
    <a class="brand" href="#network" aria-label="CareerSeer home">CareerSeer</a>
    <span class="header-meta" id="data-meta">Network view</span>
    <span class="status-chip" id="live-status">Snapshot</span>
    <div class="header-actions">
      <label class="theme-control" for="theme-select">Theme</label>
      <select id="theme-select" aria-label="Theme">
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
      <button class="quiet-button" id="help-button" type="button"
        title="Keyboard shortcuts (?)">?</button>
    </div>
  </header>
  <div class="snapshot-banner" id="snapshot-banner" role="status" hidden></div>
  <div class="state-banner" id="state-banner" role="status" hidden></div>
  <nav class="filters" aria-label="Lead filters">
    <label class="check-filter"><input id="filter-new" type="checkbox"> NEW only</label>
    <label class="check-filter"><input id="filter-open" type="checkbox" checked> Open only</label>
    <details class="cluster-filter" id="filter-cluster">
      <summary>Clusters <span id="cluster-count"></span></summary>
      <div class="cluster-menu" id="cluster-options"></div>
    </details>
    <label class="score-filter" for="filter-score">Min score <output id="score-output">0.00</output>
      <input id="filter-score" type="range" min="0" max="1" step="0.01" value="0">
    </label>
    <label class="search-wrap" for="filter-search"><span>Search</span>
      <input id="filter-search" type="search" placeholder="Title or company" autocomplete="off">
    </label>
    <button class="quiet-button" id="fit-button" type="button">Fit</button>
  </nav>
  <main class="panels" id="panels">
    <section class="panel active" data-panel="network" aria-label="Network">
      <div class="network-layout">
        <div class="canvas-wrap">
          <svg id="network-svg" class="network-svg" role="img" aria-label="Job network"
            viewBox="0 0 1200 760"></svg>
          <div class="graph-legend" id="graph-legend"></div>
          <div class="empty-state" id="empty-network" hidden>
            <strong>No leads match these filters.</strong>
            <button type="button" data-clear-filters>Clear filters</button>
          </div>
        </div>
        <aside class="drawer" id="detail-drawer" aria-label="Job details" hidden></aside>
      </div>
    </section>
    <section class="panel" data-panel="leads" aria-label="Leads">
      <div class="table-panel">
        <div class="panel-heading"><div><span class="eyebrow">YOUR PIPELINE</span>
          <h1>Leads</h1></div><span id="lead-count"></span></div>
        <div class="table-scroll"><table class="lead-table"><thead><tr>
          <th>Rank</th><th>Lead</th><th>Company</th><th>Location</th><th>Cluster</th>
          <th>Final score</th><th>Status</th><th>My score</th>
        </tr></thead><tbody id="lead-rows"></tbody></table></div>
      </div>
    </section>
    <section class="panel" data-panel="market" aria-label="Market map">
      <div class="table-panel"><div class="panel-heading"><div>
        <span class="eyebrow">THE OPPORTUNITY SPACE</span><h1>Market map</h1></div></div>
        <div id="cluster-cards" class="cluster-list"></div></div>
    </section>
    <section class="panel" data-panel="runs" aria-label="Runs">
      <div class="table-panel"><div class="panel-heading"><div>
        <span class="eyebrow">RESEARCH HISTORY</span><h1>Runs</h1></div></div>
        <div class="new-since" id="new-since"></div>
        <div class="table-scroll"><table class="lead-table"><thead><tr>
          <th>Date</th><th>Mode</th><th>Run status</th><th>New</th><th>Closed</th>
          <th>Sources</th><th>Budget</th>
        </tr></thead><tbody id="run-rows"></tbody></table></div></div>
    </section>
  </main>
  <footer class="panel-nav"><button class="quiet-button" id="previous-panel" type="button">
    ← Previous</button>
    <span id="panel-counter">1 / 4</span><button class="quiet-button" id="next-panel" type="button">
    Next →</button>
  </footer>
  <div class="tooltip" id="tooltip" role="tooltip" hidden></div>
  <div class="toast" id="toast" role="status" hidden></div>
  <div class="modal-backdrop" id="help-modal" hidden>
    <section class="help-dialog" role="dialog" aria-modal="true" aria-labelledby="help-title">
    <button class="quiet-button modal-close" id="close-help" type="button"
      aria-label="Close">&times;</button>
    <span class="eyebrow">QUICK REFERENCE</span>
    <h2 id="help-title">Keyboard shortcuts</h2>
    <dl class="shortcut-list"><dt>← / →</dt><dd>Move between panels</dd>
      <dt>Tab</dt><dd>Move through leads by rank</dd>
      <dt>Enter</dt><dd>Open selected lead or edge</dd>
      <dt>Esc</dt><dd>Close drawer or selection</dd>
      <dt>[ / ]</dt><dd>Adjust selected edge</dd><dt>Delete</dt><dd>Remove selected edge</dd>
      <dt>/</dt><dd>Focus search</dd><dt>?</dt><dd>Show this help</dd></dl>
  </section></div>
</div>
<script type="application/json" id="snapshot">{snapshot}</script>
<script id="app-script">{script}</script>
</body>
</html>
"""


def write_page(leads_dir: Path, model: Mapping[str, Any]) -> Path:
    """Write `CareerSeer-network.html` next to the lead book and return its path."""
    leads_dir.mkdir(parents=True, exist_ok=True)
    target = leads_dir / PAGE_FILENAME
    target.write_text(render(model), encoding="utf-8", newline="\n")
    return target


def workbook_model(workbook_path: Path) -> dict[str, Any]:
    """Read the C1 workbook sheets into the view's snapshot model."""
    from openpyxl import load_workbook  # type: ignore[import-untyped]

    workbook = load_workbook(workbook_path, read_only=True, data_only=True)

    def rows(sheet_name: str) -> list[dict[str, Any]]:
        if sheet_name not in workbook.sheetnames:
            return []
        values = workbook[sheet_name].iter_rows(values_only=True)
        headers = next(values, ())
        names = [str(value) if value is not None else "" for value in headers]
        return [
            {name: _json_value(value) for name, value in zip(names, row, strict=False) if name}
            for row in values
            if any(value is not None for value in row)
        ]

    try:
        leads = rows("Leads")
        edges = rows("Edges")
        clusters = rows("Clusters")
        breakdown_rows = rows("Breakdown")
        breakdown: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for entry in breakdown_rows:
            breakdown[str(entry.get("posting_id", ""))].append(entry)
        for lead in leads:
            lead["breakdown"] = sorted(
                breakdown.get(str(lead.get("posting_id", "")), []),
                key=lambda row: (str(row.get("kind", "")), str(row.get("name", ""))),
            )
        meta = {str(row.get("key")): row.get("value") for row in rows("Meta")}
        return {
            "meta": meta,
            "leads": sorted(
                leads,
                key=lambda row: (
                    row.get("rank") is None,
                    row.get("rank") or 0,
                    row.get("posting_id", ""),
                ),
            ),
            "edges": sorted(edges, key=lambda row: (str(row.get("a", "")), str(row.get("b", "")))),
            "clusters": sorted(
                clusters, key=lambda row: (row.get("slot", 0), str(row.get("cluster_id", "")))
            ),
            "companies": rows("Companies"),
            "runs": rows("Runs"),
            "how_to_use": rows("How to use"),
        }
    finally:
        workbook.close()
