import argparse
import json
import sys
from pathlib import Path
from m6eda.audit import audit
from m6eda.plan import propose_footprint
from m6eda.snapshot import summarize_web_probe

def main(argv=None):
    parser = argparse.ArgumentParser(description="M6 normalized-data review (offline)")
    parser.add_argument("action", choices=["audit", "web-summary", "plan"])
    parser.add_argument("input", type=Path)
    parser.add_argument("--side", choices=["schematic", "pcb"])
    parser.add_argument("--ref")
    parser.add_argument("--footprint")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if args.action == "audit":
            result = {"schema":"m6-audit-v1","verification":"offline-normalized-input","findings":audit(data)}
        elif args.action == "web-summary":
            result = summarize_web_probe(data)
        else:
            if not all((args.side, args.ref, args.footprint)):
                raise ValueError("plan requires --side, --ref and --footprint")
            result = propose_footprint(data,args.side,args.ref,args.footprint)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    sys.exit(main())
