"""Read GitHub evidence over HTTPS using a trusted operator's environment."""
import json
import re
from urllib.request import Request, urlopen
from factory.ci_evidence import check_run

def read_evidence(repository,pr_number,run_id,workflow_id,token=None):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repository) or any(type(v) is not int or v<=0 for v in (pr_number,run_id,workflow_id)):
        raise ValueError("invalid GitHub identifiers")
    def get(path):
        headers={"Accept":"application/vnd.github+json","User-Agent":"m6-factory"}
        if token:
            headers["Authorization"]="Bearer "+token
        with urlopen(Request("https://api.github.com/repos/"+repository+path,headers=headers),timeout=20) as response:
            return json.load(response)
    pr=get("/pulls/"+str(pr_number))
    run=get("/actions/runs/"+str(run_id))
    if pr["state"]!="open" or pr["base"]["repo"]["full_name"]!=repository:
        raise ValueError("invalid PR")
    if not any(p.get("number")==pr_number for p in run.get("pull_requests",[])):
        raise ValueError("run not linked to PR")
    evidence=check_run(run,repository,pr["head"]["sha"],workflow_id)
    current=get("/pulls/"+str(pr_number))
    if current["head"]["sha"]!=pr["head"]["sha"] or current["base"]["sha"]!=pr["base"]["sha"] or current["state"]!="open":
        raise ValueError("PR changed during evidence collection")
    return dict(evidence,pr=pr_number,base=pr["base"]["sha"])
