"""Run from repository root: python -m scripts.rehearse."""
import json
from m6eda.cases import rehearse

def main():
    report=rehearse()
    print(json.dumps(report,indent=2))
    return 0 if all(c["passed"] for c in report["cases"]) else 1

if __name__=="__main__":
    raise SystemExit(main())
