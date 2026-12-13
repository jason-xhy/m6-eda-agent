"""Bind read-only Companion execution to the local A-owned task attempt."""
from __future__ import annotations

import sqlite3
from typing import Protocol

from mac_companion.d004_codes import CALL_NOT_ADMITTED, OUTCOME_UNAVAILABLE, TOOL_FAILED


class AdmissionPort(Protocol):
    """D004 v1 execution operations. No cancellation, sealing or state access."""

    def reserve(self, scope: str, tool: str, parameters: dict) -> dict: ...

    def finish(self, scope: str, reservation: dict, result: dict | None) -> dict: ...


class ExecutionDenied(ValueError):
    pass


class ExecutionGuard:
    def __init__(self, owner: AdmissionPort):
        self.owner = owner

    def invoke(self, scope, tool, parameters, run):
        try:
            reservation = self.owner.reserve(scope, tool, parameters)
        except (KeyError, ValueError, TypeError, OSError, OverflowError, sqlite3.Error) as exc:
            raise ExecutionDenied(CALL_NOT_ADMITTED) from exc
        try:
            result = run()
            if not isinstance(result, dict) or "d004_receipt" in result:
                raise ValueError("invalid Companion result")
        except Exception as exc:
            self._finish(scope, reservation, None)
            raise ExecutionDenied(TOOL_FAILED) from exc
        receipt = self._finish(scope, reservation, result)
        return {**result, "d004_receipt": receipt}

    def _finish(self, scope, reservation, result):
        try:
            return self.owner.finish(scope, reservation, result)
        except (KeyError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
            raise ExecutionDenied(OUTCOME_UNAVAILABLE) from exc
