import argparse
import json
from m6eda.runtime import execute

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--config",default="config/runtime-demo.json")
    p.add_argument("--data",default="examples/synthetic-demo.json")
    p.add_argument("--task",default="Review demo components")
    a=p.parse_args()
    try:
        result=execute(a.config,a.data,a.task)
    except (ValueError,OSError,TypeError,KeyError) as e:
        p.exit(2,str(e)+"\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
