"""Read-only capability probe; no project modification."""
import shutil
import subprocess
import sys

def main():
    exe = shutil.which("lceda-pro")
    if not exe:
        print("BLOCKED: lceda-pro not on PATH", file=sys.stderr)
        return 2
    try:
        result = subprocess.run([exe, "--help"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(type(exc).__name__, file=sys.stderr)
        return 2
    print(result.stdout)
    print(result.stderr, file=sys.stderr)
    return result.returncode

if __name__ == "__main__":
    sys.exit(main())
