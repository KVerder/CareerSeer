"""Loopback-only server for one CareerSeer lead folder."""

from __future__ import annotations

import hmac
import importlib
import json
import math
import secrets
import sys
import threading
import webbrowser
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import unquote, urlsplit

from careerseer.errors import CareerSeerError
from careerseer.store.manifest import read_manifest
from careerseer.view.page import (
    PAGE_FILENAME,
    render,
    response_security_headers,
    workbook_model,
    write_page,
)
from careerseer.workspace import Workspace

WORKBOOK_FILENAME = "CareerSeer-leads.xlsx"
TOKEN_HEADER = "X-CareerSeer-Token"
MAX_BODY_BYTES = 1_000_000
_EDIT_KINDS = frozenset({"rescore", "status", "notes", "edge", "pin"})
_STATUSES = frozenset({"interested", "applied", "interviewing", "rejected", "not_for_me"})
_EDGE_OPS = frozenset({"set", "add", "remove", "reset"})


class ServiceProtocol(Protocol):
    """The narrow C4 interface the view can call."""

    def apply_edits(
        self, workspace: Workspace, edits: Sequence[Any], *, source: Literal["view"]
    ) -> Any:
        """Apply validated view edits through the core service."""

    def import_workbook_edits(self, workspace: Workspace) -> Any:
        """Import user-column edits written directly in the workbook."""

    def workbook_sync_pending(self, workspace: Workspace) -> bool:
        """Return whether a ledger projection is waiting for the workbook to unlock."""


class UnavailableService:
    """Read-only fallback until Agent A's C4 implementation lands."""

    def apply_edits(
        self, workspace: Workspace, edits: Sequence[Any], *, source: Literal["view"]
    ) -> Any:
        """Reject edits until the core service is available."""
        del workspace, edits, source
        raise RuntimeError("the CareerSeer edit service is not available yet")

    def import_workbook_edits(self, workspace: Workspace) -> None:
        """Do nothing while the core service is unavailable."""
        del workspace

    def workbook_sync_pending(self, workspace: Workspace) -> bool:
        """Check the durable marker even before the core service is available."""
        return (workspace.ledgers / ".workbook-sync-pending").is_file()


class ViewHTTPServer(ThreadingHTTPServer):
    """A configured HTTP server that exposes only one leads directory."""

    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(
        self,
        workspace: Workspace,
        service: ServiceProtocol,
        port: int,
        token: str,
        page_html: str,
    ) -> None:
        """Bind the handler to the loopback interface and retain its C4 context."""
        self.workspace = workspace
        self.service = service
        self.token = token
        self.page_html = page_html
        self.security_headers = response_security_headers(page_html)
        super().__init__(("127.0.0.1", port), _handler_type())

    @property
    def url(self) -> str:
        """Return the browser URL, keeping the session token in its fragment."""
        return f"http://127.0.0.1:{self.server_port}/#{self.token}"


def _handler_type() -> type[BaseHTTPRequestHandler]:
    """Create the handler class without storing per-server state globally."""

    class ViewRequestHandler(BaseHTTPRequestHandler):
        server: ViewHTTPServer
        protocol_version = "HTTP/1.1"

        def log_message(self, _format: str, *_args: object) -> None:
            # Do not log request targets, query strings, edit payloads or token-bearing headers.
            return

        def send_error(
            self, code: int, message: str | None = None, explain: str | None = None
        ) -> None:
            # Keep even stdlib-generated errors under the same no-store/security policy.
            del explain
            if not self._headers_ok():
                return
            self._send_json(HTTPStatus(code), {"error": message or HTTPStatus(code).phrase})

        def _headers_ok(self) -> bool:
            expected = {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }
            host = self.headers.get("Host", "").lower()
            if host in expected:
                return True
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Host header"})
            return False

        def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(int(status))
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in self.server.security_headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: HTTPStatus, value: Any) -> None:
            try:
                body = json.dumps(
                    _jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            except (TypeError, ValueError):
                status = HTTPStatus.INTERNAL_SERVER_ERROR
                body = b'{"error":"response could not be encoded"}'
            self._send(status, body, "application/json; charset=utf-8")

        def _path(self) -> str | None:
            try:
                path = unquote(urlsplit(self.path).path, errors="strict")
            except (UnicodeDecodeError, ValueError):
                return None
            if not path.startswith("/") or "\\" in path or "\x00" in path:
                return None
            return path

        def do_GET(self) -> None:
            if not self._headers_ok():
                return
            path = self._path()
            if path in ("/", f"/{PAGE_FILENAME}"):
                page = _safe_leads_file(self.server.workspace.leads, PAGE_FILENAME)
                if page is None or not page.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "network page not found"})
                    return
                self._send(HTTPStatus.OK, page.read_bytes(), "text/html; charset=utf-8")
                return
            if path == f"/{WORKBOOK_FILENAME}":
                workbook = _safe_leads_file(self.server.workspace.leads, WORKBOOK_FILENAME)
                if workbook is None or not workbook.is_file():
                    self._send_json(
                        HTTPStatus.NOT_FOUND, {"error": f"{WORKBOOK_FILENAME} not found"}
                    )
                    return
                self._send(
                    HTTPStatus.OK,
                    workbook.read_bytes(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                return
            if path == "/api/state":
                self._send_json(HTTPStatus.OK, _state(self.server.workspace))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._headers_ok():
                return
            if self._path() != "/api/edits":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            supplied = self.headers.get(TOKEN_HEADER, "")
            if not supplied or not hmac.compare_digest(supplied, self.server.token):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "invalid session token"})
                return
            raw_length = self.headers.get("Content-Length", "")
            try:
                length = int(raw_length)
            except ValueError:
                self._send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length is required"})
                return
            if length < 0 or length > MAX_BODY_BYTES:
                self._send_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "request body is too large"}
                )
                return
            try:
                payload = json.loads(self.rfile.read(length))
                edits = _validate_edits(payload)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            try:
                result = self.server.service.apply_edits(
                    self.server.workspace, edits, source="view"
                )
            except (CareerSeerError, RuntimeError, OSError) as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
                return
            except ValueError as exc:
                # The service rejects edits it cannot apply (unknown posting, bad edge).
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except Exception:  # noqa: BLE001 - the browser must always get an answer.
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "the edit could not be applied"}
                )
                return
            self._send_json(HTTPStatus.OK, result)

        def do_HEAD(self) -> None:
            if not self._headers_ok():
                return
            self._send(
                HTTPStatus.METHOD_NOT_ALLOWED,
                b"",
                "application/json; charset=utf-8",
            )

        def do_PUT(self) -> None:
            if not self._headers_ok():
                return
            self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"})

        def do_DELETE(self) -> None:
            if not self._headers_ok():
                return
            self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"})

        def do_OPTIONS(self) -> None:
            if not self._headers_ok():
                return
            self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"})

    return ViewRequestHandler


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict

        return asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, (list, tuple)):
        return list(value)
    return value


def _validate_edits(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list) or not payload:
        raise ValueError("request body must be a non-empty JSON list of edits")
    if len(payload) > 100:
        raise ValueError("at most 100 edits may be sent at once")
    parsed: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict) or item.get("kind") not in _EDIT_KINDS:
            raise ValueError("each edit must have a supported kind")
        kind = item["kind"]
        edit = dict(item)
        if kind == "rescore":
            if not isinstance(edit.get("posting_id"), str):
                raise ValueError("rescore edit needs a posting_id")
            value = edit.get("score")
            if value is not None and (not _finite_number(value) or not 0 <= float(value) <= 1):
                raise ValueError("score must be a number in [0, 1] or null")
            edit["score"] = None if value is None else float(value)
        elif kind == "status":
            if not isinstance(edit.get("posting_id"), str):
                raise ValueError("status edit needs a posting_id")
            status = edit.get("status")
            if status is not None and status not in _STATUSES:
                raise ValueError("status is not a supported feedback status")
        elif kind == "notes":
            if not isinstance(edit.get("posting_id"), str) or not isinstance(
                edit.get("notes"), str
            ):
                raise ValueError("notes edit needs a posting_id and string notes")
        elif kind == "edge":
            a, b = edit.get("a"), edit.get("b")
            if not isinstance(a, str) or not isinstance(b, str) or a == b:
                raise ValueError("edge edit needs two distinct posting IDs")
            edit["a"], edit["b"] = sorted((a, b))
            if edit.get("op") not in _EDGE_OPS:
                raise ValueError("edge operation is not supported")
            strength = edit.get("strength")
            if strength is not None and (
                not _finite_number(strength) or not 0 <= float(strength) <= 1
            ):
                raise ValueError("edge strength must be a number in [0, 1] or null")
            edit["strength"] = None if strength is None else float(strength)
        elif kind == "pin":
            if not isinstance(edit.get("posting_id"), str):
                raise ValueError("pin edit needs a posting_id")
            x, y = edit.get("x"), edit.get("y")
            if (x is None) != (y is None):
                raise ValueError("pin coordinates must both be numbers or both be null")
            if x is not None and y is not None and (not _finite_number(x) or not _finite_number(y)):
                raise ValueError("pin coordinates must be finite numbers")
            if x is not None and y is not None:
                edit["x"], edit["y"] = float(x), float(y)
        parsed.append(edit)
    return parsed


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _safe_leads_file(leads_dir: Path, name: str) -> Path | None:
    """Resolve one allowlisted file and reject symlinks that escape the leads folder."""
    root = leads_dir.resolve()
    candidate = leads_dir / name
    try:
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root):
            return None
    except (OSError, RuntimeError):
        return None
    if name.startswith("."):
        return None
    return resolved


def _lock_probe(workbook: Path) -> bool:
    """Report a workbook lock without keeping a file handle open."""
    if not workbook.exists():
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        create_file = ctypes.windll.kernel32.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        handle = create_file(str(workbook), 0x80000000, 0, None, 3, 0x80, None)
        invalid = ctypes.c_void_p(-1).value
        if handle == invalid:
            return True
        ctypes.windll.kernel32.CloseHandle(handle)
        return False
    else:  # noqa: RET505 - an explicit else keeps mypy --platform win32 from flagging it unreachable
        try:
            with workbook.open("rb"):
                return False
        except OSError:
            return True


def _state(workspace: Workspace) -> dict[str, Any]:
    workbook = _safe_leads_file(workspace.leads, WORKBOOK_FILENAME)
    mtime: int | None = None
    locked = False
    if workbook is not None and workbook.is_file():
        try:
            mtime = workbook.stat().st_mtime_ns
            locked = _lock_probe(workbook)
        except OSError:
            locked = True
    last_status: str | None = None
    run_ids = workspace.run_ids()
    if run_ids:
        try:
            last_status = read_manifest(workspace.manifest_path(run_ids[-1])).status
        except CareerSeerError:
            last_status = "unknown"
    return {"workbook_mtime": mtime, "locked": locked, "live": True, "last_run_status": last_status}


def _ensure_page(workspace: Workspace) -> tuple[str, Path | None]:
    workbook = _safe_leads_file(workspace.leads, WORKBOOK_FILENAME)
    page = _safe_leads_file(workspace.leads, PAGE_FILENAME)
    if page is None:
        return render({"meta": {}, "leads": [], "edges": [], "clusters": [], "runs": []}), None
    if workbook is not None and workbook.is_file():
        try:
            model = workbook_model(workbook)
        except Exception:  # noqa: BLE001 - malformed workbook errors become a user-facing state.
            message = f"Could not read leads/{WORKBOOK_FILENAME}. Check the workbook and try again."
            model = {
                "meta": {"load_error": message},
                "leads": [],
                "edges": [],
                "clusters": [],
                "runs": [],
            }
            write_page(workspace.leads, model)
            return render(model), page
        write_page(workspace.leads, model)
        return page.read_text(encoding="utf-8"), page
    model = {"meta": {"no_workbook": True}, "leads": [], "edges": [], "clusters": [], "runs": []}
    write_page(workspace.leads, model)
    return render(model), page


class WorkbookWatcher:
    """Poll the workbook and import Excel edits when its file timestamp changes."""

    def __init__(
        self,
        workspace: Workspace,
        service: ServiceProtocol,
        *,
        interval: float = 1.0,
        on_change: Any = None,
    ) -> None:
        self.workspace = workspace
        self.service = service
        self.interval = interval
        self.on_change = on_change
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._retry_pending = False
        self._failures = 0
        self.max_retries = 5
        workbook = _safe_leads_file(workspace.leads, WORKBOOK_FILENAME)
        self._mtime = _mtime(workbook)

    def start(self) -> None:
        """Start the workbook watcher and HTTP listener, then optionally launch a browser."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._watch, name="careerseer-workbook-watcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop the watcher and wait briefly for its worker thread."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(1.0, self.interval + 0.5))
            self._thread = None

    def _watch(self) -> None:
        workbook = _safe_leads_file(self.workspace.leads, WORKBOOK_FILENAME)
        while not self._stop.wait(self.interval):
            current = _mtime(workbook)
            mtime_changed = current is not None and current != self._mtime
            if not (mtime_changed or self._retry_pending or self._sync_pending()):
                continue
            # Any failure must leave this thread alive: an uncaught exception would stop
            # Excel edits from syncing for the rest of the session without telling anyone.
            # A half-saved workbook (BadZipFile, KeyError from openpyxl) is retried on the
            # next ticks; a file that keeps failing is skipped until its timestamp changes.
            try:
                result = self.service.import_workbook_edits(self.workspace)
            except Exception:  # noqa: BLE001
                self._record_failure(current)
                continue
            self._retry_pending = _result_locked(result) or self._sync_pending()
            if self._retry_pending:
                continue
            if callable(self.on_change):
                try:
                    self.on_change()
                except Exception:  # noqa: BLE001
                    self._record_failure(current)
                    continue
            self._failures = 0
            self._mtime = _mtime(workbook) or current

    def _record_failure(self, current: int | None) -> None:
        self._failures += 1
        if self._failures >= self.max_retries:
            self._failures = 0
            self._retry_pending = False
            self._mtime = current
        else:
            self._retry_pending = True

    def _sync_pending(self) -> bool:
        check = getattr(self.service, "workbook_sync_pending", None)
        if callable(check):
            try:
                return bool(check(self.workspace))
            except (CareerSeerError, OSError, RuntimeError):
                return True
        return (self.workspace.ledgers / ".workbook-sync-pending").is_file()


def _mtime(path: Path | None) -> int | None:
    if path is None:
        return None
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


class ViewServer:
    """Manage the HTTP server, workbook watcher, browser launch and shutdown."""

    def __init__(
        self,
        workspace: Workspace,
        *,
        service: ServiceProtocol | None = None,
        port: int = 0,
        open_browser: bool = True,
        browser_opener: Any = webbrowser.open,
        token_factory: Any = secrets.token_urlsafe,
        watch_interval: float = 1.0,
    ) -> None:
        self.workspace = workspace
        self.service = service if service is not None else _default_service()
        token = token_factory(32)
        page_html, self.page_path = _ensure_page(workspace)
        self.httpd = ViewHTTPServer(workspace, self.service, port, token, page_html)
        self.open_browser = open_browser
        self.browser_opener = browser_opener
        self.watcher = WorkbookWatcher(
            workspace, self.service, interval=watch_interval, on_change=self._refresh_page
        )

    @property
    def url(self) -> str:
        """Return the local URL for the browser session."""
        return self.httpd.url

    def start(self) -> None:
        """Start background workers and launch the view without blocking the caller."""
        self.watcher.start()
        thread = threading.Thread(
            target=self.httpd.serve_forever, name="careerseer-view-server", daemon=True
        )
        self._server_thread = thread
        thread.start()
        if self.open_browser:
            self.browser_opener(self.url)

    def serve_forever(self) -> None:
        """Run the view until interrupted, then stop its workers cleanly."""
        self.start()
        try:
            self._server_thread.join()
        except KeyboardInterrupt:
            pass
        finally:
            self.close()

    def close(self) -> None:
        """Stop all worker threads and close the listening socket."""
        self.watcher.stop()
        thread = getattr(self, "_server_thread", None)
        if thread is not None and thread.is_alive():
            self.httpd.shutdown()
        self.httpd.server_close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)

    def _refresh_page(self) -> None:
        """Rebuild the snapshot page and matching CSP after a workbook import."""
        workbook = _safe_leads_file(self.workspace.leads, WORKBOOK_FILENAME)
        if workbook is None or not workbook.is_file():
            return
        model = workbook_model(workbook)
        html = render(model)
        page = _safe_leads_file(self.workspace.leads, PAGE_FILENAME)
        if page is None:
            return
        page.write_text(html, encoding="utf-8", newline="\n")
        self.httpd.page_html = html
        self.httpd.security_headers = response_security_headers(html)


def _default_service() -> ServiceProtocol:
    try:
        service_module = importlib.import_module("careerseer.service")
    except ImportError:
        return UnavailableService()

    class BoundService:
        def apply_edits(
            self, workspace: Workspace, edits: Sequence[Any], *, source: Literal["view"]
        ) -> Any:
            return service_module.apply_edits(workspace, edits, source=source)

        def import_workbook_edits(self, workspace: Workspace) -> Any:
            return service_module.import_workbook_edits(workspace)

        def workbook_sync_pending(self, workspace: Workspace) -> bool:
            check = getattr(service_module, "workbook_sync_pending", None)
            if callable(check):
                return bool(check(workspace))
            return (workspace.ledgers / ".workbook-sync-pending").is_file()

    return BoundService()


def _result_locked(result: Any) -> bool:
    if isinstance(result, Mapping):
        return bool(result.get("locked", False))
    return bool(getattr(result, "locked", False))


def start_view(
    workspace: Workspace,
    *,
    service: ServiceProtocol | None = None,
    port: int = 0,
    no_browser: bool = False,
    browser_opener: Any = webbrowser.open,
) -> None:
    """Run the local view until Ctrl+C, then stop the watcher and HTTP listener."""
    ViewServer(
        workspace,
        service=service,
        port=port,
        open_browser=not no_browser,
        browser_opener=browser_opener,
    ).serve_forever()
