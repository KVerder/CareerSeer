from __future__ import annotations

import http.client
import io
import json
import os
import threading
import time
from collections.abc import Mapping
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest

from careerseer.view.page import PAGE_FILENAME
from careerseer.view.server import TOKEN_HEADER, WORKBOOK_FILENAME, ViewServer
from careerseer.workspace import Workspace
from tests.view.fake_service import FakeService
from tests.view.fixture_workbook import write_fixture


def _server(workspace: Workspace, service: FakeService | None = None) -> ViewServer:
    workspace.ensure()
    write_fixture(workspace.leads / WORKBOOK_FILENAME)
    return ViewServer(
        workspace,
        service=service or FakeService(),
        port=0,
        open_browser=False,
        token_factory=lambda _: "test-token",
    )


def _request(
    server: ViewServer,
    method: str,
    path: str,
    *,
    host: str | None = None,
    headers: Mapping[str, str] | None = None,
    body: str | bytes | None = None,
) -> tuple[int, list[tuple[str, str]], bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", server.httpd.server_port, timeout=3)
    request_headers = dict(headers or {})
    request_headers["Host"] = host or f"127.0.0.1:{server.httpd.server_port}"
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    try:
        connection.request(method, path, body=body, headers=request_headers)
        response = connection.getresponse()
        result = response.status, response.getheaders(), response.read()
        connection.close()
        return result
    except PermissionError:
        connection.close()
        return _request_in_process(server, method, path, request_headers, body)


def _request_in_process(
    server: ViewServer,
    method: str,
    path: str,
    headers: dict[str, str],
    body: str | bytes | None,
) -> tuple[int, list[tuple[str, str]], bytes]:
    """Exercise the exact handler when Work Mode blocks loopback client sockets."""
    handler_type: Any = server.httpd.RequestHandlerClass
    handler = handler_type.__new__(handler_type)
    payload = body.encode("utf-8") if isinstance(body, str) else body or b""
    if body is not None:
        headers["Content-Length"] = str(len(payload))
    status: list[int] = []
    response_headers: list[tuple[str, str]] = []
    handler.server = server.httpd
    handler.headers = headers
    handler.path = path
    handler.rfile = io.BytesIO(payload)
    handler.wfile = io.BytesIO()
    handler.send_response = lambda code: status.append(code)
    handler.send_header = lambda name, value: response_headers.append((name, value))
    handler.end_headers = lambda: None
    if hasattr(handler, f"do_{method}"):
        getattr(handler, f"do_{method}")()
    else:
        handler.send_error(HTTPStatus.NOT_IMPLEMENTED, f"Unsupported method ({method!r})")
    return status[0], response_headers, handler.wfile.getvalue()


def test_loopback_server_accepts_real_http_when_permitted(workspace: Workspace) -> None:
    server = ViewServer(workspace, port=0, open_browser=False, token_factory=lambda _: "token")
    server.start()
    connection = http.client.HTTPConnection("127.0.0.1", server.httpd.server_port, timeout=2)
    try:
        try:
            connection.request(
                "GET", "/", headers={"Host": f"127.0.0.1:{server.httpd.server_port}"}
            )
            response = connection.getresponse()
        except PermissionError:
            pytest.skip("the host OS denies loopback client sockets in this execution environment")
        assert response.status == 200
        assert b'"no_workbook":true' in response.read()
    finally:
        connection.close()
        server.close()


def test_server_loopback_host_security_headers_and_endpoints(workspace: Workspace) -> None:
    server = _server(workspace)
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        status, headers, body = _request(server, "GET", "/")
        mapping = dict(headers)
        assert status == 200
        assert b"<html" in body
        assert PAGE_FILENAME.encode() not in body
        assert mapping["Cache-Control"] == "no-store"
        assert "Content-Security-Policy" in mapping
        assert mapping["X-Content-Type-Options"] == "nosniff"
        assert mapping["Referrer-Policy"] == "no-referrer"
        assert _request(server, "GET", "/api/state")[0] == 200
        workbook = _request(server, "GET", f"/{WORKBOOK_FILENAME}")
        assert workbook[0] == 200
        assert workbook[2][:2] == b"PK"
        assert _request(server, "GET", "/api/state", host="evil.example")[0] == 400
        assert _request(server, "PUT", "/api/state", host="evil.example")[0] == 400
        assert _request(server, "PUT", "/api/state")[0] == 405
        head = _request(server, "HEAD", "/", host=f"127.0.0.1:{server.httpd.server_port}")
        assert head[0] == 405
        assert head[2] == b""
        assert _request(server, "HEAD", "/", host="evil.example")[0] == 400
        assert _request(server, "OPTIONS", "/api/state", host="evil.example")[0] == 400
        assert _request(server, "OPTIONS", "/api/state")[0] == 405
        assert _request(server, "PATCH", "/api/state", host="evil.example")[0] == 400
        assert _request(server, "PATCH", "/api/state")[0] == 501
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


def test_empty_workspace_generates_a_served_front_door(workspace: Workspace) -> None:
    server = ViewServer(
        workspace,
        service=FakeService(),
        port=0,
        open_browser=False,
        token_factory=lambda _: "token",
    )
    assert (workspace.leads / PAGE_FILENAME).is_file()
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = _request(server, "GET", "/")
        assert status == 200
        assert b'"no_workbook":true' in body
        assert b'id="snapshot"' in body
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


def test_corrupt_workbook_serves_a_clear_load_error(workspace: Workspace) -> None:
    workspace.ensure()
    (workspace.leads / WORKBOOK_FILENAME).write_bytes(b"not an xlsx archive")
    server = ViewServer(
        workspace,
        service=FakeService(),
        port=0,
        open_browser=False,
        token_factory=lambda _: "token",
    )
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = _request(server, "GET", "/")
        assert status == 200
        assert (
            b'"load_error":"Could not read leads/CareerSeer-leads.xlsx. '
            b'Check the workbook and try again."' in body
        )
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


def test_edit_requires_token_then_round_trips_to_workbook(workspace: Workspace) -> None:
    service = FakeService()
    server = _server(workspace, service)
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    payload = json.dumps(
        [{"kind": "notes", "posting_id": "p_0000000000000001", "notes": "Changed in view"}]
    )
    try:
        assert _request(server, "POST", "/api/edits", body=payload)[0] == 403
        response = _request(
            server, "POST", "/api/edits", headers={TOKEN_HEADER: "test-token"}, body=payload
        )
        assert response[0] == 200
        assert json.loads(response[2])["workbook_written"] is True
        assert service.apply_calls[0][1] == "view"
        from openpyxl import load_workbook  # type: ignore[import-untyped]

        workbook = load_workbook(
            workspace.leads / WORKBOOK_FILENAME, read_only=True, data_only=True
        )
        assert workbook["Leads"]["Y2"].value == "Changed in view"
        workbook.close()
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


@pytest.mark.parametrize(
    "path", ["/../secret", "/%2e%2e/secret", "/.hidden", "/C:/Windows/win.ini", "/secret.txt"]
)
def test_server_never_serves_unlisted_paths(workspace: Workspace, path: str) -> None:
    server = _server(workspace)
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        assert _request(server, "GET", path)[0] == 404
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


def test_symlink_outside_leads_is_not_served(workspace: Workspace, tmp_path: Path) -> None:
    outside = tmp_path / "outside.xlsx"
    outside.write_bytes(b"private")
    link = workspace.leads / WORKBOOK_FILENAME
    link.unlink(missing_ok=True)
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are unavailable in this environment")
    server = ViewServer(
        workspace,
        service=FakeService(),
        port=0,
        open_browser=False,
        token_factory=lambda _: "token",
    )
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        assert _request(server, "GET", f"/{WORKBOOK_FILENAME}")[0] == 404
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


def test_state_reports_locked_probe(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    import careerseer.view.server as module

    server = _server(workspace)
    monkeypatch.setattr(module, "_lock_probe", lambda _: True)
    state = module._state(workspace)
    assert state["locked"] is True
    assert state["live"] is True
    server.httpd.server_close()
    server.watcher.stop()


def test_watcher_imports_on_mtime_change(workspace: Workspace) -> None:
    service = FakeService()
    server = _server(workspace, service)
    changed = threading.Event()
    server.watcher.on_change = changed.set
    server.watcher.interval = 0.02
    server.watcher.start()
    try:
        time.sleep(0.03)
        (workspace.leads / WORKBOOK_FILENAME).touch()
        assert changed.wait(1)
        assert service.import_calls == 1
    finally:
        server.watcher.stop()
        server.httpd.server_close()


def test_watcher_retries_a_failed_import(workspace: Workspace) -> None:
    class FlakyService(FakeService):
        def import_workbook_edits(self, current_workspace: Workspace) -> dict[str, Any] | None:
            self.import_calls += 1
            if self.import_calls == 1:
                raise OSError("workbook is still being saved")
            return None

    service = FlakyService()
    server = _server(workspace, service)
    changed = threading.Event()
    server.watcher.on_change = changed.set
    server.watcher.interval = 0.02
    server.watcher.start()
    try:
        time.sleep(0.03)
        (workspace.leads / WORKBOOK_FILENAME).touch()
        assert changed.wait(1)
        assert service.import_calls == 2
    finally:
        server.watcher.stop()
        server.httpd.server_close()


def test_watcher_retries_pending_projection_after_unlock_without_mtime_change(
    workspace: Workspace,
) -> None:
    class LockedOnceService(FakeService):
        def import_workbook_edits(self, current_workspace: Workspace) -> dict[str, Any]:
            self.import_calls += 1
            if self.import_calls == 1:
                return {"locked": True}
            (current_workspace.ledgers / ".workbook-sync-pending").unlink()
            return {"locked": False}

    service = LockedOnceService()
    server = _server(workspace, service)
    marker = workspace.ledgers / ".workbook-sync-pending"
    marker.write_text("ledger projection pending\n", encoding="utf-8")
    initial_mtime = (workspace.leads / WORKBOOK_FILENAME).stat().st_mtime_ns
    changed = threading.Event()
    server.watcher.on_change = changed.set
    server.watcher.interval = 0.02
    server.watcher.start()
    try:
        assert changed.wait(1)
        assert service.import_calls == 2
        assert not marker.exists()
        assert (workspace.leads / WORKBOOK_FILENAME).stat().st_mtime_ns == initial_mtime
    finally:
        server.watcher.stop()
        server.httpd.server_close()


def test_edit_payload_validation(workspace: Workspace) -> None:
    server = _server(workspace)
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps([{"kind": "edge", "a": "z", "b": "a", "op": "set", "strength": 0.7}])
        response = _request(
            server, "POST", "/api/edits", headers={TOKEN_HEADER: "test-token"}, body=body
        )
        assert response[0] == 200
        assert json.loads(response[2])["workbook_written"] is True
        invalid = json.dumps([{"kind": "pin", "posting_id": "x", "x": 1, "y": None}])
        assert (
            _request(
                server, "POST", "/api/edits", headers={TOKEN_HEADER: "test-token"}, body=invalid
            )[0]
            == 400
        )
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


class _RaisingService(FakeService):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def apply_edits(self, workspace: Workspace, edits: Any, *, source: str) -> Any:
        raise self.error


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ValueError("unknown posting_id 'p_missing'"), 400),
        (KeyError("my_score"), 500),
        (OSError("disk full"), 503),
    ],
)
def test_service_failures_always_get_a_json_response(
    workspace: Workspace, error: Exception, status: int
) -> None:
    server = _server(workspace, _RaisingService(error))
    thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps([{"kind": "rescore", "posting_id": "p_missing", "score": 0.5}])
        code, headers, payload = _request(
            server, "POST", "/api/edits", headers={TOKEN_HEADER: "test-token"}, body=body
        )
        assert code == status
        assert "error" in json.loads(payload)
        assert ("Cache-Control", "no-store") in headers
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        thread.join(timeout=2)
        server.watcher.stop()


def test_watcher_survives_a_half_saved_workbook(workspace: Workspace) -> None:
    """openpyxl raises BadZipFile/KeyError while Excel is mid-save; the thread must live on."""
    import zipfile

    class HalfSavedOnce(FakeService):
        def import_workbook_edits(self, current_workspace: Workspace) -> dict[str, Any] | None:
            self.import_calls += 1
            if self.import_calls == 1:
                raise zipfile.BadZipFile("File is not a zip file")
            return None

    service = HalfSavedOnce()
    server = _server(workspace, service)
    changed = threading.Event()
    server.watcher.on_change = changed.set
    server.watcher.interval = 0.02
    server.watcher.start()
    try:
        time.sleep(0.03)
        (workspace.leads / WORKBOOK_FILENAME).touch()
        assert changed.wait(1)
        assert service.import_calls == 2
    finally:
        server.watcher.stop()
        server.httpd.server_close()


def test_watcher_gives_up_on_a_bad_file_until_it_changes_again(workspace: Workspace) -> None:
    class AlwaysBroken(FakeService):
        def import_workbook_edits(self, current_workspace: Workspace) -> dict[str, Any] | None:
            self.import_calls += 1
            if self.import_calls <= 3:
                raise KeyError("Leads")
            return None

    service = AlwaysBroken()
    server = _server(workspace, service)
    server.watcher.max_retries = 3
    changed = threading.Event()
    server.watcher.on_change = changed.set
    server.watcher.interval = 0.02
    server.watcher.start()
    try:
        time.sleep(0.03)
        (workspace.leads / WORKBOOK_FILENAME).touch()
        deadline = time.monotonic() + 1
        while service.import_calls < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.1)
        # Three failed attempts, then it waits for the file to change instead of spinning.
        assert service.import_calls == 3
        assert not changed.is_set()
        assert server.watcher._thread is not None
        assert server.watcher._thread.is_alive()

        path = workspace.leads / WORKBOOK_FILENAME
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        assert changed.wait(1)
        assert service.import_calls == 4
    finally:
        server.watcher.stop()
        server.httpd.server_close()


def test_watcher_survives_a_failing_page_refresh(workspace: Workspace) -> None:
    service = FakeService()
    server = _server(workspace, service)
    calls: list[int] = []

    def refresh() -> None:
        calls.append(1)
        if len(calls) == 1:
            raise KeyError("Clusters")

    server.watcher.on_change = refresh
    server.watcher.interval = 0.02
    server.watcher.start()
    try:
        time.sleep(0.03)
        (workspace.leads / WORKBOOK_FILENAME).touch()
        deadline = time.monotonic() + 1
        while len(calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(calls) == 2
    finally:
        server.watcher.stop()
        server.httpd.server_close()
