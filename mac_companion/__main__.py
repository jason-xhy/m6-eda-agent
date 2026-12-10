"""Run one locally supplied manifest; paths are explicit local operator choices."""
import argparse
from pathlib import Path
from mac_companion.runner import execute_manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inbox", required=True)
    parser.add_argument("--outbox", required=True)
    parser.add_argument("--ledger")
    args = parser.parse_args()
    result = execute_manifest(Path(args.inbox), Path(args.outbox),
                              ledger=Path(args.ledger) if args.ledger else None)
    print(result["status"])
    return 0 if result["status"] == "success" else 2


if __name__ == "__main__":
    raise SystemExit(main())
