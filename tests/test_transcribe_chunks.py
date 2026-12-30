"""Long audio is cut into chunks; none of it may go missing without an error."""
import subprocess

import pytest

from video_editing import transcribe_cloud as t
from video_editing.utils import get_video_info


def noise(path, seconds):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"anoisesrc=r=16000:d={seconds}",
                    "-ac", "1", "-c:a", "flac", str(path)], check=True)


@pytest.fixture
def small_chunks(monkeypatch):
    monkeypatch.setattr(t, "SAFE_CHUNK_BYTES", 400_000)
    monkeypatch.setattr(t, "CHUNK_TARGET_SECONDS", 10.0)
    monkeypatch.setattr(t, "SILENCE_SEARCH_WINDOW", 1.0)


def test_a_cut_just_before_a_frame_boundary(tmp_path, small_chunks):
    audio = tmp_path / "a.flac"
    noise(audio, 40)
    frame = 1024 / 16000  # the size of the blocks lavfi writes
    cuts = [round(n * frame, 4) - 2 / 16000 for n in (157, 314, 471)]
    chunks = t.prepare_audio_chunks(str(audio), str(audio), str(tmp_path), cuts)
    assert sum(get_video_info(c["path"]).duration for c in chunks) == pytest.approx(40, abs=0.1)


def test_a_failed_cut_is_an_error(tmp_path, small_chunks, monkeypatch):
    audio = tmp_path / "a.flac"
    noise(audio, 40)
    real = subprocess.run

    def run(cmd, **kwargs):
        if "-ss" in cmd and float(cmd[cmd.index("-ss") + 1]) > 15:
            raise subprocess.CalledProcessError(234, cmd)
        return real(cmd, **kwargs)

    monkeypatch.setattr(t.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="Could not cut"):
        t.prepare_audio_chunks(str(audio), str(audio), str(tmp_path), [10.0, 20.0, 30.0])
