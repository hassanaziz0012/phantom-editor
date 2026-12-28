"""The app's job queue: lanes, progress, cancelling, surviving a restart, and Claude's stream."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

from app import claude_jobs
from app.jobs import JobError, Jobs, Progress, start_time
from tests.test_app_support import Stage, add_project, ended, engine, make_engine, stage, wait_for  # noqa: F401

EDIT = {"type": "command", "argv": ["projects", "process", "--raw", "raw.mp4", "-y"]}
LIGHT = {"type": "command", "argv": ["yt", "titles"]}


def test_progress_of_the_processing_pipeline():
    p = Progress()
    for line in ("Raw video: x", "\x1b[34m\n--- [Step 1/8] Speech Extraction ---\x1b[0m", "50% of nothing", "[DONE] Step 1 (Speech)",
                 "--- [Step 3/8] Metadata ---", "[DONE] Step 3 (Metadata, background)", "[SKIP] Step 2: same"):
        p.feed(line)
    assert (p.progress, p.text) == (3 / 8, "Metadata")


def test_progress_of_other_commands():
    p = Progress()
    p.feed("Downloading 42% done")
    assert p.progress == 0.42
    p.feed("----")
    assert p.text == "Downloading 42% done"


def test_job_runs_and_reports(engine, stage):
    stage.script = lambda job: "print('one'); print('all good')"
    job = ended(engine, engine.submit(LIGHT)["id"])
    assert (job["status"], job["result"], job["lane"]) == ("done", "all good", "light")
    assert engine.jobs.log(job["id"]) == {"text": "one\nall good\n", "next": 13, "done": True}
    assert engine.jobs.log(job["id"], 4)["text"] == "all good\n"
    assert not any(k.startswith("_") for k in engine.jobs.list()[0])


def test_failed_job_says_why_and_can_run_again(engine, stage):
    stage.script = lambda job: "import sys; print('❌ Error: no disk space'); print('bye'); sys.exit(3)"
    job = ended(engine, engine.submit(LIGHT)["id"])
    assert (job["status"], job["error"]) == ("failed", "no disk space")
    stage.script = lambda job: "print('fine')"
    assert ended(engine, engine.retry(job["id"])["id"])["status"] == "done"
    assert engine.jobs.get(job["id"]) is None


def test_job_has_no_input(engine, stage):
    stage.script = lambda job: "input()"
    assert "EOF" in ended(engine, engine.submit(LIGHT)["id"])["error"]


def test_lanes(engine, stage):
    stage.script = lambda job: "import time; time.sleep(30)"
    for name in "ab":
        add_project(engine, name, raw=True)
        engine.submit({**EDIT, "project": name})
    for _ in range(4):
        engine.submit(LIGHT)
    by = lambda lane: sorted(j["status"] for j in engine.jobs.active(lane=lane))
    assert by("heavy") == ["queued", "running"]
    assert by("light") == ["queued", "running", "running", "running"]
    with pytest.raises(JobError, match="already being edited"):
        engine.submit({**EDIT, "project": "a"})


def _group(job: dict) -> int:
    return wait_for(lambda: job.get("_pid"))


def test_cancel_ends_everything_the_job_started(engine, stage, tmp_path):
    # The child ignores the polite request, so it takes the forced one
    child = "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    stage.script = lambda job: f"import subprocess,sys; p=subprocess.Popen([sys.executable,'-c',{child!r}]); print(p.pid); p.wait()"
    job = engine.jobs.jobs[engine.submit(LIGHT)["id"]]
    pid = int(wait_for(lambda: engine.jobs.log(job["id"])["text"].strip()))
    time.sleep(0.3)
    engine.jobs.cancel(job["id"])
    assert wait_for(lambda: engine.jobs.get(job["id"])["status"] == "cancelled")
    wait_for(lambda: start_time(pid) is None, 12)
    with pytest.raises(JobError):
        engine.jobs.cancel(job["id"])


def test_running_job_survives_an_engine_restart(tmp_path, stage):
    first = make_engine(tmp_path, stage)
    stage.script = lambda job: "import time; print('start'); time.sleep(2.5); print('the end')"
    job = first.jobs.jobs[first.submit(LIGHT)["id"]]
    pid = _group(job)
    first.stop()
    second = make_engine(tmp_path, stage)
    assert second.jobs.get(job["id"])["status"] == "running"
    assert ended(second, job["id"])["result"] == "the end"
    assert len(stage.ran) == 1 and start_time(pid) is None
    second.stop()


def test_job_that_ended_while_the_engine_was_down(tmp_path, stage):
    first = make_engine(tmp_path, stage)
    stage.script = lambda job: "import time; time.sleep(1); print('late result')"
    job = first.jobs.jobs[first.submit(LIGHT)["id"]]
    pid = _group(job)
    first.stop()
    wait_for(lambda: start_time(pid) is None)
    time.sleep(1)   # the old engine's watcher has noticed the stop
    saved = json.loads((tmp_path / "data/jobs" / job["id"] / "job.json").read_text())
    if saved["status"] == "running":   # not finished by the old engine's thread
        second = make_engine(tmp_path, stage)
        assert ended(second, job["id"])["result"] == "late result"
        assert [e for e in second.events if e[0] == "toast"]
        second.stop()
    else:
        pytest.fail("the stopped engine still finished the job")


def test_cut_off_job_is_failed_and_a_reused_pid_is_not_mistaken_for_it(tmp_path, stage):
    first = make_engine(tmp_path, stage, start=False)
    folder = tmp_path / "data/jobs/x"
    folder.mkdir()
    job = {"id": "x", "kind": "command", "title": "t", "project": None, "status": "running", "lane": "light", "command": "", "created": "2026",
           "started": "2026", "finished": None, "progress": None, "progress_text": "", "result": "", "question": None, "error": None, "machine": "",
           "_spec": LIGHT, "_meta": {}, "_hidden": False, "_quiet": False, "_needs_pc": False, "_cancelled": False,
           "_pid": os.getpid(), "_started_ticks": 1}   # our own pid, but another start time
    (folder / "job.json").write_text(json.dumps(job))
    first.start()
    assert "cut off" in ended(first, "x")["error"]
    first.stop()


def test_laptop_leaves_the_work_to_the_pc(engine, stage):
    engine.config.update({"peer": {"role": "laptop"}})
    add_project(engine, raw=True)
    spec = {**EDIT, "project": "My video"}
    job = engine.submit(spec)
    assert job["status"] == "waiting_pc"
    assert engine.jobs.waiting_for_pc() == [{"id": job["id"], "spec": spec}]
    engine.jobs.handed_over(job["id"])
    assert not engine.jobs.waiting_for_pc() and not stage.ran
    assert engine.submit({"type": "command", "argv": ["projects", "status"]})["status"] == "waiting_pc"
    with pytest.raises(JobError, match="offline"):
        engine.submit({"type": "command", "argv": ["publish", "x", "hi"]})
    assert ended(engine, engine.submit({**spec, "where": "local"})["id"])["status"] == "done"


@pytest.mark.parametrize("argv, why", [
    (["rm", "-rf", "/"], "no such"), (["projects"], "no such"), (["app", "serve"], "no such"), ("projects status", "list"), ([], "list"),
    (["studio", "login"], "terminal"), (["publish", "yt", "x.mp4"], "own page"), (["yt", "titles", "a\0b"], "list"),
])
def test_commands_that_are_refused(engine, argv, why):
    with pytest.raises(JobError, match=why):
        engine.submit({"type": "command", "argv": argv})


def test_real_command_line_has_no_shell(engine):
    add_project(engine, "a; rm -rf ~")
    job = {"project": "a; rm -rf ~", "_spec": {"type": "command", "argv": ["yt", "info", "$(whoami)"]}}
    argv, cwd, env, prompt = engine.command_for(job)
    assert argv[0].endswith("/phantom") and argv[1:] == ["yt", "info", "$(whoami)"] and cwd.name == "a; rm -rf ~"


# ── Claude ────────────────────────────────────────────────────────────────────

FAKE_CLAUDE = '''#!/usr/bin/env python3
import json, os, sys
args, prompt = sys.argv[1:], sys.stdin.read()
open(os.environ["FAKE_CLAUDE_LOG"], "a").write(json.dumps({"args": args, "prompt": prompt, "key": os.environ.get("ANTHROPIC_API_KEY"), "cwd": os.getcwd()}) + "\\n")
def say(**e): print(json.dumps({"session_id": "s-1", **e}), flush=True)
say(type="system", subtype="init")
say(type="assistant", message={"content": [{"type": "text", "text": "Looking now."}]})
say(type="assistant", parent_tool_use_id="t1", message={"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "helper"}}]})
say(type="assistant", message={"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/a/outline.md"}}]})
if "broken" in prompt:
    say(type="result", is_error=True, result="Usage limit reached"); sys.exit(1)
if "--resume" in args:
    say(type="result", result="Moved it.\\n\\nPHANTOM: DONE")
else:
    say(type="result", result="Which video is it for?\\n1. A\\n2. B\\n\\nPHANTOM: QUESTION")
'''


@pytest.fixture
def claude(tmp_path, monkeypatch, engine):
    """Real command building, with a fake `claude` first on PATH."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "claude").write_text(FAKE_CLAUDE)
    (folder / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    engine.jobs.command_for = engine.command_for
    return lambda: [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]


def test_claude_asks_and_continues_the_same_session(engine, claude):
    job = ended(engine, engine.submit({"type": "claude", "task": "organize"})["id"])
    assert (job["status"], job["question"], job["finished"]) == ("needs_answer", "Which video is it for?\n1. A\n2. B", None)
    assert [t["title"] for e, t in engine.events if e == "toast"] == ["Needs your answer: Sort recordings into projects"]
    with pytest.raises(JobError):
        engine.jobs.answer(job["id"], "  ")
    engine.jobs.answer(job["id"], "Number 2")
    job = ended(engine, job["id"])
    assert (job["status"], job["result"], job["question"]) == ("done", "Moved it.", None)
    first, second = claude()
    assert first["key"] is None and Path(first["cwd"], "phantom").exists()
    assert first["args"] == ["-p", "--output-format", "stream-json", "--verbose", "--add-dir", str(engine.videos_dir), "--permission-mode", "auto"]
    assert "organize-recordings" in first["prompt"] and "Publish nothing" in first["prompt"]
    assert second["args"][4:6] == ["--resume", "s-1"] and second["prompt"].startswith("Number 2")
    text = engine.jobs.log(job["id"])["text"]
    assert "> Reading outline.md" in text and "helper" not in text.split("Looking now.")[0] and "{" not in text


def test_claude_error(engine, claude):
    job = ended(engine, engine.submit({"type": "claude", "task": "custom", "prompt": "broken"})["id"])
    assert (job["status"], job["error"]) == ("failed", "Usage limit reached")


def test_claude_reader_follows_the_main_session():
    reader = claude_jobs.Reader()
    reader.feed('{"type":"assistant","session_id":"s","message":{"content":[{"type":"tool_use","name":"Bash","input":{"description":"Transcribe"}}]}}')
    reader.feed('{"type":"assistant","parent_tool_use_id":"x","message":{"content":[{"type":"text","text":"helper talk"}]}}')
    reader.feed("not json")
    assert (reader.text, reader.session) == ("Running: Transcribe", "s")


@pytest.mark.parametrize("result, status", [
    ("All sorted.\nPHANTOM: DONE", "done"), ("All sorted.", "done"), ("Should I go on?", "needs_answer"),
    ("Which one?\n**PHANTOM: QUESTION**", "needs_answer"), ("Did it. Want more?\nPHANTOM: DONE", "done"),
])
def test_claude_outcome(result, status):
    log = json.dumps({"type": "result", "result": result})
    out = claude_jobs.outcome(log, 0)
    assert out["status"] == status and "PHANTOM" not in json.dumps(out)


def test_claude_that_never_started():
    assert claude_jobs.outcome("Invalid API key\n", 1)["error"] == "Invalid API key"


def test_jobs_get_the_desktop_variables_known_now(tmp_path, monkeypatch):
    """The service starts before the desktop, so its own environment has no display."""
    from app import jobs
    fake = tmp_path / "systemctl"
    fake.write_text("#!/bin/sh\necho DISPLAY=:7\necho WAYLAND_DISPLAY=wayland-1\necho SECRET=x\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    monkeypatch.delenv("DISPLAY", raising=False)
    env = jobs.job_environment()
    assert (env["DISPLAY"], env["WAYLAND_DISPLAY"]) == (":7", "wayland-1")
    assert "SECRET" not in env
