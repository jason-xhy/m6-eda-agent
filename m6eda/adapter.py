import json
import subprocess

def run_json(argv, timeout=30):
    """Transport only. Caller supplies locally verified read-only argv."""
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(a, str) and a for a in argv):
        raise ValueError("expected argument vector")
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=True, shell=False)
    return json.loads(result.stdout)
