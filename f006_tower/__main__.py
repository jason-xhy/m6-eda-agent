"""CLI entry point for F006 Control Tower: snapshot | render-html | serve."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Sequence

from f006_export.envelope import Registration

from .projection import ControlTowerProjection, Principal, ProjectConfig
from .server import create_server
from .ui import render_dashboard_html


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_projection_from_file(state_path: Path | None) -> tuple[ControlTowerProjection, Principal]:
    projection = ControlTowerProjection()
    if state_path is None:
        return projection, Principal("owner", frozenset())

    raw = json.loads(state_path.read_text(encoding="utf-8"))
    allowed: set[str] = set()
    for p in raw.get("projects", []):
        cfg = ProjectConfig(
            project_id=p["project_id"],
            name=p.get("name", p["project_id"]),
            repo_allowlist=tuple(p.get("repo_allowlist", ())),
            branch_allowlist=tuple(p.get("branch_allowlist", ())),
            stages=frozenset(p.get("stages", ())),
        )
        projection.register_project(cfg)
        allowed.add(cfg.project_id)
    for s in raw.get("streams", []):
        projection.register_stream(
            Registration(
                stream=s["stream"],
                system=s["system"],
                device=s["device"],
                project=s["project"],
                task_ids=frozenset(s.get("task_ids", ())),
                message_ids=frozenset(s.get("message_ids", ())),
                worker_ids=frozenset(s.get("worker_ids", ())),
                stages=frozenset(s.get("stages", ())),
            )
        )
    for ev in raw.get("envelopes", []):
        projection.ingest_envelope(
            json.dumps(ev, separators=(",", ":")).encode("utf-8"),
            received_at=raw.get("received_at", _utc_now()),
        )
    principal = Principal(
        principal_id="owner",
        allowed_projects=frozenset(allowed),
        complete_streams=frozenset(raw.get("complete_streams", ())),
        device_wide=bool(raw.get("device_wide", False)),
    )
    return projection, principal


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="f006_tower")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("snapshot", "render-html", "serve"):
        p = sub.add_parser(name)
        p.add_argument("--state", type=Path, default=None)
        if name in ("snapshot", "render-html"):
            p.add_argument("--project", default=None)
            p.add_argument("--now", default=None)
        if name == "render-html":
            p.add_argument("--output", type=Path, default=None)
        if name == "serve":
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--port", type=int, default=8766)

    args = parser.parse_args(argv)
    projection, principal = _load_projection_from_file(args.state)

    if args.command == "snapshot":
        snap = projection.snapshot(principal, now_utc=args.now or _utc_now(), project_id=args.project)
        print(json.dumps(snap, indent=2, sort_keys=True))
        return 0

    if args.command == "render-html":
        snap = projection.snapshot(principal, now_utc=args.now or _utc_now(), project_id=args.project)
        html_doc = render_dashboard_html(snap)
        if args.output is not None:
            args.output.write_text(html_doc, encoding="utf-8")
        else:
            print(html_doc)
        return 0

    server = create_server(projection, host=args.host, port=args.port, default_principal=principal)
    try:
        server.serve_forever()
    except KeyboardInterrupt:  # pragma: no cover
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
