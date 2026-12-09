"""Offline evidence integrity helpers; hashes are not signatures."""
import hashlib
import json

def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()

def rehearsal_record(case_id, revision, result):
    if not all(isinstance(v,str) and v.strip() for v in (case_id,revision)):
        raise ValueError("case and revision required")
    if type(result) is not bool:
        raise ValueError("boolean result required")
    body={"schema":"m6-evidence-v1","level":"synthetic","case":case_id,"revision":revision,"passed":result}
    return {"body":body,"sha256":fingerprint(body)}

def verify(record):
    return record["sha256"] == fingerprint(record["body"])

def compare_rehearsals(left,right):
    for record in (left,right):
        if not verify(record) or record["body"]["level"] != "synthetic":
            raise ValueError("invalid rehearsal evidence")
    a,b=left["body"],right["body"]
    if (a["case"],a["revision"]) != (b["case"],b["revision"]):
        raise ValueError("case or revision mismatch")
    return {"level":"synthetic","same_result":a["passed"]==b["passed"]}
