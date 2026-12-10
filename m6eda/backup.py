"""In-memory byte backup for synthetic demo data only; no filesystem writes."""
import hashlib

def capture(data):
    if not isinstance(data,bytes):
        raise ValueError("bytes required")
    return {"scope":"synthetic-only","data":data,"sha256":hashlib.sha256(data).hexdigest()}

def restore(record):
    if record.get("scope")!="synthetic-only":
        raise ValueError("invalid scope")
    data=record["data"]
    if capture(data)["sha256"]!=record["sha256"]:
        raise ValueError("backup digest mismatch")
    return data
