"""`phantom publish yt`: one upload per video, announcements for public videos only, and an honest ending."""

import json
import ssl
import sys
import types

import pytest

import qc.cli
from youtube_api import upload_video as up

META = {"title": "T", "titleReviewed": True, "description": "D", "timestamps": "00:00 Intro", "resources": [],
        "recommendations": ["https://youtu.be/bbbbbbbbbbb"], "tweetTemplate": "New: {url}"}
LINK = "https://youtu.be/abcdefghijk"


@pytest.fixture
def publish(tmp_path, monkeypatch, capsys):
    """Runs the command on a fake YouTube. Returns (exit code, output, uploads, announcements)."""
    def run(*flags, meta=None, failing=(), thumbnail=True):
        (tmp_path / "final.mp4").write_bytes(b"x")
        (tmp_path / "metadata.json").write_text(json.dumps({**META, **(meta or {})}))
        uploads, sent = [], []

        def steps(items):
            sent.extend(command[2] for _, _, _, command in items)
            return {name: name not in failing for name in sent}

        monkeypatch.setattr(up, "upload_video", lambda *a: uploads.append(a) or "abcdefghijk")
        monkeypatch.setattr(up, "get_authenticated_service", lambda: None)
        monkeypatch.setattr(up, "find_thumbnail", lambda p: None)
        monkeypatch.setattr(up, "set_thumbnail", lambda *a: thumbnail)
        monkeypatch.setattr(up, "run_steps_in_parallel", steps)
        monkeypatch.setattr(qc.cli, "gate", lambda *a, **k: None)
        monkeypatch.setattr(sys, "argv", ["yt", str(tmp_path / "final.mp4"), *flags])
        code = 0
        try:
            up.main()
        except SystemExit as e:
            code = e.code
        out = capsys.readouterr()
        return code, out.out + out.err, len(uploads), sent
    return run


def test_a_public_video_is_uploaded_and_announced(publish, tmp_path):
    code, out, uploads, sent = publish()
    assert (code, uploads, sent) == (0, 1, ["x", "substack", "email"])
    assert "All done" in out
    assert json.loads((tmp_path / "metadata.json").read_text())["url"] == LINK


def test_an_uploaded_video_is_refused(publish):
    code, out, uploads, sent = publish("--playlist", "My list", meta={"url": LINK})
    assert (code, uploads, sent) == (1, 0, [])
    for command in ("--set-thumbnail-for abcdefghijk", "add-to-playlist abcdefghijk 'My list'",
                    "phantom publish x", "phantom publish substack", "phantom publish email"):
        assert command in out
    assert "phantom publish x" not in publish("--skip-socials", meta={"url": LINK})[1]


def test_an_uploaded_video_goes_up_again_when_asked(publish):
    assert publish("--reupload", meta={"url": LINK})[2] == 1


@pytest.mark.parametrize("hidden", [{"privacyStatus": "private"}, {"privacyStatus": "unlisted"}, {"publishDate": "2999-01-01"}])
def test_only_public_videos_are_announced(publish, hidden):
    code, out, uploads, sent = publish(meta=hidden)
    assert (code, uploads, sent) == (0, 1, [])
    assert "phantom publish email" in out


def test_a_failed_post_is_reported(publish):
    code, out, _, _ = publish(failing=["email"])
    assert code == 1
    assert "this failed: email" in out and "All done" not in out


def test_the_app_never_sees_a_finished_upload_as_failed(publish):
    """The app sends the posts itself, and runs the command with these flags."""
    code, out, _, sent = publish("--keep-title", "--skip-socials", "--skip-email", thumbnail=False)
    assert (code, sent) == (0, [])
    assert f"Share URL: {LINK}" in out and "this failed: thumbnail" in out


def test_a_dropped_secure_connection_is_retried(monkeypatch):
    monkeypatch.setattr(up, "time_module", types.SimpleNamespace(sleep=lambda s: None))
    answers = [ssl.SSLError("record layer failure"), ("status", "response")]

    class Request:
        def next_chunk(self):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    assert up.next_chunk_with_retry(Request()) == ("status", "response")
