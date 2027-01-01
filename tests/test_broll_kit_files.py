"""The B-roll kit must not work from files that no longer match: the face and sound of an older edit, a plan its video
wasn't rendered from, a Short's old cut, or a picture shared with the long video. And its scripts run under heavy.sh."""

import asyncio
import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
KIT = REPO / "broll_kit"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("HEAVY_")}


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def film(path: Path, seconds: float):
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=160x90:r=30:d={seconds}", "-f", "lavfi", "-i", f"sine=d={seconds}",
           "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-c:a", "aac", "-shortest", path)


def seconds(path: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                capture_output=True, text=True, check=True).stdout)


def load(path: Path, name: str):
    sys.path.insert(0, str(KIT / "scripts"))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def script(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + text + "\n")
    path.chmod(0o755)


@pytest.fixture
def kit(tmp_path) -> Path:
    """A copy of the kit (no node_modules: a stand-in for HyperFrames)."""
    kit = tmp_path / "kit"
    shutil.copytree(KIT, kit, ignore=shutil.ignore_patterns("node_modules", "__pycache__"))
    script(kit / "node/node_modules/.bin/hyperframes", "exit 0")
    return kit


# ── setup.sh ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_setup_remakes_the_media_after_a_new_edit(kit, tmp_path):
    project, music = tmp_path / "Some [video] $1", tmp_path / "music"
    (project / "broll").mkdir(parents=True)
    music.mkdir()
    (project / "broll/index.html").touch()
    (project / "trimmed-1word.srt").write_text("1\n00:00:00,100 --> 00:00:00,500\nhello\n")
    ffmpeg("-f", "lavfi", "-i", "sine=d=8", music / "one.mp3")
    ffmpeg("-f", "lavfi", "-i", "sine=f=900:d=9", music / "two.mp3")
    made = [project / "broll/assets" / f for f in ("video/face.mp4", "video/pip.mp4", "audio/voice.m4a", "audio/bgm.m4a")]

    def setup(*track):
        r = subprocess.run(["bash", kit / "setup.sh", project, *track], capture_output=True, text=True, timeout=120,
                           env={**ENV, "HEAVY_ACTIVE": "test", "BGM_DIR": str(music), "PHANTOM_X264": "1"})
        assert r.returncode == 0, r.stdout + r.stderr
        return [p.stat().st_mtime_ns for p in made]

    film(project / "final.mp4", 2)
    first = setup("one.mp3")
    assert setup() == first   # nothing changed: nothing is made again
    again = setup("two.mp3")   # a named track is used, the rest stays
    assert again[:3] == first[:3] and again[3] != first[3]
    assert json.loads((project / "bgm.json").read_text())["track"] == "two.mp3"

    film(project / "final.mp4", 4)
    assert all(a != b for a, b in zip(setup(), again))
    assert all(seconds(p) > 3.5 for p in made)

    # a build from before the stamp: a video newer than its files is a new edit
    (project / "broll/research/source.stamp").unlink()
    film(project / "final.mp4", 2)
    setup()
    assert seconds(made[0]) < 2.5


# ── a Short's render ────────────────────────────────────────────────────────────────────────────────────────────────────

def short(kit: Path, tmp_path: Path, kind: str) -> Path:
    b = tmp_path / "project/shorts/b1-x/broll"
    (b / "scripts").mkdir(parents=True)
    (b / "research").mkdir()
    (b.parent / "meta.json").write_text('{"id": "b1"}')
    (b / "research/short.json").write_text(json.dumps({"project": str(tmp_path / "project")}))
    plan = {"beats": [[0, 1, kind]], "windows": [[0, 1, 0]], "packed_total": 1.0, "total": 1.0, "audio": {}}
    (b / "scripts/build.py").write_text(f"open('research/render-plan.json', 'w').write({json.dumps(plan)!r}); print('built')\n")
    (b / "scripts/scenes.py").write_text("# one\n")
    (kit / "shorts/fx.py").write_text("open('renders/fx.m4a', 'w').write('fx')\n")
    (kit / "heavy.sh").write_text('HEAVY_ACTIVE=test exec "$@"\n')
    ffmpeg("-f", "lavfi", "-i", "color=s=1080x1920:r=30:d=1", "-c:v", "libx264", "-preset", "ultrafast", tmp_path / "clip.mp4")
    # while it draws, a check rewrites the plan and someone edits a scene
    script(kit / "node/node_modules/.bin/hyperframes", f'''while [ "$1" != -o ]; do shift; done
[ -z "${{EDIT:-}}" ] || {{ echo '{{"beats": []}}' > research/render-plan.json; echo "# two" >> scripts/scenes.py; }}
cp "{tmp_path}/clip.mp4" "$2"''')
    return b


def test_a_short_keeps_the_plan_it_was_rendered_from(kit, tmp_path):
    b = short(kit, tmp_path, "stacked")
    r = subprocess.run(["bash", kit / "shorts/render.sh", b], env={**ENV, "EDIT": "1", "PHANTOM_X264": "1"},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads((b / "renders/render-plan.rendered.json").read_text())["beats"] == [[0, 1, "stacked"]]
    assert (b / "renders/broll.mp4").is_file() and not list((b / "renders").glob("*.part*"))
    now = subprocess.run(["bash", kit / "shorts/inputs-hash.sh"], cwd=b, capture_output=True, text=True).stdout
    assert (b / "renders/.inputs-hash").read_text() != now   # the edit is not in this render


def finish(kit: Path, b: Path, **env):
    return subprocess.run(["bash", kit / "shorts/finish.sh", b], env={**ENV, "PHANTOM_X264": "1", **env},
                          capture_output=True, text=True, timeout=60)


def test_finish_asks_for_another_run_after_an_edit_mid_render(kit, tmp_path):
    r = finish(kit, short(kit, tmp_path, "stacked"), EDIT="1")
    assert r.returncode == 3 and "CHANGED" in r.stdout, r.stdout + r.stderr


def test_a_short_with_no_broll_is_not_a_failed_render(kit, tmp_path):
    b = short(kit, tmp_path, "face")
    for _ in range(2):
        r = finish(kit, b)
        assert r.returncode == 4 and "NO B-ROLL" in r.stdout and "FAILED" not in r.stdout, r.stdout + r.stderr


def test_a_short_cut_again_gets_new_voice_and_music(tmp_path, monkeypatch):
    setup = load(KIT / "shorts/setup.py", "shorts_setup")
    monkeypatch.setattr(setup, "ensure_node", lambda: None)
    project = tmp_path / "project"
    clip = project / "shorts/b1-x"
    (clip / "broll/research").mkdir(parents=True)
    (project / "broll/assets/audio").mkdir(parents=True)
    (clip / "broll/index.html").touch()
    film(project / "final.mp4", 8)
    ffmpeg("-f", "lavfi", "-i", "sine=d=10", project / "broll/assets/audio/bgm.m4a")
    (project / "trimmed-1word.srt").write_text("1\n00:00:00,100 --> 00:00:00,500\nhello\n")
    audio = [clip / "broll/assets/audio" / f for f in ("voice.m4a", "bgm.m4a")]
    for segments in ([[0, 2]], [[0, 5]]):
        (clip / "meta.json").write_text(json.dumps({"id": "b1", "segments": segments, "title": "t", "hook": "h"}))
        setup.setup(str(project), str(clip))
        assert all(seconds(p) == pytest.approx(segments[0][1], abs=0.7) for p in audio)


# ── files shared and left over ──────────────────────────────────────────────────────────────────────────────────────────

def test_pruning_old_cache_gets_past_a_leftover_folder(tmp_path, monkeypatch):
    wincache = load(KIT / "scripts/plumbing/wincache.py", "kit_wincache")
    monkeypatch.setattr(wincache, "ROOT", str(tmp_path))
    monkeypatch.setattr(wincache, "windows", lambda: [])
    old = time.time() - 30 * 86400
    (tmp_path / "renders/win/work-abc").mkdir(parents=True)
    (tmp_path / "renders/win/work-abc/frame.jpg").touch()
    (tmp_path / "renders/win/old.mp4").touch()
    for p in (tmp_path / "renders/win").iterdir():
        os.utime(p, (old, old))
    wincache.prune()
    assert not list((tmp_path / "renders/win").iterdir())


def shared(tmp_path: Path, name: str) -> tuple[Path, Path]:
    """A long video's asset and a Short's hard link to it."""
    long, short_ = tmp_path / "long" / name, tmp_path / "short" / name
    long.parent.mkdir()
    short_.parent.mkdir()
    long.write_bytes(b"old")
    os.link(long, short_)
    return long, short_


def test_a_new_screenshot_leaves_the_long_videos_copy(tmp_path):
    shoot = load(KIT / "scripts/plumbing/shoot.py", "kit_shoot")
    long, short_ = shared(tmp_path, "page.png")

    class Page:
        async def screenshot(self, path):
            Path(path).write_bytes(b"new")

    asyncio.run(shoot.screenshot(Page(), str(short_)))
    assert short_.read_bytes() == b"new" and long.read_bytes() == b"old"


def test_a_new_recording_leaves_the_long_videos_copy(tmp_path, monkeypatch):
    record = load(KIT / "scripts/plumbing/record.py", "kit_record")
    long, short_ = shared(tmp_path, "it's.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=s=64x64:d=1", "-frames:v", "1", tmp_path / "frame.jpg")
    frame = base64.b64encode((tmp_path / "frame.jpg").read_bytes()).decode()

    class Fake:
        """Playwright, as far as record() needs it: one screencast frame, and every call succeeds."""
        chromium = property(lambda self: self)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        def on(self, event, handler):
            self.handler = handler

        async def send(self, method, params=None):
            if method == "Page.startScreencast":
                self.handler({"data": frame, "metadata": {"timestamp": time.time()}, "sessionId": 1})

        async def wait_for_timeout(self, ms):
            await asyncio.sleep(ms / 1000)

        def __getattr__(self, name):
            async def call(*a, **kw):
                return self
            return call

    monkeypatch.setattr(record, "async_playwright", Fake)
    monkeypatch.setattr(record, "chrome_path", lambda pw: "")
    asyncio.run(record.main(str(short_), "https://example.com", [["wait", 0.2]], 64, 64, 30))
    assert seconds(short_) > 0.1 and long.read_bytes() == b"old"
    assert list(short_.parent.iterdir()) == [short_]   # the frames are gone


# ── heavy.sh ────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["setup.sh", "render.sh", "snap.sh", "shorts/render.sh"])
def test_render_scripts_start_themselves_under_heavy(kit, tmp_path, name):
    (kit / "heavy.sh").write_text('printf "%s\\n" "$@"; exit 7\n')
    (tmp_path / "project/broll").mkdir(parents=True)
    target = tmp_path / "project" if name == "setup.sh" else tmp_path / "project/broll"
    r = subprocess.run(["bash", kit / name, target, "x"], env=ENV, capture_output=True, text=True, timeout=30)
    assert r.returncode == 7, r.stdout + r.stderr
    assert r.stdout.split("\n")[:3] == ["bash", str(kit / name), str(target)]


def test_heavy_inside_heavy_does_not_wait_for_its_own_lock(tmp_path):
    heavy = str(KIT / "heavy.sh")
    r = subprocess.run(["bash", heavy, "bash", heavy, "sh", "-c", "echo $HEAVY_ACTIVE"], capture_output=True, text=True,
                       timeout=30, env={**ENV, "HEAVY_LOCK": str(tmp_path / "lock")})
    assert r.returncode == 0 and r.stdout == "locked\n", r.stderr
