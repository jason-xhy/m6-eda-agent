"""Private local storage for exact D004 result bodies, separate from receipts."""

import os
from tempfile import NamedTemporaryFile

from d004_contract.receipt_scope import HEX, canonical_bytes
from mac_companion.d004_receipts import checked_path


def body_path(store, scope, call_id):
    if not HEX.fullmatch(scope) or not HEX.fullmatch(call_id):
        raise ValueError("invalid local D004 result identity")
    return checked_path(store / f"{scope}-{call_id}.json")


def save_body(path, result):
    wire = canonical_bytes(result)
    with NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(wire)
        staged.flush()
        os.fsync(staged.fileno())
        os.link(staged.name, path)
