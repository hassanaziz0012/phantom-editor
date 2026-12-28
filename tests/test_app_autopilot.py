"""What the app starts by itself, each reason it holds back, and notifications that come only once."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

import pytest

from app import autopilot, notify
from tests.test_app_support import add_project, ended, engine, make_engine, stage, wait_for  # noqa: F401

NAME = "My video"
REAL_BATTERY_LOW = autopilot.battery_low
PROCESS = ["projects", "process", "--raw", "raw.mp4", "-y"]


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    monkeypatch.setattr(autopilot, "battery_low", lambda: False)
    monkeypatch.setattr(autopilot, "edit_running_elsewhere", lambda: False)


def settle(engine) -> None:
    """Two looks at the files, a minute apart."""
    engine.autopilot.files()
    engine.autopilot.seen = {k: (v[0], v[1] - 120) for k, v in engine.autopilot.seen.items()}
    engine.autopilot.files()


def test_edits_a_new_recording_once_it_has_settled(engine, stage):
    add_project(engine, raw=True)
    engine.autopilot.files()
    engine.autopilot.files()
    assert not stage.ran
    settle(engine)
    wait_for(lambda: stage.ran_argv() == [PROCESS])


def reason(engine) -> str | None:
    settle(engine)
    return engine.autopilot.refusal(engine.library.project(NAME))


@pytest.mark.parametrize("files, why", [
    ({}, "no recording"),
    ({"raw": True, "final": True}, "already edited"),
    ({"raw": True, "mistakes": "Mistake: 00:10"}, "waiting for cuts"),
    ({"raw": True, "mistakes": "Mistake: 00:10", "cuts": "# draft: saved in the app, not approved yet\n00:10-00:12\n"}, "cuts not approved"),
    ({"raw": True, "metadata": {"url": "https://youtu.be/abcdefghijk"}}, "already on YouTube"),
])
def test_reasons_to_leave_a_project_alone(engine, stage, files, why):
    add_project(engine, **files)
    assert reason(engine) == why and not stage.ran


def test_mistakes_with_approved_cuts_are_fine(engine, stage):
    add_project(engine, raw=True, mistakes="Mistake: 00:10", cuts="00:10-00:12\n")
    settle(engine)
    wait_for(lambda: stage.ran)


def test_final_older_than_a_new_recording(engine, stage):
    folder = add_project(engine, raw=True, final=True)
    os.utime(folder / "final.mp4", (1_600_000_000, 1_600_000_000))
    settle(engine)
    wait_for(lambda: stage.ran)


def test_recording_that_still_changes(engine, stage):
    raw = add_project(engine, raw=True) / "raw.mp4"
    settle_first = engine.autopilot
    settle_first.files()
    raw.write_bytes(b"0" * 200)
    os.utime(raw, (time.time() - 3600,) * 2)
    settle_first.seen = {k: (v[0], v[1] - 120) for k, v in settle_first.seen.items()}
    settle_first.files()   # changed since the last look: the wait starts again
    assert not stage.ran
    with open(raw, "ab"):
        assert reason(engine) == "still changing"
    os.utime(raw)
    assert reason(engine) == "still changing" and not stage.ran


def test_failed_edit_is_not_tried_again(tmp_path, engine, stage):
    folder = add_project(engine, raw=True)
    stage.script = lambda job: "import sys; sys.exit(1)"
    settle(engine)
    ended(engine, wait_for(lambda: engine.jobs.list())[0]["id"])
    assert reason(engine) == "already tried" and len(stage.ran) == 1
    engine.stop()
    again = make_engine(tmp_path, stage)
    settle(again)
    assert len(stage.ran) == 1
    (folder / "raw.mp4").write_bytes(b"a new recording")
    os.utime(folder / "raw.mp4", (time.time() - 3600,) * 2)
    settle(again)
    wait_for(lambda: len(stage.ran) == 2)
    ended(again, again.jobs.list()[0]["id"])
    again.stop()


def test_one_at_a_time_and_never_next_to_another_edit(engine, stage, monkeypatch):
    stage.script = lambda job: "import time; time.sleep(20)"
    for name in "ab":
        add_project(engine, name, raw=True)
    monkeypatch.setattr(autopilot, "edit_running_elsewhere", lambda: True)
    settle(engine)
    assert not stage.ran
    monkeypatch.setattr(autopilot, "edit_running_elsewhere", lambda: False)
    settle(engine)
    settle(engine)
    assert len(engine.jobs.active(lane="heavy")) == 1


@pytest.mark.parametrize("block", ["setting", "laptop", "battery"])
def test_when_nothing_is_started(engine, stage, monkeypatch, block):
    add_project(engine, raw=True)
    if block == "setting":
        engine.config.update({"autopilot": {"process": False, "refresh": False}})
    elif block == "laptop":
        engine.config.update({"peer": {"role": "laptop"}})
    else:
        monkeypatch.setattr(autopilot, "battery_low", lambda: True)
    settle(engine)
    for task in (engine.autopilot.sheets, engine.autopilot.channel, engine.autopilot.status, engine.autopilot.extras):
        task()
    time.sleep(0.1)
    assert not engine.jobs.jobs and not stage.sheet_calls


def test_shorts_and_ideas_only_when_switched_on(engine, stage):
    engine.autopilot.extras()
    assert not engine.jobs.jobs
    engine.config.update({"autopilot": {"fetch_ideas": True}})
    engine.autopilot.extras()
    engine.autopilot.extras()
    wait_for(lambda: stage.ran_argv() == [["ideas", "from-x"]])


def test_battery(tmp_path):
    bat = tmp_path / "BAT0"
    bat.mkdir()
    for name, value in (("type", "Battery"), ("status", "Discharging"), ("capacity", "29")):
        (bat / name).write_text(value + "\n")
    assert REAL_BATTERY_LOW(tmp_path)
    (bat / "status").write_text("Charging\n")
    assert not REAL_BATTERY_LOW(tmp_path) and not REAL_BATTERY_LOW(tmp_path / "none")


def test_scheduler_sleeps_until_something_is_due():
    ran = []
    scheduler = autopilot.Scheduler()
    scheduler.every("often", 0.1, lambda: ran.append("often"))
    scheduler.every("broken", 0.1, lambda: 1 / 0)
    scheduler.every("late", 60, lambda: ran.append("late"), first=60)
    scheduler.start()
    time.sleep(0.45)
    scheduler.stop()
    assert 3 <= ran.count("often") <= 6 and "late" not in ran


# ── Notifications ─────────────────────────────────────────────────────────────

def titles(engine) -> list[str]:
    return [d["title"] for e, d in engine.events if e == "toast"]


def test_daily_summary_comes_once_a_day(tmp_path, engine, stage):
    items = [{"kind": "ideas_review", "title": "3 ideas to look at", "detail": "", "action": None, "project": None, "since": None}]
    noon = datetime.now().astimezone().replace(hour=12, minute=0)
    engine.notify.check(items, noon.replace(hour=9))
    assert not titles(engine)
    engine.notify.check(items, noon)
    engine.notify.check(items, noon.replace(hour=18))
    assert titles(engine) == ["1 thing is waiting on you"]
    again = make_engine(tmp_path, stage)
    again.notify.check(items, noon.replace(hour=19))
    assert not titles(again)
    again.notify.check(items, noon + timedelta(days=1))
    assert len(titles(again)) == 1
    again.config.update({"notify": {"daily": False}})
    again.notify.check(items, noon + timedelta(days=2))
    assert len(titles(again)) == 1
    again.stop()


def test_upload_time_and_underperforming_once(engine):
    engine.config.update({"notify": {"daily": False}})
    now = datetime.now().astimezone()
    item = {"title": "t", "detail": "", "action": {"route": "/x"}, "project": "p"}
    items = [{**item, "kind": "upload_window", "since": "v1"}, {**item, "kind": "repackage", "since": now.isoformat()},
             {**item, "kind": "repackage", "project": "old", "since": (now - timedelta(days=30)).isoformat()}]
    engine.notify.check(items)
    engine.notify.check(items)
    assert len(titles(engine)) == 2
    engine.notify.check([{**items[0], "since": "v2"}])
    assert len(titles(engine)) == 3


def test_hidden_jobs_only_speak_up_when_they_fail(engine, stage):
    ended(engine, engine.submit({"type": "command", "argv": ["projects", "status"]}, hidden=True)["id"])
    assert not titles(engine) and not engine.jobs.list()
    stage.script = lambda job: "import sys; sys.exit('Error: signed out')"
    job = ended(engine, engine.submit({"type": "command", "argv": ["projects", "status"]}, hidden=True)["id"])
    assert titles(engine) == ["Failed: Check videos"] and engine.jobs.list()[0]["id"] == job["id"]


def test_the_other_computers_notifications_show_once(engine, stage):
    for _ in range(2):
        engine.notify.show_remote({"title": "Done", "body": "b", "key": "job:1"})
    wait_for(lambda: stage.shown)
    time.sleep(0.05)
    assert stage.shown == [("Done", "b", False)] and not engine.events


def test_no_notify_send_is_fine(monkeypatch):
    monkeypatch.setenv("PATH", "/nowhere")
    notify.notify_send("title", "-body")
