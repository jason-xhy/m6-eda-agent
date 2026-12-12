"""Run one locally supplied manifest; paths are explicit local operator choices."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path
from mac_companion.runner import execute_manifest
from mac_companion import synthetic_lines


def synthetic_lines_main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("plan", "run", "check"))
    parser.add_argument("--task-root", type=Path, required=True)
    parser.add_argument("--task-id", required=True)
    request = parser.add_mutually_exclusive_group()
    request.add_argument("--objective")
    request.add_argument("--commission", help="structured local counting commission as JSON")
    parser.add_argument("--artifact", default="result.json")
    args = parser.parse_args(sys.argv[2:])
    try:
        commission = None
        if args.commission is not None:
            commission = json.loads(args.commission)
            if args.action != "plan" or not isinstance(commission, dict):
                raise ValueError("commission must be a JSON object supplied at planning")
        result = synthetic_lines.operate(args.action, args.task_root, args.task_id,
                                         objective=args.objective, artifact=args.artifact,
                                         commission=commission)
    except sqlite3.DatabaseError as exc:
        print(f"synthetic task ledger {exc.sqlite_errorname}: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("accepted", True) else 1


def main() -> int:
    if sys.argv[1:2] == ["--synthetic-lines"]:
        return synthetic_lines_main()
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
