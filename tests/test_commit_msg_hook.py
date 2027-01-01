"""The commit-msg hook in .githooks keeps Claude attribution lines and claude.ai links out of the history."""

import subprocess

import pytest

from tests.app_support import REPO

HOOK = REPO / ".githooks/commit-msg"


def run(tmp_path, message: str) -> int:
    file = tmp_path / "COMMIT_EDITMSG"
    file.write_text(message)
    return subprocess.run([HOOK, file], capture_output=True).returncode


@pytest.mark.parametrize("line", [
    "Co-Authored-By: Claude <noreply@anthropic.com>",
    "co-authored-by: Claude Opus <someone@example.com>",
    "🤖 Generated with [Claude Code](https://claude.com/claude-code)",
    "Claude-Session: abc123",
    "See https://claude.ai/code/session_abc",
])
def test_attribution_is_refused(tmp_path, line):
    assert run(tmp_path, f"Fix the thing\n\n{line}\n") == 1


@pytest.mark.parametrize("message", [
    "Fix the thing\n\nCo-Authored-By: Someone <someone@example.com>\n",
    "Run Claude jobs with the model picked in Settings\n",
    "Fix the thing\n# https://claude.ai/code in a comment git drops\n",
    "Fix the thing\n# ------------------------ >8 ------------------------\ndiff --git a/x b/x\n+https://claude.ai/code\n",
])
def test_other_messages_pass(tmp_path, message):
    assert run(tmp_path, message) == 0
