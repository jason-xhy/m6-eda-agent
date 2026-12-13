import argparse
import json
import sys
from pathlib import Path
from m6eda.audit import audit
from m6eda.named_connectivity import compare_observations
from m6eda.plan import propose_footprint
from m6eda.sampled_audit import audit_sample
from m6eda.snapshot import summarize_web_probe

def main(argv=None):
    parser = argparse.ArgumentParser(description="M6 normalized-data review (offline)")
    parser.add_argument("action", choices=["audit", "web-summary", "plan", "audit-sampled", "compare-named-nets"])
    parser.add_argument("input", type=Path)
    parser.add_argument("--side", choices=["schematic", "pcb"])
    parser.add_argument("--ref")
    parser.add_argument("--footprint")
    parser.add_argument("--approved-sha256", help="independently approved conversion digest")
    parser.add_argument("--pcb-netlist", type=Path, help="PCB observation for compare-named-nets")
    args = parser.parse_args(argv)
    try:
        if args.action == "compare-named-nets":
            if args.pcb_netlist is None:
                raise ValueError("compare-named-nets requires --pcb-netlist")
            result = compare_observations(args.input, args.pcb_netlist)
        elif args.action == "audit-sampled":
            result = audit_sample(args.input, args.approved_sha256)
        elif args.action == "audit":
            data = json.loads(args.input.read_text(encoding="utf-8"))
            result = {"schema":"m6-audit-v1","verification":"offline-normalized-input","findings":audit(data)}
        elif args.action == "web-summary":
            data = json.loads(args.input.read_text(encoding="utf-8"))
            result = summarize_web_probe(data)
        else:
            data = json.loads(args.input.read_text(encoding="utf-8"))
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
