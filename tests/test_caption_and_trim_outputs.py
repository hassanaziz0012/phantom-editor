"""Captions are remade when they were made for other settings, and trimmed files are named for what they are."""

from __future__ import annotations

import subprocess

import pytest

from video_editing import auto_caption as ac
from video_editing import trim_silences as ts
from video_editing.utils import get_video_info
from tests.conftest import ffmpeg


def test_captions_are_redone_for_other_settings_or_another_video(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=s=320x240:d=1", "-pix_fmt", "yuv420p", str(video))
    made = []

    def transcribe(output_srt_path, max_words, **_):
        made.append(max_words)
        open(output_srt_path, "w").write("1\n00:00:00,000 --> 00:00:01,000\nhi\n")

    monkeypatch.setattr(ac, "transcribe_video_cloud", transcribe)
    monkeypatch.setattr(ac, "vaapi_ok", lambda: False)
    monkeypatch.setattr(ac, "verify_font", lambda name: (True, None))
    monkeypatch.chdir(tmp_path)
    run = lambda words: ac.generate_captions(str(video), max_words=words)  # noqa: E731
    run(12), run(12), run(3), run(3)
    assert made == [12, 3]
    video.write_bytes(video.read_bytes() + b"\0")
    run(3)
    assert made == [12, 3, 3]
    (tmp_path / "v.srt.json").unlink()   # a hand-made .srt is used as it is
    run(5)
    assert made == [12, 3, 3]


def test_trimmed_files_are_mp4_and_do_not_collide(tmp_path):
    pairs = ts.recursive_outputs([f"{tmp_path}/a.mkv", f"{tmp_path}/a.mp4", f"{tmp_path}/s/b.webm"], str(tmp_path), "/out")
    assert [out for _, out in pairs] == ["/out/a.mp4", "/out/a_mp4.mp4", "/out/s/b.mp4"]


def test_a_failed_cut_leaves_no_part_file(tmp_path, monkeypatch):
    source = tmp_path / "v.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=s=320x240:d=1:r=30", "-pix_fmt", "yuv420p", str(source))
    get_video_info(str(source))

    def fail(cmd, **_):
        open(cmd[-1], "w").write("half")
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr("shared.hwenc.vaapi_ok", lambda: False)
    info = get_video_info(str(source))
    monkeypatch.setattr(ts, "get_video_info", lambda path: info)
    monkeypatch.setattr(ts.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        ts.cut_video_with_ffmpeg(str(source), str(tmp_path / "out.mp4"), [(0.0, 0.5)])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v.mp4"]
