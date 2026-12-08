"""PostToolUse hook: ruff on the changed Python file, then the fast tests.

Exit code 2 sends the output back to Claude.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Used when `make` is not installed. Keep in step with `test-fast` in the Makefile.
FALLBACK = ["uv", "run", "pytest", "tests/unit", "tests/safety", "-q", "-x"]


def main() -> int:
    try:
        changed = Path(json.load(sys.stdin)["tool_input"]["file_path"]).resolve()
    except (ValueError, KeyError, TypeError):
        print("post_edit hook: could not read the changed file path.", file=sys.stderr)
        return 2
    if not changed.is_relative_to(ROOT):
        return 0

    commands = []
    if changed.suffix == ".py" and changed.is_file():
        commands.append(["uv", "run", "ruff", "check", "--force-exclude", str(changed)])
    commands.append(["make", "test-fast"] if shutil.which("make") else FALLBACK)

    failed = False
    for command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, errors="replace")
        if result.returncode != 0:
            failed = True
            output = (result.stdout + result.stderr)[-4000:]
            print(f"$ {' '.join(command)}\n{output}", file=sys.stderr)
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
