from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path

from careerseer.view.page import render, response_security_headers, workbook_model
from tests.view.fixture_workbook import write_fixture


def test_snapshot_is_deterministic_escaped_and_csp_hashes_match(tmp_path: Path) -> None:
    workbook = write_fixture(tmp_path / "CareerSeer-leads.xlsx")
    model = workbook_model(workbook)
    model["untrusted"] = "</script><script>alert(1)</script>"
    first = render(model)
    second = render(model)
    assert first == second
    assert "\\u003c/script\\u003e\\u003cscript\\u003ealert(1)" in first
    headers = response_security_headers(first)
    script = re.search(r'<script id="app-script">(.*?)</script>', first, re.S)
    style = re.search(r'<style id="page-style">(.*?)</style>', first, re.S)
    assert script is not None
    assert style is not None
    assert ".style." not in script.group(1)
    assert 'setAttribute("style"' not in script.group(1)
    script_hash = base64.b64encode(hashlib.sha256(script.group(1).encode()).digest()).decode()
    style_hash = base64.b64encode(hashlib.sha256(style.group(1).encode()).digest()).decode()
    assert f"sha256-{script_hash}" in headers["Content-Security-Policy"]
    assert f"sha256-{style_hash}" in headers["Content-Security-Policy"]


def test_snapshot_has_only_c1_sheets(tmp_path: Path) -> None:
    model = workbook_model(write_fixture(tmp_path / "CareerSeer-leads.xlsx"))
    assert len(model["leads"]) == 60
    assert len(model["clusters"]) == 5
    assert model["leads"][0]["new"] is True
    assert model["leads"][1]["pinned"] is True
    assert len(model["edges"]) >= 59
    assert "breakdown" in model["leads"][0]


def test_snapshot_survives_html_comment_and_script_open_in_data(tmp_path: Path) -> None:
    """A scraped title with "<!--<script>" must not swallow the app script (double escaping)."""
    hostile = "Engineer <!--<script> & co </script> -->"
    model = workbook_model(write_fixture(tmp_path / "CareerSeer-leads.xlsx"))
    model["leads"][0]["title"] = hostile
    page = render(model)
    snapshot = re.search(
        r'<script type="application/json" id="snapshot">(.*?)</script>', page, re.S
    )
    assert snapshot is not None
    raw = snapshot.group(1)
    assert "<" not in raw
    assert ">" not in raw
    assert "&" not in raw
    assert json.loads(raw)["leads"][0]["title"] == hostile
    # The app script still follows the data block as its own element.
    assert page.index('id="snapshot"') < page.index('<script id="app-script">')
