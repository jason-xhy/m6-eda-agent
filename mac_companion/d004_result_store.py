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
    # The admission ledger issues a unique call ID to exactly one producer.
    if path.exists():
        raise FileExistsError(path)
    wire = canonical_bytes(result)
    with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        try:
            staged.write(wire)
            staged.flush()
            os.fsync(staged.fileno())
            os.replace(staged.name, path)
        finally:
            try:
                os.unlink(staged.name)
            except FileNotFoundError:
                pass
