"""Whitebox tests for F005 architecture review validation and Ed25519 evaluator attestation."""

from __future__ import annotations

import builtins
import contextlib
import hashlib
import io
import json
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from factory_core.architecture import CHECK_ITEMS, architecture_passed, validate_architecture_report
from factory_core.attestation import evaluation_statement, parse_attestation
from mac_companion import evaluator_attestation
from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from mac_companion.evaluator_attestation import AttestationError, generate_keypair, sign, verify
from tests.governance_fixture import RULES_SHA256, arch_report, attest, pin_policy
from tests.test_mac_companion_iteration_gate import reports


class ArchitectureReportTests(unittest.TestCase):
    def _valid(self, **overrides):
        return arch_report("builder", "builder-a", "wt-b", "TASK-1", 1, "a" * 40, **overrides)

    def test_valid_report_and_not_applicable_with_evidence(self):
        rep = self._valid()
        self.assertEqual(
            validate_architecture_report(
                rep, role="builder", task_id="TASK-1", attempt=1,
                candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
            ),
            rep,
        )
        self.assertTrue(architecture_passed(rep))
        rep["items"]["decoupling"] = {
            "verdict": "not_applicable",
            "reason": "no adapter changes in this task",
            "evidence": ["git diff --stat shows only supervisor.py"],
        }
        self.assertTrue(architecture_passed(rep))

    def test_missing_or_extra_top_keys_rejected(self):
        rep = self._valid()
        for key in list(rep):
            broken = dict(rep)
            del broken[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                validate_architecture_report(
                    broken, role="builder", task_id="TASK-1", attempt=1,
                    candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
                )
        extra = dict(rep, unexpected="x")
        with self.assertRaises(ValueError):
            validate_architecture_report(
                extra, role="builder", task_id="TASK-1", attempt=1,
                candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
            )

    def test_binding_and_format_mismatches_rejected(self):
        cases = [
            {"schema_version": "2"},
            {"role": "evaluator"},
            {"task_id": "TASK-2"},
            {"attempt": 2},
            {"attempt": True},
            {"base_commit": "bad"},
            {"candidate_commit": "b" * 40},
            {"rules_sha256": "d" * 64},
            {"reviewer_id": "bad actor!"},
            {"workspace_id": ""},
        ]
        for patch_fields in cases:
            rep = self._valid()
            rep.update(patch_fields)
            with self.subTest(patch=patch_fields), self.assertRaises(ValueError):
                validate_architecture_report(
                    rep, role="builder", task_id="TASK-1", attempt=1,
                    candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
                )

    def test_items_validation_and_architecture_passed(self):
        rep = self._valid()
        del rep["items"]["layering"]
        with self.assertRaisesRegex(ValueError, "all six"):
            validate_architecture_report(
                rep, role="builder", task_id="TASK-1", attempt=1,
                candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
            )
        rep = self._valid()
        rep["items"]["extra"] = dict(rep["items"]["layering"])
        with self.assertRaisesRegex(ValueError, "all six"):
            validate_architecture_report(
                rep, role="builder", task_id="TASK-1", attempt=1,
                candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
            )
        for bad_item in (
            {"verdict": "unknown", "reason": "r", "evidence": ["e"]},
            {"verdict": "passed", "reason": "   ", "evidence": ["e"]},
            {"verdict": "passed", "reason": "x" * 2001, "evidence": ["e"]},
            {"verdict": "not_applicable", "reason": "na", "evidence": []},
            {"verdict": "passed", "reason": "ok", "evidence": ["e"] * 51},
        ):
            rep = self._valid()
            rep["items"][CHECK_ITEMS[0]] = bad_item
            with self.subTest(bad_item=bad_item), self.assertRaises(ValueError):
                validate_architecture_report(
                    rep, role="builder", task_id="TASK-1", attempt=1,
                    candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
                )

        rep = self._valid(residual_violations=["leaked global"])
        self.assertFalse(architecture_passed(rep))
        rep_un = self._valid(uncovered=["out of scope boundary"])
        self.assertTrue(architecture_passed(rep_un))
        rep_all_na = self._valid()
        for name in CHECK_ITEMS:
            rep_all_na["items"][name] = {"verdict": "not_applicable", "reason": "na", "evidence": ["e"]}
        self.assertFalse(architecture_passed(rep_all_na))
        rep_same_commit = self._valid(base="a" * 40)
        with self.assertRaisesRegex(ValueError, "must differ"):
            validate_architecture_report(
                rep_same_commit, role="builder", task_id="TASK-1", attempt=1,
                candidate_commit="a" * 40, rules_sha256=RULES_SHA256,
            )
        for verdict in ("failed", "blocked"):
            rep = self._valid()
            rep["items"]["independence"]["verdict"] = verdict
            self.assertFalse(architecture_passed(rep))


class AttestationUnitTests(unittest.TestCase):
    def test_statement_determinism_and_sensitivity(self):
        base = dict(
            project_id="demo", task_id="TASK-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="eval-a",
            evaluator_workspace_id="wt-eval", verdict="passed",
            evidence_sha256="b" * 64, rules_sha256=RULES_SHA256,
        )
        s1 = evaluation_statement(**base)
        s2 = evaluation_statement(**base)
        self.assertEqual(s1, s2)
        for field, alt in (
            ("verdict", "rejected"),
            ("candidate_commit", "f" * 40),
            ("evidence_sha256", "0" * 64),
            ("attempt", 2),
        ):
            changed = dict(base, **{field: alt})
            self.assertNotEqual(s1, evaluation_statement(**changed))

    def test_parse_and_verify_paths(self):
        priv, pub = generate_keypair()
        stmt = evaluation_statement(
            project_id="demo", task_id="TASK-1", attempt=1,
            candidate_commit=None, evaluator_id="eval-a",
            evaluator_workspace_id="wt-eval", verdict="rejected",
            evidence_sha256="b" * 64, rules_sha256=RULES_SHA256,
        )
        sig = sign(priv, stmt)
        key_id, decoded = parse_attestation({"key_id": "k1", "signature": sig.hex()})
        self.assertEqual(key_id, "k1")
        self.assertEqual(decoded, sig)
        verify(pub, stmt, sig)

        tampered = bytearray(stmt)
        tampered[0] ^= 0x01
        with self.assertRaisesRegex(AttestationError, "verification failed"):
            verify(pub, bytes(tampered), sig)

        _, other_pub = generate_keypair()
        with self.assertRaisesRegex(AttestationError, "verification failed"):
            verify(other_pub, stmt, sig)

        for bad in (
            {},
            {"key_id": "bad id!", "signature": sig.hex()},
            {"key_id": "k1", "signature": "ab" * 63},
            {"key_id": "k1", "signature": "zz" * 64},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_attestation(bad)

        orig_import = builtins.__import__

        def block_crypto(name, *args, **kwargs):
            if name.startswith("cryptography"):
                raise ImportError("missing")
            return orig_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=block_crypto):
            with self.assertRaisesRegex(AttestationError, "cryptography package required"):
                verify(pub, stmt, sig)


class GovernedSupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "state.db"
        s.create_task(
            self.db, task_id="GOV-1", project_id="demo", kind="engineering",
            title="governed", objective="gate completion",
            acceptance_criteria=["f004", "f005", "attestation"], now=100,
        )
        s.create_task(
            self.db, task_id="GOV-2", project_id="demo", kind="engineering",
            title="downstream", objective="unlock on pass",
            acceptance_criteria=["ready"], depends_on=["GOV-1"], now=100,
        )

    def _prepare_submission(self, builder_arch_override=None, *, include_builder_arch=True):
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=101)
        builder_ev = reports()
        if include_builder_arch:
            arch = arch_report("builder", "builder-a", "wt-b", "GOV-1", 1, "a" * 40)
            if builder_arch_override:
                arch.update(builder_arch_override)
            builder_ev["architecture_review"] = arch
        s.submit_for_evaluation(self.db, task_id="GOV-1", builder_id="builder-a",
                                evidence=builder_ev, now=102)
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
        for run_id, role in ((11, "builder"), (12, "evaluator")):
            with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                s.verify_iteration_ci(self.db, task_id="GOV-1", attempt=1, role=role, run_id=run_id, now=103)

    def _eval_ev(self, **arch_overrides):
        ev = reports(role="eval")
        ev["architecture_review"] = arch_report(
            "evaluator", "evaluator-a", "wt-e", "GOV-1", 1, "a" * 40, **arch_overrides,
        )
        return ev

    def _assert_blocked(self):
        self.assertEqual(s.get_task(self.db, "GOV-1")["status"], "awaiting_evaluation")
        self.assertEqual(s.get_task(self.db, "GOV-2")["status"], "queued")
        with closing(sqlite3.connect(self.db)) as conn:
            count = conn.execute("SELECT COUNT(*) FROM evaluations WHERE task_id='GOV-1'").fetchone()[0]
        self.assertEqual(count, 0)

    def test_configure_governance_policy_idempotent_and_immutable(self):
        _, pub = generate_keypair()
        evaluators = {"k1": ("evaluator-a", pub.hex())}
        s.configure_governance_policy(self.db, project_id="demo", rules_sha256=RULES_SHA256, evaluators=evaluators)
        s.configure_governance_policy(self.db, project_id="demo", rules_sha256=RULES_SHA256, evaluators=evaluators)
        with self.assertRaisesRegex(s.SupervisorError, "already pinned"):
            s.configure_governance_policy(self.db, project_id="demo", rules_sha256="d" * 64, evaluators=evaluators)
        with self.assertRaises(s.SupervisorError):
            s.configure_governance_policy(self.db, project_id="bad id!", rules_sha256=RULES_SHA256, evaluators=evaluators)
        with self.assertRaises(s.SupervisorError):
            s.configure_governance_policy(self.db, project_id="demo", rules_sha256="bad", evaluators=evaluators)
        with self.assertRaises(s.SupervisorError):
            s.configure_governance_policy(self.db, project_id="demo", rules_sha256=RULES_SHA256, evaluators={})

    def test_full_governed_pass_completes_and_unlocks_dependent(self):
        priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
        self._prepare_submission()
        ev = self._eval_ev()
        att = attest(
            priv, "eval-key-1", project_id="demo", task_id="GOV-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=ev,
        )
        res = s.evaluate_task(
            self.db, task_id="GOV-1", evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed",
            evidence=ev, now=104, attestation=att,
        )
        self.assertEqual(res["status"], "completed")
        self.assertEqual(s.get_task(self.db, "GOV-2")["status"], "ready")
        events = s.task_events(self.db, "GOV-1")
        evaluated = [e for e in events if e["event_type"] == "evaluated"][-1]["details"]
        self.assertIn("attestation_statement_sha256", evaluated)
        self.assertIn("builder_architecture_sha256", evaluated)
        self.assertIn("evaluator_architecture_sha256", evaluated)

    def test_missing_policy_or_attestation_or_wrong_key_or_self_signed_rejected(self):
        self._prepare_submission()
        ev = self._eval_ev()
        with self.assertRaisesRegex(s.SupervisorError, "governance policy not configured"):
            s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="passed", evidence=ev, now=104)
        self._assert_blocked()

        _, pub_other = generate_keypair()
        priv_eval, pub_eval = generate_keypair()
        s.configure_governance_policy(
            self.db, project_id="demo", rules_sha256=RULES_SHA256,
            evaluators={
                "eval-key": ("evaluator-a", pub_eval.hex()),
                "other-key": ("evaluator-b", pub_other.hex()),
            },
        )
        with self.assertRaisesRegex(s.SupervisorError, "attestation required"):
            s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="passed", evidence=ev, now=104)
        self._assert_blocked()

        # Unpinned key (e.g. Builder-generated self-signed key)
        builder_priv, _ = generate_keypair()
        att_unpinned = attest(
            builder_priv, "builder-self-key", project_id="demo", task_id="GOV-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=ev,
        )
        with self.assertRaisesRegex(s.SupervisorError, "not pinned"):
            s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="passed",
                            evidence=ev, now=104, attestation=att_unpinned)
        self._assert_blocked()

        # Key belongs to evaluator-b, claimed by evaluator-a
        att_wrong_owner = attest(
            priv_eval, "other-key", project_id="demo", task_id="GOV-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=ev,
        )
        with self.assertRaisesRegex(s.SupervisorError, "not pinned"):
            s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="passed",
                            evidence=ev, now=104, attestation=att_wrong_owner)
        self._assert_blocked()

        # Signature bound to different verdict/evidence/candidate
        for bad_kwargs in (
            dict(verdict="rejected"),
            dict(candidate_commit="f" * 40),
            dict(evidence=reports(role="eval")),
        ):
            stmt_kwargs = dict(
                project_id="demo", task_id="GOV-1", attempt=1,
                candidate_commit="a" * 40, evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=ev,
            )
            stmt_kwargs.update(bad_kwargs)
            bad_att = attest(priv_eval, "eval-key", **stmt_kwargs)
            with self.subTest(bad_kwargs=bad_kwargs), self.assertRaisesRegex(s.SupervisorError, "verification failed"):
                s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                                evaluator_workspace_id="wt-e", verdict="passed",
                                evidence=ev, now=104, attestation=bad_att)
            self._assert_blocked()

    def test_f005_report_rejections_and_attestation_replay(self):
        priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
        self._prepare_submission(include_builder_arch=False)
        ev = self._eval_ev()
        att = attest(
            priv, "eval-key-1", project_id="demo", task_id="GOV-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=ev,
        )
        with self.assertRaisesRegex(s.SupervisorError, "architecture report"):
            s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="passed",
                            evidence=ev, now=104, attestation=att)
        self._assert_blocked()

    def test_f005_identity_base_failed_residual_rules_and_replay(self):
        cases = [
            ("missing-eval-arch", {}, {}, True, "architecture report"),
            ("builder-reviewer-mismatch", {"reviewer_id": "other-builder"}, {}, False, "identity mismatch"),
            ("builder-workspace-mismatch", {"workspace_id": "other-wt"}, {}, False, "identity mismatch"),
            ("eval-workspace-mismatch", {}, {"workspace_id": "other-wt"}, False, "identity mismatch"),
            ("base-mismatch", {}, {"base_commit": "e" * 40}, False, "base_commit mismatch"),
            ("item-failed", {}, {"items": {**arch_report("evaluator", "evaluator-a", "wt-e", "GOV-1", 1, "a" * 40)["items"],
                                           "layering": {"verdict": "failed", "reason": "cross-layer import", "evidence": ["diff"]}}}, False, "did not pass"),
            ("residual", {}, {"residual_violations": ["debt"]}, False, "did not pass"),
            ("rules-mismatch", {}, {"rules_sha256": "d" * 64}, False, "rules_sha256 mismatch"),
        ]
        for label, b_over, e_over, drop_eval_arch, msg in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as td:
                db = Path(td) / "state.db"
                s.create_task(db, task_id="TASK-1", project_id="demo", kind="engineering",
                              title="t", objective="o", acceptance_criteria=["c"], now=100)
                priv = pin_policy(db, "demo", evaluator_id="evaluator-a")
                s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101)
                bev = reports()
                b_arch = arch_report("builder", "builder-a", "wt-b", "TASK-1", 1, "a" * 40)
                b_arch.update(b_over)
                bev["architecture_review"] = b_arch
                s.submit_for_evaluation(db, task_id="TASK-1", builder_id="builder-a", evidence=bev, now=102)
                s.configure_ci_policy(db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
                for run_id, role in ((1, "builder"), (2, "evaluator")):
                    with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                        s.verify_iteration_ci(db, task_id="TASK-1", attempt=1, role=role, run_id=run_id, now=103)
                eev = reports(role="eval")
                if not drop_eval_arch:
                    e_arch = arch_report("evaluator", "evaluator-a", "wt-e", "TASK-1", 1, "a" * 40)
                    e_arch.update(e_over)
                    eev["architecture_review"] = e_arch
                att = attest(
                    priv, "eval-key-1", project_id="demo", task_id="TASK-1", attempt=1,
                    candidate_commit="a" * 40, evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
                )
                with self.assertRaisesRegex(s.SupervisorError, msg):
                    s.evaluate_task(db, task_id="TASK-1", evaluator_id="evaluator-a",
                                    evaluator_workspace_id="wt-e", verdict="passed",
                                    evidence=eev, now=104, attestation=att)
                self.assertEqual(s.get_task(db, "TASK-1")["status"], "awaiting_evaluation")

        # Replay test
        priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
        self._prepare_submission()
        ev = self._eval_ev()
        att = attest(
            priv, "eval-key-1", project_id="demo", task_id="GOV-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=ev,
        )
        _, ev_digest = s._canonical(ev, limit=65_536, field="evaluation evidence")
        stmt = evaluation_statement(
            project_id="demo", task_id="GOV-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed",
            evidence_sha256=ev_digest, rules_sha256=RULES_SHA256,
        )
        stmt_sha = hashlib.sha256(stmt).hexdigest()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                """INSERT INTO evaluation_attestations(statement_sha256, task_id, attempt,
                   evaluator_id, key_id, signature, created_at) VALUES (?, 'GOV-1', 1, 'evaluator-a', 'eval-key-1', ?, 103)""",
                (stmt_sha, att["signature"]),
            )
        with self.assertRaisesRegex(s.SupervisorError, "attestation replay"):
            s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="passed",
                            evidence=ev, now=104, attestation=att)
        self._assert_blocked()

    def test_non_pass_verdict_requires_attestation_only_when_policy_pinned(self):
        self._prepare_submission()
        # With pinned policy, changes_requested requires attestation
        pin_policy(self.db, "demo", evaluator_id="evaluator-a")
        ev = reports(role="eval", status="failed")
        with self.assertRaisesRegex(s.SupervisorError, "attestation required"):
            s.evaluate_task(self.db, task_id="GOV-1", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="changes_requested",
                            evidence=ev, now=104)
        self._assert_blocked()


class AttestationCliTests(unittest.TestCase):
    def test_cli_keygen_statement_sign_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            priv_path = root / "eval.key"
            kg = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "keygen", "--private-out", str(priv_path)],
                capture_output=True, text=True, check=True,
            )
            pub_hex = json.loads(kg.stdout)["public_key"]
            self.assertEqual(len(pub_hex), 64)
            self.assertEqual(stat.S_IMODE(priv_path.stat().st_mode), 0o600)

            overwrite = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "keygen", "--private-out", str(priv_path)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(overwrite.returncode, 0)

            ev_path = root / "evidence.json"
            ev_data = reports(role="eval")
            ev_path.write_text(json.dumps(ev_data), encoding="utf-8")
            st = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "statement", "--project-id", "demo", "--task-id", "GOV-1", "--attempt", "1",
                 "--candidate-commit", "a" * 40, "--evaluator-id", "evaluator-a",
                 "--evaluator-workspace-id", "wt-e", "--verdict", "passed",
                 "--evidence-file", str(ev_path), "--rules-sha256", RULES_SHA256],
                capture_output=True, check=True,
            )
            stmt_path = root / "statement.bin"
            stmt_path.write_bytes(st.stdout)

            sg = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "sign", "--private", str(priv_path), "--statement-file", str(stmt_path)],
                capture_output=True, text=True, check=True,
            )
            sig_hex = sg.stdout.strip()
            self.assertEqual(len(sig_hex), 128)
            verify(bytes.fromhex(pub_hex), st.stdout, bytes.fromhex(sig_hex))

    def test_inprocess_cli_and_error_branches(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            priv_path = root / "inproc.key"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = evaluator_attestation.main(["keygen", "--private-out", str(priv_path)])
            self.assertEqual(rc, 0)
            pub_hex = json.loads(buf.getvalue())["public_key"]

            ev_path = root / "ev.json"
            ev_path.write_text(json.dumps(reports(role="eval")), encoding="utf-8")
            raw_out = io.BytesIO()

            class _FakeStdout:
                buffer = raw_out

            with patch.object(sys, "stdout", _FakeStdout()):
                rc = evaluator_attestation.main([
                    "statement", "--project-id", "demo", "--task-id", "GOV-1", "--attempt", "1",
                    "--candidate-commit", "a" * 40, "--evaluator-id", "evaluator-a",
                    "--evaluator-workspace-id", "wt-e", "--verdict", "passed",
                    "--evidence-file", str(ev_path), "--rules-sha256", RULES_SHA256,
                ])
            self.assertEqual(rc, 0)
            stmt_path = root / "stmt.bin"
            stmt_path.write_bytes(raw_out.getvalue())

            sig_buf = io.StringIO()
            with contextlib.redirect_stdout(sig_buf):
                rc = evaluator_attestation.main([
                    "sign", "--private", str(priv_path), "--statement-file", str(stmt_path),
                ])
            self.assertEqual(rc, 0)
            verify(bytes.fromhex(pub_hex), raw_out.getvalue(), bytes.fromhex(sig_buf.getvalue().strip()))

            bad_key = root / "bad.key"
            bad_key.write_text("abcd", encoding="utf-8")
            with self.assertRaisesRegex(AttestationError, "private key hex"):
                evaluator_attestation.main(["sign", "--private", str(bad_key), "--statement-file", str(stmt_path)])

        with self.assertRaisesRegex(AttestationError, "public key"):
            verify(b"short", b"msg", b"x" * 64)
        with self.assertRaisesRegex(AttestationError, "signature length"):
            verify(b"x" * 32, b"msg", b"short")
        with self.assertRaisesRegex(AttestationError, "statement must be bytes"):
            verify(b"x" * 32, "not-bytes", b"x" * 64)  # type: ignore[arg-type]
        with self.assertRaisesRegex(AttestationError, "private key"):
            sign(b"short", b"msg")
        with self.assertRaisesRegex(AttestationError, "statement must be bytes"):
            sign(b"x" * 32, "not-bytes")  # type: ignore[arg-type]

        orig_import = builtins.__import__

        def block_crypto(name, *args, **kwargs):
            if name.startswith("cryptography"):
                raise ImportError("missing")
            return orig_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=block_crypto):
            with self.assertRaisesRegex(AttestationError, "cryptography package required"):
                generate_keypair()
            with self.assertRaisesRegex(AttestationError, "cryptography package required"):
                sign(b"x" * 32, b"msg")

    def test_evaluator_attestation_does_not_import_supervisor(self):
        import ast
        path = Path(evaluator_attestation.__file__)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn("supervisor", alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn("supervisor", node.module)
