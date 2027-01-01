"""Shorts on their way to YouTube: never uploaded twice, never unseen, never in the wrong row or time slot.

Google, YouTube and ffmpeg are all faked."""

from __future__ import annotations

import argparse
import json
import multiprocessing
import sys
from datetime import date, datetime, timedelta

import pytest

from shorts import drive, make, plan, post, sheet, status
from tests.test_shorts_drive import OK_ROW, SHEET_ID, FakeSheets, env  # noqa: F401 - env is a fixture

YT = {"video_id": "vid12345678", "url": "u", "publish_at": "2099-01-01T13:05+00:00", "related_linked": True}
CLIP = {"id": "b1_2", "title": "A title", "body": [1, 2], "verdict": "keep"}


@pytest.fixture(autouse=True)
def no_drive(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(drive, "sync_quietly", lambda *a, **k: True)


def meta_of(clip) -> dict:
    return json.loads((clip / "meta.json").read_text())


def set_meta(clip, **fields) -> None:
    (clip / "meta.json").write_text(json.dumps(fields))


# ---------------------------------------------------------------- rendering again

@pytest.fixture
def render(env, monkeypatch):  # noqa: F811
    """Runs make_project on the one clip with a fake render. Returns how many renders ran."""
    project = env.parents[1]
    (project / "final.mp4").write_bytes(b"x")
    (project / "shorts" / "plan.json").write_text(json.dumps({"clips": [CLIP]}))
    words = [make.Word(0, 10, "one"), make.Word(10, 20, "two.")]
    monkeypatch.setattr(make, "load_words", lambda p: words)
    monkeypatch.setattr(make, "build_segments", lambda *a: [make.Segment(0, 20, words)])
    monkeypatch.setattr(make, "probe_duration", lambda p: 100)
    for name in ("Loudness", "load_broll_scenes", "sample_broll_background", "BrollSource"):
        monkeypatch.setattr(make, name, lambda *a: None)
    monkeypatch.setattr(make.qc, "find_flashes", lambda *a: [])
    renders = []

    def fake_render(project, segments, scenes, out, *a):
        renders.append(out)
        out.write_bytes(b"render %d" % len(renders))
        return [{"start": 0, "end": 20, "layout": "face", "at": [0, 20]}]
    monkeypatch.setattr(make, "render_clip", fake_render)

    def run(**flags) -> int:
        args = {"replan": False, "count": None, "profile": None, "plan_only": False, "no_sheet": True, "selected": False,
                "cut_only": False, "force": False, "no_short_broll": False, "face_x": None, "captions": "pill", **flags}
        before = len(renders)
        make.make_project(project, argparse.Namespace(**args), None)
        return len(renders) - before
    return run


@pytest.mark.parametrize("cut_only", [False, True])
def test_uploaded_short_is_skipped_unless_forced_and_keeps_its_record(env, render, capsys, cut_only):  # noqa: F811
    old = {"status": "scheduled", "youtube": YT, "source_video_id": "long1234567"}
    set_meta(env, **old)
    assert render(cut_only=cut_only) == 0 and meta_of(env) == old
    assert "already uploaded" in capsys.readouterr().out

    assert render(cut_only=cut_only, force=True) == (0 if cut_only else 1)
    new = meta_of(env)
    assert {k: new[k] for k in old} == old and new["segments"] == [[0, 20]] and "rerendered" not in new


def test_damaged_meta_is_left_alone(env, render, capsys):  # noqa: F811
    (env / "meta.json").write_text('{"youtube": {"vid')
    assert render(force=True) == 0
    assert (env / "meta.json").read_text() == '{"youtube": {"vid' and "damaged" in capsys.readouterr().out


def test_upload_that_ends_during_the_render_is_kept(env, render, monkeypatch):  # noqa: F811
    inner = make.render_clip

    def slow(*a):
        plan.update_meta(env, status="scheduled", youtube=YT)
        return inner(*a)
    monkeypatch.setattr(make, "render_clip", slow)
    render()
    assert meta_of(env)["youtube"] == YT and meta_of(env)["status"] == "scheduled"


def test_rendering_keeps_changes_others_made_to_the_plan(env, render, monkeypatch):  # noqa: F811
    path = env.parent / "plan.json"
    inner = make.render_clip

    def slow(*a):
        path.write_text(json.dumps({"clips": [CLIP, {**CLIP, "id": "b5_6", "dir": "b5_6-other"}]}))
        return inner(*a)
    monkeypatch.setattr(make, "render_clip", slow)
    render()
    assert [c["dir"] for c in json.loads(path.read_text())["clips"]] == [env.name, "b5_6-other"]


def test_first_render_needs_no_second_approval(env, render):  # noqa: F811
    (env / "short.mp4").unlink()
    render()
    assert "rerendered" not in meta_of(env)


def sync(clip, tab, monkeypatch) -> None:
    monkeypatch.setattr(sheet, "ensure_headers", lambda *a: list(tab.headers))
    sheet.sync_project(clip.parents[1], tab, SHEET_ID)


@pytest.mark.parametrize("before, after", [("Approved", "Rendered"), ("Rejected", "Rejected"), ("Scheduled", "Scheduled"),
                                           ("Posted", "Posted")])
def test_sync_takes_back_only_an_approval_of_the_old_render(env, render, monkeypatch, before, after):  # noqa: F811
    set_meta(env, status=before.lower())
    render()
    tab = FakeSheets([{**OK_ROW, "Status": before}])
    sync(env, tab, monkeypatch)
    assert tab.cell("Status") == after
    tab.grid[1][tab.headers.index("Status")] = "Approved"   # approved again: this time it stays
    sync(env, tab, monkeypatch)
    assert tab.cell("Status") == "Approved"


def test_forced_render_of_an_upload_the_sheet_missed_stays_approved(env, render, monkeypatch):  # noqa: F811
    set_meta(env, status="scheduled", youtube=YT)
    render(force=True)
    tab = FakeSheets([{**OK_ROW, "Status": "Approved"}])
    sync(env, tab, monkeypatch)
    assert tab.cell("Status") == "Approved"   # the next post run finds the upload and writes Scheduled


# ---------------------------------------------------------------- posting

def command(module, tab, monkeypatch, *argv) -> None:
    monkeypatch.setattr("projects.google_sheet_utils.get_sheets_service", lambda: tab)
    monkeypatch.setattr(status, "get_sheets_service", lambda: tab)
    monkeypatch.setattr(sys, "argv", ["x", *map(str, argv), "--sheet-id", SHEET_ID])
    module.main()


def test_post_sends_back_a_short_rendered_after_its_approval(env, monkeypatch, capsys):  # noqa: F811
    set_meta(env, rerendered=5)
    tab = FakeSheets([{**OK_ROW, "Status": "Approved"}])
    command(post, tab, monkeypatch, "yt", env.parents[1], "--dry-run")
    assert tab.cell("Status") == "Approved"
    command(post, tab, monkeypatch, "yt", env.parents[1])
    assert tab.cell("Status") == "Rendered" and "Nothing to post" in capsys.readouterr().out
    command(status, tab, monkeypatch, env.parents[1], "--approve", "b1_2", "--skip-qc")
    assert tab.cell("Status") == "Approved" and meta_of(env) == {"status": "approved"}


def rows_of(tab) -> list:
    return sheet.read_rows(tab, SHEET_ID, tab.headers)


def test_posting_writes_to_the_row_the_clip_moved_to(env, monkeypatch):  # noqa: F811
    project = env.parents[1]
    tab = FakeSheets([{**OK_ROW, "Status": "Approved"}])
    [short] = post.load_queue([(n, {**r, "project": str(project)}) for n, r in rows_of(tab)], None)

    def upload(*a, **k):
        tab.grid.insert(1, ["other", "b9_9"])   # the sheet is sorted while the upload runs
        return "vid12345678"
    monkeypatch.setattr(post, "upload", upload)
    monkeypatch.setattr(post, "link_many", lambda studio, items, on_done: on_done(items[0][0], True) or {items[0][0]: True})
    post.run_real(None, None, tab, SHEET_ID, [short], [], [], iter([datetime.now().astimezone()]), {project: "long1234567"}, {})
    assert tab.grid[1] == ["other", "b9_9"] and tab.cell("Status", 3) == "Scheduled"
    assert meta_of(env)["youtube"]["related_linked"] is True and meta_of(env)["source_video_id"] == "long1234567"


def test_sync_edits_follow_rows_that_move(env, monkeypatch):  # noqa: F811
    tab = FakeSheets([{**OK_ROW, "Status": "Candidate"}])
    existing = rows_of(tab)
    tab.grid.insert(1, ["other", "b9_9"])
    col = tab.headers.index("Status")
    new = ["proj", "b3_4"]
    sheet.write_sync(tab, SHEET_ID, tab.headers, existing, [(2, col, "Rendered")], [new, ["other", "b9_9"]])
    assert tab.grid[1] == ["other", "b9_9"] and tab.cell("Status", 3) == "Rendered"
    assert tab.grid[3:] == [new]


def queue_of(tab, project) -> list:
    return post.load_queue([(n, {**r, "project": str(project)}) for n, r in rows_of(tab)], None)


def test_short_with_two_rows_is_queued_once(env):  # noqa: F811
    approved = {**OK_ROW, "Status": "Approved"}
    assert len(queue_of(FakeSheets([approved, approved]), env.parents[1])) == 1
    assert queue_of(FakeSheets([approved, {**OK_ROW, "Status": "Scheduled"}]), env.parents[1]) == []


def _hold(path, ready, release) -> None:
    sheet.LOCK_FILE = path
    with sheet.sheet_lock():
        ready.set()
        release.wait(20)


def test_second_run_waits_and_then_gives_up():
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    other = ctx.Process(target=_hold, args=(sheet.LOCK_FILE, ready, release))
    other.start()
    try:
        assert ready.wait(20)
        with pytest.raises(sheet.Busy), sheet.sheet_lock(wait=0.3):
            pass
    finally:
        release.set()
        other.join()
    with sheet.sheet_lock(wait=0.3):
        pass


# ---------------------------------------------------------------- time slots

def test_upload_missing_from_the_sheet_keeps_its_slot(env):  # noqa: F811
    day = date.today() + timedelta(days=3)
    at = datetime(day.year, day.month, day.day, 13, 5).astimezone()
    set_meta(env, youtube={**YT, "publish_at": at.isoformat(timespec="minutes")})
    rows = [(2, {"project": str(env.parents[1]), "clip id": "b1_2", "status": "Approved"})]
    taken = post.taken_times(rows)
    assert taken == [at]
    windows = post.parse_windows(post.DEFAULT_TIME)
    for start in (None, day.isoformat()):
        first, after = post.first_slot(argparse.Namespace(start=start), taken)
        assert next(post.slots(first, windows, 1, after, taken)).strftime("%Y-%m-%d %H") == f"{day} 18"


# ---------------------------------------------------------------- rejecting

@pytest.mark.parametrize("old, meta", [("Scheduled", {}), ("Posted", {}), ("Approved", {"youtube": YT})])
def test_short_on_youtube_is_not_rejected(env, monkeypatch, capsys, old, meta):  # noqa: F811
    set_meta(env, **meta)
    tab = FakeSheets([{**OK_ROW, "Status": old}])
    command(status, tab, monkeypatch, env.parents[1], "--reject", "b1_2")
    assert tab.cell("Status") == old and meta_of(env) == meta
    assert "❌ b1_2" in (out := capsys.readouterr().out) and "Studio" in out


# ---------------------------------------------------------------- B-roll

def test_short_broll_uses_the_plan_it_was_rendered_from(tmp_path):
    def write(path, kind):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"segments": [[0, 20]], "beats": [[0, 20, kind]]}))
    broll = tmp_path / "broll"
    write(broll / "research" / "render-plan.json", "face")
    (broll / "renders").mkdir()
    (broll / "renders" / "broll.mp4").write_bytes(b"x")
    segments = [make.Segment(0, 20)]
    assert make.load_short_broll(tmp_path, segments).beats == [(0, 20, "face")]   # an older render: no copy kept
    write(broll / "renders" / "render-plan.rendered.json", "broll")
    assert make.load_short_broll(tmp_path, segments).beats == [(0, 20, "broll")]
