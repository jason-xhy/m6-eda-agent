"""Validate API-shaped CI metadata supplied by a trusted external reader.
Does not fetch or authenticate GitHub itself.
"""
from factory.gate import sha

def check_run(run,repository,candidate,workflow_id):
    sha(candidate)
    if (run.get("head_sha")!=candidate or run.get("status")!="completed"
        or run.get("conclusion")!="success" or run.get("event")!="pull_request"
        or run.get("workflow_id")!=workflow_id
        or run.get("repository",{}).get("full_name")!=repository):
        raise ValueError("CI evidence mismatch")
    if type(run.get("id")) is not int or run["id"]<=0:
        raise ValueError("invalid run id")
    return {"run_id":run["id"],"candidate":candidate,"workflow_id":workflow_id}
