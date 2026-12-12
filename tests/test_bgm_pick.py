"""broll_kit/scripts/plumbing/bgm.py: each video gets its own random track, never one of the last two videos',
saved in <project>/bgm.json so a re-run keeps it."""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "broll_kit" / "scripts"))
from plumbing import bgm  # noqa: E402

TRACKS = ["Coffee and You.mp3", "Echoes of Time.mp3", "First Light.mp3", "Morning Calm.mp3",
          "Quiet Moments with You.mp3", "Rainy Day Moments.mp3"]


@pytest.fixture
def lib(tmp_path, monkeypatch):
    d = tmp_path / "BGM"
    (d / "old").mkdir(parents=True)
    for t in TRACKS:
        (d / t).write_bytes(b"x")
    (d / "old" / "Hello World.mp3").write_bytes(b"x")
    (d / "notes.txt").write_text("not a track")
    monkeypatch.setenv("BGM_DIR", str(d))
    return d


def project(root: Path, name: str, track: str | None = None, at: str | None = None) -> Path:
    p = root / "YT Projects" / name
    p.mkdir(parents=True, exist_ok=True)
    if track:
        (p / "bgm.json").write_text(json.dumps({"track": track, "picked_at": at}))
    return p


def test_pool_is_top_level_mp3s_only(lib):
    assert bgm.pool() == TRACKS


def test_never_one_of_the_last_two_videos_tracks(lib, tmp_path):
    project(tmp_path, "a", "Morning Calm.mp3", "2026-12-01T10:00:00+05:00")
    project(tmp_path, "b", "First Light.mp3", "2026-12-05T10:00:00+05:00")
    project(tmp_path, "c", "Coffee and You.mp3", "2026-12-09T10:00:00+05:00")
    p = project(tmp_path, "new")
    assert bgm.recent_tracks(p) == ["Coffee and You.mp3", "First Light.mp3"]
    seen = set()
    for seed in range(200):
        (p / "bgm.json").unlink(missing_ok=True)
        seen.add(os.path.basename(bgm.pick(str(p), rng=random.Random(seed))))
    assert seen == set(TRACKS) - {"Coffee and You.mp3", "First Light.mp3"}


def test_saved_pick_is_kept_on_rerun(lib, tmp_path):
    p = project(tmp_path, "v")
    first = bgm.pick(str(p), rng=random.Random(1))
    saved = json.loads((p / "bgm.json").read_text())
    assert saved["track"] == os.path.basename(first) and saved["picked_at"]
    for seed in range(20):
        assert bgm.pick(str(p), rng=random.Random(seed)) == first


def test_named_track_wins_and_is_saved(lib, tmp_path):
    p = project(tmp_path, "v", "Morning Calm.mp3", "2026-12-01T10:00:00+05:00")
    assert bgm.pick(str(p), "First Light") == str(lib / "First Light.mp3")
    assert json.loads((p / "bgm.json").read_text())["track"] == "First Light.mp3"


def test_missing_saved_track_is_replaced(lib, tmp_path):
    p = project(tmp_path, "v", "Gone.mp3", "2026-12-01T10:00:00+05:00")
    assert os.path.basename(bgm.pick(str(p), rng=random.Random(0))) in TRACKS


def test_small_pool_still_picks(lib, tmp_path, monkeypatch):
    d = tmp_path / "small"
    d.mkdir()
    for t in ("A.mp3", "B.mp3"):
        (d / t).write_bytes(b"x")
    monkeypatch.setenv("BGM_DIR", str(d))
    project(tmp_path, "a", "A.mp3", "2026-12-01T10:00:00+05:00")
    project(tmp_path, "b", "B.mp3", "2026-12-02T10:00:00+05:00")
    p = project(tmp_path, "new")
    assert os.path.basename(bgm.pick(str(p))) == "A.mp3"   # both are recent: avoid only the newest


def test_empty_folder_exits(tmp_path, monkeypatch):
    monkeypatch.setenv("BGM_DIR", str(tmp_path / "none"))
    with pytest.raises(SystemExit):
        bgm.pick(str(project(tmp_path, "v")))
