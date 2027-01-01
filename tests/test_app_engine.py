"""
The engine (app/native/src/engine/) as the window sees it: a real one, with stand-ins for the sheet, the phantom commands and
Claude. What matters most is here: nothing is published twice, no edit is lost, and no job is forgotten.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests.app_support import REPO, Machine, needs_engine, wait, write
from twitter.post_tweet import NOT_POSTED

pytestmark = needs_engine
NAME = "My video"
HERE = "/api/projects/My%20video"
URL = "https://youtu.be/abcdefghijk"
METADATA = {"title": "A good title", "titles": ["A good title"], "titleReviewed": True, "description": "What it's about.", "tags": ["a"],
            "tweetTemplate": "New: {title} {url}", "timestamps": [{"timestamp": "00:00", "topic": "Intro"}, {"timestamp": "00:20", "topic": "One"}, {"timestamp": "00:40", "topic": "Two"}],
            "recommendations": [{"rank": 1, "title": "Other", "url": "https://youtu.be/bbbbbbbbbbb"}], "resources": []}
ALL = {"keep_checks": True, "announce": {"x": True, "substack": True, "email": True}, "publish_at": None}
LIGHT = {"type": "command", "argv": ["projects", "status"]}


@pytest.fixture
def app(tmp_path):
    machine = Machine(tmp_path)
    yield machine
    machine.stop()


def script(app, command: str, text: str):
    """What the stand-in for `phantom <group> <command>` does."""
    (app.fake / f"{command}.sh").write_text(text)


def project(app, name=NAME, **files):
    folder = app.projects / name
    write(folder / "outline.md", "# Hook\n\nHello\n\n# Outline\n\n- One\n\n[LIKE / SUBSCRIBE]\n")
    for file, data in files.items():
        write(folder / {"raw": "raw.mp4", "final": "final.mp4", "mistakes": "mistakes.txt", "cuts": "cuts.txt", "metadata": "metadata.json", "thumb": "thumbnail.png", "face": "final-face.mp4"}[file],
              json.dumps(data) if isinstance(data, dict) else data)
    wait(lambda: any(p["id"] == name for p in app.get("/api/projects")["projects"]))
    return folder


def ready(app, **metadata):
    return project(app, raw=b"r", final=b"f", thumb=b"t", metadata={**METADATA, **metadata})


def ended(app, job, seconds=20):
    return wait(lambda: next((j for j in app.get("/api/jobs")["jobs"] if j["id"] == job["id"] and j["status"] not in ("queued", "running")), None), seconds)


def ok(reply):
    assert reply[0] == 200, reply
    return reply[1]


def refused(reply, why):
    assert reply[0] >= 400 and re.search(why, reply[1]["error"]), reply


# ── Publishing ───────────────────────────────────────────────────────────────

def uploads(app, save=True, code=0, wait=0):
    note = f"""python3 - "$PWD/metadata.json" <<'P'
import json, sys
d = json.load(open(sys.argv[1])); d["url"] = "{URL}"; json.dump(d, open(sys.argv[1], "w"))
P
""" if save else ""
    script(app, "publish-yt", f"sleep {wait}\n{note}echo '🔗 Share URL: {URL}'\nexit {code}\n")


def states(app):
    return {a["channel"]: a["state"] for a in app.get(HERE)["announcements"]}


def sent(app):
    return [line.split("|")[1] for line in app.ran() if "|publish" in line and "|publish yt" not in line]


def act(app, channel, action, **more):
    return app.ask("POST", f"/api/announcements/My%20video/{channel}", {"action": action, **more})


def in_two_days():
    return (datetime.now().astimezone() + timedelta(days=2)).isoformat(timespec="minutes")


def restart(app, change=None, how="terminate"):
    file = app.home / "data" / "announcements.json"
    if change:   # a job shows as done just before its result is noted here
        wait(lambda: json.loads(file.read_text())[NAME]["state"] == "up")
    app.stop(how)
    if change:
        records = json.loads(file.read_text())
        change(records[NAME])
        file.write_text(json.dumps(records))
    app.start()


def make_public(record):
    record["publish_at"] = (datetime.now().astimezone() - timedelta(minutes=1)).isoformat()


def test_public_now_sends_everything_once(app):
    folder = ready(app)
    uploads(app)
    ok(app.ask("POST", HERE + "/upload", {**ALL, "playlist": "AI stuff"}))
    refused(app.ask("POST", HERE + "/upload", ALL), "already")
    wait(lambda: set(states(app).values()) == {"sent"})
    assert app.ran()[0] == f"{folder}|publish yt {folder / 'final.mp4'} --keep-title --skip-socials --skip-email --playlist=AI stuff"
    text = f"New: A good title {URL}"
    assert sorted(sent(app)) == [f"publish email --title=A good title --description=What it's about. --url={URL}", f"publish substack --text={text}", f"publish x -- {text}"]
    for channel in ("x", "email"):
        refused(act(app, channel, "send", checked=True), "already sent")
    refused(app.ask("POST", HERE + "/upload", ALL), "already on YouTube")
    restart(app)
    time.sleep(1)
    assert len(sent(app)) == 3


def test_a_scheduled_video_waits_for_him(app):
    folder = ready(app)
    uploads(app)
    when = in_two_days()
    ended(app, ok(app.ask("POST", HERE + "/upload", {**ALL, "keep_checks": False, "publish_at": when})))
    assert json.loads((folder / "metadata.json").read_text())["publishDate"] == when and "--skip-qc" in app.ran()[0]
    assert set(states(app).values()) == {"pending"}
    refused(act(app, "x", "send"), "isn't public yet")
    restart(app, make_public)
    time.sleep(2.5)
    assert not sent(app)
    [item] = [i for i in app.get("/api/state")["today"] if i["kind"] == "announce"]
    assert item["action"]["path"].endswith("/all") and "X, Substack and email" in item["detail"]
    ok(act(app, "email", "dismiss"))
    ok(act(app, "all", "send"))
    wait(lambda: states(app) == {"x": "sent", "substack": "sent", "email": "dismissed"})
    assert len(sent(app)) == 2


def test_a_failed_upload_sends_nothing_and_can_run_again(app):
    ready(app)
    script(app, "publish-yt", "echo '❌ Error: quota'; exit 1")
    job = ended(app, ok(app.ask("POST", HERE + "/upload", ALL)))
    assert (job["status"], job["error"]) == ("failed", "quota") and states(app) == {} and not sent(app)
    uploads(app, save=False, code=1)   # now it's up, but the command failed after that and noted nothing
    ok(app.ask("POST", f"/api/jobs/{job['id']}/retry"))
    wait(lambda: states(app) and set(states(app).values()) == {"sent"})
    assert app.get(HERE)["yt_url"] == URL, "found in the output, or it would be uploaded twice"
    job = next(j for j in app.get("/api/jobs")["jobs"] if j["status"] == "failed")
    refused(app.ask("POST", f"/api/jobs/{job['id']}/retry"), "already on YouTube")


def test_a_post_that_surely_failed_can_be_sent_again_right_away(app):
    ready(app)
    uploads(app)
    script(app, "publish-x", f"echo 'Error: {NOT_POSTED}: Timeout 30000ms exceeded.' >&2; exit 1")
    ok(app.ask("POST", HERE + "/upload", ALL))
    wait(lambda: states(app) == {"x": "failed", "substack": "sent", "email": "sent"})
    [item] = [i for i in app.get("/api/state")["today"] if i["kind"] == "announce"]
    assert "safe to send again" in item["detail"] and item["action"]["body"] == {"action": "send"}
    assert {a["channel"]: a["not_posted"] for a in app.get(HERE)["announcements"]} == {"x": True, "substack": False, "email": False}
    script(app, "publish-x", "")
    ok(act(app, "x", "send"))
    wait(lambda: states(app)["x"] == "sent")


def test_a_failed_post_asks_to_check_first(app):
    ready(app)
    uploads(app)
    script(app, "publish-x", "echo 'Error: timed out'; exit 1")
    ok(app.ask("POST", HERE + "/upload", ALL))
    wait(lambda: states(app) == {"x": "failed", "substack": "sent", "email": "sent"})
    today = app.get("/api/state")["today"]
    [item] = [i for i in today if i["kind"] == "announce"]
    assert item["action"]["body"] == {"action": "send", "checked": True} and not [i for i in today if i["kind"] == "job_failed"]
    refused(act(app, "x", "send"), "may already have gone out")
    job = next(j for j in app.get("/api/jobs")["jobs"] if j["title"] == "Send to X")
    refused(app.ask("POST", f"/api/jobs/{job['id']}/retry"), "may already have gone out")
    script(app, "publish-x", "")
    ok(act(app, "x", "send", checked=True))
    wait(lambda: states(app)["x"] == "sent")
    assert len(sent(app)) == 4
    script(app, "publish-x", "exit 1")
    job = ended(app, ok(app.ask("POST", "/api/jobs", {"type": "command", "argv": ["publish", "x", "hello"]})))
    refused(app.ask("POST", f"/api/jobs/{job['id']}/retry"), "may already have gone out")


@pytest.mark.parametrize("how", ["terminate", "kill"])
def test_restarted_while_uploading(app, how):
    ready(app)
    uploads(app, wait=1.5)
    ok(app.ask("POST", HERE + "/upload", ALL))
    wait(app.ran)
    restart(app, how=how)
    wait(lambda: states(app) and set(states(app).values()) == {"sent"})
    restart(app)
    time.sleep(1)
    assert len(sent(app)) == 3 and len(app.ran()) == 4


def test_killed_between_marking_a_post_and_starting_it(app):
    ready(app)
    uploads(app)
    ended(app, ok(app.ask("POST", HERE + "/upload", {**ALL, "publish_at": in_two_days()})))
    restart(app, lambda r: (make_public(r), r["channels"]["x"].update(state="sending")))   # the worst moment: marked, but no job
    time.sleep(1)
    assert states(app) == {"x": "failed", "substack": "pending", "email": "pending"} and not sent(app)


def test_an_upload_from_a_terminal_got_there_first(app):
    """The command refuses a second upload. The first may have sent the posts, so they aren't sent again unasked."""
    ready(app)
    uploads(app, code=1)
    with open(app.fake / "publish-yt.sh", "r+") as f:
        text = f.read().replace("echo '🔗 Share URL", f"echo '❌ This video is already on YouTube: {URL}' >&2\n: '")
        f.seek(0), f.truncate(), f.write(text)
    ended(app, ok(app.ask("POST", HERE + "/upload", ALL)))
    wait(lambda: set(states(app).values()) == {"failed"})
    restart(app)
    time.sleep(1)
    assert not sent(app) and app.get(HERE)["yt_url"] == URL
    [item] = [i for i in app.get("/api/state")["today"] if i["kind"] == "announce"]
    assert "uploaded outside the app" in item["detail"]
    refused(act(app, "x", "send"), "may already have gone out")
    ok(act(app, "x", "send", checked=True))
    wait(lambda: states(app)["x"] == "sent")
    assert len(sent(app)) == 1


def test_posts_go_out_when_the_folder_is_gone(app):
    folder = ready(app)
    uploads(app)
    ended(app, ok(app.ask("POST", HERE + "/upload", {**ALL, "publish_at": in_two_days()})))
    shutil.rmtree(folder)
    restart(app, make_public)
    ok(act(app, "all", "send"))
    record = lambda: {c: a["state"] for c, a in json.loads((app.home / "data/announcements.json").read_text())[NAME]["channels"].items()}
    wait(lambda: set(record().values()) == {"sent"})
    assert len(sent(app)) == 3 and {line.split("|")[0] for line in app.ran() if "|publish x" in line} == {str(app.home / "repo")}


def test_a_post_that_could_not_start_waits_for_him_again(app):
    ready(app, tweetTemplate="New {url} " + "x" * 100_001)   # longer than a command may be, so there is never a job
    uploads(app)
    ended(app, ok(app.ask("POST", HERE + "/upload", {**ALL, "announce": {"x": False, "substack": True, "email": True}})))
    wait(lambda: states(app) == {"substack": "pending", "email": "sent"})
    assert [i["kind"] for i in app.get("/api/state")["today"] if i["kind"] == "announce"] == ["announce"]
    refused(act(app, "substack", "send"), "too long")
    assert states(app)["substack"] == "pending"


def test_what_stops_an_upload(app):
    folder = ready(app)
    problems = lambda: " ".join(app.get(HERE)["upload"]["problems"])
    for change, why in [({"title": ""}, "Pick a title"), ({"description": " "}, "description"), ({"timestamps": []}, "chapters"), ({"recommendations": []}, "watch next"),
                        ({"resources": [{"key": "Repo", "url": ""}]}, "link for: Repo"), ({"title": "x" * 101}, "101 characters"), ({"title": "a <b>"}, "< and >"),
                        ({"description": "é" * 2500}, "too long"), ({"url": URL}, "already on YouTube")]:
        write(folder / "metadata.json", json.dumps({**METADATA, **change}))
        wait(lambda: re.search(why, problems()))
        assert app.ask("POST", HERE + "/upload", ALL)[0] >= 400
    write(folder / "metadata.json", json.dumps(METADATA))
    (folder / "thumbnail.png").unlink()
    wait(lambda: "Add a thumbnail." in problems())
    write(folder / "thumbnail-a.png", b"a"), write(folder / "thumbnail-b.png", b"b")
    wait(lambda: "several thumbnails" in problems())
    write(folder / "thumbnail.jpg", b"c")
    wait(lambda: not problems())
    for body, why in [({"keep_checks": True}, "each post"), ({**ALL, "announce": {"x": "yes"}}, "each post"), ({**ALL, "publish_at": "2020-01-01"}, "passed"),
                      ({**ALL, "publish_at": "soon"}, "can't be read")]:
        refused(app.ask("POST", HERE + "/upload", body), why)
    write(folder / "metadata.json", json.dumps({**METADATA, "tweetTemplate": "x" * 270 + " {url}"}))
    wait(lambda: app.ask("POST", HERE + "/upload", {**ALL, "publish_at": "soon"}) and app.get(HERE)["metadata"]["tweetTemplate"].startswith("xxx"))
    refused(app.ask("POST", HERE + "/upload", ALL), "280")
    ok(app.ask("PATCH", "/api/settings", {"peer": {"role": "laptop"}}))
    refused(app.ask("POST", HERE + "/upload", {**ALL, "announce": {}}), "offline")
    assert not app.ran()


# ── Jobs ─────────────────────────────────────────────────────────────────────

def alive(pid):
    try:
        return "Z" not in open(f"/proc/{pid}/stat").read().split(")")[1][:3]
    except OSError:
        return False


def test_lanes_and_stopping(app):
    script(app, "projects-process", "sleep 30"), script(app, "projects-status", "trap '' TERM; sleep 60 & echo $!; wait; sleep 60")
    edit = {"type": "command", "argv": ["projects", "process", "--raw", "raw.mp4", "-y"]}
    for name in "ab":
        project(app, name, raw=b"r")
        ok(app.ask("POST", "/api/jobs", {**edit, "project": name}))
    jobs = [ok(app.ask("POST", "/api/jobs", LIGHT)) for _ in range(4)]
    by = lambda lane: sorted(j["status"] for j in app.get("/api/jobs")["jobs"] if j["lane"] == lane)
    wait(lambda: by("heavy") == ["queued", "running"] and by("light") == ["queued", "running", "running", "running"])
    refused(app.ask("POST", "/api/jobs", {**edit, "project": "a"}), "already being edited")
    log = f"/api/jobs/{jobs[0]['id']}"
    pid = int(wait(lambda: app.get(log + "/log")["text"].strip()))
    ok(app.ask("POST", log + "/cancel"))
    wait(lambda: not alive(pid) and by("light").count("cancelled") == 1, 15)   # it ignored the polite request
    assert app.ask("POST", log + "/cancel")[0] == 400
    for job in app.get("/api/jobs")["jobs"]:
        app.ask("POST", f"/api/jobs/{job['id']}/cancel")
    wait(lambda: not {"running", "queued"} & set(by("light") + by("heavy")), 15)


@pytest.mark.parametrize("how", ["terminate", "kill"])
def test_jobs_outlive_the_engine(app, how):
    script(app, "projects-status", "read x; echo \"[$x]\"; sleep 2; echo 'the end'")
    script(app, "qc-check", "sleep 0.7; echo 'late result'")
    long, short = (ok(app.ask("POST", "/api/jobs", {"type": "command", "argv": a})) for a in (["projects", "status"], ["qc", "check"]))
    wait(lambda: len(app.ran()) == 2)
    app.stop(how)
    time.sleep(1)
    app.start()
    assert next(j for j in app.get("/api/jobs")["jobs"] if j["id"] == long["id"])["status"] == "running"
    assert ended(app, short)["result"] == "late result" and ended(app, long)["result"] == "the end"
    assert len(app.ran()) == 2


def test_a_job_that_was_cut_off(app):
    app.stop()
    job = {"id": "x", "kind": "command", "title": "t", "project": None, "status": "running", "lane": "light", "command": "", "created": "2026", "started": "2026",
           "finished": None, "progress": None, "progress_text": "", "result": "", "question": None, "error": None, "machine": "", "_spec": LIGHT, "_meta": {},
           "_hidden": False, "_quiet": False, "_needs_pc": False, "_cancelled": False, "_pid": os.getpid(), "_started_ticks": 1}   # our pid, but not our start time
    write(app.home / "data/jobs/x/job.json", json.dumps(job))
    app.start()
    assert "cut off" in ended(app, job)["error"]


def test_commands_that_are_refused(app):
    for argv, why in [(["rm", "-rf", "/"], "no such"), (["projects"], "no such"), (["app", "serve"], "no such"), ("projects status", "list"), ([], "list"),
                      (["studio", "login"], "terminal"), (["publish", "yt", "x.mp4"], "own page"), (["yt", "titles", "a\0b"], "list")]:
        refused(app.ask("POST", "/api/jobs", {"type": "command", "argv": argv}), why)
    name = "a; rm -rf ~"
    folder = project(app, name)
    ended(app, ok(app.ask("POST", "/api/jobs", {"type": "command", "argv": ["yt", "info", "$(whoami)"], "project": name})))
    assert app.ran() == [f"{folder}|yt info $(whoami)"], "no shell reads it"


CLAUDE = '''#!/usr/bin/env python3
import json, os, sys
args, prompt = sys.argv[1:], sys.stdin.read()
open(os.environ["FAKE"] + "/claude.jsonl", "a").write(json.dumps({"args": args, "prompt": prompt, "key": os.environ.get("ANTHROPIC_API_KEY"), "cwd": os.getcwd()}) + "\\n")
def say(**e): print(json.dumps({"session_id": "s-1", **e}), flush=True)
say(type="system", subtype="init")
say(type="assistant", message={"content": [{"type": "text", "text": "Looking now."}]})
say(type="assistant", parent_tool_use_id="t1", message={"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "helper"}}]})
say(type="assistant", message={"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/a/outline.md"}}]})
if "broken" in prompt: say(type="result", is_error=True, result="Usage limit reached"); sys.exit(1)
say(type="result", result="Moved it.\\n\\nPHANTOM: DONE" if "--resume" in args else "Which video is it for?\\n1. A\\n2. B\\n\\nPHANTOM: QUESTION")
'''


def test_claude_asks_and_goes_on_in_the_same_session(app):
    app.stop()
    write(app.home / "bin/claude", CLAUDE).chmod(0o755)
    app.env["ANTHROPIC_API_KEY"] = "sk-secret"
    app.start()
    job = ended(app, ok(app.ask("POST", "/api/jobs", {"type": "claude", "task": "organize"})))
    assert (job["status"], job["question"], job["finished"]) == ("needs_answer", "Which video is it for?\n1. A\n2. B", None)
    assert app.ask("POST", f"/api/jobs/{job['id']}/answer", {"text": "  "})[0] == 400
    ok(app.ask("POST", f"/api/jobs/{job['id']}/answer", {"text": "Number 2"}))
    job = wait(lambda: next((j for j in app.get("/api/jobs")["jobs"] if j["status"] == "done"), None))
    assert (job["result"], job["question"]) == ("Moved it.", None)
    first, second = map(json.loads, (app.fake / "claude.jsonl").read_text().splitlines())
    assert first["key"] is None and os.path.exists(first["cwd"] + "/phantom")
    assert first["args"] == ["-p", "--output-format", "stream-json", "--verbose", "--add-dir", str(app.projects.parent), "--permission-mode", "auto"]
    assert "organize-recordings" in first["prompt"] and "Publish nothing" in first["prompt"]
    assert second["args"][4:6] == ["--resume", "s-1"] and second["prompt"].startswith("Number 2")
    text = app.get(f"/api/jobs/{job['id']}/log")["text"]
    assert "> Reading outline.md" in text and "{" not in text
    job = ended(app, ok(app.ask("POST", "/api/jobs", {"type": "claude", "task": "custom", "prompt": "broken"})))
    assert (job["status"], job["error"]) == ("failed", "Usage limit reached")


# ── The sheet ────────────────────────────────────────────────────────────────

def clip(n, **more):
    return {"project": NAME, "clip id": f"b{n}", "rank": str(n), "decision": "", "status": "Candidate", "title": f"Clip {n}", "verdict": "keep", **more}


@pytest.fixture
def sheet(app):
    project(app)
    (app.fake / "sheet.json").write_text(json.dumps({
        "shorts": [clip(1), *(clip(n, status="Rendered") for n in (2, 3, 4))],
        "ideas": [{"idea": "One", "source": "a https://x.com/1", "decision": "", "reason": ""}, {"idea": "Two", "source": "", "decision": "", "reason": ""}]}))
    ok(app.ask("POST", "/api/refresh", {"what": "sheets"}))
    wait(lambda: len(app.get("/api/shorts")["clips"]) == 4)
    return app


def tabs(app):
    return json.loads((app.fake / "sheet.json").read_text())


def short(app, n):
    return next(c for c in app.get("/api/shorts")["clips"] if c["id"] == f"b{n}")


def test_a_pick_plays_the_face_only_video(sheet):
    """final.mp4's B-roll is made for a wide picture: a clip that's still to pick shows only the face."""
    folder = sheet.projects / NAME
    (folder / "final-face.mp4").unlink(missing_ok=True)
    write(folder / "final.mp4", b"wide")
    plays = lambda n: (short(sheet, n)["source_media"] or "").split("?")[0]
    assert plays(1) == "/media/My%20video/final.mp4", "no B-roll yet: final.mp4 is all face"
    write(folder / "final-face.mp4", b"face")
    assert plays(1) == "/media/My%20video/final-face.mp4", "also for a clip that was already there"
    assert sheet.ask("GET", short(sheet, 1)["source_media"], raw=True) == (200, b"face")
    write(folder / "shorts/b2-clip/short.mp4", b"made")
    assert short(sheet, 2)["media"].startswith("/media/My%20video/shorts/b2-clip/short.mp4"), "a finished one plays itself"


def film(path, seconds, size="1920x1080", tone=440):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30", "-f", "lavfi", "-i", f"sine={tone}", "-t", str(seconds),
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", path], check=True)
    os.utime(path, (time.time() - 3600,) * 2)


def test_each_pick_gets_a_file_of_its_own(app):
    """Played from the long video, a clip stops where it jumps from one part to the next. So it's cut out of it, in the app's cache."""
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    folder = project(app)
    film(folder / "final.mp4", 8)
    film(folder / "final-face.mp4", 8, "1280x720")
    write(folder / "shorts/plan.json", "{}")
    before = {p: p.stat().st_mtime_ns for p in folder.rglob("*")}
    times = "00:05.0-00:06.5, 00:01.2-00:03.2"
    (app.fake / "sheet.json").write_text(json.dumps({"ideas": [], "shorts": [
        clip(1, **{"source times": times}), clip(2, **{"source times": times, "decision": "Discarded"}), clip(3, **{"source times": times, "status": "Rendered"}), clip(4)]}))
    ok(app.ask("POST", "/api/refresh", {"what": "sheets"}))
    address = wait(lambda: app.get("/api/shorts")["clips"] and short(app, 1)["preview"], 40)
    assert [short(app, n)["preview"] for n in (2, 3, 4)] == [None] * 3, "nothing for clips that are decided or whose times aren't known"
    cache = app.home / "cache/picks"
    (made,) = cache.glob("*.mp4")
    assert app.ask("GET", address, raw=True) == (200, made.read_bytes())
    look = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,nb_frames", "-show_entries", "format=duration", "-of", "json", made], capture_output=True).stdout)
    assert {s["codec_type"] for s in look["streams"]} == {"video", "audio"} and look["streams"][0]["height"] == 720
    assert abs(int(look["streams"][0]["nb_frames"]) - 105) <= 1 and abs(float(look["format"]["duration"]) - 3.5) < 0.08

    # Cut again when the clip or the video changes
    (app.fake / "sheet.json").write_text(json.dumps({"ideas": [], "shorts": [clip(1, **{"source times": "00:05.0-00:06.5"})]}))
    ok(app.ask("POST", "/api/refresh", {"what": "sheets"}))
    assert wait(lambda: short(app, 1)["preview"] not in (None, address) and short(app, 1)["preview"], 40)

    # Decided: it stays for a day, for an undo, and then only Phantom's own file goes
    ok(app.ask("PATCH", "/api/shorts/My%20video/b1", {"decision": "Selected"}))
    note = next(cache.glob("*.json"))
    since = wait(lambda: json.loads(note.read_text()).get("decided"), 40)
    assert made.exists() and short(app, 1)["preview"]
    ok(app.ask("PATCH", "/api/shorts/My%20video/b1", {"decision": ""}))
    wait(lambda: "decided" not in json.loads(note.read_text()), 40)
    ok(app.ask("PATCH", "/api/shorts/My%20video/b1", {"decision": "Discarded"}))
    wait(lambda: "decided" in json.loads(note.read_text()), 40)
    write(note, json.dumps({**json.loads(note.read_text()), "decided": since - 90000}))
    wait(lambda: not list(cache.iterdir()), 40)
    assert short(app, 1)["preview"] is None
    assert {p: p.stat().st_mtime_ns for p in folder.rglob("*")} == before, "his own files are never touched"


def test_a_pick_is_cut_without_the_graphics_chip_if_need_be(tmp_path):
    """A chip that encodes the engine's small trial but not the clip: the processor does it then."""
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    tools = tmp_path / "tools"
    write(tools / "ffmpeg", f"""#!/bin/bash
echo "$*" >> "{tmp_path}/ffmpeg.txt"
case "$*" in *testsrc*) exit 0;; *vaapi*) exit 1;; esac
exec {shutil.which("ffmpeg")} "$@"
""").chmod(0o755)
    app = Machine(tmp_path, env={"PATH": f"{tools}:{os.environ['PATH']}", "PHANTOM_VAAPI_DEVICE": "/dev/null", "PHANTOM_X264": ""})
    try:
        film(project(app) / "final.mp4", 3)
        (app.fake / "sheet.json").write_text(json.dumps({"ideas": [], "shorts": [clip(1, **{"source times": "00:01.0-00:02.0"})]}))
        ok(app.ask("POST", "/api/refresh", {"what": "sheets"}))
        wait(lambda: app.get("/api/shorts")["clips"] and short(app, 1)["preview"], 40)
        assert sum("h264_vaapi" in line and "testsrc" not in line for line in (tmp_path / "ffmpeg.txt").read_text().splitlines()) == 1
    finally:
        app.stop()


def test_edits_show_at_once_and_survive(sheet):
    (sheet.fake / "sheet-down").touch()
    edit = lambda n, body: sheet.ask("PATCH", f"/api/shorts/My%20video/b{n}", body)
    ok(edit(1, {"decision": "Selected"}))
    assert ok(edit(1, {"decision": "Discarded", "title": "Better"}))["decision"] == "Discarded"
    idea = sheet.get("/api/ideas")["ideas"][0]
    assert idea["source_url"] == "https://x.com/1" and ok(sheet.ask("PATCH", f"/api/ideas/{idea['id']}", {"decision": "Yes"}))["decision"] == "Yes"
    for body in ({"status": "Posted"}, {"decision": "Maybe"}, {"rank": "1"}, {}, {"title": 5}, {"status": "Approved"}):
        assert edit(1, body)[0] == 400
    assert edit(9, {"decision": ""})[0] == 404
    wait(lambda: sheet.get("/api/shorts")["error"], 30)
    sheet.stop("kill")
    sheet.start()
    assert short(sheet, 1)["decision"] == "Discarded" and sheet.get("/api/shorts")["pending_writes"] == 3
    (sheet.fake / "sheet-down").unlink()
    ok(sheet.ask("POST", "/api/refresh", {"what": "sheets"}))
    wait(lambda: sheet.get("/api/shorts")["pending_writes"] == 0)
    assert (tabs(sheet)["shorts"][0]["decision"], tabs(sheet)["shorts"][0]["title"], tabs(sheet)["ideas"][0]["decision"]) == ("Discarded", "Better", "Yes")


def test_a_newer_change_in_the_sheet_stays(sheet):
    (sheet.fake / "sheet-down").touch()
    edit = lambda n, body: ok(sheet.ask("PATCH", f"/api/shorts/My%20video/b{n}", body))
    edit(1, {"decision": "Selected"})
    edit(1, {"decision": "Discarded", "title": "Better"})
    edit(2, {"notes": "first"})
    wait(lambda: sheet.get("/api/shorts")["error"], 30)
    edit(2, {"notes": "second"})
    now = tabs(sheet)   # meanwhile, on the phone. The first note did arrive, only the answer got lost
    now["shorts"][0]["decision"], now["shorts"][1]["notes"] = "Selected later", "first"
    (sheet.fake / "sheet.json").write_text(json.dumps(now))
    (sheet.fake / "sheet-down").unlink()
    ok(sheet.ask("POST", "/api/refresh", {"what": "sheets"}))
    wait(lambda: sheet.get("/api/shorts")["pending_writes"] == 0)
    assert (tabs(sheet)["shorts"][0]["decision"], tabs(sheet)["shorts"][0]["title"], tabs(sheet)["shorts"][1]["notes"]) == ("Selected later", "Better", "second")
    assert short(sheet, 1)["decision"] == "Selected later"
    told = wait(lambda: [line for line in (sheet.fake / "ran.txt").read_text().splitlines() if "Changed somewhere else too" in line])
    assert len(told) == 1 and 'stays "Selected later"' in told[0] and 'Yours was "Discarded"' in told[0]


def test_an_idea_thats_in_the_sheet_twice_is_asked_once(sheet):
    row = lambda decision: {"idea": "Skills", "source": "s", "decision": decision, "reason": ""}
    (sheet.fake / "sheet.json").write_text(json.dumps({"shorts": [], "ideas": [row("Yes"), {"idea": "Two", "source": "", "decision": "", "reason": ""}, row("")]}))
    ok(sheet.ask("POST", "/api/refresh", {"what": "sheets"}))
    ideas = lambda: [(i["idea"], i["decision"]) for i in sheet.get("/api/ideas")["ideas"]]
    wait(lambda: ideas() == [("Skills", ""), ("Two", "")])
    assert sheet.get("/api/state")["counts"]["ideas"] == 2
    ok(sheet.ask("PATCH", f"/api/ideas/{sheet.get('/api/ideas')['ideas'][0]['id']}", {"decision": "Yes"}))
    assert ideas() == [("Skills", "Yes"), ("Two", "")]
    wait(lambda: sheet.get("/api/ideas")["pending_writes"] == 0)
    assert [r["decision"] for r in tabs(sheet)["ideas"]] == ["Yes", "", "Yes"] and ideas() == [("Skills", "Yes"), ("Two", "")]


def test_his_own_idea(sheet):
    ideas = lambda: sheet.get("/api/ideas")["ideas"]
    add = lambda **body: sheet.ask("POST", "/api/ideas", body)
    (sheet.fake / "sheet-down").touch()
    mine = ok(add(idea="  Why I count\r\nmy steps ", note="Saw it on https://x.com/2 today"))
    assert (mine["idea"], mine["source_type"], mine["source_url"], mine["decision"], mine["score"]) == ("Why I count\nmy steps", "My idea", "https://x.com/2", "", None)
    assert [i["idea"] for i in ideas()] == ["One", "Two", "Why I count\nmy steps"] and sheet.get("/api/state")["counts"]["ideas"] == 3
    quick = ok(add(idea="=A second one", decision="Yes"))
    assert quick["decision"] == "Yes" and quick["source"] == ""
    for body in ({}, {"idea": " "}, {"idea": "?!"}, {"idea": 5}, {"idea": "x" * 2001}, {"idea": "new", "note": "x" * 5001}, {"idea": "new", "note": ["x"]}, {"idea": "new", "decision": "Later"}):
        assert add(**body)[0] == 400, body
    assert [add(idea=t)[0] for t in ("one!", "why I count MY steps")] == [409, 409] and len(ideas()) == 4
    assert ok(sheet.ask("PATCH", f"/api/ideas/{mine['id']}", {"decision": "Maybe", "reason": "later"}))["decision"] == "Maybe"
    wait(lambda: sheet.get("/api/ideas")["error"], 30)
    sheet.stop("kill")
    sheet.start()
    assert [i["decision"] for i in ideas()] == ["", "", "Maybe", "Yes"]
    made = ok(sheet.ask("POST", "/api/projects", {"name": "Steps", "idea_id": mine["id"]}))
    assert made["id"] == "Steps" and "Notes:\nWhy I count\nmy steps\n\nSaw it on https://x.com/2 today" in (sheet.projects / "Steps/outline.md").read_text()
    (sheet.fake / "sheet-down").unlink()
    ok(sheet.ask("POST", "/api/refresh", {"what": "sheets"}))
    wait(lambda: sheet.get("/api/ideas")["pending_writes"] == 0)
    saved = tabs(sheet)["ideas"]
    assert [(r["idea"], r["decision"], r["reason"]) for r in saved[2:]] == [("Why I count\nmy steps", "Maybe", "later"), ("=A second one", "Yes", "")]
    ok(sheet.ask("POST", "/api/refresh", {"what": "sheets"}))   # another look at the sheet neither loses nor doubles them
    time.sleep(1)
    assert len(ideas()) == 4 and ideas()[2] == {**mine, "decision": "Maybe", "reason": "later"} and len(tabs(sheet)["ideas"]) == 4


def test_approving_goes_through_the_command(sheet):
    script(sheet, "shorts-status", r"""python3 - <<'P'
import json, os
f = os.environ["FAKE"] + "/sheet.json"; d = json.load(open(f)); d["shorts"][1]["status"] = "Approved"; d["shorts"][3]["status"] = "Rejected"; json.dump(d, open(f, "w"))
P
echo '❌ b3              not approved: the render QC fails (re-render it, or --skip-qc):'
echo '     black: 1.2 s of black at 00:14 [B3]'
echo 'b2 Rendered -> Approved'
""")
    for n, status in ((2, "Approved"), (3, "Approved"), (4, "Rejected")):
        assert ok(sheet.ask("PATCH", f"/api/shorts/My%20video/b{n}", {"status": status}))["status"] == status
    wait(lambda: sheet.get("/api/shorts")["pending_writes"] == 0, 30)
    assert [short(sheet, n)["status"] for n in (2, 3, 4)] == ["Approved", "Rendered", "Rejected"]
    assert short(sheet, 3)["problem"] == "black: 1.2 s of black at 00:14"
    asked = [json.loads(line) for line in (sheet.fake / "asked.jsonl").read_text().splitlines()]
    assert not [e for a in asked for e in a["edits"]], "only the command writes a status"
    script(sheet, "shorts-status", "echo 'No rows for this video' >&2; exit 1")
    ok(sheet.ask("PATCH", "/api/shorts/My%20video/b3", {"status": "Approved"}))
    wait(lambda: short(sheet, 3)["problem"] == "No rows for this video" and short(sheet, 3)["status"] == "Rendered", 30)
    script(sheet, "shorts-status", """echo "❌ b2              not rejected: it's already on YouTube:"; echo "     Unschedule it in YouTube Studio first\"""")
    ok(sheet.ask("PATCH", "/api/shorts/My%20video/b2", {"status": "Rejected"}))
    wait(lambda: short(sheet, 2)["problem"] == "Unschedule it in YouTube Studio first" and short(sheet, 2)["status"] == "Approved", 30)


# ── What it starts by itself ─────────────────────────────────────────────────

def edits(app):
    return [line.split("|")[0].rsplit("/", 1)[1] for line in app.ran() if "|projects process" in line]


def test_edits_new_recordings_once(app):
    draft = "# draft: saved in the app, not approved yet\n00:10-00:12\n"
    for name, files in {"plain": {"raw": b"r"}, "none": {}, "edited": {"raw": b"r", "final": b"f"}, "waiting": {"raw": b"r", "mistakes": "Mistake: 00:10"},
                        "draft": {"raw": b"r", "mistakes": "Mistake: 00:10", "cuts": draft}, "up": {"raw": b"r", "metadata": {"url": URL}},
                        "cut": {"raw": b"r", "mistakes": "Mistake: 00:10", "cuts": "00:10-00:12\n"}, "newer": {"raw": b"r", "final": b"f"}, "writing": {"raw": b"r"}}.items():
        project(app, name, **files)
    os.utime(app.projects / "newer/final.mp4", (1_600_000_000,) * 2)
    script(app, "projects-process", "sleep 0.5; exit 1")
    ok(app.ask("PATCH", "/api/settings", {"peer": {"role": "laptop"}, "autopilot": {"process": True}}))
    time.sleep(3)
    assert not edits(app), "never on the laptop"
    with open(app.projects / "writing/raw.mp4", "ab"):
        ok(app.ask("PATCH", "/api/settings", {"peer": {"role": "pc"}}))
        wait(lambda: len(edits(app)) == 3, 30)
        time.sleep(4)
        assert sorted(edits(app)) == ["cut", "newer", "plain"], "each once, though they failed"
    wait(lambda: "writing" in edits(app))
    app.stop()
    app.start()
    time.sleep(4)
    assert len(edits(app)) == 4
    write(app.projects / "plain/raw.mp4", b"a new recording")
    wait(lambda: edits(app).count("plain") == 2)


@pytest.mark.parametrize("files, why", [({"face": b"f", "metadata": METADATA}, "already has its B-roll"), ({"metadata": {**METADATA, "url": URL}}, "already on YouTube"), ({"metadata": {**METADATA, "videoId": "abcdefghijk"}}, "already on YouTube")])
def test_a_finished_video_is_not_edited_again(app, files, why):
    draft = "# draft: saved in the app, not approved yet\n00:10-00:12\n"
    folder = project(app, raw=b"r", final=b"f", cuts=draft, **files)
    os.utime(folder / "final.mp4", (1_600_000_000,) * 2)   # older than the recording
    edit = {"type": "command", "argv": ["projects", "process", "--raw", "raw.mp4", "-y"], "project": NAME}
    refused(app.ask("PUT", HERE + "/cuts", {"cuts": [{"start": 1, "end": 2}], "process": True}), f"{why}.*phantom projects process raw.mp4 -f")
    refused(app.ask("POST", "/api/jobs", edit), why)
    assert (folder / "cuts.txt").read_text() == draft and not edits(app)
    ok(app.ask("PUT", HERE + "/cuts", {"cuts": [{"start": 1, "end": 2}]}))   # only saving them is fine
    project(app, "other", raw=b"r")
    (folder / "cuts.txt").unlink()
    ok(app.ask("PATCH", "/api/settings", {"autopilot": {"process": True}}))
    wait(lambda: edits(app) == ["other"])
    ok(app.ask("POST", "/api/jobs", {**edit, "argv": [*edit["argv"], "-f"]}))
    wait(lambda: NAME in edits(app))


# ── Deleting finished videos ─────────────────────────────────────────────────

def looks(app):
    return [line.split("|")[1] for line in app.ran() if "|projects delete-finished" in line]


def finished(app, name="Done", days=3.0, undecided=0, seen=0.1):
    """A video whose Shorts are out, for so many days now."""
    project(app, name, final=b"f", thumb=b"t", metadata={**METADATA, "url": URL, "uploadedDate": "2026-01-01", "performanceCheckSkipped": {"reason": "old"}})
    write(app.projects / name / "shorts/01-a/short.mp4", "x")
    ago = lambda days: time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - days * 86400))
    write(app.projects / name / ".phantom-finished.json", json.dumps({"since": ago(days), "undecided": undecided, **({"seen": ago(seen)} if seen is not None else {})}))
    return app.projects / name


def switch(app, on):
    return ok(app.ask("PATCH", "/api/storage", {"on": on}))


def video(app, name="Done"):
    return next(p for p in app.get("/api/projects")["projects"] if p["id"] == name)


def test_looks_for_finished_videos_by_itself(app):
    script(app, "projects-delete-finished", "sleep 1")
    app.stop()
    app.start()
    time.sleep(7)
    assert not looks(app), "switched off"
    switch(app, True)
    wait(lambda: looks(app) == ["projects delete-finished"])
    app.stop()
    app.start()
    time.sleep(7)
    assert len(looks(app)) == 1, "every six hours"
    assert app.get("/api/jobs")["jobs"] == [], "nothing to worry him with"


def test_a_video_that_is_being_worked_on_is_named(app):
    finished(app, "a 'b' | 100%")
    script(app, "qc-check", "sleep 20")
    ok(app.ask("POST", "/api/jobs", {"type": "command", "argv": ["qc", "check", "x.mp4"], "project": "a 'b' | 100%"}))
    switch(app, True)
    assert wait(lambda: looks(app)) and "projects delete-finished --skip=a 'b' | 100%" in "\n".join(app.ran())


def test_a_look_that_was_cut_off_says_nothing_and_a_failed_one_does(app):
    script(app, "projects-delete-finished", "sleep 60")
    switch(app, True)
    wait(lambda: looks(app))
    app.stop("kill")
    subprocess.run(["pkill", "-9", "-f", str(app.home / "data/jobs")])      # a power cut: no exit code
    script(app, "projects-delete-finished", "echo 'Nothing was deleted, because: signed out' >&2; exit 1")
    app.start()
    assert app.get("/api/jobs")["jobs"] == []
    switch(app, False)
    switch(app, True)
    failed = wait(lambda: app.get("/api/jobs")["jobs"])
    assert [(j["title"], j["status"]) for j in failed] == [("Delete finished videos", "failed")]


def test_the_day_it_goes_and_keep(app):
    folder = finished(app, days=3, undecided=2)
    assert video(app)["leaves_at"] is None and not video(app)["kept"], "switched off: nothing goes"
    config = json.loads((app.home / "config/app.json").read_text())
    app.stop()
    write(app.home / "config/app.json", json.dumps(config | {"storage": {"delete_finished": True}}))
    app.start()
    v = video(app)
    day = time.localtime(time.time() + 4 * 86400)
    assert v["next"] == f"The whole folder is deleted on {time.strftime('%a', day)} {day.tm_mday} {time.strftime('%b', day)}, 2 clips undecided." and v["action"]["label"] == "Keep"
    item = next(i for i in app.get("/api/state")["today"] if i["kind"] == "finished")
    assert item["action"]["label"] == "Keep" and item["project"] == "Done" and "2 clips still undecided" in item["detail"]
    s = app.get("/api/storage")
    assert (s["on"], [g["id"] for g in s["going"]], s["kept"], s["deleted"]) == (True, ["Done"], [], 0) and s["free"] > 0

    ok(app.ask(v["action"]["method"], v["action"]["path"], v["action"]["body"]))
    v = video(app)
    assert (folder / ".phantom-keep").exists() and v["leaves_at"] is None and v["kept"] and v["action"]["label"] == "Don't keep"
    assert not [i for i in app.get("/api/state")["today"] if i["kind"] == "finished"] and [k["id"] for k in app.get("/api/storage")["kept"]] == ["Done"]

    ok(app.ask(v["action"]["method"], v["action"]["path"], v["action"]["body"]))
    assert not (folder / ".phantom-keep").exists() and not (folder / ".phantom-finished.json").exists(), "the days start over"
    wait(lambda: looks(app))
    for wrong in ("nope", "..", "..%2FDone", ".hidden"):
        assert app.ask("POST", f"/api/projects/{wrong}/keep", {"keep": True})[0] == 404
    assert app.ask("POST", "/api/projects/Done/keep", {})[0] == 400 and app.ask("PATCH", "/api/storage", {})[0] == 400


@pytest.mark.parametrize("seen", [None, 2.5])
def test_a_countdown_that_starts_over_shows_no_day(app, seen):
    switch(app, True)
    finished(app, days=20, seen=seen)
    assert video(app)["leaves_at"] is None and not app.get("/api/storage")["going"]
    assert not [i for i in app.get("/api/state")["today"] if i["kind"] == "finished"]
    finished(app, days=6, seen=1.5)
    assert video(app)["leaves_at"]


def test_switching_it_on_gives_everything_a_new_week(app):
    folder = finished(app, days=40)
    switch(app, True)
    assert not (folder / ".phantom-finished.json").exists() and (folder / "final.mp4").exists()
    finished(app, days=40)
    switch(app, True)
    assert (folder / ".phantom-finished.json").exists(), "it was on already"
    assert "at the next look" in video(app)["next"]


def test_switching_it_off_stops_what_was_coming(app):
    script(app, "projects-delete-finished", "sleep 60")
    switch(app, True)
    folder = finished(app, days=40)
    wait(lambda: looks(app))
    switch(app, False)
    assert not (folder / ".phantom-finished.json").exists()
    job = lambda: [json.loads(f.read_text())["status"] for f in (app.home / "data/jobs").glob("*/job.json")]
    wait(lambda: job() == ["cancelled"])
    assert app.get("/api/jobs")["jobs"] == [], "nothing to worry him with"


def test_trying_a_deletion_again_looks_anew(app):
    script(app, "projects-delete-finished", "exit 1")
    switch(app, True)
    [job] = wait(lambda: [j for j in app.get("/api/jobs")["jobs"] if j["status"] == "failed"])
    finished(app)
    script(app, "qc-check", "sleep 20")
    ok(app.ask("POST", "/api/jobs", {"type": "command", "argv": ["qc", "check", "x.mp4"], "project": "Done"}))
    script(app, "projects-delete-finished", "exit 0")
    ok(app.ask("POST", f"/api/jobs/{job['id']}/retry"))
    wait(lambda: looks(app)[1:] == ["projects delete-finished --skip=Done"])

    script(app, "projects-delete-finished", "exit 1")
    switch(app, False)
    switch(app, True)
    [job] = wait(lambda: [j for j in app.get("/api/jobs")["jobs"] if j["status"] == "failed"])
    switch(app, False)
    before = len(looks(app))
    refused(app.ask("POST", f"/api/jobs/{job['id']}/retry"), "switched off")
    time.sleep(1)
    assert len(looks(app)) == before


@pytest.mark.parametrize("damaged", ['{"storage": {"delete_finished": fal', '{"storage": {"delete_finished": "false"}}'])
def test_damaged_settings_delete_nothing_and_are_left_alone(app, damaged):
    folder = finished(app, days=40)
    file = app.home / "config/app.json"
    good = file.read_text()
    app.stop()
    file.write_text(damaged)
    app.start()
    time.sleep(7)
    assert not looks(app) and not app.get("/api/storage")["on"] and not (folder / ".phantom-finished.json").exists()
    [item] = [i for i in app.get("/api/state")["today"] if i["kind"] == "settings_broken"]
    assert str(file) in item["detail"]
    refused(app.ask("PATCH", "/api/storage", {"on": True}), "damaged")
    refused(app.ask("PATCH", "/api/settings", {"schedule_goal_per_week": 1}), "damaged")
    assert file.read_text() == damaged
    file.write_text(good)
    assert not [i for i in app.get("/api/state")["today"] if i["kind"] == "settings_broken"]
    ok(app.ask("PATCH", "/api/settings", {"schedule_goal_per_week": 1}))
    assert json.loads(file.read_text())["schedule_goal_per_week"] == 1


def test_its_clip_folders_may_be_gone_already(app):
    """Then it's back at Repurpose, but it has its Shorts: it goes, and isn't asked about again."""
    folder = finished(app)
    shutil.rmtree(folder / "shorts")
    config = json.loads((app.home / "config/app.json").read_text())
    app.stop()
    write(app.home / "config/app.json", json.dumps(config | {"storage": {"delete_finished": True}}))
    app.start()
    assert video(app)["stage_num"] == 11 and video(app)["action"]["label"] == "Keep"
    assert [i["kind"] for i in app.get("/api/state")["today"] if i["kind"] in ("finished", "shorts_pick")] == ["finished"]


def test_several_at_once_are_one_line_on_today(app):
    switch(app, True)
    for n in range(4):
        finished(app, f"Video {n}", days=n)
    item = [i for i in app.get("/api/state")["today"] if i["kind"] == "finished"]
    assert [i["title"] for i in item] == ["4 finished videos get deleted"] and item[0]["action"]["route"] == "/settings"
    assert [g["id"] for g in app.get("/api/storage")["going"]] == ["Video 3", "Video 2", "Video 1", "Video 0"]


# ── New recordings ───────────────────────────────────────────────────────────

def recordings(app, n):
    """`n` made-up recordings next to the projects, each with its own bytes."""
    names = [f"2026-01-02 10-0{i}-00.mp4" for i in range(n)]
    for i, name in enumerate(names):
        write(app.projects.parent / name, f"recording {i}".encode() * 1000)
    return names


def to_sort(app):
    return next((i for i in app.get("/api/state")["today"] if i["kind"] == "recording_unsorted"), None)


@pytest.fixture
def far(app):
    """The projects on a disk of their own, as on his PC: a recording is copied there, then removed here."""
    there = Path("/dev/shm") / f"phantom-sort-{os.getpid()}"
    if not there.parent.is_dir() or there.parent.stat().st_dev == app.projects.parent.stat().st_dev:
        pytest.skip("needs a second file system")
    there.mkdir()
    app.stop()
    app.projects.rmdir()
    app.projects.symlink_to(there)
    app.start()
    yield there
    app.stop()
    shutil.rmtree(there, ignore_errors=True)


def test_sort_goes_where_recordings_are_sorted(app):
    """The button opened Today, the screen it's on, so nothing happened."""
    names = recordings(app, 6)
    write(app.projects.parent / "2026-01-02 10-03-00.txt", "Mistake #1: 00:10")
    for i in range(6):
        project(app, f"video {i}")
    item = to_sort(app)
    assert item["title"] == "6 new recordings to sort" and item["action"] == {"label": "Sort", "type": "open", "route": "/videos/sort"}
    assert item["secondary"]["spec"] == {"type": "claude", "task": "organize"}
    for i, name in enumerate(names):
        found = app.get("/api/recordings")
        assert len(found["recordings"]) == len(found["candidates"]) == 6 - i
        assert not ok(app.ask("POST", "/api/recordings/assign", {"file": name, "project": f"video {i}"}))["moving"]
    assert to_sort(app) is None
    for i in range(6):
        assert (app.projects / f"video {i}/raw.mp4").read_bytes() == f"recording {i}".encode() * 1000
    assert (app.projects / "video 3/mistakes.txt").read_text() == "Mistake #1: 00:10"
    assert not [p.name for p in app.projects.parent.iterdir() if p.is_file()]


def test_a_recording_never_replaces_one(app):
    first, second, third = recordings(app, 3)
    write((app.projects.parent / third).with_suffix(".txt"), "0:10")
    folder = project(app, "taken", raw=b"already here")
    project(app, "noted", mistakes="his own")
    assert app.ask("POST", "/api/recordings/assign", {"file": first, "project": "taken"}) == (409, {"error": "This video already has a recording."})
    assert app.ask("POST", "/api/recordings/assign", {"file": third, "project": "noted"})[0] == 409
    assert app.ask("POST", "/api/recordings/assign", {"file": first, "project": "gone"})[0] == 404
    assert (folder / "raw.mp4").read_bytes() == b"already here" and (app.projects / "noted/mistakes.txt").read_text() == "his own"
    assert sorted(p.name for p in app.projects.parent.iterdir() if p.is_file()) == sorted([first, second, third, third.replace("mp4", "txt")])


def test_two_recordings_on_their_way_to_another_disk(app, far):
    """While one is being copied the video takes no second one, and it says where it's going instead of waiting to be sorted."""
    first, second = recordings(app, 2)
    data = os.urandom(1 << 20) * 400
    write(app.projects.parent / first, data)
    write((app.projects.parent / first).with_suffix(".txt"), "0:10")
    for name in ("a", "b"):
        project(app, name)
    assert ok(app.ask("POST", "/api/recordings/assign", {"file": first, "project": "a"}))["moving"]
    assert app.ask("POST", "/api/recordings/assign", {"file": second, "project": "a"})[0] == 409
    found = app.get("/api/recordings")
    assert {r["file"]: r["moving"] for r in found["recordings"]} == {first: "a", second: None} and found["candidates"] == ["b"]
    assert to_sort(app)["title"] == "1 new recording to sort"
    wait(lambda: not (app.projects.parent / first).exists(), 60)
    assert (far / "a/raw.mp4").read_bytes() == data and (far / "a/mistakes.txt").read_text() == "0:10"
    assert (app.projects.parent / second).is_file() and not list(far.rglob("*.part"))
    wait(lambda: not (app.home / "data/moving.json").exists())


def test_a_move_that_was_cut_off_goes_on(app, far):
    """A power cut in the middle of the copy: the recording is whole in one of the two places all along, and it gets there."""
    first, second = recordings(app, 2)
    data = os.urandom(1 << 20) * 400
    write(app.projects.parent / first, data)
    write((app.projects.parent / first).with_suffix(".txt"), "0:10")
    project(app, "a")
    ok(app.ask("POST", "/api/recordings/assign", {"file": first, "project": "a"}))
    app.stop("kill")
    assert (app.projects.parent / first).read_bytes() == data and not (far / "a/raw.mp4").exists(), "cut off in the middle"
    app.start()
    wait(lambda: not (app.projects.parent / first).exists(), 60)
    assert (far / "a/raw.mp4").read_bytes() == data and (far / "a/mistakes.txt").read_text() == "0:10"
    assert (app.projects.parent / second).is_file()
    wait(lambda: sorted(p.name for p in (far / "a").iterdir()) == ["mistakes.txt", "outline.md", "raw.mp4"] and not (app.home / "data/moving.json").exists())


# ── Files ────────────────────────────────────────────────────────────────────

def test_a_broll_render_outside_the_app(app):
    """broll_kit/progress.py writes the file; the window hears of it within seconds, and no longer once the video is delivered."""
    folder = ready(app)
    note = lambda **now: write(folder / "broll/research/progress.json", json.dumps(
        {"state": "running", "text": "Drawing section 1 of 3", "share": 0.25, "left": 12.0, "test": False, "at": time.time(), **now}), 0)
    entry = lambda: next(p for p in app.get("/api/projects")["projects"] if p["id"] == NAME)["render"]
    assert entry() is None
    with urllib.request.urlopen(f"http://127.0.0.1:{app.port}/api/events", timeout=15) as events:
        note()
        while b"event: render" not in events.readline():
            pass
        assert json.loads(events.readline().split(b":", 1)[1]) == {"id": NAME, "render": entry()}
        assert entry() == app.get(HERE)["render"] == {"state": "running", "share": 0.25, "left": 12.0, "text": "Drawing section 1 of 3", "test": False}
        note(state="done", text="Done", share=1.0)
        while b"event: render" not in events.readline():
            pass
        assert json.loads(events.readline().split(b":", 1)[1]) == {"id": NAME, "render": None}
    note(state="failed", text="Checking the finished video")
    assert entry() == {"state": "failed", "text": "Checking the finished video"}
    note(at=time.time() - 600)
    assert entry() == {"state": "failed", "text": "Drawing section 1 of 3"}, "cut off without a word"
    write(folder / "final.mp4", b"newer", -1)
    assert entry() is None


def test_the_same_stage_as_the_command_line(app):
    """The engine has its own copy of the rules in projects/current_pipeline.py: they have to agree."""
    from projects import current_pipeline as pipeline
    full = {**METADATA, "titles": [{"rank": 1, "title": "A good title"}]}
    cases = [{}, {"thumb": b"t"}, {"raw": b"r"}, {"raw": b"r", "thumb": b"t"}, {"raw": b"r", "final": b"f"}, {"raw": b"r", "final": b"f", "metadata": full},
             {"raw": b"r", "final": b"f", "metadata": {**full, "titleReviewed": False}, "thumb": b"t"}, {"final": b"f", "metadata": full, "thumb": b"t"},
             {"final": b"f", "metadata": {**full, "resources": [{"key": "Repo", "url": ""}]}, "thumb": b"t"},
             {"final": b"f", "metadata": {**full, "publishDate": in_two_days()}, "thumb": b"t"}, {"metadata": {**full, "url": URL, "uploadedDate": "2020-01-01"}},
             {"metadata": {**full, "url": URL, "uploadedDate": datetime.now().date().isoformat()}},
             {"metadata": {**full, "url": URL, "uploadedDate": "2026-01-01", "performanceCheck": {"checked_at": "2026-01-03T10:00", "needs_repackaging": True, "video": {}, "channel_28d": {}}}},
             {"raw": b"r", "metadata": "{broken"}, {"final": b"f", "thumb": b"t", "metadata": {**full, "title": " "}}, {"final": b"f", "thumb": b"t", "metadata": "[1]"},
             {"final": b"f", "metadata": {**full, "titleReviewed": False}}]
    skipped = {"brollSkipped": {"skipped_at": "2026-12-30T12:00:00+05:00"}}
    cases += [{**c, "face": b"f"} for c in cases if "final" in c] + [{"raw": b"r", "metadata": skipped}, {"final": b"f", "metadata": skipped}, {"final": b"f", "thumb": b"t", "metadata": {**full, **skipped}},
              {"final": b"f", "thumb": b"t", "metadata": {**full, "brollSkipped": None}}]
    for n, files in enumerate(cases):
        project(app, f"case {n}", **files)
    (app.projects / "empty").mkdir()
    write(app.projects / "half/outline.md", "# Hook\n\nHi\n\n# Outline\n\n")
    write(app.projects / "script/script.md", "Hello")
    write(app.projects / "started/final.mp4", b"f")
    write(app.projects / "started/broll/index.html", "x")
    write(app.projects / "cut again/broll/index.html", "x")   # its B-roll was made for the final.mp4 before this one
    write(app.projects / "cut again/final.mp4", b"f", -5)
    wait(lambda: len(app.get("/api/projects")["projects"]) == len(cases) + 5)
    ours = {p["id"]: p for p in app.get("/api/projects")["projects"]}
    for folder in app.projects.iterdir():
        theirs = pipeline.analyze_project(folder)
        ours_, theirs = ours[folder.name], theirs.to_dict()
        for key in ("stage_num", "stage_name", "next_step", "broll_made", "broll_started", "broll_skipped"):
            assert ours_[key] == theirs[key], (folder.name, key)
    assert ours["started"]["broll_started"] and not ours["cut again"]["broll_started"]
    assert {p["stage_num"] for p in ours.values()} == set(range(1, 12)) - {9}


def test_a_stage_never_claims_what_is_not_there(app):
    """Without a thumbnail a video waits at Needs Thumbnail however far the rest is, and without a title at Needs Details."""
    entry = lambda: next(p for p in app.get("/api/projects")["projects"] if p["id"] == NAME)
    now = lambda stage: wait(lambda: (p := entry())["stage_name"] == stage and p)
    today = lambda: {i["kind"]: i for i in app.get("/api/state")["today"]}
    done = lambda p: [s["key"] for s in p["steps"] if s["done"]]
    current = lambda p: [s["key"] for s in p["steps"] if s["current"]]
    folder = project(app)
    p = now("Needs Thumbnail")
    assert p["next"] == "Design the thumbnail before you record." and p["meanwhile"] is None and current(p) == ["thumbnail"]

    write(folder / "raw.mp4", b"r")   # recorded before it had one: the edit doesn't wait
    p = wait(lambda: (p := entry())["edit_due"] and p)
    assert p["stage_name"] == "Needs Thumbnail" and p["action"]["label"] == "Add a thumbnail" and p["meanwhile"]["label"] == "Start the edit" and "edit" in p["next"]
    write(folder / "mistakes.txt", "Mistake #1: 00:05")
    wait(lambda: entry()["meanwhile"]["label"] == "Mark cuts" and "needs_cuts" in today())

    write(folder / "final.mp4", b"f")   # nor does the B-roll
    p = wait(lambda: (p := entry())["broll_due"] and p)
    assert p["stage_name"] == "Needs Thumbnail" and p["meanwhile"]["label"] == "Make B-roll" and not p["edit_due"]
    assert today()["make_broll"]["action"]["spec"]["task"] == "long_broll" and "needs_cuts" not in today()
    assert any("no B-roll" in w for w in app.get(HERE)["upload"]["warnings"]) or not (folder / "metadata.json").exists()

    write(folder / "final-face.mp4", b"f")   # his "new broll test": finished, no title, no thumbnail
    p = wait(lambda: (p := entry())["broll_made"] and p)
    assert p["stage_name"] == "Needs Thumbnail" and p["next"] == "Add a thumbnail. It needs a title and details too." and p["meanwhile"] is None
    assert current(p) == ["thumbnail"] and done(p) == ["new", "script", "record", "edit", "broll"]

    write(folder / "thumbnail.png", b"t")   # with it, only the title and the details are left
    p = now("Needs Details")
    assert p["action"]["label"] == "Fill in details" and current(p) == ["ready"] and "make_broll" not in today()
    write(folder / "metadata.json", json.dumps({**METADATA, "resources": [{"key": "Repo", "url": ""}]}))
    assert wait(lambda: (p := entry())["has_metadata"] is False and p["title"] and p)["next"] == "Fill in: link for Repo." and entry()["stage_name"] == "Needs Details"

    (folder / "thumbnail.png").unlink()   # his "Freelancer Intro": everything but the thumbnail
    write(folder / "metadata.json", json.dumps(METADATA), 0)
    p = wait(lambda: (p := entry())["has_metadata"] and p)
    assert p["stage_name"] == "Needs Thumbnail" and p["next"] == "Add a thumbnail. The rest is done." and "metadata_gaps" in today()
    write(folder / "metadata.json", json.dumps({**METADATA, "titleReviewed": False}), -5)
    wait(lambda: "approve_title" in today())
    write(folder / "metadata.json", json.dumps(METADATA), -10)
    write(folder / "thumbnail.png", b"t")
    now("Ready to Schedule")


def test_the_status_command_lists_by_what_is_due(tmp_path, capsys, monkeypatch):
    from projects import current_pipeline as pipeline
    for name, files in {"scripted": ["outline.md"], "recorded": ["raw.mp4"], "edited": ["raw.mp4", "final.mp4"], "with B-roll": ["final.mp4", "final-face.mp4"],
                        "due": ["final.mp4", "thumbnail.png"], "to record": ["outline.md", "thumbnail.png"], "empty": []}.items():
        (tmp_path / name).mkdir()
        for file in files:
            write(tmp_path / name / file, "# Hook\n\nHi\n\n# Outline\n\n- One\n\n[LIKE / SUBSCRIBE]\n")

    def listed(*options):
        monkeypatch.setattr(sys, "argv", ["status", "--dir", str(tmp_path), "--no-sync", "--no-analytics", *options])
        pipeline.main()
        return capsys.readouterr().out
    names = lambda *options: {p["name"] for p in json.loads(listed("--json", *options))["projects"]}
    assert names("--needs-thumbnail") == names("--scripted") == {"scripted", "recorded", "edited", "with B-roll"}
    assert names("--broll") == {"edited", "due"}
    assert names("--pending") == {"scripted", "recorded", "edited", "with B-roll", "due", "to record"}
    plain = re.sub(r"\x1b\[[0-9;]*m", "", listed())
    assert "✓1 ➔ [2:Thumb] ➔ ✓3 ➔ ✓4 ➔ ✓5 ➔ 6:Details" in plain and "Needs thumbnail: 4 | Needs recording: 1" in plain


def test_a_video_can_skip_its_broll(app):
    """Processed videos wait for B-roll, and one can go without: at any time before the upload, and back again."""
    entry = lambda: next(p for p in app.get("/api/projects")["projects"] if p["id"] == NAME)
    today = lambda: {i["kind"]: i for i in app.get("/api/state")["today"]}
    skip = lambda **body: app.ask("POST", HERE + "/skip-broll", body)
    folder = project(app, raw=b"r")
    assert not (folder / "metadata.json").exists()
    assert ok(skip())["broll_skipped"] and entry()["stage_num"] == 2 and json.loads((folder / "metadata.json").read_text())["brollSkipped"]["skipped_at"]
    ok(skip(undo=True))
    write(folder / "metadata.json", json.dumps({**METADATA, "mine": 1}), 0)
    write(folder / "thumbnail.png", b"t")
    write(folder / "final.mp4", b"f")
    wait(lambda: entry()["stage_name"] == "B-roll")
    item = today()["make_broll"]
    assert item["action"]["spec"]["task"] == "long_broll" and item["secondary"]["path"].endswith("/skip-broll") and "ready_to_upload" not in today()
    assert app.get(HERE)["upload"]["ready"] and any("no B-roll" in w for w in app.get(HERE)["upload"]["warnings"])
    assert ok(skip())["stage_name"] == "Ready to Schedule" and ok(skip())["broll_skipped"]
    assert "make_broll" not in today() and "ready_to_upload" in today() and not app.get(HERE)["upload"]["warnings"]
    assert [s["label"] for s in entry()["steps"] if s["key"] == "broll"] == ["No B-roll"]
    assert ok(skip(undo=True))["stage_name"] == "B-roll" and json.loads((folder / "metadata.json").read_text()) == {**METADATA, "mine": 1}
    write(folder / "broll/index.html", "x")   # someone is making it: no second one
    app.ask("POST", "/api/refresh", {"what": "projects"})
    wait(lambda: entry()["broll_started"])
    assert entry()["action"] is None and "make_broll" not in today()
    write(folder / "final-face.mp4", b"f")
    wait(lambda: entry()["stage_name"] == "Ready to Schedule")
    refused(skip(), "already in")


def test_the_command_that_skips_broll(tmp_path):
    from projects.skip_broll import skip_broll
    folder = tmp_path / "video"
    write(folder / "final.mp4", b"f")
    assert "wasn't skipped" in skip_broll(str(folder), undo=True) and not (folder / "metadata.json").exists()
    assert "no B-roll" in skip_broll(str(folder)) and "already skipped" in skip_broll(str(folder))
    assert set(json.loads((folder / "metadata.json").read_text())["brollSkipped"]) == {"skipped_at"}
    skip_broll(str(folder), undo=True)
    assert json.loads((folder / "metadata.json").read_text()) == {}
    write(folder / "final-face.mp4", b"f")
    with pytest.raises(ValueError, match="already in"):
        skip_broll(str(folder))


def test_edits_to_files(app):
    folder = project(app, metadata={**METADATA, "mine": {"kept": 1}})
    os.chmod(folder / "metadata.json", 0o640)
    ok(app.ask("PATCH", HERE + "/metadata", {"title": "Ünï 🎬"}))
    text = (folder / "metadata.json").read_text()
    assert json.loads(text) == {**METADATA, "title": "Ünï 🎬", "mine": {"kept": 1}, "previousTitles": ["A good title"]} and "Ünï 🎬" in text and (folder / "metadata.json").stat().st_mode & 0o777 == 0o640
    (folder / "metadata.json").write_text("{broken")
    assert app.ask("PATCH", HERE + "/metadata", {"title": "x"})[0] >= 400 and (folder / "metadata.json").read_text() == "{broken"
    base = app.get(HERE)["outline_mtime"]
    write(folder / "outline.md", "changed elsewhere", 5)
    assert app.ask("PUT", HERE + "/outline", {"text": "mine", "base_mtime": base})[0] == 409 and (folder / "outline.md").read_text() == "changed elsewhere"


def test_a_replaced_title_is_kept(app):
    folder = project(app, metadata={**METADATA, "title": "My own words", "titleReviewed": False, "titles": [{"rank": 1, "title": "Idea one", "total": 13}, {"rank": 2, "title": "Idea two", "total": 12}]})
    saved = lambda: json.loads((folder / "metadata.json").read_text())
    title = lambda t, **more: ok(app.ask("PATCH", HERE + "/metadata", {"title": t, **more}))
    title("Idea one")
    assert (saved()["title"], saved()["titleReviewed"], saved()["previousTitles"]) == ("Idea one", True, ["My own words"])
    title("Idea one")
    assert saved()["previousTitles"] == ["My own words"], "the same title again replaces nothing"
    title("Idea two")
    app.stop()
    app.start()
    assert app.get(HERE)["metadata"]["previousTitles"] == ["My own words", "Idea one"]
    title("My own words", titleReviewed=False)  # what undo sends: also that nobody had approved it yet
    assert (saved()["title"], saved()["titleReviewed"], saved()["previousTitles"]) == ("My own words", False, ["Idea one", "Idea two"])
    before = saved()
    refused(app.ask("PATCH", HERE + "/metadata", {"titleReviewed": True}), "titleReviewed")
    refused(app.ask("PATCH", HERE + "/metadata", {"title": " "}), "empty")
    assert saved() == before


def test_a_replaced_thumbnail_is_kept(app):
    folder = project(app, thumb=b"mine")
    ok(app.ask("POST", HERE + "/thumbnail?name=new.png", b"\x89PNG\r\n\x1a\nnew"))
    assert (folder / "old-thumbnail.png").read_bytes() == b"mine" and (folder / "thumbnail.png").read_bytes().endswith(b"new")
    write(folder / "thumbnail-old.png", b"older")   # the name an earlier version gave it
    ok(app.ask("POST", HERE + "/thumbnail?name=new.webp", b"RIFF0000WEBPnew"))
    assert sorted(f.name for f in folder.glob("*thumbnail*")) == ["old-thumbnail-2.png", "old-thumbnail-3.png", "old-thumbnail.png", "thumbnail.webp"]
    assert "humbnail" not in " ".join(app.get(HERE)["upload"]["problems"]) and "thumbnail.webp" in app.get(HERE)["upload"]["thumbnail"]


def test_a_broken_link_does_not_hide_a_video(app):
    folder = app.projects / NAME
    write(folder / "outline.md", "# Hook\n")
    (folder / "music.mp3").symlink_to("/nowhere/music.mp3")
    (folder / "thumbnail.png").symlink_to("/nowhere/thumbnail.png")
    (folder / "shorts").mkdir()
    (folder / "shorts/a").symlink_to("/nowhere/a")
    assert [p["id"] for p in app.get("/api/projects")["projects"]] == [NAME]
    write(folder / "raw.mp4", b"r")
    assert app.get(HERE)["raw_files"] == ["raw.mp4"], "and it's still kept up to date"


@pytest.mark.parametrize("post, length", [("a" * 250 + " {url}", 274), ("🎬 {url}", 26), ("👩‍💻👍🏽🇵🇰1️⃣❤️ {url}", 34), ("日本 https://example.com/" + "x" * 90 + ". {url}", 53)])
def test_a_post_is_as_long_as_x_says(app, post, length):
    ready(app, tweetTemplate=post)
    assert app.get(HERE)["upload"]["post_length"] == length


def test_old_small_pictures_go(app):
    keep = [write(app.home / "cache" / f, b"x", age=days * 86400) for f, days in (("thumbs/new.jpg", 50), ("peer-cache/thumb-new", 50), ("peer-cache/answer.json", 90))]
    gone = [write(app.home / "cache" / f, b"x", age=90 * 86400) for f in ("thumbs/old.jpg", "peer-cache/thumb-old", "peer-cache/thumb-old.type")]
    app.stop()
    app.start()
    wait(lambda: not any(f.exists() for f in gone))
    assert all(f.exists() for f in keep)


def test_only_the_window_gets_in(app):
    outside = write(app.projects.parent / "secret.txt", "secret")
    project(app, thumb=b"t", final=b"0123456789")
    (app.projects / NAME / "link.txt").symlink_to(outside)
    for path in ("../secret.txt", "..%2Fsecret.txt", "%2e%2e/secret.txt", "link.txt", "%2Fetc%2Fpasswd"):
        assert app.ask("GET", f"/media/My%20video/{path}")[0] == 404
        assert app.ask("GET", f"/thumb/My%20video/{path}")[0] == 404
    for project_ in ("..", "%2e%2e", ".", "", "nope"):
        assert app.ask("GET", f"/media/{project_}/secret.txt")[0] == 404
    assert app.ask("GET", "/api/state", headers={"Host": "evil.example"})[0] == 403
    for headers in ({"Origin": "http://evil.example"}, {"X-Phantom": ""}, {"Host": "evil.example"}):
        assert app.ask("POST", "/api/refresh", {"what": "peer"}, headers=headers)[0] == 403
    listening = [line.split()[1] for line in open("/proc/net/tcp") if line.split()[3] == "0A" and line.split()[1].endswith(f":{app.port:04X}")]
    assert listening == [f"0100007F:{app.port:04X}"], "on this computer only"
    status, data = app.ask("GET", "/media/My%20video/final.mp4", headers={"Range": "bytes=-3"}, raw=True)
    assert (status, data) == (206, b"789")


def test_programs_can_be_stopped(app):
    """The engine waits for its own stop signal: nothing it starts may inherit that."""
    script(app, "projects-status", "sleep 60 & echo $!; wait")
    job = ok(app.ask("POST", "/api/jobs", LIGHT))
    pid = int(wait(lambda: app.get(f"/api/jobs/{job['id']}/log")["text"].strip()))
    blocked = int(re.search(r"SigBlk:\s*(\w+)", open(f"/proc/{pid}/status").read())[1], 16)
    assert not blocked & (1 << signal.SIGTERM - 1)
    ok(app.ask("POST", f"/api/jobs/{job['id']}/cancel"))


def test_a_light_copy_of_a_heavy_video(app):
    if subprocess.run(["which", "ffmpeg"], capture_output=True).returncode:
        pytest.skip("needs ffmpeg")
    folder = project(app)
    file = folder / "raw.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=3840x2160:rate=30", "-f", "lavfi", "-i", "sine", "-t", "1", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", file], check=True)
    ask = lambda: app.ask("POST", "/api/light", {"url": "/media/My%20video/raw.mp4?v=1"})
    assert ask() == (200, {"making": True})
    wait(lambda: ask()[1] == {"ready": True}, 60)
    assert app.ask("GET", "/light/My%20video/raw.mp4", raw=True)[0] == 200
    copy = next((app.home / "cache/light").glob("*.mp4"))
    said = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=height,nb_frames", "-of", "csv=p=0", copy], capture_output=True, text=True).stdout
    assert said.strip() == "1080,30" and [p.name for p in folder.iterdir()].count("raw.mp4") == 1
    write(file, b"another recording")
    assert app.ask("GET", "/light/My%20video/raw.mp4")[0] == 404, "a copy of the old one isn't shown for the new one"
    assert app.ask("POST", "/api/light", {"url": "/media/nope/x.mp4"})[0] == 404


def test_the_board_has_a_picture_of_every_stage_name():
    """An empty column shows its name on its side, from a picture: app/native/ui/icons/stages.py makes them again after a rename."""
    native = REPO / "app/native"
    names = dict(re.findall(r'\((\d+), "([^"]+)", "', re.search(r"const STAGES.*?;\n", (native / "src/ui/videos.rs").read_text())[0]))
    assert len(names) == 11
    assert {n: re.search("<title>(.*?)</title>", (native / f"ui/icons/stage-{n}.svg").read_text())[1] for n in names} == names
