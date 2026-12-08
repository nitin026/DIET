"""PreToolUse hook: block shell commands that could expose secrets or stage everything.

Exit code 2 blocks the command. The command is never echoed, as it may hold a token.
"""

import json
import re
import sys

BLOCKED = {
    ".env": re.compile(r"\.env", re.IGNORECASE),
    "gsk_": re.compile(r"gsk_"),
    "hf_": re.compile(r"hf_"),
    "a stage-everything git add (name the files instead)": re.compile(
        r"\bgit\b[^;&|\n]*\badd\b[^;&|\n]*\s(-A|--all)\b"
    ),
}


def main() -> int:
    try:
        command = json.load(sys.stdin)["tool_input"]["command"]
        found = [name for name, pattern in BLOCKED.items() if pattern.search(command)]
    except (ValueError, KeyError, TypeError):
        print("Blocked: the hook could not read the command.", file=sys.stderr)
        return 2
    if found:
        print(f"Blocked by project hook: command contains {', '.join(found)}.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
