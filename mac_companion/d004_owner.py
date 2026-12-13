"""Local A-owned policy and durable state operations for one D004 attempt."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from d004_contract.receipt_scope import HEX, attempt_scope, digest
from d004_contract.task import OPERATIONS, SHA, TASK_ID, execution_limits, task_timestamp
from mac_companion.d004_receipts import (
    checked_path, finish_call, read_scope, read_sealed_scope, reserve_call, seal_scope,
)
from mac_companion.protocol import validate_operation
from mac_companion.supervisor import apply_running_attempt_write, claim_started_at, get_task


LOCAL_BACKEND = "local_a"


class D004AttemptOwner:
    def __init__(self, tasks: Path, task_id: str, attempt: int, *, clock=time.time,
                 backend="chatgpt_ui"):
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id) or type(attempt) is not int or not 1 <= attempt <= 10:
            raise ValueError("invalid local D004 task attempt binding")
        self.tasks = checked_path(tasks).resolve()
        if not self.tasks.is_file():
            raise OSError("D004 supervisor database is unavailable")
        self.task_id = task_id
        self.attempt = attempt
        self.clock = clock
        if backend not in ("chatgpt_ui", LOCAL_BACKEND):
            raise ValueError("invalid D004 execution backend")
        self.backend = backend

    def _scoped_task(self, scope):
        task = get_task(checked_path(self.tasks), self.task_id, include_payload=True, read_only=True)
        if task is None:
            raise ValueError("D004 task is unavailable")
        payload = task["payload"]
        if payload.get("session_backend") != self.backend:
            raise ValueError("D004 task backend does not match the attempt owner")
        manifest, source = payload.get("manifest_sha256"), payload.get("source_commit_sha")
        if (not isinstance(manifest, str) or not HEX.fullmatch(manifest)
                or not isinstance(source, str) or not SHA.fullmatch(source)
                or scope != attempt_scope(self.task_id, self.attempt, manifest, source)):
            raise ValueError("D004 scope does not match the authorized attempt")
        return task

    def _bound_attempt(self, scope):
        task = self._scoped_task(scope)
        if (task["status"] != "running" or task["attempt_count"] != self.attempt
                or not task["builder_id"] or not task["workspace_id"] or task["lease_until"] is None):
            raise ValueError("D004 task attempt is inactive")
        payload = task["payload"]
        allowed, limit, runtime = execution_limits(payload)
        if payload.get("mode") != "read_only" or allowed != task["required_capabilities"]:
            raise ValueError("D004 execution policy differs from the authorized attempt")
        return task, allowed, limit, runtime

    def _write(self, task, write, *, require_live_lease=True):
        return apply_running_attempt_write(
            self.tasks, task_id=self.task_id, attempt=self.attempt,
            builder_id=task["builder_id"], workspace_id=task["workspace_id"],
            lease_until=task["lease_until"], clock=self.clock, write=write,
            require_live_lease=require_live_lease,
        )

    def reserve(self, scope, tool, parameters):
        task, allowed, limit, runtime = self._bound_attempt(scope)
        if tool not in allowed:
            raise ValueError("D004 task does not authorize this tool")
        validate_operation(OPERATIONS[tool], parameters)
        if self.backend == LOCAL_BACKEND and task["payload"].get("approved_call") != {
            "tool": tool, "parameters_sha256": digest(parameters),
        }:
            raise ValueError("D004 call differs from the local approval")
        expiry = task_timestamp(task["payload"]["expires_at"], "expires_at")
        started = claim_started_at(self.tasks, task_id=self.task_id, attempt=self.attempt)
        if started is None:
            raise ValueError("invalid D004 task deadline")

        def admit(db, check_lease):
            stamp = check_lease()
            hard_deadline = min(expiry.timestamp(), started + 60 * runtime)
            if stamp >= hard_deadline:
                raise ValueError("D004 task deadline passed")
            reservation = reserve_call(db, scope, tool, parameters, limit, stamp)
            if check_lease() >= hard_deadline:
                raise ValueError("D004 task deadline passed")
            return reservation

        return self._write(task, admit)

    def finish(self, scope, reservation, result):
        self._scoped_task(scope)
        return finish_call(self.tasks, scope, reservation, result)

    def seal(self, scope):
        """Close admission on trusted local instruction, including during drain."""
        task, _, _, _ = self._bound_attempt(scope)
        require_live_lease = self.backend != LOCAL_BACKEND

        def seal(db, check_lease):
            seal_scope(db, scope)
            if require_live_lease:
                check_lease()

        self._write(task, seal, require_live_lease=require_live_lease)

    def _require_claimed_scope(self, scope):
        task = self._scoped_task(scope)
        if task["attempt_count"] < self.attempt:
            raise ValueError("D004 task attempt has not been claimed")

    def read_receipts(self, scope: str) -> list[dict]:
        """Serve the native receipt view for this attempt through ReceiptSourceV1."""
        try:
            self._require_claimed_scope(scope)
            return read_scope(self.tasks, scope)
        except (ValueError, sqlite3.Error) as exc:
            raise OSError("D004 attempt receipts are unavailable") from exc

    def snapshot(self, scope):
        """Read only complete, terminal evidence for a previously sealed scope."""
        self._require_claimed_scope(scope)
        return read_sealed_scope(self.tasks, scope)
