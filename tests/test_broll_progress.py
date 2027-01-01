"""
How far a B-roll render is (broll_kit/progress.py, run by broll_kit/render.sh): the numbers the app draws its bar from, and
that every way a render can end is written down.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from broll_kit import progress

KIT = Path(progress.__file__).parent


@pytest.fixture
def broll(tmp_path) -> Path:
    broll = tmp_path / "My video" / "broll"
    for folder in ("research", "renders/win", "assets/video", "scripts"):
        (broll / folder).mkdir(parents=True)
    (broll / "research/render-plan.current").write_text("research/render-plan.json\n")
    (broll / "research/render-plan.json").write_text(json.dumps({"packed_total": 430.0, "span": [0.0, 600.0]}))
    return broll


def at(broll: Path, stage: str) -> dict:
    (broll / "research/render-stage.txt").write_text(stage + "\n")
    progress.note(str(broll), "running", 1.0)
    return json.loads((broll / "research/progress.json").read_text())


def windows(broll: Path, *rows) -> None:
    (broll / "research/render-windows.tsv").write_text(
        "".join(f"{n}\tw{n}.html\trenders/win/{n}.mp4\t{hit}\t{seconds}\n" for n, (hit, seconds) in enumerate(rows)))


def started(broll: Path, minutes: float) -> None:
    os.utime(broll / "research/render-windows.tsv", (time.time() - minutes * 60,) * 2)


def test_the_bar_goes_through_every_stage(broll):
    windows(broll, ("miss", 215), ("miss", 215))
    started(broll, 5)
    seen = [at(broll, "build")]
    seen.append(at(broll, "chrome"))
    (broll / "renders/win/0.mp4").touch()
    half = at(broll, "chrome")
    assert half["text"] == "Drawing section 2 of 2" and half["state"] == "running" and not half["test"]
    # Half of 430 s took 5 minutes, so 5 more, then 10 min to put a 10 min film together and 2 to finish
    assert half["left"] == pytest.approx(17, abs=0.2)
    seen.append(half)
    (broll / "renders/win/1.mp4").touch()
    seen.append(at(broll, "chrome"))
    (broll / "research/assemble-progress.txt").write_text("out_time_us=300000000\nspeed=2.0x\nprogress=continue\n")
    middle = at(broll, "assemble")
    assert middle["left"] == pytest.approx(4.5, abs=0.1) and middle["text"] == "Putting the film together"
    seen += [middle, at(broll, "verify"), at(broll, "qc"), at(broll, "sheet"), at(broll, "deliver")]
    shares = [s["share"] for s in seen]
    assert shares == sorted(shares) and shares[0] < 0.1 and 0.9 < shares[-1] < 1
    assert (broll / "research/progress.txt").read_text() == "render finishing: deliver (a minute or two)\n"


def test_sections_that_are_ready_cost_nothing(broll):
    windows(broll, ("hit", 400), ("miss", 30))
    started(broll, 0.2)
    now = at(broll, "chrome")
    assert now["text"] == "Drawing section 2 of 2" and now["left"] is None   # too early to say
    windows(broll, ("hit", 400), ("hit", 30))
    assert at(broll, "chrome")["text"] == "Scenes drawn"


def test_it_never_goes_back(broll):
    (broll / "research/render-stage.txt").write_text("assemble\n")
    assert progress.note(str(broll), "running", 1.0, share=0.95) == 0.95
    assert json.loads((broll / "research/progress.json").read_text())["share"] == 0.95


def test_a_test_render_says_so(broll):
    (broll / "research/render-plan.current").write_text("research/render-plan.test.json\n")
    assert at(broll, "chrome")["test"]


def test_the_line_for_the_agent(broll):
    (broll / "research/render-stage.txt").write_text("qc\n")
    said = subprocess.run([sys.executable, KIT / "progress.py", broll], capture_output=True, text=True, check=True).stdout
    assert said == "render finishing: qc (a minute or two)\n" and not (broll / "research/progress.json").exists()


def test_a_render_that_was_killed(broll):
    (broll / "research/render-stage.txt").write_text("qc\n")
    render = subprocess.Popen(["sleep", "60"])
    watch = subprocess.Popen([sys.executable, KIT / "progress.py", broll, "--watch", str(render.pid)])
    file = broll / "research/progress.json"
    for _ in range(100):
        if file.exists():
            break
        time.sleep(0.1)
    assert json.loads(file.read_text())["state"] == "running"
    render.kill()
    render.wait()
    assert watch.wait(15) == 0
    assert json.loads(file.read_text())["state"] == "failed"


# ── render.sh itself, with stand-ins for Chrome, ffmpeg's long parts and the checks ─────────────────────────────────────────

@pytest.fixture
def kit(tmp_path, broll) -> Path:
    if not shutil.which("rg"):
        pytest.skip("render.sh needs ripgrep")
    kit = tmp_path / "kit"
    (kit / "scripts/plumbing").mkdir(parents=True)
    for file in ("render.sh", "lib.sh", "progress.py"):
        shutil.copy(KIT / file, kit)
    for file in ("__init__.py", "core.py", "anchors.py"):
        shutil.copy(KIT / "scripts/plumbing" / file, kit / "scripts/plumbing")
    for file in ("sketch.py", "doodles.py", "cast.py", "blocks.py", "tools.py"):
        (kit / "scripts" / file).touch()
    (kit / "scripts/build.py").write_text("print('built')\n")
    stubs = {"layout.py": "open('research/layout.txt', 'w').write('ok')", "layout_codes.py": "",
             "wincache.py": "import sys, shutil\nif sys.argv[1] == 'plan': print('0\\tw0.html\\trenders/win/a.mp4\\tmiss\\t2')\n"
                            "if sys.argv[1] == 'concat': shutil.copy('renders/win/a.mp4', sys.argv[2])",
             "assemble.py": "import sys, shutil\nshutil.copy(sys.argv[1], sys.argv[2])",
             "qc.py": "import os, sys\nsys.exit(int(os.environ.get('BAD_QC', 0)))"}
    for file, text in stubs.items():
        (kit / "scripts/plumbing" / file).write_text(text + "\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2", "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264",
                    "-preset", "ultrafast", tmp_path / "clip.mp4"], check=True)
    hyperframes = kit / "node/node_modules/.bin/hyperframes"
    hyperframes.parent.mkdir(parents=True)
    hyperframes.write_text(f'#!/bin/bash\nsleep "${{SLOW:-0}}"\n[ -z "${{BREAK:-}}" ] || {{ echo error; exit 1; }}\nwhile [ "$1" != -o ]; do shift; done\ncp "{tmp_path}/clip.mp4" "$2"\n')
    hyperframes.chmod(0o755)
    (broll / "research/render-plan.json").write_text(json.dumps({"packed_total": 2.0, "span": [0.0, 2.0], "window_html": []}))
    shutil.copy(broll / "research/render-plan.json", broll / "research/render-plan.test.json")
    (broll.parent / "final.mp4").write_bytes((tmp_path / "clip.mp4").read_bytes())
    for file in ("face.mp4", "pip.mp4"):
        shutil.copy(tmp_path / "clip.mp4", broll / "assets/video" / file)
    (broll / "index.html").touch()
    os.utime(broll / "index.html", (1, 1))
    return kit


def render(kit: Path, broll: Path, *args: str, **env: str) -> subprocess.Popen:
    return subprocess.Popen(["bash", kit / "render.sh", broll, *args], env={**os.environ, "PHANTOM_X264": "1", "HEAVY_ACTIVE": "test", **env}, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)


def last(broll: Path) -> dict:
    return json.loads((broll / "research/progress.json").read_text())


def watchers(broll: Path) -> str:
    return subprocess.run(["pgrep", "-f", f"progress.py {broll} --watch"], capture_output=True, text=True).stdout


def test_a_render_from_start_to_delivery(kit, broll):
    p = render(kit, broll, SLOW="5")
    for _ in range(200):
        if (broll / "research/progress.json").exists() and last(broll)["stage"] == "chrome":
            break
        time.sleep(0.05)
    now = last(broll)
    assert now["state"] == "running" and now["text"] == "Drawing the scenes" and time.time() - now["at"] < 5
    out = p.communicate(timeout=60)[0]
    assert p.returncode == 0 and "delivered:" in out, out
    assert last(broll)["state"] == "done" and last(broll)["share"] == 1 and not watchers(broll)
    assert (broll / "research/progress.txt").read_text() == "render done\n" and (broll.parent / "final-face.mp4").exists()


@pytest.mark.parametrize("env, stage", [({"BREAK": "1"}, "chrome"), ({"BAD_QC": "1"}, "qc")])
def test_a_render_that_stops_says_where(kit, broll, env, stage):
    p = render(kit, broll, **env)
    out = p.communicate(timeout=60)[0]
    assert p.returncode == 1, out
    assert last(broll)["state"] == "failed" and last(broll)["text"] == {"chrome": "Drawing the scenes", "qc": "Checking the finished video"}[stage]
    assert not watchers(broll) and not (broll.parent / "final-face.mp4").exists()
    assert (broll / "research/progress.txt").read_text() == f"render stopped at: {stage}\n"


def test_a_test_render(kit, broll):
    p = render(kit, broll, "--test", "0", "2")
    out = p.communicate(timeout=60)[0]
    assert p.returncode == 0, out
    assert last(broll)["state"] == "done" and last(broll)["test"] and not (broll.parent / "final-face.mp4").exists()


def test_a_killed_render_is_not_done(kit, broll):
    p = render(kit, broll, SLOW="3")
    for _ in range(200):
        if (broll / "research/progress.json").exists() and last(broll)["stage"] == "chrome":
            break
        time.sleep(0.05)
    p.terminate()   # render.sh itself; bash acts on it once the command in front returns
    p.communicate(timeout=60)
    assert p.returncode == 143 and last(broll)["state"] == "failed" and not watchers(broll)
    assert not (broll.parent / "final-face.mp4").exists()


def test_a_copy_that_fails_is_not_delivered(kit, broll, tmp_path):
    cp = tmp_path / "bin/cp"   # stands in for a full disk at the last step
    cp.parent.mkdir()
    cp.write_text(f'#!/bin/bash\n[[ "${{@: -1}}" != */final.tmp.mp4 ]] || exit 1\nexec {shutil.which("cp")} "$@"\n')
    cp.chmod(0o755)
    before = (broll.parent / "final.mp4").read_bytes()
    p = render(kit, broll, PATH=f"{cp.parent}:{os.environ['PATH']}")
    out = p.communicate(timeout=60)[0]
    assert p.returncode == 1 and "delivered:" not in out, out
    assert (broll.parent / "final.mp4").read_bytes() == before and not (broll.parent / "final-face.mp4").exists()
    assert last(broll)["state"] == "failed"


def test_a_render_refuses_face_files_of_another_edit(kit, broll):
    (broll / "research/source.stamp").write_text("1 1\n")
    p = render(kit, broll)
    out = p.communicate(timeout=60)[0]
    assert p.returncode == 1 and "re-run setup.sh" in out, out
    assert not (broll.parent / "final-face.mp4").exists()
