"""Publishing from the app: the upload's checks, and that no post or email ever goes out twice."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

import pytest

from app.library import EditError
from tests.test_app_support import (  # noqa: F401
    METADATA, add_project, ended, engine, make_engine, ready_project, stage, wait_for,
)

URL = "https://youtu.be/abcdefghijk"
ALL = {"keep_checks": True, "announce": {"x": True, "substack": True, "email": True}, "publish_at": None}
NAME = "My video"


def uploads(engine, save: bool = True, code: int = 0, then: str = "") -> object:
    """A script for the upload job that does what the real one does last; other jobs just print."""
    path = str(engine.projects_dir / NAME / "metadata.json")
    note = f"d=json.load(open({path!r})); d['url']={URL!r}; json.dump(d, open({path!r},'w'))" if save else "pass"
    return lambda job: (f"import json,sys\n{note}\nprint('🔗 Share URL: {URL}')\n{then}\nsys.exit({code})"
                        if job["_spec"]["argv"][1] == "yt" else "print('sent')")


def states(engine) -> dict:
    return {a["channel"]: a["state"] for a in engine.publisher.describe(NAME)}


def in_two_days() -> str:
    return (datetime.now().astimezone() + timedelta(days=2)).isoformat(timespec="minutes")


def make_public(engine) -> None:
    engine.publisher.records[NAME]["publish_at"] = (datetime.now().astimezone() - timedelta(minutes=1)).isoformat()


def announcements(stage) -> list[str]:
    return [a[1] for a in stage.ran_argv() if a[1] != "yt"]


def test_public_now_sends_everything_once(engine, stage):
    folder = ready_project(engine)
    stage.script = uploads(engine)
    engine.publisher.upload(NAME, {**ALL, "playlist": "AI stuff"})
    wait_for(lambda: set(states(engine).values()) == {"sent"})
    upload, *sends = stage.ran_argv()
    assert upload == ["publish", "yt", str(folder / "final.mp4"), "--keep-title", "--skip-socials", "--skip-email", "--playlist=AI stuff"]
    text = f"New: A good title {URL}"
    assert sorted(sends) == sorted([["publish", "x", "--", text], ["publish", "substack", f"--text={text}"],
                                    ["publish", "email", "--title=A good title", "--description=What it's about.", f"--url={URL}"]])
    assert not engine.publisher.due()
    for channel in ("x", "email"):
        with pytest.raises(EditError, match="already sent"):
            engine.publisher.act(NAME, channel, "send", checked=True)
    with pytest.raises(EditError, match="already on YouTube"):
        engine.publisher.upload(NAME, ALL)


def test_only_what_was_switched_on(engine, stage):
    ready_project(engine)
    stage.script = uploads(engine)
    engine.publisher.upload(NAME, {**ALL, "keep_checks": False, "announce": {"x": False, "substack": False, "email": True}})
    wait_for(lambda: states(engine) == {"email": "sent"})
    assert announcements(stage) == ["email"] and stage.ran_argv()[0][-1] == "--skip-qc"


def test_scheduled_video_waits_for_him(engine, stage):
    folder = ready_project(engine)
    stage.script = uploads(engine)
    when = in_two_days()
    ended(engine, engine.publisher.upload(NAME, {**ALL, "publish_at": when})["id"])
    assert json.loads((folder / "metadata.json").read_text())["publishDate"] == when
    assert set(states(engine).values()) == {"pending"} and not engine.publisher.due() and not announcements(stage)
    with pytest.raises(EditError, match="isn't public yet"):
        engine.publisher.act(NAME, "x", "send")
    make_public(engine)
    [item] = [i for i in engine.today() if i["kind"] == "announce"]
    assert item["action"]["path"].endswith("/all") and "X, Substack and email" in item["detail"]
    engine.autopilot.today()
    engine.autopilot.today()
    assert len([t for e, t in engine.events if e == "toast" and "Tell people" in t["title"]]) == 1
    engine.publisher.act(NAME, "email", "dismiss")
    engine.publisher.act(NAME, "all", "send")
    wait_for(lambda: states(engine) == {"x": "sent", "substack": "sent", "email": "dismissed"})
    assert sorted(announcements(stage)) == ["substack", "x"]


def test_scheduled_video_moved_in_studio_is_not_called_public(engine, stage):
    ready_project(engine)
    stage.script = uploads(engine)
    ended(engine, engine.publisher.upload(NAME, {**ALL, "publish_at": in_two_days()})["id"])
    make_public(engine)
    engine.channel.data = {"fetched_at": datetime.now().astimezone().isoformat(), "videos": [{"video_id": "abcdefghijk", "privacy": "private"}]}
    assert not engine.publisher.due()


def test_failed_upload_sends_nothing_and_can_be_retried(engine, stage):
    ready_project(engine)
    stage.script = lambda job: "import sys; print('❌ Error: quota'); sys.exit(1)"
    job = ended(engine, engine.publisher.upload(NAME, ALL)["id"])
    assert job["status"] == "failed" and states(engine) == {} and len(stage.ran) == 1
    stage.script = uploads(engine)
    engine.retry(job["id"])
    wait_for(lambda: set(states(engine).values()) == {"sent"})
    assert len(stage.ran) == 5


def test_upload_that_fails_after_the_video_is_up(engine, stage):
    """The note in metadata.json is missing too: it comes from the output, or the video would be uploaded twice."""
    folder = ready_project(engine)
    stage.script = uploads(engine, save=False, code=1)
    job = ended(engine, engine.publisher.upload(NAME, ALL)["id"])
    wait_for(lambda: set(states(engine).values()) == {"sent"})
    assert json.loads((folder / "metadata.json").read_text())["url"] == URL
    with pytest.raises(EditError, match="already on YouTube"):
        engine.retry(job["id"])


def test_failed_post_asks_to_check_first(engine, stage):
    ready_project(engine)
    good = uploads(engine)
    stage.script = lambda job: "import sys; print('Error: timed out'); sys.exit(1)" if job["_spec"]["argv"][1] == "x" else good(job)
    engine.publisher.upload(NAME, ALL)
    wait_for(lambda: states(engine) == {"x": "failed", "substack": "sent", "email": "sent"})
    [item] = [i for i in engine.today() if i["kind"] == "announce"]
    assert item["action"]["body"] == {"action": "send", "checked": True}
    assert not [i for i in engine.today() if i["kind"] == "job_failed"]
    with pytest.raises(EditError, match="may already have gone out"):
        engine.publisher.act(NAME, "x", "send")
    failed = next(j for j in engine.jobs.list() if j["title"] == "Send to X")
    with pytest.raises(ValueError):
        engine.retry(failed["id"])
    stage.script = good
    engine.publisher.act(NAME, "x", "send", checked=True)
    wait_for(lambda: states(engine)["x"] == "sent")
    assert announcements(stage).count("x") == 2


def test_restart_while_uploading(tmp_path, stage):
    first = make_engine(tmp_path, stage)
    ready_project(first)
    stage.script = uploads(first, then="import time; time.sleep(1.5)")
    job = first.jobs.jobs[first.publisher.upload(NAME, ALL)["id"]]
    wait_for(lambda: job.get("_pid"))
    first.stop()
    second = make_engine(tmp_path, stage)
    wait_for(lambda: states(second) and set(states(second).values()) == {"sent"})
    second.stop()
    third = make_engine(tmp_path, stage)
    assert sorted(announcements(stage)) == ["email", "substack", "x"] and set(states(third).values()) == {"sent"}
    third.stop()


def test_killed_between_marking_and_starting_a_post(tmp_path, stage):
    """The worst moment: it's marked as sending, but no job exists. It must not go out by itself."""
    first = make_engine(tmp_path, stage)
    ready_project(first)
    stage.script = uploads(first)
    ended(first, first.publisher.upload(NAME, {**ALL, "publish_at": in_two_days()})["id"])
    make_public(first)
    real_submit = first.submit

    def killed(*a, **k):
        raise KeyboardInterrupt
    first.submit = killed
    with pytest.raises(KeyboardInterrupt):
        first.publisher.act(NAME, "x", "send")
    first.submit = real_submit
    first.stop()
    assert json.loads((tmp_path / "data/announcements.json").read_text())[NAME]["channels"]["x"]["state"] == "sending"
    second = make_engine(tmp_path, stage)
    assert states(second) == {"x": "failed", "substack": "pending", "email": "pending"} and not announcements(stage)
    second.stop()


def test_killed_after_the_upload_before_its_posts(tmp_path, stage):
    first = make_engine(tmp_path, stage)
    ready_project(first)
    stage.script = uploads(first)
    first.publisher._send_now = lambda: None   # killed right here
    ended(first, first.publisher.upload(NAME, ALL)["id"])
    first.stop()
    assert not announcements(stage)
    second = make_engine(tmp_path, stage)
    wait_for(lambda: set(states(second).values()) == {"sent"})
    assert len(announcements(stage)) == 3
    second.stop()


def test_two_clicks_start_one_upload(engine, stage):
    ready_project(engine)
    stage.script = lambda job: "import time; time.sleep(20)"
    engine.publisher.upload(NAME, ALL)
    with pytest.raises(EditError, match="already running"):
        engine.publisher.upload(NAME, ALL)


@pytest.mark.parametrize("change, problem", [
    ({"title": ""}, "Pick a title"), ({"description": " "}, "description"), ({"timestamps": []}, "chapters"), ({"recommendations": []}, "watch next"),
    ({"resources": [{"key": "Repo", "url": ""}]}, "link for: Repo"), ({"title": "x" * 101}, "101 characters"), ({"title": "a <b>"}, "< and >"),
    ({"description": "é" * 2500}, "too long"), ({"url": URL}, "already on YouTube"),
])
def test_problems_that_would_stop_the_upload(engine, stage, change, problem):
    ready_project(engine, **change)
    info = engine.library.detail(NAME)["upload"]
    assert not info["ready"] and re.search(problem, " ".join(info["problems"]))
    with pytest.raises(EditError):
        engine.publisher.upload(NAME, ALL)
    assert not stage.ran


def test_thumbnail_problems(engine):
    folder = add_project(engine, final=True, metadata=METADATA)
    problems = lambda: engine.library.detail(NAME)["upload"]["problems"]
    assert problems() == ["Add a thumbnail."]
    (folder / "thumbnail-a.png").write_bytes(b"a")
    assert problems() == []
    (folder / "thumbnail-b.png").write_bytes(b"b")
    assert "several thumbnails" in problems()[0]
    (folder / "thumbnail.jpg").write_bytes(b"c")
    assert problems() == []


@pytest.mark.parametrize("body, why", [
    ({"keep_checks": True}, "each post"), ({**ALL, "announce": {"x": "yes"}}, "each post"), ({**ALL, "publish_at": "2020-01-01"}, "passed"),
    ({**ALL, "publish_at": "soon"}, "can't be read"),
])
def test_bad_upload_requests(engine, stage, body, why):
    ready_project(engine)
    with pytest.raises(EditError, match=why):
        engine.publisher.upload(NAME, body)
    assert not stage.ran


def test_too_long_post_blocks_only_x(engine, stage):
    ready_project(engine, tweetTemplate="x" * 270 + " {url}")
    with pytest.raises(EditError, match="280"):
        engine.publisher.upload(NAME, ALL)
    stage.script = uploads(engine)
    engine.publisher.upload(NAME, {**ALL, "announce": {"x": False, "substack": True}})
    wait_for(lambda: states(engine) == {"substack": "sent"})


def test_laptop_never_uploads(engine, stage):
    engine.config.update({"peer": {"role": "laptop"}})
    ready_project(engine)
    with pytest.raises(EditError, match="offline"):
        engine.publisher.upload(NAME, ALL)


def test_a_post_from_all_commands_is_not_repeated_by_a_retry(engine, stage):
    stage.script = lambda job: "import sys; sys.exit('timed out')"
    job = ended(engine, engine.submit({"type": "command", "argv": ["publish", "x", "hello"]})["id"])
    with pytest.raises(ValueError, match="may already have gone out"):
        engine.retry(job["id"])
    assert len(stage.ran) == 1
