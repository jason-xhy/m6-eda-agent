"""Verify a persisted result against trusted attempt evidence."""

import hashlib
from typing import NamedTuple


class ResultBinding(NamedTuple):
    project_id: str
    task_id: str
    attempt: int
    candidate: str


def verify_result_body(expected: ResultBinding, actual: ResultBinding, body: bytes,
                       expected_sha256: str) -> bytes:
    if expected != actual:
        raise ValueError("result belongs to a different attempt")
    if hashlib.sha256(body).hexdigest() != expected_sha256:
        raise ValueError("result body digest mismatch")
    return body
