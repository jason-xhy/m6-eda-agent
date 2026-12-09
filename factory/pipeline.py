"""Compose governance checks. Inputs must come from a trusted controller."""
import hashlib
from factory.gate import start,built,evaluated,approved
from factory.change_gate import check_changes
from factory.ci_evidence import check_run

def spec_hash(spec_bytes):
    if not isinstance(spec_bytes,bytes) or not spec_bytes.strip():
        raise ValueError("nonempty specification bytes required")
    return hashlib.sha256(spec_bytes).hexdigest()

def prepare(ticket,spec_bytes,builder,candidate,paths,layers):
    changes=check_changes(paths,layers)
    state=built(start(ticket,spec_hash(spec_bytes),builder),builder,candidate)
    return dict(state,changes=changes)

def finalize(state,*,reviewer,reviewed_candidate,reviewed_spec,passed,evidence,
             approver,ci_run,repository,workflow_id,human_approved):
    review=evaluated(state,reviewer,reviewed_candidate,reviewed_spec,passed,evidence)
    if review["state"]=="rejected":
        return review
    ci=check_run(ci_run,repository,state["candidate"],workflow_id)
    result=approved(review,approver,state["candidate"],True,human_approved)
    return dict(result,ci=ci)
