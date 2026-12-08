import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "pre_bash.py"


def run_hook(command: str) -> subprocess.CompletedProcess[str]:
    payload = json.dumps({"tool_input": {"command": command}})
    return subprocess.run(
        [sys.executable, str(HOOK)], input=payload, capture_output=True, text=True
    )


@pytest.mark.parametrize(
    "command",
    [
        "cat .env",
        "type .ENV",
        "echo gsk_abc123",
        "export T=hf_abc123",
        "git add -A",
        "git add --all",
        "git -C . add -A",
    ],
)
def test_blocks(command):
    result = run_hook(command)
    assert result.returncode == 2
    assert command not in result.stderr


@pytest.mark.parametrize("command", ["uv run pytest", "git add backend/main.py", "ls -A"])
def test_allows(command):
    assert run_hook(command).returncode == 0
