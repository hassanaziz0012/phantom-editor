"""
Claude jobs: Claude Code run headless (`claude -p`), read through its stream-json output.

It runs on the plan's login, never an API key, so the key variables are taken out of its
environment. Nobody can answer a prompt while it runs, so it is asked to end with a marker line;
a question is shown in the app and the reply continues the same session.
"""

import json
import re
from pathlib import Path
from typing import Any, Optional

DONE_MARKER, QUESTION_MARKER = "PHANTOM: DONE", "PHANTOM: QUESTION"
MARKER = re.compile(r"^\W*PHANTOM:\s*(DONE|QUESTION)\W*$", re.M)
KEY_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
RESULT_CHARS = 4000

# task -> (title, needs a project, what to ask for)
TASKS: dict[str, tuple[str, bool, str]] = {
    "organize": ("Sort recordings into projects", False,
                 "Use the organize-recordings skill in its auto-match mode to put the new recordings into their projects. "
                 "Only move the files: skip the processing and everything after it (Steps 4B to 8), the app does that. "
                 "Ask about any match you are not sure of."),
    "shorts_plan": ("Find Shorts in this video", True,
                    "Use the repurpose-shorts skill on this project, Stage A only: plan and rank the clips, render nothing."),
    "shorts_broll": ("Make the picked Shorts", True,
                     "Use the repurpose-shorts skill on this project, Stage B only: render the clips marked Selected and build "
                     "their B-roll. Wait for every builder to finish before you end. Do not do Stage C."),
    "long_broll": ("Make B-roll for this video", True, "Use the excalidraw-broll skill on this project."),
    "thumbnail": ("Design a thumbnail", True,
                  "Use the generate-thumbnail skill to design thumbnail options for this project from its outline and title. "
                  "Save them in the project folder and never overwrite a file."),
    "studio_analysis": ("Analyse the channel", False, "Use the studio-analysis skill to analyse the channel."),
    "custom": ("Ask Claude", False, ""),
}

RULES = f"""
You were started by the Phantom app and no one is watching this session. So:
- Run long commands in the foreground and wait for them. Nothing continues after your last message.
- Publish nothing: no uploads, posts, emails or scheduling, even if a skill says to.
- If you need a decision, don't guess and don't use a question tool. Write the question, with its options, as your last message.
- Say in a few plain sentences what you did, or what you need to know. Then end with one line on its own:
  "{DONE_MARKER}" when the work is finished, or "{QUESTION_MARKER}" when you need an answer.
"""


def build_prompt(task: str, project: Optional[Path], projects_dir: Path, extra: str = "") -> str:
    parts = [TASKS[task][2], f"Project folder: {project}" if project else f"Projects folder: {projects_dir}", extra.strip()]
    return "\n\n".join(p for p in parts if p) + "\n" + RULES


def answer_prompt(answer: str) -> str:
    return f"{answer}\n\n(Same rules as before: end with {DONE_MARKER} or {QUESTION_MARKER} on its own line.)\n"


def build_argv(settings: dict, folders: list[Path], session: Optional[str] = None) -> list[str]:
    argv = ["claude", "-p", "--output-format", "stream-json", "--verbose"]
    if session:
        argv += ["--resume", session]
    if settings.get("model"):
        argv += ["--model", settings["model"]]
    for folder in folders:
        argv += ["--add-dir", str(folder)]
    return argv + ["--permission-mode", settings.get("permission_mode") or "auto"]


def without_keys(env: dict) -> dict:
    return {k: v for k, v in env.items() if k not in KEY_VARIABLES}


# ── Reading the stream ────────────────────────────────────────────────────────

def _event(line: str) -> dict:
    try:
        event = json.loads(line)
    except ValueError:
        return {}
    return event if isinstance(event, dict) else {}


def _blocks(event: dict) -> list[dict]:
    content = (event.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def describe_tool(name: str, given: Any) -> str:
    """One short line for a tool call, e.g. "Reading outline.md"."""
    given = given if isinstance(given, dict) else {}
    if name == "Bash":
        return f"Running: {given.get('description') or given.get('command') or 'a command'}"
    if name in ("Read", "Edit", "Write", "NotebookEdit"):
        return f"{'Reading' if name == 'Read' else 'Writing'} {Path(str(given.get('file_path') or 'a file')).name}"
    if name in ("Agent", "Task"):
        return f"Helper: {given.get('description') or 'working'}"
    if name == "Skill":
        return f"Following the guide: {given.get('skill') or 'skill'}"
    return {"Glob": "Looking through files", "Grep": "Looking through files", "WebSearch": "Looking on the web",
            "WebFetch": "Looking on the web"}.get(name, f"Using {name}")


def _one_line(text: str, limit: int = 160) -> str:
    return " ".join(MARKER.sub("", str(text)).split())[:limit]


class Reader:
    """Follows the stream: the session id, and what Claude is doing right now."""

    progress = None   # there is no honest percentage for these

    def __init__(self) -> None:
        self.text = ""
        self.session: Optional[str] = None

    def feed(self, line: str) -> None:
        event = _event(line)
        if event.get("session_id"):
            self.session = event["session_id"]
        # Helpers' messages carry a parent id: only the main session is worth following
        if event.get("type") != "assistant" or event.get("parent_tool_use_id"):
            return
        for block in _blocks(event):
            if block.get("type") == "tool_use":
                self.text = _one_line(describe_tool(block.get("name", "a tool"), block.get("input")))
            elif block.get("type") == "text":
                self.text = _one_line(block.get("text", "")) or self.text


def readable(line: str) -> str:
    """A stream line as text for the log view ("" for the ones not worth showing)."""
    event = _event(line)
    if not event:
        return line + "\n" if line.strip() else ""
    if event.get("type") == "result" and event.get("is_error"):
        return f"Stopped with an error: {event.get('result') or event.get('subtype') or 'unknown'}\n"
    if event.get("type") != "assistant":
        return ""
    out = ""
    for block in _blocks(event):
        if block.get("type") == "text" and block.get("text", "").strip():
            out += block["text"].strip() + "\n"
        elif block.get("type") == "tool_use":
            out += "> " + _one_line(describe_tool(block.get("name", "a tool"), block.get("input")), 300) + "\n"
    return out


def outcome(log: str, code: int) -> dict:
    """The job's fields for how the session ended."""
    result, plain = {}, ""
    for line in log.splitlines():
        event = _event(line)
        if event.get("type") == "result":
            result = event
        elif not event and line.strip():
            plain = line.strip()   # e.g. "not logged in", printed outside the stream
    if not result or result.get("is_error") or code != 0:
        reason = result.get("result") if result.get("is_error") else None
        return {"status": "failed", "error": str(reason or plain or "Claude stopped without finishing.")[:400], "progress_text": "Failed"}
    text = str(result.get("result") or "")
    body = MARKER.sub("", text).strip()
    markers = MARKER.findall(text)
    if markers[-1] == "QUESTION" if markers else body.endswith("?"):
        return {"status": "needs_answer", "question": body[-RESULT_CHARS:] or "Claude has a question. The log has the details.",
                "progress_text": "Waiting for your answer"}
    return {"status": "done", "result": body[-RESULT_CHARS:], "progress": 1.0, "progress_text": "Done"}
