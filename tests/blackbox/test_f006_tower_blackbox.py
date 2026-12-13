"""Black-box acceptance tests for f006_tower (all 16 §13 cases + HTTP/CLI/Watchdog)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from f006_export.envelope import Registration, canonical, digest

from f006_tower import (
    ControlTowerProjection,
    DeliveryRecord,
    EvidenceRecord,
    MilestoneSpec,
    Principal,
    ProjectConfig,
    QualityGateRecord,
    TaskMetadata,
    WatchdogEpochAuthority,
    WatchdogSessionRegistration,
    WorkerReadFailure,
    create_server,
    render_dashboard_html,
)
from f006_tower.__main__ import main as cli_main


COMMIT_A = "a" * 40
STAMP = "2026-12-10T01:20:00Z"


def _env(
    *,
    event_id: str,
    event_type: str,
    system: str,
    component: str,
    device_id: str,
    stream_id: str,
    sequence: int,
    occurred_at: str,
    observed_at: str,
    project_id: str,
    task_id: str | None,
    attempt: int | None,
    candidate_commit: str | None,
    payload: dict,
    schema_version: str = "1",
) -> bytes:
    return canonical({
        "schema_version": schema_version,
        "event_id": event_id,
        "event_type": event_type,
        "source": {"system": system, "component": component, "device_id": device_id},
        "source_stream_id": stream_id,
        "source_sequence": sequence,
        "occurred_at": occurred_at,
        "observed_at": observed_at,
        "project_id": project_id,
        "task_id": task_id,
        "attempt": attempt,
        "candidate_commit": candidate_commit,
        "payload": payload,
        "payload_sha256": digest(canonical(payload)),
        "visibility": "owner_private",
        "evidence_refs": [],
    })


class BlackBoxTowerTests(unittest.TestCase):
    def _build_base_projection(self) -> tuple[ControlTowerProjection, Principal, WatchdogEpochAuthority]:
        auth = WatchdogEpochAuthority()
        proj = ControlTowerProjection(watchdog_authority=auth)
        proj.register_project(
            ProjectConfig(
                project_id="proj-pilot",
                name="Pilot Project",
                repo_allowlist=("org/pilot",),
                branch_allowlist=("main",),
                stages=frozenset({"requirements", "design", "implementation", "evaluation"}),
            )
        )
        proj.register_project(ProjectConfig(project_id="proj-private", name="Private Project"))
        proj.register_stream(
            Registration(
                stream="s-f3", system="F003", device="mac-1", project="proj-pilot",
                task_ids=frozenset({"task-1"}),
                stages=frozenset({"requirements", "design", "implementation", "evaluation"}),
            )
        )
        proj.register_stream(
            Registration(
                stream="s-f2", system="F002", device="mac-1", project="proj-pilot",
                task_ids=frozenset({"task-1"}), message_ids=frozenset({"msg-1"}),
            )
        )
        wd_reg = WatchdogSessionRegistration(
            device_id="mac-1", system="Watchdog", publisher="wd-pub", session_id="sess-1",
            epoch=1, stream_id="s-wd-1", allowed_scopes=frozenset({"proj-pilot"}),
            worker_ids=frozenset({"daemon-a", "daemon-b"}),
        )
        self.assertEqual(proj.register_watchdog_session(wd_reg).status, "accepted")
        owner = Principal("owner", frozenset({"proj-pilot"}), complete_streams=frozenset({"s-f3", "s-f2", "s-wd-1"}))
        return proj, owner, auth

    def test_cases_1_to_8_dimensions_gates_and_states(self) -> None:
        proj, owner, _auth = self._build_base_projection()
        # Case 1, 5: Fresh task (running lifecycle + blocked stage), worker, delivery, gate independently
        proj.ingest_envelope(_env(
            event_id="e-lc-1", event_type="task.lifecycle_observed",
            system="F003", component="supervisor", device_id="mac-1", stream_id="s-f3", sequence=1,
            occurred_at="2026-12-10T01:19:00Z", observed_at=STAMP, project_id="proj-pilot",
            task_id="task-1", attempt=1, candidate_commit=COMMIT_A, payload={"state": "running"},
        ), received_at=STAMP)
        proj.ingest_envelope(_env(
            event_id="e-st-1", event_type="task.stage_changed",
            system="F003", component="supervisor", device_id="mac-1", stream_id="s-f3", sequence=2,
            occurred_at="2026-12-10T01:19:10Z", observed_at=STAMP, project_id="proj-pilot",
            task_id="task-1", attempt=1, candidate_commit=COMMIT_A,
            payload={"previous_stage": "design", "stage": "implementation"},
        ), received_at=STAMP)
        proj.set_task_metadata(TaskMetadata(
            project_id="proj-pilot", task_id="task-1", stage_blocked=True,
            milestones=(MilestoneSpec("m1", 60, True), MilestoneSpec("m2", 40, False)),
            milestones_predeclared=True,
        ))
        # Case 2 & 3: daemon-a is fresh idle; daemon-b has missing heartbeat -> unobserved
        proj.ingest_envelope(_env(
            event_id="e-wd-a", event_type="worker.observed",
            system="Watchdog", component="watchdog", device_id="mac-1", stream_id="s-wd-1", sequence=1,
            occurred_at="2026-12-10T01:19:30Z", observed_at=STAMP, project_id="proj-pilot",
            task_id=None, attempt=None, candidate_commit=None,
            payload={"worker_id": "daemon-a", "phase": "idle", "raw_freshness": "recent", "heartbeat_at": "2026-12-10T01:19:30Z"},
        ), received_at=STAMP)
        # Case 6: F002 unknown delivery preserved
        proj.ingest_envelope(_env(
            event_id="e-f2-1", event_type="delivery.state_observed",
            system="F002", component="delivery", device_id="mac-1", stream_id="s-f2", sequence=1,
            occurred_at="2026-12-10T01:19:20Z", observed_at=STAMP, project_id="proj-pilot",
            task_id="task-1", attempt=1, candidate_commit=None,
            payload={"message_id": "msg-1", "state": "unknown"},
        ), received_at=STAMP)
        # Case 7 & 8: Green CI without independent Evaluator or F005 blocks acceptance
        proj.record_quality_gate(QualityGateRecord(
            project_id="proj-pilot", task_id="task-1", attempt=1, candidate_commit=COMMIT_A,
            role="ci", gate_kind="blackbox", status="passed", provenance_verified=True,
            reviewer_id="github-actions", passed_count=10,
        ))

        snap = proj.snapshot(owner, now_utc=STAMP)
        t = snap["tasks"][0]
        self.assertEqual((t["lifecycle_state"], t["stage"], t["stage_blocked"]), ("running", "implementation", True))
        self.assertEqual(t["progress_pct"], 60.0)
        self.assertEqual(t["quality_gates"]["evaluator_accepted"], False)
        self.assertEqual(t["quality_gates"]["f005_present"], False)
        self.assertEqual(t["quality_gates"]["rollup_status"], "blocked")
        workers = {w["worker_id"]: w for w in snap["workers"]}
        self.assertEqual((workers["daemon-a"]["freshness"], workers["daemon-a"]["phase"]), ("fresh", "idle"))
        self.assertEqual(workers["daemon-b"]["freshness"], "unobserved")
        self.assertEqual(snap["deliveries"][0]["state"], "unknown")

    def test_cases_9_to_16_and_watchdog_epoch_rebuild_and_http(self) -> None:
        proj, owner, auth = self._build_base_projection()
        # Case 15: 179s fresh vs 180s stale, explicit read failure -> unavailable with separate cache age
        proj.ingest_envelope(_env(
            event_id="e-wd-1", event_type="worker.observed",
            system="Watchdog", component="watchdog", device_id="mac-1", stream_id="s-wd-1", sequence=1,
            occurred_at="2026-12-10T01:00:00Z", observed_at="2026-12-10T01:00:01Z", project_id="proj-pilot",
            task_id=None, attempt=None, candidate_commit=None,
            payload={"worker_id": "daemon-a", "phase": "polling", "raw_freshness": "recent", "heartbeat_at": "2026-12-10T01:00:00Z"},
        ), received_at=STAMP)

        snap_179 = proj.snapshot(owner, now_utc="2026-12-10T01:02:59Z")
        self.assertEqual(snap_179["overview"]["live_worker_count"], 1)
        snap_180 = proj.snapshot(owner, now_utc="2026-12-10T01:03:00Z")
        self.assertEqual(snap_180["overview"]["live_worker_count"], 0)
        wa_180 = [w for w in snap_180["workers"] if w["worker_id"] == "daemon-a"][0]
        self.assertEqual((wa_180["freshness"], wa_180["as_of"]), ("stale", "2026-12-10T01:00:00Z"))

        proj.record_worker_read_failure(WorkerReadFailure("proj-pilot", "daemon-a", "busy", "2026-12-10T01:02:59Z"))
        snap_fail = proj.snapshot(owner, now_utc="2026-12-10T01:02:59Z")
        wa_fail = [w for w in snap_fail["workers"] if w["worker_id"] == "daemon-a"][0]
        self.assertEqual((wa_fail["freshness"], wa_fail["cache_freshness"], wa_fail["read_error"]), ("unavailable", "fresh", "busy"))
        proj.clear_worker_read_failure("proj-pilot", "daemon-a")

        # Case 16: Dotmail unavailable does not affect dashboard
        proj.set_dotmail_status(enabled=True, status="unavailable")
        html_doc = render_dashboard_html(proj.snapshot(owner, now_utc="2026-12-10T01:02:59Z"))
        # Case 13 & 14: No private project, no secret/PAT, no write controls in HTML
        self.assertNotIn("proj-private", html_doc)
        self.assertNotIn("ghp_", html_doc)
        self.assertNotIn("form-action &#x27;self&#x27;", html_doc)
        self.assertIn("form-action &#x27;none&#x27;", html_doc)

        # Watchdog Epoch 1/2 rebuild checks (§13)
        reg1 = proj._watchdog_registrations[("mac-1", "Watchdog")][0]
        wd_ev1 = _env(
            event_id="e-wd-1", event_type="worker.observed",
            system="Watchdog", component="watchdog", device_id="mac-1", stream_id="s-wd-1", sequence=1,
            occurred_at="2026-12-10T01:00:00Z", observed_at="2026-12-10T01:00:01Z", project_id="proj-pilot",
            task_id=None, attempt=None, candidate_commit=None,
            payload={"worker_id": "daemon-a", "phase": "polling", "raw_freshness": "recent", "heartbeat_at": "2026-12-10T01:00:00Z"},
        )
        # Rebuild epoch 1 backup against epoch 1 authority -> original as-of value restored
        rebuilt1 = ControlTowerProjection()
        rebuilt1.register_project(ProjectConfig("proj-pilot", "Pilot Project"))
        res1 = rebuilt1.rebuild_watchdog_state(
            device_id="mac-1", registrations=[reg1], envelopes=[wd_ev1], authority=auth, received_at=STAMP,
        )
        self.assertEqual(res1["status"], "available")
        self.assertEqual(rebuilt1.snapshot(owner, now_utc="2026-12-10T01:02:59Z")["workers"][0]["freshness"], "fresh")

        # Advance to epoch 2 (no scan yet) -> unobserved
        reg2 = WatchdogSessionRegistration(
            device_id="mac-1", system="Watchdog", publisher="wd-pub", session_id="sess-2",
            epoch=2, stream_id="s-wd-2", allowed_scopes=frozenset({"proj-pilot"}),
            worker_ids=frozenset({"daemon-a", "daemon-b"}),
        )
        self.assertEqual(proj.register_watchdog_session(reg2).status, "accepted")
        snap_ep2 = proj.snapshot(owner, now_utc="2026-12-10T01:02:59Z")
        self.assertEqual(snap_ep2["workers"][0]["freshness"], "unobserved")

        # Rebuild epoch 1 backup against epoch 2 authority (missing tail) -> unavailable
        rebuilt_missing_tail = ControlTowerProjection()
        rebuilt_missing_tail.register_project(ProjectConfig("proj-pilot", "Pilot Project"))
        res_tail = rebuilt_missing_tail.rebuild_watchdog_state(
            device_id="mac-1", registrations=[reg1], envelopes=[wd_ev1], authority=auth, received_at=STAMP,
        )
        self.assertEqual(res_tail["status"], "unavailable")
        self.assertEqual(rebuilt_missing_tail.snapshot(owner, now_utc="2026-12-10T01:02:59Z")["workers"][0]["freshness"], "unavailable")

        # Checkpoint authority unreadable -> unavailable
        auth.set_unavailable(True, "corrupt")
        rebuilt_unreadable = ControlTowerProjection()
        rebuilt_unreadable.register_project(ProjectConfig("proj-pilot", "Pilot Project"))
        res_unr = rebuilt_unreadable.rebuild_watchdog_state(
            device_id="mac-1", registrations=[reg1, reg2], envelopes=[wd_ev1], authority=auth, received_at=STAMP,
        )
        self.assertEqual(res_unr["status"], "unavailable")

    def test_http_server_loopback_readonly_405_403_and_cli(self) -> None:
        proj, owner, _auth = self._build_base_projection()
        # Non-loopback host rejected
        with self.assertRaises(ValueError):
            create_server(proj, host="0.0.0.0", port=0, default_principal=owner)

        server = create_server(proj, host="127.0.0.1", port=0, default_principal=owner, clock=lambda: STAMP)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # GET / -> 200 HTML with CSP
            with urlopen(f"http://127.0.0.1:{port}/") as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("form-action 'none'", resp.headers.get("Content-Security-Policy", ""))
                body = resp.read().decode("utf-8")
                self.assertIn("Pilot Project", body)

            # GET /api/snapshot -> 200 JSON
            with urlopen(f"http://127.0.0.1:{port}/api/snapshot") as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["projects"][0]["project_id"], "proj-pilot")

            # GET unauthorized project -> 403
            with self.assertRaises(HTTPError) as ctx403:
                urlopen(f"http://127.0.0.1:{port}/api/projects/proj-private")
            self.assertEqual(ctx403.exception.code, 403)

            # POST/PUT/PATCH/DELETE -> 405
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                req = Request(f"http://127.0.0.1:{port}/api/snapshot", method=method, data=b"{}")
                with self.assertRaises(HTTPError) as ctx405:
                    urlopen(req)
                self.assertEqual(ctx405.exception.code, 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        # CLI snapshot & render-html
        with tempfile.TemporaryDirectory() as root:
            out_html = Path(root) / "dash.html"
            self.assertEqual(cli_main(["snapshot", "--now", STAMP]), 0)
            self.assertEqual(cli_main(["render-html", "--now", STAMP, "--output", str(out_html)]), 0)
            self.assertTrue(out_html.is_file())
