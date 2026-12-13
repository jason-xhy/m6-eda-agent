"""Synthetic proof authority, restricted to disposable unittest data."""
import hashlib
import hmac
import json

from mac_orchestrator.session_delivery import bootstrap_receipt
from mac_orchestrator.result_contract import native_request_digest

TOOL = "companion.eda.doc_api"
CALL = {"call_id_sha256": "d" * 64, "tool": TOOL, "parameters_sha256": "e" * 64,
        "status": "success", "exit_code": 0, "stdout_sha256": "f" * 64}
_FIXTURE_KEY = b"public unittest fixture, never a trust root"


def fixture_binding(task_id):
    session, message_id, prompt_digest = "fixture-chat", "fixture-message", "e" * 64
    return {"task_id": task_id, "attempt": 1, "session_ref": session,
            "message_id": message_id, "delivery_attempt": 1,
            "manifest_sha256": "a" * 64, "source_commit_sha": "b" * 40,
            "prompt_sha256": prompt_digest,
            "bootstrap_receipt": bootstrap_receipt(session, message_id, prompt_digest)}


def fixture_request(binding):
    return native_request_digest(binding["session_ref"], "user", "exchange-fixture")


def proposal(binding, calls=None, *, result_version="3", schema_version="2",
             pre_request=None, post_request=None, result_sha256=None, **policy):
    request = fixture_request(binding)
    wire = json.dumps({"schema_version": result_version, "binding": binding,
                       "native_request_sha256": request,
                       "calls": [CALL] if calls is None else calls},
                      sort_keys=True, separators=(",", ":")).encode()
    pre = {"binding": binding, "native_request_sha256": request if pre_request is None else pre_request,
           "effective_tools": [TOOL], "allowed_tools": [TOOL], "max_tool_calls": 1}
    pre.update(policy)
    post = {"native_request_sha256": request if post_request is None else post_request,
            "result_sha256": hashlib.sha256(wire).hexdigest() if result_sha256 is None else result_sha256}
    claim = {"schema_version": schema_version, "pre_send": pre, "post_run": post}
    return wire, sign_fixture(claim)


def sign_fixture(claim):
    body = json.dumps(claim, sort_keys=True).encode()
    return hmac.digest(_FIXTURE_KEY, body, "sha256") + body


def verify_fixture(proof):
    signature, body = proof[:32], proof[32:]
    if hmac.compare_digest(signature, hmac.digest(_FIXTURE_KEY, body, "sha256")):
        return json.loads(body)
    return None
