"""The YouTube link in metadata.json is what marks a project as uploaded, so nothing may drop it."""

import argparse
import json

import pytest

from metadata import auto_create_metadata as create
from metadata.recommendations import recommend
from projects.current_pipeline import analyze_project
from projects.pipeline.cli import resolve_input
from projects.pipeline.context import Outputs

LINK = {"url": "https://youtu.be/abcdefghijk", "uploadedDate": "2026-12-09"}
SRT = "1\n00:00:00,000 --> 00:00:02,000\nHello there\n"


def read(folder):
    return json.loads((folder / "metadata.json").read_text())


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "video"
    folder.mkdir()
    (folder / "final.mp4").write_bytes(b"x")
    (folder / "trimmed.srt").write_text(SRT)
    (folder / "metadata.json").write_text(json.dumps({"title": "T", "description": "D", "titleReviewed": False}))
    return folder


def upload(folder):
    """What `phantom publish yt` leaves behind, plus a title approved for it."""
    (folder / "metadata.json").write_text(json.dumps({**read(folder), **LINK, "title": "Approved", "titleReviewed": True}))


def test_pipeline_writes_next_to_a_linked_recording(tmp_path):
    """A test run on a symlinked raw.mp4 replaced the real project's metadata.json (Dec 10 2026)."""
    real, scratch = tmp_path / "real", tmp_path / "scratch"
    real.mkdir()
    scratch.mkdir()
    (real / "raw.mp4").write_bytes(b"x")
    (scratch / "raw.mp4").symlink_to(real / "raw.mp4")
    video = resolve_input(argparse.Namespace(raw=str(scratch / "raw.mp4"), video=None))
    assert video.parent == scratch
    assert Outputs.for_project(video, video.parent).metadata == scratch / "metadata.json"


def test_metadata_created_during_an_upload_keeps_the_link(project, monkeypatch):
    def titles(*args, **kwargs):
        upload(project)
        return [{"title": "Generated", "score": 9}]

    monkeypatch.setattr(create, "generate_titles_for_project", titles)
    monkeypatch.setattr(create, "generate_description_for_project", lambda *a, **k: "New description")
    monkeypatch.setattr(create, "generate_tweet_for_project", lambda *a, **k: "{url}")
    monkeypatch.setattr(create, "generate_timestamps_for_project", lambda *a, **k: [])
    monkeypatch.setattr(create, "check_resource_links_for_project", lambda *a, **k: [])
    create.auto_create_metadata(project, skip_recommendations=True)

    data = read(project)
    assert {key: data.get(key) for key in LINK} == LINK
    assert data["description"] == "New description"
    assert data["title"] == "Approved" and data["titleReviewed"] is True
    assert analyze_project(project).yt_url == LINK["url"]


def test_recommendations_picked_during_an_upload_keep_the_link(project, monkeypatch):
    def pick(**kwargs):
        upload(project)
        return [{"title": "Other", "url": "https://youtu.be/bbbbbbbbbbb"}]

    monkeypatch.setattr(recommend, "compute_video_embedding", lambda **k: None)
    monkeypatch.setattr(recommend, "shortlist_candidate_videos", lambda **k: [{"title": "Other"}])
    monkeypatch.setattr(recommend, "select_recommendations_with_claude", pick)
    recommend.recommend_videos_for_project(target=project)

    data = read(project)
    assert {key: data.get(key) for key in LINK} == LINK
    assert data["recommendations"][0]["title"] == "Other"
