"""Synthetic A task and fixed clock. No configured CLI or product access."""
import hashlib
import json
from datetime import datetime, timezone

from mac_companion.supervisor import claim_next
from mac_orchestrator.receipt_scope import attempt_scope
from mac_orchestrator.supervisor_intake import import_cloud_task
from mac_orchestrator.task import parse_cloud_task


def active_task(path, *, tools=("companion.eda.doc_api",), limit=2,
                expiry=1200, lease=120, runtime=3):
    def iso(seconds):
        return datetime.fromtimestamp(seconds, timezone.utc).isoformat()

    task_id = "FIXTURE-001"
    raw = json.dumps({
        "schema_version": "1", "task_id": task_id, "title": "Read a public reference",
        "session_backend": "chatgpt_ui", "objective": "Read documentation",
        "acceptance_criteria": ["Return documentation"], "mode": "read_only",
        "repository": "jason-xhy/m6-eda-agent", "branch": "main",
        "allowed_tools": list(tools), "max_runtime_minutes": runtime,
        "max_tool_calls": limit, "created_at": iso(990), "expires_at": iso(expiry),
        "requested_by_commit": "a" * 40,
    }).encode()
    task, manifest = parse_cloud_task(raw, now=datetime.fromtimestamp(1000, timezone.utc))
    source = hashlib.sha1(b"synthetic source").hexdigest()
    stored, _ = import_cloud_task(path, task=task, manifest_sha256=manifest,
                                  source_commit_sha=source)
    claim_next(path, builder_id="fixture-builder", workspace_id="fixture-workspace",
               target_task_id=task_id, expected_payload_sha256=stored["payload_sha256"],
               expected_attempt_count=0, now=1000, lease_seconds=lease)
    binding = {"task_id": task_id, "attempt": 1, "manifest_sha256": manifest,
               "source_commit_sha": source}
    return binding, attempt_scope(*binding.values())


DOC = {"status": "success", "exit_code": 0, "stdout_sha256": "d" * 64,
       "stdout_redacted": "synthetic documentation"}
ARGS = {"class_name": "Fixture"}
