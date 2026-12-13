"""Unit tests for tools.release_steward.steward."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.release_steward.steward import (
    NetworkDeferredError,
    canonical_json,
    evaluate_request,
    find_ed25519_openssl,
    run_once,
    verify_ed25519_signature,
)

RULES_SHA = "8ee232f9a15b41706373cd8b546dd82d830a34edc70ba614ae694130c16db9aa"
CANDIDATE = "a" * 40
PUB_HEX = "023d25f2db106a2413ea37e3e296d752c3c63574db960aed4cbea7cff6f264d2"
WF_BLOB_SHA = "35cc29e7069036fc5a50a7346dd4c2fe5593e133"
REQUIRED_JOBS = [
    "test",
    "whitebox-coverage",
    "updater-contract",
    "mcp-contract",
    "blackbox-contract",
]


class ReleaseStewardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="steward_test_"))
        self.inbox = self.tmp / "inbox"
        self.outbox = self.tmp / "outbox"
        self.state = self.tmp / "state"
        self.veto = self.tmp / "veto"
        for d in (self.inbox, self.outbox, self.state, self.veto):
            d.mkdir(parents=True)
        self.config = {
            "repo": "jason-xhy/m6-eda-agent",
            "project_id": "m6-eda-agent",
            "rules_sha256_allowlist": [RULES_SHA],
            "public_key_hex": PUB_HEX,
            "inbox_dir": str(self.inbox),
            "outbox_dir": str(self.outbox),
            "state_dir": str(self.state),
            "veto_dir": str(self.veto),
            "veto_window_seconds": 1800,
            "openssl_path": "/opt/local/bin/openssl",
            "key_path": str(self.tmp / "unused.pem"),
            "evaluator_id_regex": r"^antigravity-evaluator-[0-9a-f]{8}$",
            "evaluator_id_denylist": ["antigravity-evaluator-deadbeef"],
            "workflow_path": ".github/workflows/test.yml",
            "workflow_name": "Offline tests",
            "allowed_workflow_blob_shas": [],
            "required_jobs": REQUIRED_JOBS,
        }
        self.now_val = 1_700_000_000.0
        self.req_meta = {
            "builder_run_id": 1001,
            "evaluator_run_id": 1002,
            "builder_branch": "validation/dec032a-aaaaaa-builder",
            "evaluator_branch": "validation/dec032a-aaaaaa-evaluator",
        }
        self.evidence = {"ok": True, "suite": "dec032a"}
        _, self.ev_sha = canonical_json(self.evidence, limit=1_000_000, field="evidence")
        self.stmt = {
            "attempt": 1,
            "candidate_commit": CANDIDATE,
            "evaluator_id": "antigravity-evaluator-1234abcd",
            "evaluator_workspace_id": "eval-ws-1234abcd",
            "evidence_sha256": self.ev_sha,
            "project_id": "m6-eda-agent",
            "rules_sha256": RULES_SHA,
            "schema": "factory-evaluation-attestation-v1",
            "task_id": "dec032a",
            "verdict": "passed",
        }

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_request(self, name: str = "req-1", *, raw_stmt: bytes | None = None) -> Path:
        rdir = self.inbox / name
        rdir.mkdir(parents=True, exist_ok=True)
        if raw_stmt is None:
            enc, _ = canonical_json(self.stmt, limit=1_000_000, field="statement")
            raw_stmt = enc.encode("utf-8")
        (rdir / "statement.bin").write_bytes(raw_stmt)
        (rdir / "evidence.json").write_text(json.dumps(self.evidence), encoding="utf-8")
        (rdir / "request.json").write_text(json.dumps(self.req_meta), encoding="utf-8")
        return rdir

    def _fake_fetch(self, overrides: dict[str, object] | None = None):
        overrides = overrides or {}
        jobs = [{"name": j, "conclusion": "success"} for j in REQUIRED_JOBS]
        responses: dict[str, object] = {
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1001": {
                "status": "completed",
                "conclusion": "success",
                "event": "push",
                "head_sha": CANDIDATE,
                "head_branch": "validation/dec032a-aaaaaa-builder",
                "path": ".github/workflows/test.yml",
                "name": "Offline tests",
                "created_at": "2026-12-13T01:00:00Z",
            },
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1001/jobs?per_page=100": {
                "jobs": jobs,
            },
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1002": {
                "status": "completed",
                "conclusion": "success",
                "event": "push",
                "head_sha": CANDIDATE,
                "head_branch": "validation/dec032a-aaaaaa-evaluator",
                "path": ".github/workflows/test.yml",
                "name": "Offline tests",
                "created_at": "2026-12-13T01:05:00Z",
            },
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1002/jobs?per_page=100": {
                "jobs": jobs,
            },
            f"https://api.github.com/repos/jason-xhy/m6-eda-agent/compare/main...{CANDIDATE}": {
                "status": "ahead",
            },
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows/test.yml?ref=main": {
                "type": "file",
                "sha": WF_BLOB_SHA,
            },
            f"https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows/test.yml?ref={CANDIDATE}": {
                "type": "file",
                "sha": WF_BLOB_SHA,
            },
        }
        responses.update(overrides)

        def _fn(url: str) -> dict[str, object]:
            val = responses[url]
            if isinstance(val, Exception):
                raise val
            return val  # type: ignore[return-value]

        return _fn

    def test_happy_path_after_veto_window_and_idempotent_replay(self) -> None:
        rdir = self._write_request()
        fake_sig = b"\xab" * 64
        r1 = evaluate_request(
            rdir,
            self.config,
            fetch_json=self._fake_fetch(),
            sign_bytes=lambda _: fake_sig,
            verify_sig=lambda p, d, s: s == fake_sig,
            now=lambda: self.now_val,
        )
        self.assertEqual(r1["status"], "pending_veto_window")

        r2 = evaluate_request(
            rdir,
            self.config,
            fetch_json=self._fake_fetch(),
            sign_bytes=lambda _: fake_sig,
            verify_sig=lambda p, d, s: s == fake_sig,
            now=lambda: self.now_val + 1799,
        )
        self.assertEqual(r2["status"], "pending_veto_window")

        r3 = evaluate_request(
            rdir,
            self.config,
            fetch_json=self._fake_fetch(),
            sign_bytes=lambda _: fake_sig,
            verify_sig=lambda p, d, s: s == fake_sig,
            now=lambda: self.now_val + 1800,
        )
        self.assertEqual(r3["status"], "signed")
        self.assertTrue((self.outbox / "req-1.sig.hex").exists())
        self.assertTrue((self.outbox / "req-1.attestation.json").exists())

        r4 = evaluate_request(
            rdir,
            self.config,
            fetch_json=self._fake_fetch(),
            sign_bytes=lambda _: (_ for _ in ()).throw(AssertionError("should not re-sign")),
            verify_sig=lambda p, d, s: True,
            now=lambda: self.now_val + 2000,
        )
        self.assertEqual(r4["status"], "signed_idempotent")

        self.stmt["candidate_commit"] = "b" * 40
        rdir2 = self._write_request("req-2")
        r5 = evaluate_request(
            rdir2,
            self.config,
            fetch_json=self._fake_fetch({
                "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1001": {
                    "status": "completed", "conclusion": "success", "event": "push",
                    "head_sha": "b" * 40, "head_branch": "validation/dec032a-aaaaaa-builder",
                    "path": ".github/workflows/test.yml", "name": "Offline tests",
                    "created_at": "2026-12-13T01:00:00Z",
                },
                "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1002": {
                    "status": "completed", "conclusion": "success", "event": "push",
                    "head_sha": "b" * 40, "head_branch": "validation/dec032a-aaaaaa-evaluator",
                    "path": ".github/workflows/test.yml", "name": "Offline tests",
                    "created_at": "2026-12-13T01:05:00Z",
                },
                f"https://api.github.com/repos/jason-xhy/m6-eda-agent/compare/main...{'b'*40}": {"status": "ahead"},
                f"https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows/test.yml?ref={'b'*40}": {
                    "type": "file", "sha": WF_BLOB_SHA,
                },
            }),
            sign_bytes=lambda _: fake_sig,
            verify_sig=lambda p, d, s: True,
            now=lambda: self.now_val + 2000,
        )
        self.assertEqual(r5["status"], "rejected")
        self.assertEqual(r5["code"], "REPLAY_CONFLICT")

    def test_c1_statement_rejections(self) -> None:
        rdir = self._write_request(raw_stmt=json.dumps(self.stmt, indent=2).encode("utf-8"))
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "STATEMENT_FORMAT")

        self.stmt["attempt"] = True  # type: ignore[assignment]
        rdir = self._write_request()
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "STATEMENT_FORMAT")

        self.stmt["attempt"] = 1
        self.stmt["verdict"] = "changes_requested"
        rdir = self._write_request()
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "STATEMENT_FORMAT")

    def test_c2_evidence_hash_mismatch(self) -> None:
        rdir = self._write_request()
        (rdir / "evidence.json").write_text('{"tampered": true}', encoding="utf-8")
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "EVIDENCE_HASH")

    def test_c3_ci_runs_and_workflow_pinning_variants(self) -> None:
        rdir = self._write_request()
        # Wrong head_sha
        res = evaluate_request(
            rdir,
            self.config,
            dry_run=True,
            fetch_json=self._fake_fetch({
                "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1002": {
                    "status": "completed", "conclusion": "success", "event": "push",
                    "head_sha": "c" * 40, "head_branch": "validation/dec032a-aaaaaa-evaluator",
                    "path": ".github/workflows/test.yml", "name": "Offline tests",
                    "created_at": "2026-12-13T01:05:00Z",
                }
            }),
        )
        self.assertEqual(res["code"], "CI_RUNS")

        # X6: Wrong workflow path / name
        res = evaluate_request(
            rdir,
            self.config,
            dry_run=True,
            fetch_json=self._fake_fetch({
                "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1002": {
                    "status": "completed", "conclusion": "success", "event": "push",
                    "head_sha": CANDIDATE, "head_branch": "validation/dec032a-aaaaaa-evaluator",
                    "path": ".github/workflows/evil.yml", "name": "evil",
                    "created_at": "2026-12-13T01:05:00Z",
                }
            }),
        )
        self.assertEqual(res["code"], "CI_RUNS")

        # X6: Candidate modified .github/workflows/test.yml blob vs main
        res = evaluate_request(
            rdir,
            self.config,
            dry_run=True,
            fetch_json=self._fake_fetch({
                f"https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows/test.yml?ref={CANDIDATE}": {
                    "type": "file", "sha": "f" * 40,
                }
            }),
        )
        self.assertEqual(res["code"], "CI_RUNS")

        # Allowlisted workflow blob SHA passes
        self.config["allowed_workflow_blob_shas"] = ["f" * 40]
        res = evaluate_request(
            rdir,
            self.config,
            dry_run=True,
            fetch_json=self._fake_fetch({
                f"https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows/test.yml?ref={CANDIDATE}": {
                    "type": "file", "sha": "f" * 40,
                }
            }),
        )
        self.assertEqual(res["status"], "checks_passed_dry_run")
        self.config["allowed_workflow_blob_shas"] = []

        # Failed job
        bad_jobs = [{"name": j, "conclusion": ("failure" if j == "test" else "success")} for j in REQUIRED_JOBS]
        res = evaluate_request(
            rdir,
            self.config,
            dry_run=True,
            fetch_json=self._fake_fetch({
                "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1002/jobs?per_page=100": {
                    "jobs": bad_jobs
                }
            }),
        )
        self.assertEqual(res["code"], "CI_RUNS")

        # Evaluator run older
        res = evaluate_request(
            rdir,
            self.config,
            dry_run=True,
            fetch_json=self._fake_fetch({
                "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1002": {
                    "status": "completed", "conclusion": "success", "event": "push",
                    "head_sha": CANDIDATE, "head_branch": "validation/dec032a-aaaaaa-evaluator",
                    "path": ".github/workflows/test.yml", "name": "Offline tests",
                    "created_at": "2026-12-13T00:59:00Z",
                }
            }),
        )
        self.assertEqual(res["code"], "CI_RUNS")

        # Same run ID
        self.req_meta["evaluator_run_id"] = 1001
        rdir = self._write_request()
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "CI_RUNS")

        # Branch slug mismatch
        self.req_meta["evaluator_run_id"] = 1002
        self.req_meta["evaluator_branch"] = "validation/other-aaaaaa-evaluator"
        rdir = self._write_request()
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "CI_RUNS")

    def test_c4_c5_c7_content_bound_veto_and_network_deferred(self) -> None:
        rdir = self._write_request()
        res = evaluate_request(
            rdir,
            self.config,
            dry_run=True,
            fetch_json=self._fake_fetch({
                f"https://api.github.com/repos/jason-xhy/m6-eda-agent/compare/main...{CANDIDATE}": {"status": "behind"}
            }),
        )
        self.assertEqual(res["code"], "MAIN_ANCESTRY")

        self.stmt["evaluator_id"] = "antigravity-evaluator-deadbeef"
        rdir = self._write_request()
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "EVALUATOR_ID")

        # X5: Content-bound veto keys survive renaming req-1 -> req-renamed
        self.stmt["evaluator_id"] = "antigravity-evaluator-1234abcd"
        rdir_a = self._write_request("req-a")
        rdir_b = self._write_request("req-renamed")
        stmt_sha = Path(rdir_a / "statement.bin").read_bytes()
        import hashlib
        sha_hex = hashlib.sha256(stmt_sha).hexdigest()
        for key in ("ALL", "dec032a", "dec032a--1", CANDIDATE, sha_hex):
            marker = self.veto / key
            marker.write_text("stop\n", encoding="utf-8")
            res = evaluate_request(rdir_b, self.config, dry_run=True, fetch_json=self._fake_fetch())
            self.assertEqual(res["code"], "VETOED", f"failed veto key {key}")
            marker.unlink()

        # Network error -> deferred
        res = evaluate_request(
            rdir_a,
            self.config,
            dry_run=False,
            fetch_json=self._fake_fetch({
                "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/1001": NetworkDeferredError("timeout")
            }),
            now=lambda: self.now_val,
        )
        self.assertEqual(res["status"], "deferred")

    def test_x4_symlink_and_fifo_protections(self) -> None:
        # Symlink in inbox
        rdir = self._write_request("req-sym")
        (rdir / "statement.bin").unlink()
        target = self.tmp / "real.bin"
        target.write_bytes(b"{}")
        (rdir / "statement.bin").symlink_to(target)
        res = evaluate_request(rdir, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "STATEMENT_FORMAT")

        # FIFO in inbox (must fail immediately without blocking)
        rdir_fifo = self._write_request("req-fifo")
        (rdir_fifo / "statement.bin").unlink()
        os.mkfifo(str(rdir_fifo / "statement.bin"))
        res = evaluate_request(rdir_fifo, self.config, dry_run=True, fetch_json=self._fake_fetch())
        self.assertEqual(res["code"], "STATEMENT_FORMAT")

        # Symlink in outbox refused without overwriting victim
        victim = self.tmp / "victim.txt"
        victim.write_text("DO_NOT_OVERWRITE", encoding="utf-8")
        (self.outbox / "req-sym-out.rejected.json").symlink_to(victim)
        rdir_bad = self._write_request("req-sym-out", raw_stmt=b"not-json")
        with self.assertRaises(RuntimeError):
            evaluate_request(rdir_bad, self.config, dry_run=False, fetch_json=self._fake_fetch())
        self.assertEqual(victim.read_text(encoding="utf-8"), "DO_NOT_OVERWRITE")

        # Symlink audit.jsonl refused
        (self.state / "audit.jsonl").symlink_to(victim)
        rdir_bad2 = self._write_request("req-sym-audit", raw_stmt=b"not-json")
        with self.assertRaises(RuntimeError):
            evaluate_request(rdir_bad2, self.config, dry_run=False, fetch_json=self._fake_fetch())
        self.assertEqual(victim.read_text(encoding="utf-8"), "DO_NOT_OVERWRITE")

    def test_run_once_writes_status_md(self) -> None:
        self._write_request()
        results = run_once(
            self.config,
            fetch_json=self._fake_fetch(),
            sign_bytes=lambda _: b"\xab" * 64,
            verify_sig=lambda p, d, s: True,
            now=lambda: self.now_val,
        )
        self.assertEqual(len(results), 1)
        self.assertTrue((self.outbox / "STATUS.md").exists())

    def test_real_openssl_sign_and_self_verify(self) -> None:
        openssl = find_ed25519_openssl()
        if not openssl:
            self.skipTest("No Ed25519-capable OpenSSL binary found")
        priv = self.tmp / "ed25519.pem"
        pub_der = self.tmp / "ed25519.pub.der"
        subprocess.run([openssl, "genpkey", "-algorithm", "Ed25519", "-out", str(priv)], check=True)
        subprocess.run([openssl, "pkey", "-in", str(priv), "-pubout", "-outform", "DER", "-out", str(pub_der)], check=True)
        pub_raw_hex = pub_der.read_bytes()[-32:].hex()
        self.config["openssl_path"] = openssl
        self.config["key_path"] = str(priv)
        self.config["public_key_hex"] = pub_raw_hex
        self.config["veto_window_seconds"] = 0
        rdir = self._write_request("req-real")
        r1 = evaluate_request(rdir, self.config, fetch_json=self._fake_fetch(), now=lambda: self.now_val)
        self.assertEqual(r1["status"], "pending_veto_window")
        r2 = evaluate_request(rdir, self.config, fetch_json=self._fake_fetch(), now=lambda: self.now_val + 1)
        self.assertEqual(r2["status"], "signed")
        sig_bytes = bytes.fromhex((self.outbox / "req-real.sig.hex").read_text().strip())
        stmt_bytes = (rdir / "statement.bin").read_bytes()
        self.assertTrue(verify_ed25519_signature(pub_raw_hex, stmt_bytes, sig_bytes, openssl_path=openssl))
