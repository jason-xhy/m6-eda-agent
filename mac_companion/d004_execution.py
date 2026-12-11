"""Bind read-only Companion execution to the local A-owned task attempt."""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path

from mac_companion.d004_receipts import checked_path, finish_call, reserve_call
from mac_companion.protocol import validate_operation
from mac_companion.supervisor import claim_started_at, get_task, running_attempt_transaction
from mac_orchestrator.receipt_scope import HEX, attempt_scope
from mac_orchestrator.task import ALLOWED_TOOLS, SHA, TASK_ID


class ExecutionDenied(ValueError):
    pass


class ExecutionGuard:
    def __init__(self, tasks: Path, task_id: str, attempt: int, *, clock=time.time):
        if not TASK_ID.fullmatch(task_id) or type(attempt) is not int or not 1 <= attempt <= 10:
            raise ValueError("invalid local D004 task attempt binding")
        self.tasks = checked_path(tasks).resolve()
        if not self.tasks.is_file():
            raise OSError("D004 supervisor database is unavailable")
        self.task_id = task_id
        self.attempt = attempt
        self.clock = clock

    def _reserve(self, scope, tool, parameters):
        if not isinstance(scope, str) or not HEX.fullmatch(scope) or tool not in ALLOWED_TOOLS:
            raise ValueError("D004 scope or tool is invalid")
        validate_operation("eda.version" if tool == "companion.health" else "eda.doc_api", parameters)
        task = get_task(checked_path(self.tasks), self.task_id, include_payload=True)
        if (task is None or task["status"] != "running" or task["attempt_count"] != self.attempt
                or not task["builder_id"] or not task["workspace_id"] or task["lease_until"] is None):
            raise ValueError("D004 task attempt is inactive")
        payload = task["payload"]
        limit, runtime = payload.get("max_tool_calls"), payload.get("max_runtime_minutes")
        allowed = payload.get("allowed_tools")
        manifest, source = payload.get("manifest_sha256"), payload.get("source_commit_sha")
        if (payload.get("mode") != "read_only" or payload.get("session_backend") != "chatgpt_ui"
                or not isinstance(allowed, list) or not all(item in ALLOWED_TOOLS for item in allowed)
                or allowed != task["required_capabilities"] or tool not in allowed
                or type(limit) is not int or not 1 <= limit <= 500
                or type(runtime) is not int or not 1 <= runtime <= 120
                or not isinstance(manifest, str) or not HEX.fullmatch(manifest)
                or not isinstance(source, str) or not SHA.fullmatch(source)
                or scope != attempt_scope(self.task_id, self.attempt, manifest, source)):
            raise ValueError("D004 task does not authorize this call")
        expiry = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
        started = claim_started_at(self.tasks, task_id=self.task_id, attempt=self.attempt)
        if expiry.tzinfo is None or started is None:
            raise ValueError("invalid D004 task deadline")
        with running_attempt_transaction(
            self.tasks, task_id=self.task_id, attempt=self.attempt,
            builder_id=task["builder_id"], workspace_id=task["workspace_id"],
            lease_until=task["lease_until"], clock=self.clock,
        ) as (db, check_lease):
            stamp = check_lease()
            hard_deadline = min(expiry.timestamp(), started + 60 * runtime)
            if stamp >= hard_deadline:
                raise ValueError("D004 task deadline passed")
            reservation = reserve_call(db, scope, tool, parameters, limit, stamp)
            if check_lease() >= hard_deadline:
                raise ValueError("D004 task deadline passed")
        return reservation

    def invoke(self, scope, tool, parameters, run):
        try:
            reservation = self._reserve(scope, tool, parameters)
        except (KeyError, ValueError, TypeError, OSError, OverflowError, sqlite3.Error) as exc:
            raise ExecutionDenied("D004_CALL_NOT_ADMITTED") from exc
        try:
            result = run()
            if not isinstance(result, dict) or "d004_receipt" in result:
                raise ValueError("invalid Companion result")
        except Exception as exc:
            self._finish(scope, reservation, None)
            raise ExecutionDenied("D004_TOOL_FAILED") from exc
        receipt = self._finish(scope, reservation, result)
        return {**result, "d004_receipt": receipt}

    def _finish(self, scope, reservation, result):
        try:
            return finish_call(self.tasks, scope, reservation, result)
        except (KeyError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
            raise ExecutionDenied("D004_OUTCOME_UNAVAILABLE") from exc
