"""After a scene fix, only the changed seconds of the film are encoded again, and the result is the film a full pass gives."""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import ffmpeg

PLUMBING = Path(__file__).resolve().parent.parent / "broll_kit/scripts/plumbing"
TOTAL = 9.0
# tagged like setup.sh's and HyperFrames' files: with untagged clips ffmpeg leaves the face square at its pop-in size
ENC = ("-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
       "-color_primaries", "bt709", "-color_trc", "bt709")
PIECES = [[2.0, 3.5], [3.5, 5.0], [5.0, 7.0]]


def packed(root: Path, colours: list[str]) -> None:
    """The three scenes back to back; a scene's html (its cache key) follows its picture."""
    src = [f"testsrc2=s=1920x1080:r=30:d={b - a},hue=h={c}[p{i}]" for i, ((a, b), c) in enumerate(zip(PIECES, colours))]
    graph = ";".join(src) + ";[p0][p1][p2]concat=n=3[v]"
    ffmpeg("-filter_complex", graph, "-map", "[v]", *ENC, root / "renders/packed.mp4")
    for i, c in enumerate(colours):
        (root / f"render-w{i:02d}.html").write_text(c)


@pytest.fixture()
def film(tmp_path, monkeypatch):
    for d in ("research", "renders", "assets/video", "assets/audio"):
        (tmp_path / d).mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", f"testsrc=s=1920x1080:r=30:d={TOTAL + 1}", *ENC, tmp_path / "assets/video/face.mp4")
    ffmpeg("-f", "lavfi", "-i", f"testsrc=s=360x360:r=30:d={TOTAL + 1}", *ENC, tmp_path / "assets/video/pip.mp4")
    ffmpeg("-f", "lavfi", "-i", f"sine=f=300:r=48000:d={TOTAL + 1}", "-ac", "1", tmp_path / "assets/audio/voice.wav")
    plan = dict(fps=30, total=TOTAL, span=[0.0, TOTAL], packed_total=5.0, windows=[[2.0, 7.0, 0.0]],
                pieces=[[a, b, a - 2.0] for a, b in PIECES], window_html=["render-w00.html", "render-w01.html", "render-w02.html"],
                pip_runs=[[2.7, 6.3]], pip_box=[1512, 672, 360, 360], audio=dict(voice=["assets/audio/voice.wav", 1.0], bgm=None, sfx=[], total=TOTAL))
    (tmp_path / "research/render-plan.json").write_text(json.dumps(plan))
    packed(tmp_path, ["0", "60", "120"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BROLL_X264", "1")
    monkeypatch.setenv("WIN_SALT", "test")
    monkeypatch.syspath_prepend(str(PLUMBING))
    for name in ("assemble", "wincache", "hwenc"):
        sys.modules.pop(name, None)
    yield tmp_path, importlib.import_module("assemble")
    for name in ("assemble", "wincache", "hwenc"):
        sys.modules.pop(name, None)


def frame_hashes(path: Path) -> list[str]:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"], capture_output=True, text=True, check=True)
    return [line.split(",")[-1].strip() for line in out.stdout.splitlines() if not line.startswith("#")]


def ssim(a: Path, b: Path) -> list[float]:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(a), "-i", str(b), "-lavfi", "ssim=stats_file=-", "-f", "null", "-"], capture_output=True, text=True, check=True)
    return [float(x) for x in re.findall(r"All:([\d.]+)", out.stdout)]


def test_only_the_changed_seconds(film, capsys):
    root, asm = film
    cut = root / "renders/broll.mp4"
    asm.main("renders/packed.mp4", "renders/broll.mp4")
    first = frame_hashes(cut)
    sys.modules.pop("soundcheck", None)
    soundcheck = importlib.import_module("soundcheck")
    assert soundcheck.damaged(str(cut), soundcheck.mix_of(str(cut))) == [], "the cut's sound differs from the mix kept for QC"

    packed(root, ["0", "200", "120"])   # scene 2 (3.5-5.0 s) looks different now
    asm.main("renders/packed.mp4", "renders/broll.mp4")
    assert "2 s encoded again" in capsys.readouterr().out
    second = frame_hashes(cut)
    changed = {i // 30 for i, (a, b) in enumerate(zip(first, second)) if a != b}
    assert len(second) == len(first) == TOTAL * 30 and changed == {3, 4}

    asm.main("renders/packed.mp4", "renders/full.mp4")   # no earlier cut of that name: a full pass
    assert "encoded again" not in capsys.readouterr().out
    same = ssim(cut, root / "renders/full.mp4")
    assert len(same) == TOTAL * 30 and min(same) > 0.98


def test_full_pass_when_the_cut_is_not_the_one_on_record(film, capsys):
    root, asm = film
    asm.main("renders/packed.mp4", "renders/broll.mp4")
    ffmpeg("-i", root / "renders/broll.mp4", "-c", "copy", root / "renders/other.mp4")
    (root / "renders/other.mp4").replace(root / "renders/broll.mp4")
    packed(root, ["0", "200", "120"])
    asm.main("renders/packed.mp4", "renders/broll.mp4")
    assert "encoded again" not in capsys.readouterr().out


def test_stretches(film):
    _, asm = film
    assert asm.stretches("aaaaaaaaaaaa", "abaaaaaaabab") == [[1, 2], [9, 12]]
    assert asm.stretches("aaaa", "aaaa") == []
