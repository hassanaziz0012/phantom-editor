"""A Chrome run of several B-roll pieces is split at the pieces' first frames: nothing lost, repeated or cached half done."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import ffmpeg

KIT = Path(__file__).resolve().parent.parent / "broll_kit"
FRAMES = [40, 7, 65]


@pytest.fixture()
def project(tmp_path, monkeypatch):
    (tmp_path / "research").mkdir()
    (tmp_path / "renders/win").mkdir(parents=True)
    names, spans, at = [], [], 0.0
    for i, n in enumerate(FRAMES):
        names.append(f"render-w{i:02d}.html")
        (tmp_path / names[-1]).write_text(str(i))
        spans.append([at, at + n / 30, at])
        at += n / 30
    (tmp_path / "research/render-plan.json").write_text(json.dumps(dict(fps=30, windows=[[0, at, 0]], pieces=spans, window_html=names)))
    (tmp_path / "research/render-batch.json").write_text(json.dumps(dict(pieces=[0, 1, 2], frames=FRAMES)))
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(KIT / "scripts/plumbing"))
    sys.modules.pop("wincache", None)
    yield tmp_path, importlib.import_module("wincache")
    sys.modules.pop("wincache", None)


def draw(out: Path, keys: str) -> None:
    """What HyperFrames asks of ffmpeg, through the kit's wrapper."""
    subprocess.run([str(KIT / "bin/ffmpeg-hf"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=4", "-frames:v",
                    str(sum(FRAMES)), "-c:v", "libx264", "-g", "250", "-pix_fmt", "yuv420p", str(out)],
                   check=True, env=dict(os.environ, HF_KEYFRAMES=keys))


def md5s(path: Path) -> list[str]:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "framemd5", "-"], capture_output=True, text=True, check=True).stdout
    return [line.split(",")[-1].strip() for line in out.splitlines() if not line.startswith("#")]


def test_split_and_join(project):
    root, wc = project
    keys = subprocess.run([sys.executable, str(KIT / "scripts/plumbing/wincache.py"), "starts"], capture_output=True, text=True, check=True).stdout.strip()
    draw(root / "batch.mp4", keys)
    wc.split("batch.mp4")
    files = [w[2] for w in wc.windows()]
    assert [wc.frames_of(f) for f in files] == [(n, True) for n in FRAMES]
    wc.concat("packed.mp4")
    assert md5s(root / "packed.mp4") == md5s(root / "batch.mp4")


def test_a_run_without_the_keyframes_caches_nothing(project):
    root, wc = project
    draw(root / "batch.mp4", "")
    with pytest.raises(SystemExit):
        wc.split("batch.mp4")
    assert list((root / "renders/win").iterdir()) == []
