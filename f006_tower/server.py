"""Loopback-only, read-only HTTP server for F006 Control Tower."""

from __future__ import annotations

from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .projection import ControlTowerProjection, Principal, UnauthorizedError
from .ui import CSP_POLICY, render_dashboard_html


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TowerHTTPServer(ThreadingHTTPServer):
    """Loopback-only read-only HTTP server."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        *,
        projection: ControlTowerProjection,
        principal_resolver: Callable[[Any], Principal | None],
        clock: Callable[[], str] = _utc_now,
    ) -> None:
        host, _port = server_address
        if host not in LOOPBACK_HOSTS:
            raise ValueError(f"f006_tower must bind to loopback only, got {host!r}")
        self.projection = projection
        self.principal_resolver = principal_resolver
        self.clock = clock
        super().__init__(server_address, RequestHandlerClass)


class _TowerRequestHandler(BaseHTTPRequestHandler):
    server: TowerHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # pragma: no cover - quiet test output
        return

    def _send_bytes(self, status: int, content_type: str, body: bytes, *, head_only: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP_POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _send_json(self, status: int, payload: Any, *, head_only: bool = False) -> None:
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", body, head_only=head_only)

    def _reject_write(self) -> None:
        body = json.dumps({"error": "method_not_allowed"}).encode("utf-8")
        self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        self._reject_write()

    def do_PUT(self) -> None:
        self._reject_write()

    def do_PATCH(self) -> None:
        self._reject_write()

    def do_DELETE(self) -> None:
        self._reject_write()

    def do_OPTIONS(self) -> None:
        self._reject_write()

    def do_HEAD(self) -> None:
        self._handle_read(head_only=True)

    def do_GET(self) -> None:
        self._handle_read(head_only=False)

    def _handle_read(self, *, head_only: bool) -> None:
        principal = self.server.principal_resolver(self.headers)
        if principal is None:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"}, head_only=head_only)
            return

        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        now_utc = qs.get("now", [self.server.clock()])[0]

        try:
            if path in ("/", "/index.html"):
                project = qs.get("project", [None])[0]
                snap = self.server.projection.snapshot(principal, now_utc=now_utc, project_id=project)
                html_doc = render_dashboard_html(snap).encode("utf-8")
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html_doc, head_only=head_only)
                return

            if path == "/api/snapshot":
                project = qs.get("project", [None])[0]
                snap = self.server.projection.snapshot(principal, now_utc=now_utc, project_id=project)
                self._send_json(HTTPStatus.OK, snap, head_only=head_only)
                return

            if path == "/api/timeline":
                project = qs.get("project", [None])[0]
                task = qs.get("task", [None])[0]
                event_type = qs.get("event_type", [None])[0]
                worker = qs.get("worker", [None])[0]
                commit = qs.get("candidate_commit", [None])[0]
                attempt_raw = qs.get("attempt", [None])[0]
                attempt = int(attempt_raw) if attempt_raw is not None else None
                cursor = int(qs.get("cursor", ["0"])[0])
                limit = min(100, max(1, int(qs.get("limit", ["100"])[0])))
                result = self.server.projection.timeline(
                    principal,
                    project_id=project,
                    task_id=task,
                    attempt=attempt,
                    worker_id=worker,
                    event_type=event_type,
                    candidate_commit=commit,
                    cursor=cursor,
                    limit=limit,
                )
                self._send_json(HTTPStatus.OK, result, head_only=head_only)
                return

            parts = [unquote(seg) for seg in path.strip("/").split("/") if seg]
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "projects":
                snap = self.server.projection.snapshot(principal, now_utc=now_utc, project_id=parts[2])
                self._send_json(HTTPStatus.OK, snap, head_only=head_only)
                return

            if len(parts) == 5 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "tasks":
                snap = self.server.projection.snapshot(principal, now_utc=now_utc, project_id=parts[2])
                matching = [t for t in snap["tasks"] if t["task_id"] == parts[4]]
                if not matching:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"}, head_only=head_only)
                    return
                self._send_json(HTTPStatus.OK, matching[0], head_only=head_only)
                return

            if len(parts) == 4 and parts[0] == "api" and parts[1] == "evidence":
                ev = self.server.projection.evidence_lookup(principal, parts[2], parts[3])
                if ev is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"}, head_only=head_only)
                    return
                self._send_json(HTTPStatus.OK, ev, head_only=head_only)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"}, head_only=head_only)
        except UnauthorizedError:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"}, head_only=head_only)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_request"}, head_only=head_only)


def create_server(
    projection: ControlTowerProjection,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    principal_resolver: Callable[[Any], Principal | None] | None = None,
    default_principal: Principal | None = None,
    clock: Callable[[], str] = _utc_now,
) -> TowerHTTPServer:
    """Create a loopback-only read-only TowerHTTPServer."""
    if principal_resolver is None:
        if default_principal is None:
            default_principal = Principal("owner", frozenset())
        principal_resolver = lambda _headers: default_principal
    return TowerHTTPServer(
        (host, port),
        _TowerRequestHandler,
        projection=projection,
        principal_resolver=principal_resolver,
        clock=clock,
    )
