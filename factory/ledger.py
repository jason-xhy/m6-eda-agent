"""Exclusive local record creation. Not tamper-proof or an authorization store."""
import json
import re
from pathlib import Path

def save_record(directory,record_id,record):
    if not isinstance(record_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",record_id):
        raise ValueError("invalid record id")
    payload=json.dumps(record,sort_keys=True,indent=2,allow_nan=False)+"\n"
    root=Path(directory)
    root.mkdir(parents=True,exist_ok=True)
    path=root/(record_id+".json")
    with path.open("x",encoding="utf-8") as f:
        f.write(payload)
    return path
