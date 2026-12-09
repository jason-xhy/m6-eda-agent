"""Validate merge-candidate evidence; never execute a merge."""
from factory.gate import sha

def check_merge(state,*,current_head,current_base,reviewed_base,merge_commit,merge_parents,combined_ci):
    for v in (current_head,current_base,reviewed_base,merge_commit):
        sha(v)
    if state.get("state")!="eligible_for_merge" or state.get("candidate")!=current_head:
        raise ValueError("candidate not approved or stale")
    if current_base!=reviewed_base:
        raise ValueError("base changed; re-evaluation required")
    if merge_parents!=[current_base,current_head]:
        raise ValueError("merge parents mismatch")
    if combined_ci.get("head_sha")!=merge_commit or combined_ci.get("status")!="completed" or combined_ci.get("conclusion")!="success":
        raise ValueError("combined CI missing or stale")
    return {"status":"merge_candidate_checked","head":current_head,"base":current_base,"merge_commit":merge_commit}
