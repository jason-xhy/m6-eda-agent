"""Unit tests for PR attestation verification, GitHub App merge, and request submission."""
from __future__ import annotations

import base64
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.release_steward.github_app_merge import auto_merge_pr, create_app_jwt
from tools.release_steward.steward import canonical_json, find_ed25519_openssl
from tools.release_steward.submit_request import main as submit_main
from tools.release_steward.verify_pr_attestation import (
    AttestationRejectedError,
    ENVELOPE_SCHEMA,
    verify_pr_attestation,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = "d" * 40
REQUIRED_JOBS = [
    "test",
    "whitebox-coverage",
    "updater-contract",
    "mcp-contract",
    "blackbox-contract",
]


class PRAttestationAndMergeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.openssl = find_ed25519_openssl()
        if not self.openssl:
            self.fail("Ed25519/RSA capable OpenSSL binary is required for gov-10 tests")
        self.tmp = Path(tempfile.mkdtemp(prefix="gov10_test_"))
        # Ephemeral Ed25519 keypair
        self.ed_priv = self.tmp / "ed.pem"
        self.ed_pub_der = self.tmp / "ed.pub.der"
        subprocess.run([self.openssl, "genpkey", "-algorithm", "Ed25519", "-out", str(self.ed_priv)], check=True)
        subprocess.run(
            [self.openssl, "pkey", "-in", str(self.ed_priv), "-pubout", "-outform", "DER", "-out", str(self.ed_pub_der)],
            check=True,
        )
        self.pub_hex = self.ed_pub_der.read_bytes()[-32:].hex()

        # Ephemeral RSA-2048 keypair for GitHub App JWT
        self.rsa_priv = self.tmp / "rsa.pem"
        self.rsa_pub = self.tmp / "rsa.pub.pem"
        subprocess.run(
            [self.openssl, "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(self.rsa_priv)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [self.openssl, "pkey", "-in", str(self.rsa_priv), "-pubout", "-out", str(self.rsa_pub)],
            check=True,
            capture_output=True,
        )

        # Fake repo root with AGENTS.md
        self.repo_dir = self.tmp / "repo"
        self.repo_dir.mkdir()
        agents = self.repo_dir / "AGENTS.md"
        agents.write_text("# rules\n", encoding="utf-8")
        self.rules_sha = hashlib.sha256(agents.read_bytes()).hexdigest()

        self.evidence = {"ok": True, "task": "demo-task"}
        _, self.ev_sha = canonical_json(self.evidence, limit=1_000_000, field="evidence")
        self.stmt = {
            "attempt": 1,
            "candidate_commit": CANDIDATE,
            "evaluator_id": "antigravity-evaluator-1234abcd",
            "evaluator_workspace_id": "eval-ws-1234abcd",
            "evidence_sha256": self.ev_sha,
            "project_id": "m6-eda-agent",
            "rules_sha256": self.rules_sha,
            "schema": "factory-evaluation-attestation-v1",
            "task_id": "demo-task",
            "verdict": "passed",
        }
        self.stmt_bytes = canonical_json(self.stmt, limit=1_000_000, field="statement")[0].encode("utf-8")
        self.sig_hex = self._sign_ed25519(self.stmt_bytes)
        self.pr_body = self._make_pr_body()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sign_ed25519(self, data: bytes) -> str:
        p = self.tmp / "to_sign.bin"
        p.write_bytes(data)
        res = subprocess.run(
            [self.openssl, "pkeyutl", "-sign", "-inkey", str(self.ed_priv), "-rawin", "-in", str(p)],
            capture_output=True,
            check=True,
        )
        return res.stdout.hex()

    def _make_pr_body(self, overrides: dict[str, object] | None = None) -> str:
        env = {
            "schema": ENVELOPE_SCHEMA,
            "statement": self.stmt,
            "signature_hex": self.sig_hex,
            "builder_run_id": 2001,
            "evaluator_run_id": 2002,
            "builder_branch": "validation/demo-task-ddddddd-builder",
            "evaluator_branch": "validation/demo-task-ddddddd-evaluator",
        }
        if overrides:
            env.update(overrides)
        return "PR summary\n\n```json\n" + json.dumps(env, indent=2) + "\n```\n"

    def _fake_fetch(self, overrides: dict[str, object] | None = None):
        jobs = [{"name": j, "conclusion": "success"} for j in REQUIRED_JOBS]
        responses: dict[str, object] = {
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/2001": {
                "status": "completed", "conclusion": "success", "event": "push",
                "head_sha": CANDIDATE, "head_branch": "validation/demo-task-ddddddd-builder",
                "path": ".github/workflows/test.yml", "name": "Offline tests",
                "created_at": "2026-12-13T03:00:00Z",
            },
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/2001/jobs?per_page=100": {"jobs": jobs},
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/2002": {
                "status": "completed", "conclusion": "success", "event": "push",
                "head_sha": CANDIDATE, "head_branch": "validation/demo-task-ddddddd-evaluator",
                "path": ".github/workflows/test.yml", "name": "Offline tests",
                "created_at": "2026-12-13T03:05:00Z",
            },
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/2002/jobs?per_page=100": {"jobs": jobs},
            f"https://api.github.com/repos/jason-xhy/m6-eda-agent/compare/main...{CANDIDATE}": {
                "status": "ahead",
                "behind_by": 0,
                "files": [{"filename": "mac_companion/cloud_probe.py", "status": "modified"}],
            },
            "https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows?ref=main": [
                {"path": ".github/workflows/test.yml", "sha": "111"},
                {"path": ".github/workflows/attestation-merge.yml", "sha": "222"},
            ],
            f"https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows?ref={CANDIDATE}": [
                {"path": ".github/workflows/test.yml", "sha": "111"},
                {"path": ".github/workflows/attestation-merge.yml", "sha": "222"},
            ],
        }
        if overrides:
            responses.update(overrides)
        return lambda url: responses[url]

    def _verify(self, **kw):
        params = {
            "pr_body": self.pr_body,
            "pr_head_sha": CANDIDATE,
            "pr_head_ref": "validation/demo-task-ddddddd-builder",
            "pr_head_repo": "jason-xhy/m6-eda-agent",
            "pr_base_ref": "main",
            "github_repo": "jason-xhy/m6-eda-agent",
            "repo_root": self.repo_dir,
            "pinned_public_key_hex": self.pub_hex,
            "fetch_json": self._fake_fetch(),
        }
        params.update(kw)
        return verify_pr_attestation(**params)  # type: ignore[arg-type]

    def test_happy_path_real_ed25519(self) -> None:
        res = self._verify()
        self.assertEqual(res["status"], "verified")
        self.assertEqual(res["task_id"], "demo-task")

    def test_p1_p2_p3_rejections(self) -> None:
        # Fork PR rejected
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(pr_head_repo="attacker/m6-eda-agent")
        self.assertEqual(ctx.exception.code, "PR_METADATA")

        # NaN in PR body rejected
        bad_body = "```json\n{\"schema\": \"factory-release-attestation-v1\", \"x\": NaN}\n```"
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(pr_body=bad_body)
        self.assertEqual(ctx.exception.code, "STATEMENT_AND_SIGNATURE")

        # Oversized PR body rejected
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(pr_body="x" * 70000)
        self.assertEqual(ctx.exception.code, "STATEMENT_AND_SIGNATURE")

        # Wrong signature rejected
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(pr_body=self._make_pr_body({"signature_hex": "00" * 64}))
        self.assertEqual(ctx.exception.code, "STATEMENT_AND_SIGNATURE")

        # Wrong rules_sha256 rejected
        (self.repo_dir / "AGENTS.md").write_text("# modified rules\n", encoding="utf-8")
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify()
        self.assertEqual(ctx.exception.code, "STATEMENT_AND_SIGNATURE")
        (self.repo_dir / "AGENTS.md").write_text("# rules\n", encoding="utf-8")

        # Evaluator run older than builder rejected
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(
                fetch_json=self._fake_fetch({
                    "https://api.github.com/repos/jason-xhy/m6-eda-agent/actions/runs/2002": {
                        "status": "completed", "conclusion": "success", "event": "push",
                        "head_sha": CANDIDATE, "head_branch": "validation/demo-task-ddddddd-evaluator",
                        "path": ".github/workflows/test.yml", "name": "Offline tests",
                        "created_at": "2026-12-13T02:59:00Z",
                    }
                })
            )
        self.assertEqual(ctx.exception.code, "CI_RUNS")

    def test_p4_tcb_freeze_and_truncation(self) -> None:
        for tcb_file in ("AGENTS.md", ".github/workflows/attestation-merge.yml", "tools/release_steward/steward.py"):
            with self.assertRaises(AttestationRejectedError) as ctx:
                self._verify(
                    fetch_json=self._fake_fetch({
                        f"https://api.github.com/repos/jason-xhy/m6-eda-agent/compare/main...{CANDIDATE}": {
                            "status": "ahead",
                            "behind_by": 0,
                            "files": [{"filename": tcb_file, "status": "modified"}],
                        }
                    })
                )
            self.assertEqual(ctx.exception.code, "TCB_MODIFIED")

        # Rename from TCB path rejected
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(
                fetch_json=self._fake_fetch({
                    f"https://api.github.com/repos/jason-xhy/m6-eda-agent/compare/main...{CANDIDATE}": {
                        "status": "ahead",
                        "behind_by": 0,
                        "files": [{"filename": "docs/moved.md", "previous_filename": "tools/release_steward/steward.py"}],
                    }
                })
            )
        self.assertEqual(ctx.exception.code, "TCB_MODIFIED")

        # >= 300 files truncation fails closed
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(
                fetch_json=self._fake_fetch({
                    f"https://api.github.com/repos/jason-xhy/m6-eda-agent/compare/main...{CANDIDATE}": {
                        "status": "ahead",
                        "behind_by": 0,
                        "files": [{"filename": f"f{i}.py"} for i in range(300)],
                    }
                })
            )
        self.assertEqual(ctx.exception.code, "TCB_AND_ANCESTRY")

        # Workflow directory mismatch rejected
        with self.assertRaises(AttestationRejectedError) as ctx:
            self._verify(
                fetch_json=self._fake_fetch({
                    f"https://api.github.com/repos/jason-xhy/m6-eda-agent/contents/.github/workflows?ref={CANDIDATE}": [
                        {"path": ".github/workflows/test.yml", "sha": "999"},
                    ]
                })
            )
        self.assertEqual(ctx.exception.code, "TCB_MODIFIED")

    def test_github_app_jwt_and_cas_merge(self) -> None:
        pem = self.rsa_priv.read_text(encoding="utf-8")
        jwt_str = create_app_jwt("12345", pem, now=lambda: 1_700_000_000.0, openssl_path=self.openssl)
        parts = jwt_str.split(".")
        self.assertEqual(len(parts), 3)
        # Verify RS256 signature with rsa_pub
        sig_bin = base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4))
        sig_file = self.tmp / "jwt.sig"
        sig_file.write_bytes(sig_bin)
        res = subprocess.run(
            [self.openssl, "dgst", "-sha256", "-verify", str(self.rsa_pub), "-signature", str(sig_file)],
            input=f"{parts[0]}.{parts[1]}".encode("ascii"),
            capture_output=True,
        )
        self.assertEqual(res.returncode, 0)

        calls: list[tuple[str, str, object]] = []
        fetch = self._fake_fetch()

        def fake_gh(method: str, url: str, *, token: str | None = None, body: dict[str, object] | None = None):
            calls.append((method, url, body))
            if url.endswith("/installation"):
                return {"id": 99}
            if url.endswith("/access_tokens"):
                return {"token": "ghs_inst_token"}
            if url.endswith("/pulls/42") and method == "GET":
                return {
                    "state": "open", "draft": False, "base": {"ref": "main"},
                    "head": {"repo": {"full_name": "jason-xhy/m6-eda-agent"}, "sha": CANDIDATE, "ref": "validation/demo-task-ddddddd-builder"},
                }
            if url.endswith("/pulls/42/merge") and method == "PUT":
                return {"merged": True, "sha": CANDIDATE}
            return fetch(url)

        merged = auto_merge_pr(
            app_id="12345",
            private_key_pem=pem,
            pr_number=42,
            pr_body=self.pr_body,
            pr_head_sha=CANDIDATE,
            pr_head_ref="validation/demo-task-ddddddd-builder",
            pr_head_repo="jason-xhy/m6-eda-agent",
            pr_base_ref="main",
            github_repo="jason-xhy/m6-eda-agent",
            repo_root=self.repo_dir,
            pinned_public_key_hex=self.pub_hex,
            github_request=fake_gh,
            openssl_path=self.openssl,
        )
        self.assertEqual(merged["status"], "merged")
        put_calls = [c for c in calls if c[0] == "PUT"]
        self.assertEqual(len(put_calls), 1)
        self.assertEqual(put_calls[0][2]["sha"], CANDIDATE)  # type: ignore[index]

        # Defense-in-depth failure aborts before PUT /merge
        calls.clear()
        with self.assertRaises(AttestationRejectedError):
            auto_merge_pr(
                app_id="12345",
                private_key_pem=pem,
                pr_number=42,
                pr_body=self.pr_body,
                pr_head_sha=CANDIDATE,
                pr_head_ref="validation/demo-task-ddddddd-builder",
                pr_head_repo="attacker/m6-eda-agent",
                pr_base_ref="main",
                github_repo="jason-xhy/m6-eda-agent",
                repo_root=self.repo_dir,
                pinned_public_key_hex=self.pub_hex,
                github_request=fake_gh,
                openssl_path=self.openssl,
            )
        self.assertEqual([c for c in calls if c[0] == "PUT"], [])

    def test_submit_request_stage_and_format_pr_body_roundtrip(self) -> None:
        inbox = self.tmp / "inbox"
        inbox.mkdir()
        stmt_file = self.tmp / "statement.bin"
        ev_file = self.tmp / "evidence.json"
        req_file = self.tmp / "request.json"
        att_file = self.tmp / "att.json"
        pr_out = self.tmp / "pr.md"

        stmt_file.write_bytes(self.stmt_bytes)
        ev_file.write_text(json.dumps(self.evidence), encoding="utf-8")
        req_file.write_text(json.dumps({
            "builder_run_id": 2001,
            "evaluator_run_id": 2002,
            "builder_branch": "validation/demo-task-ddddddd-builder",
            "evaluator_branch": "validation/demo-task-ddddddd-evaluator",
        }), encoding="utf-8")
        att_file.write_text(json.dumps({
            "statement_sha256": hashlib.sha256(self.stmt_bytes).hexdigest(),
            "signature_hex": self.sig_hex,
            "public_key_hex": self.pub_hex,
        }), encoding="utf-8")

        rc1 = submit_main([
            "stage", "--request-name", "demo-task-1",
            "--statement", str(stmt_file), "--evidence", str(ev_file), "--request-json", str(req_file),
            "--inbox-dir", str(inbox),
        ])
        self.assertEqual(rc1, 0)
        self.assertTrue((inbox / "demo-task-1" / "statement.bin").is_file())

        rc2 = submit_main([
            "format-pr-body",
            "--statement", str(stmt_file), "--attestation", str(att_file), "--request-json", str(req_file),
            "--output", str(pr_out), "--openssl-path", self.openssl,
        ])
        self.assertEqual(rc2, 0)
        res = self._verify(pr_body=pr_out.read_text(encoding="utf-8"))
        self.assertEqual(res["status"], "verified")
