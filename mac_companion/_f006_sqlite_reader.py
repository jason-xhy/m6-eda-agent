"""Dedicated subprocess for F006 SQLite reads, with no inherited connections."""

from dataclasses import asdict
import json
from pathlib import Path
import sys

from f006_export.envelope import Registration
from f006_export.journal import Unavailable
from mac_companion.f006_sources import SqliteSource


def main():
    source, registration, cursor, limit = json.load(sys.stdin)
    source["path"] = Path(source["path"])
    try:
        page = SqliteSource(**source)._read_page(
            Registration(**registration), cursor, limit, confined=sys.platform == "darwin",
        )
        reply = asdict(page)
    except Unavailable as exc:
        reply = {"error": str(exc)}
    json.dump(reply, sys.stdout)


if __name__ == "__main__":
    main()
