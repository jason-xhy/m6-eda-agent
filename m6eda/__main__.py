import argparse
import json
import sys
from pathlib import Path

from m6eda.audit import audit
from m6eda.eprj3 import audit_eprj3, check_eprj3_consistency
from m6eda.eprj3_revision import apply_eprj3_revision, propose_eprj3_revision
from m6eda.lceda_cli import inspect_eprj3_headless, validate_eprj3_format
from m6eda.named_connectivity import compare_observations
from m6eda.plan import propose_footprint
from m6eda.runtime import run_eprj3_agent
from m6eda.sampled_audit import audit_sample
from m6eda.snapshot import summarize_web_probe

_ACTIONS = [
    "audit",
    "web-summary",
    "plan",
    "audit-sampled",
    "compare-named-nets",
    "audit-eprj3",
    "check-consistency-eprj3",
    "plan-revision-eprj3",
    "apply-revision-eprj3",
    "lceda-inspect",
    "agent-run",
]


def _load_json_arg(raw_or_path: str):
    p = Path(raw_or_path)
    if p.exists() and p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return json.loads(raw_or_path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="M6 normalized-data and eprj3 review (offline)")
    parser.add_argument("action", choices=_ACTIONS)
    parser.add_argument("input", type=Path)
    parser.add_argument("--side", choices=["schematic", "pcb"])
    parser.add_argument("--ref")
    parser.add_argument("--footprint")
    parser.add_argument("--approved-sha256", help="independently approved conversion digest")
    parser.add_argument("--pcb-netlist", type=Path, help="PCB observation for compare-named-nets")
    parser.add_argument("--operations", help="JSON array or file path of revision operations")
    parser.add_argument("--target-dir", type=Path, help="target directory for apply-revision-eprj3")
    parser.add_argument("--plan", help="JSON plan object or file path for apply-revision-eprj3")
    parser.add_argument("--approval-token", help="approval token APPROVE:<plan_sha256>")
    parser.add_argument("--simulate-failure", action="store_true", help="simulate post-apply failure")
    parser.add_argument("--validate-only", action="store_true", help="only run format validate in lceda-inspect")
    parser.add_argument("--binary", help="LCEDA-Pro binary path override")
    parser.add_argument("--task", help="task description for agent-run")
    parser.add_argument(
        "--provider",
        default="mock",
        choices=["mock", "claude-cli", "codex-cli", "agy-cli", "gemini-cli", "stdio-json"],
    )
    parser.add_argument("--model", help="model name for CLI provider")
    parser.add_argument("--command", help="custom CLI command for stdio-json provider")
    parser.add_argument("--max-steps", type=int, default=5)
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
            result = {"schema": "m6-audit-v1", "verification": "offline-normalized-input", "findings": audit(data)}
        elif args.action == "web-summary":
            data = json.loads(args.input.read_text(encoding="utf-8"))
            result = summarize_web_probe(data)
        elif args.action == "plan":
            data = json.loads(args.input.read_text(encoding="utf-8"))
            if not all((args.side, args.ref, args.footprint)):
                raise ValueError("plan requires --side, --ref and --footprint")
            result = propose_footprint(data, args.side, args.ref, args.footprint)
        elif args.action == "audit-eprj3":
            result = audit_eprj3(args.input)
        elif args.action == "check-consistency-eprj3":
            result = check_eprj3_consistency(args.input)
        elif args.action == "plan-revision-eprj3":
            if not args.operations:
                raise ValueError("plan-revision-eprj3 requires --operations")
            ops = _load_json_arg(args.operations)
            if isinstance(ops, dict) and "operations" in ops:
                ops = ops["operations"]
            result = propose_eprj3_revision(args.input, ops)
        elif args.action == "apply-revision-eprj3":
            if args.target_dir is None or not args.plan or not args.approval_token:
                raise ValueError("apply-revision-eprj3 requires --target-dir, --plan, and --approval-token")
            plan_obj = _load_json_arg(args.plan)
            result = apply_eprj3_revision(
                args.input,
                args.target_dir,
                plan_obj,
                approval_token=args.approval_token,
                simulate_failure=args.simulate_failure,
            )
        elif args.action == "lceda-inspect":
            if args.validate_only:
                result = validate_eprj3_format(args.input, binary=args.binary)
            else:
                result = inspect_eprj3_headless(args.input, binary=args.binary)
        elif args.action == "agent-run":
            if not args.task:
                raise ValueError("agent-run requires --task")
            result = run_eprj3_agent(
                args.input,
                args.task,
                provider_name=args.provider,
                model=args.model,
                command=args.command,
                max_steps=args.max_steps,
            )
        else:
            raise ValueError(f"unsupported action: {args.action}")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
