"""Projects in the app: reading the pipeline's files, and edits that never lose or overwrite anything."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from app import library
from app.library import EditError
from projects.pipeline.cuts import load_cuts
from projects.pipeline.summary import AudioFlag, RepetitionFlag, RunSummary, VideoFlag, write_summary
from tests.test_app_support import METADATA, OUTLINE, add_project, engine, ready_project, stage  # noqa: F401

NAME = "My video"


def test_reads_the_summary_the_pipeline_writes(tmp_path):
    s = RunSummary("T", "raw.mp4", None, "1920x1080", 30.0, final_duration=507, review_note="from an earlier run", total_execution_time=313)
    s.record_step(7, "Video Review", "ran", 1)
    s.record_step(8, "Repetition Review", "ran", 1)
    s.audio_flags = [AudioFlag("Cough", 72, 73, 0.2)]
    s.video_flags = [VideoFlag("freeze", 504, 507, 3)]
    s.repetition_flags = [RepetitionFlag(242, 255, "cut", "Same: again", "so [again]", 48, 61), RepetitionFlag(3700, 3710, "check", "", "")]
    got = library.parse_summary(write_summary(s, 7, 8, tmp_path).read_text())
    assert (got["final_length"], got["runtime"], got["review_note"], got["repetition_note"]) == (507, "5m13s", "from an earlier run", "")
    assert [(f["kind"], f["start"], f["end"], f["text"]) for f in got["review"]] == [
        ("audio", 72, 73, "Cough (conf 0.20, borderline)"), ("video", 504, 507, "freeze (3.0s) (at end of video)")]
    assert [(f["kind"], f["start"], f["original_start"], f["text"]) for f in got["repetition"]] == [
        ("cut", 242, 48, 'Same: again ("so [again]")'), ("check", 3700, None, "")]


def test_video_length_without_ffprobe(tmp_path):
    video = tmp_path / "a.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=3.5:r=10", str(video)], check=True)
    assert library.mp4_duration(video) == pytest.approx(3.5, abs=0.11)
    (tmp_path / "b.mp4").write_bytes(b"\0" * 5000)
    assert library.mp4_duration(tmp_path / "b.mp4") is None and library.mp4_duration(tmp_path / "none.mp4") is None


def test_mistakes():
    assert library.parse_mistakes("Mistake #1: 02:17\nnote\n 1:02:03\n") == [{"label": "Mistake #1", "time": 137}, {"label": "Mistake", "time": 3723}]


def test_folder_is_read_again_only_when_it_changed(engine, monkeypatch):
    folder = ready_project(engine)
    read = []
    real = library.analyze_project
    monkeypatch.setattr(library, "analyze_project", lambda p: read.append(p.name) or real(p))
    engine.library.list()
    engine.library.list()
    assert read == [NAME]
    (folder / "metadata.json").write_text(json.dumps({**METADATA, "title": "Other"}))
    assert engine.library.list()[0]["title"] == "Other" and read == [NAME] * 2
    (folder / "shorts" / "b1-x").mkdir(parents=True)
    assert engine.library.list()[0]["shorts_built"] == 1


def test_no_command_names_in_what_he_reads(engine):
    add_project(engine, "a")
    add_project(engine, "b", raw=True)
    ready_project(engine, "c")
    ready_project(engine, "d", titleReviewed=False)
    add_project(engine, "e", raw=True, mistakes="x: 00:10")
    for project in engine.library.list():
        assert "phantom" not in project["next"] and "`" not in project["next"] and "—" not in project["next"]
        assert [s["key"] for s in project["steps"]] == ["new", "script", "thumbnail", "record", "review", "ready", "schedule", "upload"]


def test_metadata_edits_merge(engine):
    folder = add_project(engine, metadata={**METADATA, "titleReviewed": False, "custom": {"keep": "é"}, "publishDate": "2030-01-01"})
    engine.library.edit_metadata(NAME, {"description": "New"})
    data = json.loads((folder / "metadata.json").read_text())
    assert data["custom"] == {"keep": "é"} and data["description"] == "New" and data["titleReviewed"] is False
    engine.library.edit_metadata(NAME, {"title": " Mine ", "publishDate": None})
    data = json.loads((folder / "metadata.json").read_text())
    assert data["title"] == "Mine" and data["titleReviewed"] is True and "publishDate" not in data
    for bad in ({"title": "x" * 101}, {"title": " "}, {"titles": []}, {"publishDate": "soon"}, {"resources": ["x"]}, {}, {"description": 5}):
        with pytest.raises(EditError):
            engine.library.edit_metadata(NAME, bad)


def test_damaged_metadata_is_never_overwritten(engine):
    folder = add_project(engine)
    (folder / "metadata.json").write_text('{"title": "half')
    with pytest.raises(EditError):
        engine.library.edit_metadata(NAME, {"title": "x"})
    assert (folder / "metadata.json").read_text() == '{"title": "half'
    assert engine.library.detail(NAME)["upload"]["ready"] is False


def test_outline_conflict(engine):
    folder = add_project(engine)
    base = engine.library.detail(NAME)["outline_mtime"]
    after = engine.library.save_outline(NAME, "mine", base)
    assert engine.library.detail(NAME)["outline_mtime"] == after != base
    with pytest.raises(EditError) as error:
        engine.library.save_outline(NAME, "older window", base)
    assert error.value.status == 409 and (folder / "outline.md").read_text() == "mine"


def test_cuts(engine):
    folder = add_project(engine, raw=True)
    engine.library.save_cuts(NAME, [{"start": 125, "end": 137.5}, {"start": 59.996, "end": 3661.25}], approved=False)
    assert load_cuts(folder / "cuts.txt", 0) == [(60, 3661.25)]   # merged, and readable by the pipeline
    detail = engine.library.detail(NAME)
    assert detail["cuts_draft"] and detail["action"]["label"] == "Check cuts"
    engine.library.approve_cuts(NAME)
    assert not engine.library.detail(NAME)["cuts_draft"] and (folder / "cuts.txt").read_text() == "02:05-02:17.50\n01:00-01:01:01.25\n"
    engine.library.save_cuts(NAME, [], approved=True)
    assert load_cuts(folder / "cuts.txt", 0) == []
    for bad in ([{"start": 5, "end": 5}], [{"start": -1, "end": 5}], [{"start": "x", "end": 5}], [{"start": float("nan"), "end": 5}], "x", [{"start": 1, "end": 1.001}]):
        with pytest.raises(EditError):
            engine.library.save_cuts(NAME, bad, approved=True)


def test_new_project(engine):
    assert engine.library.create(" From an idea ", "The idea") == "From an idea"
    text = (engine.projects_dir / "From an idea" / "outline.md").read_text()
    assert text.startswith("Notes:\nThe idea\n\n# Hook") and engine.library.project("From an idea").stage_num == 1
    for bad in ("", "a/b", "..", ".hidden", "x" * 300, "from an IDEA", "a\nb"):
        with pytest.raises(EditError):
            engine.library.create(bad)


def recording(engine, name: str = "2026-10-20 12-32-11", notes: bool = True) -> str:
    video = engine.videos_dir / f"{name}.mp4"
    video.write_bytes(b"video")
    os.utime(video, (1_700_000_000, 1_700_000_000))
    if notes:
        video.with_suffix(".txt").write_text("Mistake #1: 00:10")
    return video.name


def test_assigning_a_recording(engine):
    folder = add_project(engine)
    file = recording(engine)
    (engine.videos_dir / "2026-10-20 12-32-11-trimmed.mp4").write_bytes(b"x")
    assert [(r["file"], r["has_mistakes"], r["writing"]) for r in engine.recordings()] == [(file, True, False)]
    engine.assign_recording(file, NAME)
    assert (folder / "raw.mp4").read_bytes() == b"video" and (folder / "mistakes.txt").exists() and not engine.recordings()
    second = recording(engine, "2026-10-21 12-32-11")
    with pytest.raises(EditError, match="already has a recording"):
        engine.assign_recording(second, NAME)
    assert (engine.videos_dir / second).exists() and (folder / "raw.mp4").read_bytes() == b"video"
    for bad in ("../../etc/passwd", "2026-10-20 12-32-11.txt", None, "2030-10-20 12-32-11.mp4"):
        with pytest.raises(EditError):
            engine.assign_recording(bad, NAME)


def test_a_closed_file_does_not_hide_the_others(tmp_path, monkeypatch):
    """A handle that closed during the scan hid the rest of its process's files, so a recording looked finished."""
    listdir = os.listdir
    monkeypatch.setattr(library.os, "listdir", lambda path: (["999999"] if str(path).endswith("/fd") else []) + listdir(path))
    with open(tmp_path / "recording.mp4", "wb"):
        assert str((tmp_path / "recording.mp4").resolve()) in library.open_for_writing()


def test_a_reference_clip_is_not_the_recording(engine):
    """A 30 s interview clip, saved to talk over, put a video in Recorded and offered to edit it (Dec 28 2026)."""
    folder = add_project(engine, thumbnail=True)
    for name in ("lauren-poteto-quote.mp4", "broll-01.mp4", "final-face.pre-headfix.mp4", "raw-clip.mov"):
        (folder / name).write_bytes(b"clip")
    project = engine.library.project(NAME)
    assert (project.stage_num, project.raw_files) == (3, [])
    [entry] = engine.library.list()
    assert entry["duration"] is None and entry["next"] == "Record the video."
    engine.assign_recording(recording(engine), NAME)   # the clip doesn't get in the way of the real one
    project = engine.library.project(NAME)
    assert (project.stage_num, [f.name for f in project.raw_files]) == (4, ["raw.mp4"])


def test_recording_in_progress_is_left_alone(engine):
    add_project(engine)
    file = recording(engine)
    with open(engine.videos_dir / file, "ab"):   # like OBS holds it
        assert engine.recordings()[0]["writing"]
        with pytest.raises(EditError, match="still being written"):
            engine.assign_recording(file, NAME)
    assert (engine.videos_dir / file).exists()


def test_outline_of_the_support_module_counts_as_written(engine):
    add_project(engine)
    assert OUTLINE and engine.library.project(NAME).stage_num == 2


def test_metadata_half_written_during_a_scan(tmp_path, stage, monkeypatch):
    """Another program saving metadata.json between the scan's two reads must not break the whole list."""
    from app import library
    from tests.test_app_support import make_engine, ready_project
    engine = make_engine(tmp_path, stage)
    folder = ready_project(engine)
    ready_project(engine, "Other video")
    path, text = folder / "metadata.json", (folder / "metadata.json").read_text()
    real = library.analyze_project

    def then_truncated(where):
        project = real(where)
        if where == folder:
            path.write_text("")
        return project
    monkeypatch.setattr(library, "analyze_project", then_truncated)
    assert "Other video" in [p.name for p in engine.library.projects()]
    monkeypatch.setattr(library, "analyze_project", real)
    path.write_text(text)
    assert engine.library.project(folder.name).metadata_error is None
    engine.stop()
