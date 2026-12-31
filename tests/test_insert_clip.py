"""phantom edit insert-clip: the clip lands in a pause, nothing of the film is lost or repeated around it, and everything
on the film's clock (captions, chapters, processed-audio.wav, the pipeline's cut points) moves with it."""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from shared.srt import parse_srt
from tests.conftest import ffmpeg
from video_editing import insert_clip as ic

SPEECH = "between(t,0,2.9)+between(t,3.3,6.9)+between(t,7.2,8)"   # tones with pauses at 2.9-3.3 and 6.9-7.2


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(ic, "vaapi_ok", lambda: False)
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=8", "-f", "lavfi", "-i", f"aevalsrc='0.2*sin(1900*t)*({SPEECH})':s=48000:d=8",
           "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-metadata", "comment=phantom-encode/relit=0", str(tmp_path / "final.mp4"))
    ffmpeg("-i", str(tmp_path / "final.mp4"), "-vn", "-c:a", "pcm_s16le", str(tmp_path / "processed-audio.wav"))
    ffmpeg("-f", "lavfi", "-i", "color=red:s=320x240:r=25:d=2", "-f", "lavfi", "-i", "sine=f=500:r=44100:d=2,volume=0.05",
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(tmp_path / "quote.mp4"))
    (tmp_path / "trimmed.srt").write_text("1\n00:00:00,200 --> 00:00:02,900\nhello there\n\n2\n00:00:03,300 --> 00:00:05,900\nsecond line\n")
    (tmp_path / "trimmed-1word.srt").write_text("1\n00:00:00,200 --> 00:00:01,000\nhello\n\n2\n00:00:01,000 --> 00:00:02,900\nthere,\n\n"
                                                "3\n00:00:03,300 --> 00:00:04,000\nsecond\n\n4\n00:00:04,000 --> 00:00:05,900\nline\n")
    (tmp_path / "metadata.json").write_text(json.dumps({"title": "x", "timestamps": [{"timestamp": "00:00", "topic": "a"},
                                                                                        {"timestamp": "00:05", "topic": "b"}]}))
    return tmp_path


def frames(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 36, 64).astype(int)


@pytest.mark.parametrize("at", ["3.1", "hello there"])
def test_insert(project, at):
    old = frames(project / "final.mp4")
    ic.insert(project, project / "quote.mp4", at, "full", None, 0.0, None, False)
    new, done = frames(project / "final.mp4"), json.loads((project / "clips.json").read_text())
    cut = round(done["clips"][0]["at"] * 30)
    assert 87 <= cut <= 99 and len(new) == len(old) + 60
    # every old frame is still there, once and in order, on both sides
    assert np.abs(new[:cut] - old[:cut]).mean(axis=(1, 2)).max() < 6    # a frame off is 6 or more
    assert np.abs(new[cut + 60:] - old[cut:]).mean(axis=(1, 2)).max() < 6
    assert new[cut + 5:cut + 55].std(axis=0).max() < 3    # the clip: a still red picture
    assert parse_srt(project / "trimmed.srt")[1][0] == pytest.approx(5.3, abs=0.01)
    assert [c["timestamp"] for c in json.loads((project / "metadata.json").read_text())["timestamps"]] == ["00:00", "00:07"]
    assert ic.probe(project / "processed-audio.wav")["duration"] == pytest.approx(10, abs=0.05)
    assert ic.probe(project / "final.mp4")["tags"]["comment"].startswith("phantom-encode/")
    assert ic.shift_points(project, [1.0, 5.0]) == [1.0, 7.0]
    assert not (project / ".insert-clip").exists() and (project / "final-before-clip.mp4").exists()


def test_two_clips_and_framed(project):
    ic.insert(project, project / "quote.mp4", "3.1", "framed", "dark", 0.0, 1.0, False)
    ic.insert(project, project / "quote.mp4", "8.0", "framed", "light", 0.5, 1.5, False)
    assert len(frames(project / "final.mp4")) == 8 * 30 + 60
    assert ic.shift_points(project, [1.0, 5.0, 7.5]) == [1.0, 6.0, 9.5]
    assert len(frames(project / "final-before-clip.mp4")) == 240    # still the film without any clip


@pytest.mark.parametrize("gop", ["30", "250"])    # 250: no keyframe near the cut, so all of it is encoded again
def test_a_film_with_b_frames(project, gop):
    ffmpeg("-i", str(project / "final.mp4"), "-c:v", "libx264", "-preset", "medium", "-bf", "3", "-g", gop, "-c:a", "copy", str(project / "b.mp4"))
    (project / "b.mp4").replace(project / "final.mp4")
    old = frames(project / "final.mp4")
    assert ic.keyframes(project / "final.mp4")[2] > 0
    ic.insert(project, project / "quote.mp4", "3.1", "full", None, 0.0, None, False)
    new, cut = frames(project / "final.mp4"), round(json.loads((project / "clips.json").read_text())["clips"][0]["at"] * 30)
    assert len(new) == 300 and np.abs(np.concatenate([new[:cut], new[cut + 60:]]) - old).mean(axis=(1, 2)).max() < 6


def test_refusals_leave_the_project_alone(project):
    before = (project / "final.mp4").read_bytes()
    for at, why in (("5.1", "no pause"), ("not said", "not in the captions"), ("99", "outside")):
        with pytest.raises(ic.ClipError, match=why):
            ic.insert(project, project / "quote.mp4", at, "full", None, 0.0, None, False)
    (project / "final-face.mp4").write_bytes(b"x")
    with pytest.raises(ic.ClipError, match="B-roll"):
        ic.insert(project, project / "quote.mp4", "3.1", "full", None, 0.0, None, False)
    assert (project / "final.mp4").read_bytes() == before and not (project / "clips.json").exists()


def test_caption_across_the_cut_is_split(tmp_path):
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\none two three four\n")
    srt.write_text(ic.shift_srt(srt, 2.0, 10.0))
    assert parse_srt(srt) == [(1.0, 2.0, "one two"), (12.0, 13.0, "three four")]


def test_cut_is_on_a_frame_in_the_nearest_pause():
    rate, t = 16000, np.arange(16000 * 3) / 16000
    voice = 0.2 * np.sin(1200 * t) * ~(((t > 0.5) & (t < 0.8)) | ((t > 1.6) & (t < 1.9)))
    cut, pause = ic.quiet_cut(voice.astype(np.float32), rate, 10.0, 11.5, Fraction(30))
    assert 11.6 < cut < 11.9 and pause == pytest.approx(0.3, abs=0.05) and abs(cut * 30 - round(cut * 30)) < 1e-6
