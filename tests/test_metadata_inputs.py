"""What ends up in a description comes from the right captions, a complete AI reply and videos that still exist."""

import json
from datetime import datetime

import pytest

from metadata import auto_create_metadata as create
from metadata.check_resource_links import format_resources
from metadata.recommendations import summarize_my_channel as channel
from youtube_api.models import Video

SRT = "1\n00:00:00,000 --> 00:00:02,000\nHello there\n"


@pytest.mark.parametrize("found, target, given", [
    ("trimmed.srt", "", "trimmed.srt"), ("raw.srt", "", None), ("raw.srt", "raw.srt", "raw.srt")])
def test_chapters_never_use_captions_of_the_unedited_video(tmp_path, monkeypatch, found, target, given):
    (tmp_path / found).write_text(SRT)
    got = []
    for step in ("description", "tweet"):
        monkeypatch.setattr(create, f"generate_{step}_for_project", lambda *a, **k: "x")
    monkeypatch.setattr(create, "generate_titles_for_project", lambda *a, **k: [])
    monkeypatch.setattr(create, "check_resource_links_for_project", lambda *a, **k: [])
    monkeypatch.setattr(create, "generate_timestamps_for_project", lambda *a, **k: got.append(k["captions_path"]) or [])
    create.auto_create_metadata(tmp_path / target, skip_recommendations=True)
    assert got == [tmp_path / given if given else None]


def test_a_partial_reply_is_not_read_as_no_links():
    assert format_resources({"resources": []}) == []
    assert format_resources({"resources": [{"key": "Repo"}]})[0]["key"] == "Repo"
    for broken in ({"key": "Repo", "url": ""}, {"links": []}, {"resources": ["Repo"]}):
        with pytest.raises(ValueError):
            format_resources(broken)


@pytest.mark.parametrize("options, left", [
    ({}, ["new"]), ({"limit": 1}, ["new"]), ({"channel": "@other"}, ["new", "gone"])])
def test_videos_that_left_the_channel_are_forgotten(monkeypatch, tmp_path, options, left):
    record = {"ai_summary": "s", "category": "c", "title": "t"}
    saved = tmp_path / "videos.json"
    saved.write_text(json.dumps([{"video_id": v, **record} for v in ("new", "gone")]))
    video = Video("new", "New", "", datetime(2026, 12, 29), "", "c", "C")
    monkeypatch.setattr(channel, "load_channel_videos", lambda *a, **k: ([video], "c", None))
    channel.summarize_channel(output_path=saved, **options)
    assert [r["video_id"] for r in json.loads(saved.read_text())] == left


def test_a_limit_keeps_the_other_videos(monkeypatch, tmp_path):
    saved = tmp_path / "videos.json"
    saved.write_text(json.dumps([{"video_id": v, "ai_summary": "s", "category": "c"} for v in ("a", "b")]))
    videos = [Video(v, v, "", datetime(2026, 12, 29), "", "c", "C") for v in ("a", "b")]
    monkeypatch.setattr(channel, "load_channel_videos", lambda *a, **k: (videos, "c", None))
    channel.summarize_channel(output_path=saved, limit=1)
    assert len(json.loads(saved.read_text())) == 2
