"""Generate review instructions, not review approval."""
from factory.gate import sha
from factory.pipeline import spec_hash

def packet(ticket,base,candidate,spec_bytes):
    if not isinstance(ticket,str) or not ticket.strip():
        raise ValueError("ticket required")
    sha(base)
    sha(candidate)
    if base==candidate:
        raise ValueError("empty candidate")
    return {"ticket":ticket,"base":base,"candidate":candidate,"spec_sha256":spec_hash(spec_bytes),
            "status":"awaiting_independent_review",
            "instructions":["Use separate read-only sandbox with no merge credentials",
                            "Inspect candidate diff against frozen specification",
                            "Run trusted acceptance tests and collect raw evidence",
                            "Report failures without editing candidate",
                            "Do not use builder self-assessment as evidence"]}
