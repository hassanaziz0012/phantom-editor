"""Reading JSON out of model replies: a broken reply is an error, never a piece of it; and BrowserLLM's limit
messages are only looked for when a run failed."""

from __future__ import annotations

import subprocess

import pytest

from agentic import ask_browserllm as ab
from agentic.schema_utils import parse_json_response
from ideas.common import extract_json_list

IDEAS = [{"idea": "a", "best_formats": ["YT short"]}]
GOOD = '[{"idea": "a", "best_formats": ["YT short"]}]'


@pytest.mark.parametrize("reply", [
    GOOD,
    f"```json\n{GOOD}\n```",
    f"Here you go:\n{GOOD}\nHope that helps.",
    f"As in [1] and [note], the list:\n{GOOD}\n(see [2])",
    GOOD.replace('"', "\u201c", 1),
])
def test_valid_replies_parse(reply):
    assert parse_json_response(reply) == IDEAS


def test_line_breaks_and_unescaped_quotes_inside_strings_parse():
    assert parse_json_response('{"idea": "two\nlines"}') == {"idea": "two\nlines"}
    assert parse_json_response('{"idea": "the "best" one"}') == {"idea": 'the "best" one'}


@pytest.mark.parametrize("reply", [
    '[{"idea": "a", "best_formats": ["YT short", "LinkedIn post"]},]',
    '{"resources": [{"key": "repo"}],}',
    'Sure: [{"idea": "a"}, {"idea": "b", "best_formats": ["YT short"]',
    "{'source': 'x', 'best_formats': ['YT short']}",
])
def test_broken_replies_are_errors(reply):
    with pytest.raises(ValueError):
        parse_json_response(reply)


def test_only_the_ideas_list_is_unwrapped():
    assert extract_json_list('{"ideas": [1, 2]}') == [1, 2]
    assert extract_json_list('{"idea": "a", "best_formats": ["YT short"]}') is None


def run_once(monkeypatch, code, reply="", stderr=""):
    def fake_run(cmd, **_):
        assert "--output-json" not in cmd
        open(cmd[cmd.index("-o") + 1], "w").write(reply)
        return subprocess.CompletedProcess(cmd, code, "", stderr)
    monkeypatch.setattr(ab.subprocess, "run", fake_run)
    return ab._ask_browserllm_once("hi", output_json=True)


def test_a_good_answer_may_mention_errors(monkeypatch):
    reply = '{"t": "Fixing a FATAL ERROR: hard rate limit reached"}'
    assert run_once(monkeypatch, 0, reply) == reply


@pytest.mark.parametrize("code,stderr", [(75, "FATAL ERROR: hard rate limit reached"), (1, "Usage limit reached")])
def test_a_limit_moves_to_the_next_profile(monkeypatch, code, stderr):
    with pytest.raises(ab.BrowserLLMUsageLimitError):
        run_once(monkeypatch, code, stderr=stderr)
