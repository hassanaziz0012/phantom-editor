"""Frames that stay on the iGPU from decode to encode must be the frames the CPU path picks: same count, same
order, same pictures, also on a variable-frame-rate recording (where an earlier GPU attempt lost A/V sync)."""

import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from shared import hwenc

from tests.conftest import ffmpeg


@pytest.fixture(autouse=True)
def gpu():
    if not hwenc.vaapi_ok():
        pytest.skip("no VAAPI encoder on this machine")


TAGS = "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"


def h264(path, vf=TAGS, *args, src="testsrc2=size=1280x720:rate=30:duration=8"):
    ffmpeg("-f", "lavfi", "-i", src, "-f", "lavfi", "-i", "sine=f=300:sample_rate=48000:duration=8", "-vf", vf,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p", "-g", "120", *args,
           "-c:a", "aac", "-shortest", str(path))
    return path


def gray(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=160:90,format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160).astype(np.int16)


@pytest.mark.parametrize("source", ["cfr", "vfr"])
def test_gpu_cut_picks_the_same_frames(tmp_path, monkeypatch, capfd, source):
    from video_editing import trim_silences as ts
    video = tmp_path / "in.mp4"
    if source == "cfr":
        h264(video)
    else:   # irregular timestamps with gaps, as OBS writes when it skips frames
        h264(video, "select='not(eq(mod(n,7),3))*not(between(n,60,71))',setpts=PTS+0.004*mod(N\\,3)/TB," + TAGS, "-fps_mode", "vfr")
    intervals = [(0.5, 2.3), (3.1, 4.0), (5.5, 7.4)]
    assert hwenc.gpu_frames_ok(str(video))
    ts.cut_video_with_ffmpeg(str(video), str(tmp_path / "gpu.mp4"), intervals)
    out = capfd.readouterr().out
    assert "iGPU decode" in out and "failed" not in out
    monkeypatch.setattr(hwenc, "gpu_frames_ok", lambda _: False)
    ts.cut_video_with_ffmpeg(str(video), str(tmp_path / "cpu.mp4"), intervals)
    a, b = gray(tmp_path / "gpu.mp4"), gray(tmp_path / "cpu.mp4")
    assert a.shape == b.shape
    assert np.abs(a - b).mean(axis=(1, 2)).max() < 1.0
    # testsrc2 moves: one frame off differs by more than that (the median, as a vfr source repeats some frames).
    assert np.median(np.abs(a[1:] - b[:-1]).mean(axis=(1, 2))) > 1.5


def test_only_plain_h264_stays_on_the_gpu(tmp_path):
    assert hwenc.gpu_frames_ok(str(h264(tmp_path / "ok.mp4")))
    assert not hwenc.gpu_frames_ok(str(h264(tmp_path / "full.mp4", "scale=out_range=pc," + TAGS.replace("tv", "pc"))))
    assert not hwenc.gpu_frames_ok(str(h264(tmp_path / "untagged.mp4", "null")))
    ffmpeg("-display_rotation", "90", "-i", str(tmp_path / "ok.mp4"), "-c", "copy", str(tmp_path / "rot.mp4"))
    assert not hwenc.gpu_frames_ok(str(tmp_path / "rot.mp4"))
    ffmpeg("-i", str(tmp_path / "ok.mp4"), "-an", "-c:v", "mpeg4", str(tmp_path / "mpeg4.mp4"))
    assert not hwenc.gpu_frames_ok(str(tmp_path / "mpeg4.mp4"))
    assert not hwenc.gpu_frames_ok(str(tmp_path / "missing.mp4"))


def test_inspection_finds_the_same_glitches(tmp_path):
    from review import video_inspector as vi
    # black 2.0-2.5 s, frozen 4.0-5.5 s
    video = h264(tmp_path / "bad.mp4", "drawbox=t=fill:color=black:enable='between(t,2,2.49)',"
                                       "loop=loop=45:size=1:start=120,setpts=N/30/TB," + TAGS)
    assert hwenc.gpu_frames_ok(str(video))
    args = SimpleNamespace(black_duration=0.1, black_pix_th=0.10, black_pic_th=0.98, freeze_duration=0.5,
                           tail_freeze_duration=2.0, freeze_noise=0.003, scale_width=640, total_duration=9.5)
    on_gpu, on_cpu = (vi._run_inspection(str(video), args, on_gpu=g) for g in (True, False))
    assert [len(x) for x in on_gpu] == [len(x) for x in on_cpu] == [1, 2]   # the black stretch is frozen too
    for got, want in zip([*on_gpu[0], *on_gpu[1]], [*on_cpu[0], *on_cpu[1]]):
        assert got[:2] == pytest.approx(want[:2], abs=0.04)
