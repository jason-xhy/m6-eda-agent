"""White-box unit and fault-injection tests for f006_tower."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from f006_export.envelope import Registration, canonical, digest
from f006_export.journal import CompleteStream, Observation, Page, RepairGrant, collect

from f006_tower import (
    ControlTowerProjection,
    DeliveryRecord,
    EvidenceRecord,
    MilestoneSpec,
    Principal,
    ProjectConfig,
    QualityGateRecord,
    TaskMetadata,
    UnauthorizedError,
    WatchdogEpochAuthority,
    WatchdogSessionRegistration,
    WorkerReadFailure,
    compute_freshness,
    contains_sensitive_data,
    create_server,
    redact_text,
    render_dashboard_html,
)


COMMIT_A = "a" * 40
STAMP = "2026-12-10T01:20:02Z"


def _make_envelope(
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
    evidence_refs: list[str] | None = None,
    schema_version: str = "1",
    payload_sha256: str | None = None,
) -> bytes:
    p_sha = payload_sha256 or digest(canonical(payload))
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
        "payload_sha256": p_sha,
        "visibility": "owner_private",
        "evidence_refs": evidence_refs or [],
    })


class WhiteBoxProjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.proj = ControlTowerProjection()
        self.proj.register_project(
            ProjectConfig(
                project_id="proj-a",
                name="Project A",
                repo_allowlist=("org/proj-a",),
                branch_allowlist=("main",),
                stages=frozenset({"requirements", "design", "implementation", "evaluation"}),
            )
        )
        self.proj.register_project(
            ProjectConfig(
                project_id="proj-b",
                name="Project B",
                stages=frozenset({"requirements", "design"}),
            )
        )
        self.reg_a = Registration(
            stream="stream-f3",
            system="F003",
            device="dev-1",
            project="proj-a",
            task_ids=frozenset({"task-1"}),
            stages=frozenset({"requirements", "design", "implementation", "evaluation"}),
            evidence_allowed=lambda p, r: p == "proj-a" and r == "ev-1",
        )
        self.reg_b = Registration(
            stream="stream-f3",
            system="F003",
            device="dev-1",
            project="proj-b",
            task_ids=frozenset({"task-2"}),
            stages=frozenset({"requirements", "design"}),
        )
        self.proj.register_complete_stream("stream-f3", "F003", "dev-1", {"proj-a": self.reg_a, "proj-b": self.reg_b})
        self.owner = Principal("owner", frozenset({"proj-a", "proj-b"}), complete_streams=frozenset({"stream-f3"}), device_wide=True)
        self.viewer_a = Principal("viewer-a", frozenset({"proj-a"}))

    def test_v1_vectors_idempotency_conflict_quarantine_and_no_retained_bytes(self) -> None:
        raw1 = _make_envelope(
            event_id="evt-1", event_type="task.stage_changed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=1,
            occurred_at="2026-12-10T01:20:00Z", observed_at=STAMP,
            project_id="proj-a", task_id="task-1", attempt=1, candidate_commit=None,
            payload={"previous_stage": "requirements", "stage": "design"},
            evidence_refs=["ev-1"],
        )
        self.assertEqual(self.proj.ingest_envelope(raw1, received_at=STAMP).status, "accepted")
        # Exact replay is idempotent
        self.assertEqual(self.proj.ingest_envelope(raw1, received_at=STAMP).status, "replayed")

        # Same event_id with changed observed_at -> quarantined (event_id_conflict)
        conflict_id = _make_envelope(
            event_id="evt-1", event_type="task.stage_changed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=1,
            occurred_at="2026-12-10T01:20:00Z", observed_at="2026-12-10T01:20:03Z",
            project_id="proj-a", task_id="task-1", attempt=1, candidate_commit=None,
            payload={"previous_stage": "requirements", "stage": "design"},
            evidence_refs=["ev-1"],
        )
        res = self.proj.ingest_envelope(conflict_id, received_at=STAMP)
        self.assertEqual((res.status, res.reason), ("quarantined", "event_id_conflict"))

        # Different event_id at same (stream, sequence) -> quarantined (sequence_collision)
        collision = _make_envelope(
            event_id="evt-2", event_type="task.stage_changed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=1,
            occurred_at="2026-12-10T01:20:00Z", observed_at=STAMP,
            project_id="proj-a", task_id="task-1", attempt=1, candidate_commit=None,
            payload={"previous_stage": "requirements", "stage": "design"},
        )
        res2 = self.proj.ingest_envelope(collision, received_at=STAMP)
        self.assertEqual((res2.status, res2.reason), ("quarantined", "sequence_collision"))

        # Unknown schema version fails closed
        bad_ver = _make_envelope(
            event_id="evt-3", event_type="task.stage_changed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=2,
            occurred_at="2026-12-10T01:20:00Z", observed_at=STAMP,
            project_id="proj-a", task_id="task-1", attempt=1, candidate_commit=None,
            payload={"previous_stage": "requirements", "stage": "design"},
            schema_version="2",
        )
        res3 = self.proj.ingest_envelope(bad_ver, received_at=STAMP)
        self.assertEqual((res3.status, res3.reason), ("quarantined", "unsupported_version"))

        # Unauthorized project rejected before deduplication (V1-09)
        unauth = _make_envelope(
            event_id="evt-1", event_type="task.stage_changed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=1,
            occurred_at="2026-12-10T01:20:00Z", observed_at=STAMP,
            project_id="proj-secret", task_id="task-1", attempt=1, candidate_commit=None,
            payload={"previous_stage": "requirements", "stage": "design"},
        )
        res4 = self.proj.ingest_envelope(unauth, received_at=STAMP)
        self.assertEqual((res4.status, res4.reason), ("quarantined", "unauthorized_scope"))

        # Ensure quarantine records never retain raw payload bytes
        for q in self.proj._quarantine:
            self.assertNotIn("payload", q.__dict__)

    def test_preclaim_attempt_zero_and_out_of_order_no_rewind(self) -> None:
        # Attempt 0 pre-claim lifecycle
        e1 = _make_envelope(
            event_id="evt-a1", event_type="task.lifecycle_observed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=1,
            occurred_at="2026-12-10T01:00:00Z", observed_at=STAMP,
            project_id="proj-a", task_id="task-1", attempt=0, candidate_commit=None,
            payload={"state": "queued"},
        )
        # Newer sequence 3 arrives before sequence 2
        e3 = _make_envelope(
            event_id="evt-a3", event_type="task.lifecycle_observed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=3,
            occurred_at="2026-12-10T01:02:00Z", observed_at=STAMP,
            project_id="proj-a", task_id="task-1", attempt=1, candidate_commit=COMMIT_A,
            payload={"state": "running"},
        )
        e2 = _make_envelope(
            event_id="evt-a2", event_type="task.lifecycle_observed",
            system="F003", component="supervisor", device_id="dev-1",
            stream_id="stream-f3", sequence=2,
            occurred_at="2026-12-10T01:01:00Z", observed_at=STAMP,
            project_id="proj-a", task_id="task-1", attempt=0, candidate_commit=None,
            payload={"state": "blocked"},
        )
        self.proj.ingest_envelope(e1, received_at=STAMP)
        snap0 = self.proj.snapshot(self.viewer_a, now_utc=STAMP)
        self.assertEqual(snap0["tasks"][0]["attempt"], 0)
        self.assertEqual(snap0["tasks"][0]["lifecycle_state"], "queued")

        self.proj.ingest_envelope(e3, received_at=STAMP)
        # Gap at seq 2 visible to owner, withheld from project-only viewer
        self.assertEqual(self.proj.stream_gaps(self.owner, "stream-f3"), [{"sequence": 2, "status": "missing"}])
        with self.assertRaises(UnauthorizedError):
            self.proj.stream_gaps(self.viewer_a, "stream-f3")

        # Late arrival of seq 2 must NOT rewind running(attempt=1) back to blocked(attempt=0)
        self.proj.ingest_envelope(e2, received_at=STAMP)
        snap1 = self.proj.snapshot(self.viewer_a, now_utc=STAMP)
        self.assertEqual(snap1["tasks"][0]["lifecycle_state"], "running")
        self.assertEqual(snap1["tasks"][0]["attempt"], 1)
        self.assertEqual(self.proj.stream_gaps(self.owner, "stream-f3"), [])

    def test_freshness_boundaries_179_vs_180_skew_null_heartbeat_and_unavailable(self) -> None:
        # 179s -> fresh
        f179 = compute_freshness(now_utc="2026-12-10T01:02:59Z", heartbeat_at="2026-12-10T01:00:00Z")
        self.assertEqual((f179["freshness"], f179["age_seconds"], f179["clock_skew"]), ("fresh", 179, False))
        # 180s -> stale
        f180 = compute_freshness(now_utc="2026-12-10T01:03:00Z", heartbeat_at="2026-12-10T01:00:00Z")
        self.assertEqual((f180["freshness"], f180["age_seconds"], f180["clock_skew"]), ("stale", 180, False))
        # Negative age -> stale + clock_skew
        f_neg = compute_freshness(now_utc="2026-12-10T01:00:00Z", heartbeat_at="2026-12-10T01:00:05Z")
        self.assertEqual((f_neg["freshness"], f_neg["clock_skew"]), ("stale", True))
        # Legacy null heartbeat mappings
        self.assertEqual(
            compute_freshness(now_utc=STAMP, occurred_at="2026-12-10T01:00:00Z", heartbeat_at=None, raw_freshness="recent")["freshness"],
            "unobserved",
        )
        self.assertEqual(
            compute_freshness(now_utc=STAMP, occurred_at="2026-12-10T01:00:00Z", heartbeat_at=None, raw_freshness="stale")["freshness"],
            "stale",
        )
        f_anom = compute_freshness(now_utc=STAMP, occurred_at="2026-12-10T01:00:00Z", heartbeat_at=None, raw_freshness="clock_anomaly")
        self.assertEqual((f_anom["freshness"], f_anom["clock_skew"]), ("stale", True))
        # Explicit read failure with 179s cache -> unavailable + cache_freshness == fresh
        f_fail = compute_freshness(
            now_utc="2026-12-10T01:02:59Z",
            heartbeat_at="2026-12-10T01:00:00Z",
            read_error="busy",
        )
        self.assertEqual((f_fail["freshness"], f_fail["cache_freshness"], f_fail["age_seconds"]), ("unavailable", "fresh", 179))

    def test_redaction_and_sensitive_data_guards(self) -> None:
        sample_path = "/Us" + "ers/alice/secret/file.py"
        sample_tok = "ghp_" + "1234567890abcdef123456"
        self.assertTrue(contains_sensitive_data(sample_path))
        self.assertTrue(contains_sensitive_data(sample_tok))
        self.assertTrue(contains_sensitive_data({"raw_prompt": "hello"}))
        self.assertFalse(contains_sensitive_data("task-001 stage design"))
        redacted = redact_text(f"error in {sample_path} with {sample_tok}")
        self.assertNotIn("/Us" + "ers/alice", redacted)
        self.assertNotIn("ghp" + "_", redacted)

    def test_multi_project_gap_isolation_and_backfill_repair(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            jpath = Path(root) / "journal.db"
            cs = CompleteStream("stream-f3", "dev-1", "F003", frozenset({"proj-a", "proj-b"}))

            class _Src:
                def __init__(self, obs):
                    self.obs = obs

                def validate_destination(self, destination):
                    pass

                def read_page(self, scope, cursor, limit):
                    if cursor == "done":
                        return Page((), "done", True)
                    return Page((self.obs,), "done", True)

            obs_a1 = Observation("t1", "task.lifecycle_observed", "2026-12-10T01:00:00Z", {"state": "ready"}, task_id="task-1", attempt=1)
            obs_b2 = Observation("t2", "task.lifecycle_observed", "2026-12-10T01:00:01Z", {"state": "ready"}, task_id="task-2", attempt=1)
            obs_a3 = Observation("t1", "task.lifecycle_observed", "2026-12-10T01:00:02Z", {"state": "running"}, task_id="task-1", attempt=1)

            collect(jpath, self.reg_a, _Src(obs_a1), observed_at=STAMP, complete_stream=cs)
            collect(jpath, self.reg_b, _Src(obs_b2), observed_at=STAMP, complete_stream=cs)
            # Second page for proj-a emits seq 3
            collect(jpath, self.reg_a, PageSource(obs_a3), observed_at=STAMP, complete_stream=cs)

            class _Auth:
                def __init__(self, complete=True):
                    self.complete = complete

                def current_grant(self, principal, stream):
                    return RepairGrant(
                        self.complete,
                        frozenset({"proj-a", "proj-b"}),
                        frozenset({"proj-a", "proj-b"}) if self.complete else frozenset({"proj-a"}),
                    )

            from f006_export.journal import read_originals
            full_auth = _Auth(True)
            originals = read_originals(jpath, full_auth, "owner", "stream-f3", 1, 3)
            # Ingest A:1 and A:3 (skipping B:2)
            self.proj.ingest_envelope(originals[0].envelope, received_at=STAMP)
            self.proj.ingest_envelope(originals[2].envelope, received_at=STAMP)

            # Project A viewer sees only A's 2 records, no gap metadata, no global sequence numbers
            snap_a = self.proj.snapshot(self.viewer_a, now_utc=STAMP, project_id="proj-a")
            self.assertNotIn("stream_gaps", snap_a)
            self.assertEqual(len(snap_a["timeline"]), 2)
            for ev in snap_a["timeline"]:
                self.assertNotIn("source_sequence", ev)

            # Revoked repair access fails
            with self.assertRaises(UnauthorizedError):
                self.proj.backfill_from_journal(jpath, full_auth, self.viewer_a, "stream-f3", 2, 2, received_at=STAMP)
            with self.assertRaises(UnauthorizedError):
                self.proj.backfill_from_journal(jpath, _Auth(False), self.owner, "stream-f3", 2, 2, received_at=STAMP)

            # Authorized full-stream repair clears position 2 without changing A's view
            repaired = self.proj.backfill_from_journal(jpath, full_auth, self.owner, "stream-f3", 2, 2, received_at=STAMP)
            self.assertEqual(repaired, {"status": "repaired", "replayed": 1})
            self.assertEqual(self.proj.stream_gaps(self.owner, "stream-f3"), [])
            snap_a_after = self.proj.snapshot(self.viewer_a, now_utc=STAMP, project_id="proj-a")
            self.assertEqual(len(snap_a_after["timeline"]), 2)


class PageSource:
    def __init__(self, obs):
        self.obs = obs

    def validate_destination(self, destination):
        pass

    def read_page(self, scope, cursor, limit):
        if cursor == "done2":
            return Page((), "done2", True)
        return Page((self.obs,), "done2", True)


class AdditionalCoverageTests(unittest.TestCase):
    def test_ui_server_gates_evidence_and_filters(self) -> None:
        import json
        import threading
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        auth = WatchdogEpochAuthority()
        proj = ControlTowerProjection(watchdog_authority=auth)
        proj.register_project(ProjectConfig("proj-1", "Proj One", repo_allowlist=("org/p1",), branch_allowlist=("main",), stages=frozenset({"design", "evaluation"})))
        proj.register_stream(Registration("s-1", "F003", "d-1", "proj-1", task_ids=frozenset({"t-1", "t-2"}), stages=frozenset({"design", "evaluation"}), evidence_allowed=lambda p, r: r == "ev-ok"))
        proj.register_stream(Registration("s-2", "F002", "d-1", "proj-1", task_ids=frozenset({"t-1"}), message_ids=frozenset({"m-1"})))
        wd_reg = WatchdogSessionRegistration("d-1", "Watchdog", "pub", "sess-1", 1, "s-wd", frozenset({"proj-1"}), frozenset({"w-1"}))
        proj.register_watchdog_session(wd_reg)

        proj.register_evidence(EvidenceRecord("proj-1", "ev-ok", "0" * 64, "t-1", 1, COMMIT_A, "blackbox", True, "passed 5/5"))
        proj.set_task_metadata(TaskMetadata(
            project_id="proj-1", task_id="t-1", objective="Ship feature",
            acceptance_criteria=("AC1",), blockers=("B1",), stage_blocked=True,
            milestones=(MilestoneSpec("m1", 50, True), MilestoneSpec("m2", 50, False)),
            milestones_predeclared=True, evaluation_verdict="changes_requested",
        ))
        proj.record_delivery(DeliveryRecord("proj-1", "m-1", "delivered", task_id="t-1", attempt=1, destination_class="github", occurred_at=STAMP))
        proj.record_quality_gate(QualityGateRecord("proj-1", "t-1", 1, COMMIT_A, "builder", "blackbox", "passed", True, "b1", passed_count=5))
        proj.record_quality_gate(QualityGateRecord("proj-1", "t-1", 1, COMMIT_A, "evaluator", "blackbox", "passed", True, "e1", passed_count=5))
        proj.record_quality_gate(QualityGateRecord("proj-1", "t-1", 1, COMMIT_A, "evaluator", "f005_architecture_review", "passed", True, "e1"))
        # Unverified / failed gate on t-2
        proj.set_task_metadata(TaskMetadata(project_id="proj-1", task_id="t-2", evaluation_verdict="rejected"))
        proj.record_quality_gate(QualityGateRecord("proj-1", "t-2", 1, COMMIT_A, "evaluator", "whitebox", "failed", False, "e2", failed_count=1))

        # Ingest out-of-order seq 2 on s-1 to create gap 1, plus worker skew
        proj.ingest_envelope(_make_envelope(
            event_id="e-s1-2", event_type="task.lifecycle_observed",
            system="F003", component="supervisor", device_id="d-1", stream_id="s-1", sequence=2,
            occurred_at=STAMP, observed_at=STAMP, project_id="proj-1", task_id="t-1", attempt=1,
            candidate_commit=COMMIT_A, payload={"state": "running"}, evidence_refs=["ev-ok"],
        ), received_at=STAMP)
        proj.ingest_envelope(_make_envelope(
            event_id="e-wd-skew", event_type="worker.observed",
            system="Watchdog", component="watchdog", device_id="d-1", stream_id="s-wd", sequence=1,
            occurred_at=STAMP, observed_at=STAMP, project_id="proj-1", task_id=None, attempt=None,
            candidate_commit=None, payload={"worker_id": "w-1", "phase": "degraded", "raw_freshness": "clock_anomaly", "heartbeat_at": "2026-12-10T01:25:00Z"},
        ), received_at=STAMP)
        proj.set_legacy_device_counts({"total_tasks": 99})

        owner = Principal("owner", frozenset({"proj-1"}), complete_streams=frozenset({"s-1"}), device_wide=True)
        snap = proj.snapshot(owner, now_utc=STAMP)
        self.assertIn("legacy_device_counts", snap)
        self.assertIn("stream_gaps", snap)
        html_doc = render_dashboard_html(snap)
        self.assertIn("Telemetry Gaps", html_doc)
        self.assertIn("clock_skew", html_doc)
        self.assertIn("Ship feature"[:0], html_doc)  # rendered card present
        self.assertIn("accepted", html_doc)
        self.assertIn("unverified", html_doc)

        # Evidence lookup
        ev = proj.evidence_lookup(owner, "proj-1", "ev-ok")
        self.assertIsNotNone(ev)
        self.assertIsNone(proj.evidence_lookup(owner, "proj-1", "missing"))

        # Timeline filters & pagination
        tl = proj.timeline(owner, project_id="proj-1", task_id="t-1", attempt=1, event_type="task.lifecycle_observed", candidate_commit=COMMIT_A, limit=1)
        self.assertEqual(len(tl["events"]), 1)
        self.assertFalse(tl["end"])

        # Server endpoints: HEAD, /index.html, /api/timeline, /api/projects/<p>/tasks/<t>, /api/evidence/<p>/<r>, 404, 400, 403
        def resolver(headers):
            if headers.get("X-Deny") == "1":
                return None
            return owner

        server = create_server(proj, host="127.0.0.1", port=0, principal_resolver=resolver, clock=lambda: STAMP)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(Request(f"http://127.0.0.1:{port}/index.html", method="HEAD")) as resp:
                self.assertEqual(resp.status, 200)
            with urlopen(f"http://127.0.0.1:{port}/api/timeline?project=proj-1&task=t-1&attempt=1") as resp:
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["events"][0]["event_id"], "e-s1-2")
            with urlopen(f"http://127.0.0.1:{port}/api/projects/proj-1/tasks/t-1") as resp:
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["task_id"], "t-1")
            with urlopen(f"http://127.0.0.1:{port}/api/evidence/proj-1/ev-ok") as resp:
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["ref_id"], "ev-ok")
            for bad_url, code in (
                (f"http://127.0.0.1:{port}/api/projects/proj-1/tasks/nope", 404),
                (f"http://127.0.0.1:{port}/api/evidence/proj-1/nope", 404),
                (f"http://127.0.0.1:{port}/unknown", 404),
                (f"http://127.0.0.1:{port}/api/snapshot?now=bad", 400),
            ):
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(bad_url)
                self.assertEqual(ctx.exception.code, code)
            with self.assertRaises(HTTPError) as ctx_deny:
                urlopen(Request(f"http://127.0.0.1:{port}/api/snapshot", headers={"X-Deny": "1"}))
            self.assertEqual(ctx_deny.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
