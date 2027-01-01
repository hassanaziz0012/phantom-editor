"""
The laptop and the PC (app/native/src/engine/peer.rs, previews.rs): two real engines on this computer with a line
between them that can be watched and cut. The laptop's projects folder is a link into the PC's, as it is for real
(over a network mount). No files are copied between them.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pytest

from tests.app_support import Machine, Wire, needs_engine, wait, write

pytestmark = needs_engine


class Pair:
    def __init__(self, tmp):
        self.wire = Wire()
        self.pc = Machine(tmp, "arch", "pc")
        self.wire.to = self.pc.port
        self.laptop = Machine(tmp, "hassan-laptop", "laptop", self.wire.url)
        self.laptop.projects.rmdir()
        self.mount()
        wait(lambda: self.link()["online"])

    def mount(self):
        self.laptop.projects.symlink_to(self.pc.projects)

    def unmount(self):
        """The PC is off: the link points at nothing."""
        self.laptop.projects.unlink()
        self.laptop.projects.symlink_to(self.pc.home / "not mounted")

    def down(self):
        self.wire.down()
        self.unmount()

    def up(self):
        self.laptop.projects.unlink()
        self.mount()
        self.wire.up = True
        self.laptop.ask("POST", "/api/refresh", {"what": "peer"})

    def link(self) -> dict:
        return self.laptop.get("/api/state")["machine"]["peer"]

    def settle(self):
        """The laptop has a copy of every page the window reads."""
        self.laptop.ask("POST", "/api/refresh", {"what": "peer"})
        ids = lambda: {p["id"] for p in self.pc.get("/api/projects")["projects"]}
        wait(lambda: all(any(c[1] == "/api/projects/" + quote(i, safe="") for c in self.wire.calls) for i in ids()) and self.laptop.ask("POST", "/api/refresh", {"what": "peer"}), 40)
        time.sleep(1)

    def stop(self):
        for machine in (self.laptop, self.pc):
            machine.stop()


@pytest.fixture
def pair(tmp_path):
    pair = Pair(tmp_path)
    yield pair
    pair.stop()


def test_a_recording_moves_to_another_disk(pair):
    """Filing a laptop recording into the PC's folder crosses file systems, so it is copied, then removed."""
    far = Path("/dev/shm") / f"phantom-test-{os.getpid()}"
    if not far.parent.is_dir() or far.parent.stat().st_dev == pair.laptop.projects.parent.stat().st_dev:
        pytest.skip("needs a second file system")
    raw = os.urandom(20 << 20)
    write(pair.pc.projects / "video/outline.md", "o")
    try:
        (far / "video").mkdir(parents=True)
        shutil.copy(pair.pc.projects / "video/outline.md", far / "video/outline.md")
        pair.laptop.projects.unlink()
        pair.laptop.projects.symlink_to(far)
        name = "2026-01-02 10-00-00.mp4"
        write(pair.laptop.projects.parent / name, raw)
        write(pair.laptop.projects.parent / "2026-01-02 10-00-00.txt", "0:10")
        assert pair.laptop.ask("POST", "/api/recordings/assign", {"file": name, "project": "video"})[0] == 200
        wait(lambda: not (pair.laptop.projects.parent / name).exists(), 30)
        assert (far / "video/raw.mp4").read_bytes() == raw and (far / "video/mistakes.txt").read_text() == "0:10"
        assert sorted(p.name for p in (far / "video").iterdir()) == ["mistakes.txt", "outline.md", "raw.mp4"]
        assert not (pair.laptop.projects.parent / "2026-01-02 10-00-00.txt").exists()
    finally:
        shutil.rmtree(far, ignore_errors=True)


def test_the_laptop_copies_no_files(pair):
    write(pair.pc.projects / "video/outline.md", "o")
    pair.settle()
    for path in ("/api/peer/manifest", "/api/peer/file?path=video/outline.md"):
        assert pair.pc.ask("GET", path)[0] == 404
    assert not any("manifest" in c[1] or "/api/peer/file" in c[1] for c in pair.wire.calls)
    assert [p.name for p in pair.pc.projects.iterdir()] == ["video"]


# ── The window on the laptop ─────────────────────────────────────────────────

def test_online_it_shows_the_pc_and_acts_there(pair):
    write(pair.pc.projects / "video/outline.md", "on the pc")
    write(pair.pc.projects / "video/final.mp4", b"0123456789")
    write(pair.pc.projects.parent / "2026-01-01 10-00-00.mp4", b"pc")
    write(pair.laptop.projects.parent / "2026-01-02 10-00-00.mp4", b"laptop")
    state = pair.laptop.get("/api/state")
    assert state["machine"]["name"] == "hassan-laptop" and state["machine"]["peer"]["online"] and state["settings"]["peer"]["role"] == "laptop"
    assert pair.pc.get("/api/state")["machine"]["peer"]["name"] == "hassan-laptop"
    job = {"type": "command", "argv": ["qc", "check"]}
    there = pair.laptop.ask("POST", "/api/jobs", job)[1]
    here = pair.laptop.ask("POST", "/api/jobs", {**job, "where": "local"})[1]
    assert (there["machine"], here["machine"]) == ("arch", "hassan-laptop")
    assert {there["id"], here["id"]} <= {j["id"] for j in pair.laptop.get("/api/jobs")["jobs"]}
    wait(lambda: pair.pc.ran() and pair.laptop.ran() and all(j["status"] == "done" for j in pair.laptop.get("/api/jobs")["jobs"]))
    for job in (there, here):
        assert pair.laptop.ask("DELETE", f"/api/jobs/{job['id']}")[0] == 200
    pair.laptop.ask("POST", "/api/projects/video/open", {"what": "folder"})   # that window opens here: the folder has to be here too
    assert not any("xdg-open" in line for line in pair.pc.ran())
    assert pair.laptop.ask("GET", "/media/video/final.mp4", headers={"Range": "bytes=2-5"}, raw=True) == (206, b"2345")
    found = pair.laptop.get("/api/recordings")["recordings"]
    assert sorted(r["file"] for r in found) == ["2026-01-01 10-00-00.mp4", "2026-01-02 10-00-00.mp4"]
    for name in ("2026-01-02 10-00-00.mp4", "2026-01-01 10-00-00.mp4"):
        project = "filed " + name[9]
        assert pair.laptop.ask("POST", "/api/projects", {"name": project})[0] == 200
        assert pair.laptop.ask("POST", "/api/recordings/assign", {"file": name, "project": project})[0] == 200
    assert (pair.pc.projects / "filed 2/raw.mp4").read_bytes() == b"laptop"
    assert (pair.pc.projects / "filed 1/raw.mp4").read_bytes() == b"pc"


def test_sorting_from_the_laptop(pair):
    """Today on the laptop counts the PC's recordings, and Sort lists and files those. With the PC off it says so."""
    names = [f"2026-01-01 10-0{i}-00.mp4" for i in range(6)]
    for i, name in enumerate(names):
        write(pair.pc.projects / f"video {i}/outline.md", "o")
        write(pair.pc.projects.parent / name, f"recording {i}")
    item = next(i for i in pair.laptop.get("/api/state")["today"] if i["kind"] == "recording_unsorted")
    assert item["title"] == "6 new recordings to sort" and item["action"]["route"] == "/videos/sort"
    found = pair.laptop.get("/api/recordings")
    assert len(found["recordings"]) == len(found["candidates"]) == 6
    for i, name in enumerate(names[:5]):
        assert pair.laptop.ask("POST", "/api/recordings/assign", {"file": name, "project": f"video {i}"})[0] == 200
        assert (pair.pc.projects / f"video {i}/raw.mp4").read_text() == f"recording {i}"
    pair.settle()
    pair.down()
    wait(lambda: not pair.link()["online"])
    item = next(i for i in pair.laptop.get("/api/state")["today"] if i["kind"] == "recording_unsorted")
    assert item["title"] == "1 new recording to sort" and pair.laptop.get("/api/recordings") == {"recordings": [], "candidates": []}
    assert pair.laptop.ask("POST", "/api/recordings/assign", {"file": names[5], "project": "video 5"}) == (503, {"error": "The PC is off. The video files are on its disk, so this waits until it's back."})
    assert (pair.pc.projects.parent / names[5]).read_text() == "recording 5"


def test_broll_renders_show_on_both_machines(pair):
    """A render writes its progress into the video's folder, wherever it runs, and the PC reads it."""
    for video in ("on the pc", "on the laptop"):
        write(pair.pc.projects / video / "outline.md", "x")
    pair.settle()
    for machine, video, text in ((pair.pc, "on the pc", "P"), (pair.laptop, "on the laptop", "L")):
        write(machine.projects / video / "broll/research/progress.json", json.dumps({"state": "running", "text": text, "share": 0.5, "left": 9, "at": time.time()}), 0)
    seen = lambda machine: {p["id"]: (p["render"] or {}).get("text") for p in machine.get("/api/projects")["projects"]}
    assert seen(pair.laptop) == seen(pair.pc) == {"on the pc": "P", "on the laptop": "L"}
    assert pair.laptop.get("/api/projects/on%20the%20pc")["render"]["text"] == "P"
    pair.down()
    assert set(seen(pair.laptop).values()) == {None}, "nobody knows how far the PC's are now"


def test_each_machine_answers_for_its_own_version(pair):
    write(pair.laptop.home / "data/update.json", json.dumps({"checked": time.time(), "found": {"version": "99.0.0", "notes": "", "published": ""}}))
    pair.laptop.stop()
    pair.laptop.start()
    wait(lambda: pair.link()["online"])
    for look in (lambda m: m.get("/api/update"), lambda m: m.get("/api/state")["machine"]["app"]):
        assert (look(pair.laptop)["next"] or {}).get("version") == "99.0.0" and look(pair.pc)["next"] is None
    assert not [c for c in pair.wire.calls if c[1] == "/api/update"]


def test_offline_shows_the_last_known_with_picks_made_since(pair):
    row = {"project": "video", "clip id": "c1", "decision": "", "status": "Candidate", "title": "A clip", "score": "90", "rank": "1"}
    (pair.pc.fake / "sheet.json").write_text(json.dumps({"shorts": [row], "ideas": []}))
    pair.pc.ask("POST", "/api/refresh", {"what": "sheets"})
    wait(lambda: pair.pc.get("/api/shorts")["clips"])
    write(pair.pc.projects / "video/outline.md", "first")
    write(pair.pc.projects / "video/final.mp4", b"0123456789")
    write(pair.pc.projects / "a b & c/outline.md", "never opened")
    wait(lambda: len(pair.pc.get("/api/projects")["projects"]) == 2)
    pair.settle()
    shutil.copy(next(p for p in (__import__("pathlib").Path(__file__).parent.parent).rglob("*.png")), pair.pc.projects / "video/late.png")
    picture = pair.laptop.ask("GET", "/thumb/video/late.png?w=64", raw=True)[1]
    pair.down()
    assert pair.laptop.get("/api/projects/video")["stale"] and not pair.link()["online"]
    video = pair.laptop.get("/api/projects/video")
    assert video["outline"] == "first" and video["final_file"]
    for method, path, body in (("PUT", "/api/projects/video/outline", {"text": "written on the train", "base_mtime": video["outline_mtime"]}), ("POST", "/api/projects", {"name": "new one"})):
        status, answer = pair.laptop.ask(method, path, body)
        assert status == 503 and "PC is off" in answer["error"]
    assert pair.laptop.ask("PATCH", "/api/shorts/video/c1", {"decision": "Selected"})[0] in (200, 404)
    assert pair.laptop.get("/api/projects/a%20b%20%26%20c")["stale"]
    assert pair.laptop.ask("GET", "/thumb/video/late.png?w=64", raw=True)[1] == picture
    assert pair.laptop.ask("GET", "/media/video/final.mp4")[0] == 503
    waiting = pair.laptop.ask("POST", "/api/jobs", {"type": "command", "argv": ["qc", "check"], "project": "video"})[1]
    assert waiting["status"] == "waiting_pc"
    assert "offline" in pair.laptop.ask("POST", "/api/jobs", {"type": "command", "argv": ["publish", "x", "hello"], "project": "video"})[1]["error"]
    time.sleep(1)
    assert not pair.pc.ran()
    pair.up()
    wait(lambda: pair.pc.ran(), 40)
    assert pair.pc.ran() == [f"{pair.pc.projects / 'video'}|qc check"] and not pair.laptop.ran()
    assert "stale" not in pair.laptop.get("/api/projects/video")


def test_his_own_idea_shows_on_both(pair):
    """One sheet that both machines read, as in real life."""
    shared = pair.pc.fake / "sheet.json"
    shared.write_text(json.dumps({"shorts": [], "ideas": [{"idea": "Old", "source": "", "decision": "", "reason": ""}]}))
    (pair.laptop.fake / "sheet.json").unlink()
    (pair.laptop.fake / "sheet.json").symlink_to(shared)
    look = lambda m: {i["idea"]: i["decision"] for i in m.get("/api/ideas")["ideas"]}
    add = lambda m, idea: m.ask("POST", "/api/ideas", {"idea": idea})
    rows = lambda: [(r["idea"], r["decision"]) for r in json.loads(shared.read_text())["ideas"]]
    pair.pc.ask("POST", "/api/refresh", {"what": "sheets"})
    wait(lambda: look(pair.pc) == {"Old": ""})
    assert add(pair.laptop, "From the laptop")[0] == 200 and add(pair.pc, "From the PC")[0] == 200
    assert look(pair.laptop) == look(pair.pc) == {"Old": "", "From the laptop": "", "From the PC": ""}
    wait(lambda: len(rows()) == 3 and not pair.pc.get("/api/ideas")["pending_writes"])
    pair.settle()
    pair.wire.down()
    # The PC is off: one that reaches the sheet from here, and one that doesn't
    wait(lambda: not pair.link()["online"])
    ids = [add(pair.laptop, "On the train")[1]["id"]]
    wait(lambda: len(rows()) == 4)
    (pair.laptop.fake / "sheet-down").touch()
    ids.append(add(pair.laptop, "In the tunnel")[1]["id"])
    assert pair.laptop.ask("PATCH", f"/api/ideas/{ids[1]}", {"decision": "Yes", "reason": "good"})[0] == 200
    want = {"Old": "", "From the laptop": "", "From the PC": "", "On the train": "", "In the tunnel": "Yes"}
    assert look(pair.laptop) == want and "In the tunnel" not in look(pair.pc)
    pair.wire.up = True
    pair.laptop.ask("POST", "/api/refresh", {"what": "peer"})
    wait(lambda: pair.link()["online"])
    assert set(look(pair.laptop)) == set(want), "never gone in between"
    wait(lambda: look(pair.pc) == want, 40)
    assert look(pair.laptop) == want
    (pair.laptop.fake / "sheet-down").unlink()
    wait(lambda: len(rows()) == 5 and not pair.pc.get("/api/ideas")["pending_writes"])
    time.sleep(3)
    assert sorted(rows()) == sorted(want.items()), "each once"


def test_a_waiting_job_runs_once(pair):
    write(pair.pc.projects / "video/outline.md", "x")
    pair.settle()
    pair.down()
    pair.laptop.get("/api/state")
    job = {"type": "command", "argv": ["qc", "check"], "project": "video"}
    assert pair.laptop.ask("POST", "/api/jobs", job)[1]["status"] == "waiting_pc"
    refused = pair.laptop.ask("POST", "/api/jobs", {**job, "argv": ["projects", "process", "--raw", "raw.mp4"]})[1]
    assert refused["status"] == "waiting_pc"
    lost = []

    def lose(method, path, body):   # the PC did it, but its answer never came back
        if path == "/api/peer/run" and len(lost) < 2:
            lost.append(json.loads(body)["key"])
            return "after"

    pair.wire.on = lose
    pair.up()
    for _ in range(4):
        pair.laptop.ask("POST", "/api/refresh", {"what": "peer"})
        time.sleep(1.5)
    wait(lambda: not any(j["status"] == "waiting_pc" for j in pair.laptop.get("/api/jobs")["jobs"]), 60)
    assert len(lost) == 2 and [line.split("|")[1] for line in pair.pc.ran()].count("qc check") == 1


def test_the_pc_goes_away_mid_request(pair):
    write(pair.pc.projects / "video/outline.md", "x")
    pair.settle()
    pair.wire.on = lambda method, path, body: "after" if method == "POST" and path == "/api/projects" else None
    status, answer = pair.laptop.ask("POST", "/api/projects", {"name": "Made once"})
    assert status == 502 and "Check" in answer["error"]
    assert (pair.pc.projects / "Made once").is_dir()
    pair.wire.on = lambda method, path, body: "before"
    assert pair.laptop.get("/api/shorts") is not None


def test_previews(pair):
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    for rel, size in (("video/final.mp4", "1920x1080"), ("video/final-face.mp4", "1280x720"), ("video/shorts/c1/short.mp4", "1080x1920")):
        file = pair.pc.projects / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30", "-f", "lavfi", "-i", "sine", "-t", "1",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", file], check=True)
        os.utime(file, (time.time() - 3600,) * 2)
    before = sorted(pair.pc.projects.rglob("*"))
    rows = [{"project": "video", "clip id": "c2", "decision": "", "status": "Candidate", "source times": "00:00.5-00:00.9, 00:00.0-00:00.4"}]
    (pair.pc.fake / "sheet.json").write_text(json.dumps({"shorts": rows, "ideas": []}))
    pair.pc.ask("POST", "/api/refresh", {"what": "sheets"})
    pick = lambda m: (m.get("/api/shorts")["clips"] or [{"preview": None}])[0]
    wait(lambda: pick(pair.pc)["preview"], 40)
    cut = next((pair.pc.home / "cache/picks").glob("*.mp4")).read_bytes()
    assert pair.laptop.ask("GET", pick(pair.laptop)["preview"], raw=True) == (200, cut)
    made = pair.pc.home / "cache" / "previews"
    wait(lambda: len(list(made.glob("*.json"))) == 2 and not list(made.glob("*.part")), 90)   # one every 20 seconds
    assert sorted(p for p in pair.pc.projects.rglob("*") if p.name != ".phantom-sync") == before, "nothing is written into a project"
    assert not list((pair.laptop.home / "cache/picks").iterdir()), "the laptop cuts nothing itself"
    pair.laptop.stop()
    pair.laptop.start()   # it looks 20 seconds after it starts, and then every five minutes
    here = pair.laptop.home / "cache" / "previews"
    wait(lambda: len(list(here.glob("*.mp4"))) == 3, 60)
    sizes = {subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height", "-of", "csv=p=0", f],
                            capture_output=True, text=True).stdout.strip() for f in here.glob("*.mp4")}
    assert sizes == {"960,540", "540,960", "1280,720"}
    pair.settle()
    pair.down()
    status, data = pair.laptop.ask("GET", "/media/video/final.mp4", headers={"Range": "bytes=0-99"}, raw=True)
    assert status == 206 and len(data) == 100
    assert pair.laptop.ask("GET", pick(pair.laptop)["preview"], raw=True) == (200, cut), "a pick's own file came along"
    copy = {json.loads(f.read_text())["rel"]: f.with_suffix(".mp4") for f in here.glob("*.json")}
    copy["pick/video/c2"].unlink()
    clip = pick(pair.laptop)
    assert clip["preview"] is None and clip["source_media"].startswith("/media/video/final-face.mp4")
    assert pair.laptop.ask("GET", clip["source_media"], raw=True) == (200, copy["video/final.mp4"].read_bytes()), "without it, the finished video's preview"


# ── ssh ──────────────────────────────────────────────────────────────────────

FAKE_SSH = """#!{python}
# Stands in for ssh -N -L: forwards the local port to the "PC" on this computer
import os, socket, sys, threading
spec = sys.argv[sys.argv.index("-L") + 1].split(":")
open(os.environ["FAKE"] + "/ssh.txt", "a").write(str(os.getpid()) + " " + " ".join(sys.argv[1:]) + "\\n")
server = socket.create_server((spec[0], int(spec[1])))
def pipe(a, b):
    try:
        while data := a.recv(65536): b.sendall(data.replace(b"Host: 127.0.0.1:8765", b"Host: 127.0.0.1:{port}"))
    except OSError: pass
    for s in (a, b):
        try: s.shutdown(socket.SHUT_RDWR)
        except OSError: pass
while True:
    client, _ = server.accept()
    try: upstream = socket.create_connection(("127.0.0.1", {port}))
    except OSError: client.close(); continue
    for pair in ((client, upstream), (upstream, client)): threading.Thread(target=pipe, args=pair, daemon=True).start()
"""


def test_the_tunnel(tmp_path):
    pc = Machine(tmp_path, "arch")
    ssh = write(tmp_path / "bin/ssh", FAKE_SSH.format(python=sys.executable, port=pc.port))
    ssh.chmod(0o755)
    old, os.environ["PATH"] = os.environ["PATH"], f"{ssh.parent}:{os.environ['PATH']}"
    try:
        laptop = Machine(tmp_path, "hassan-laptop", "laptop")
    finally:
        os.environ["PATH"] = old
    write(pc.projects / "video/outline.md", "from the pc")
    tunnels = lambda: (laptop.fake / "ssh.txt").read_text().splitlines() if (laptop.fake / "ssh.txt").exists() else []
    alive = lambda pid: os.path.exists(f"/proc/{pid}") and "Z" not in open(f"/proc/{pid}/stat").read().split(")")[1][:3]
    try:
        wait(lambda: laptop.get("/api/state")["machine"]["peer"]["online"], 40)
        for option in ("BatchMode=yes", "ConnectTimeout=8", "ServerAliveInterval=15", "ExitOnForwardFailure=yes", ":127.0.0.1:8765", "-- arch"):
            assert option in tunnels()[0]
        laptop.ask("POST", "/api/refresh", {"what": "peer"})
        wait(lambda: any(p["id"] == "video" for p in laptop.get("/api/projects")["projects"]))
        first = int(tunnels()[0].split()[0])
        os.kill(first, 9)
        laptop.ask("POST", "/api/refresh", {"what": "peer"})
        wait(lambda: len(tunnels()) > 1 and laptop.get("/api/state")["machine"]["peer"]["online"], 40)
        second = int(tunnels()[-1].split()[0])
        laptop.stop("kill")
        wait(lambda: not alive(second))   # it dies with the engine
    finally:
        laptop.stop()
        pc.stop()


def test_the_laptop_shows_and_sets_what_the_pc_deletes(pair):
    write(pair.pc.home / "data/finished.json", json.dumps({"deleted": [{"name": "Old", "size": 9}]}))
    write(pair.pc.projects / "Done/outline.md", "# Hook\n\nHello\n")
    wait(lambda: pair.laptop.get("/api/projects")["projects"])
    assert pair.laptop.get("/api/storage")["freed"] == 9
    assert pair.laptop.ask("PATCH", "/api/storage", {"on": True})[0] == 200
    assert pair.pc.get("/api/storage")["on"] and not json.loads((pair.laptop.home / "config/app.json").read_text()).get("storage", {}).get("delete_finished")
    assert pair.laptop.ask("POST", "/api/projects/Done/keep", {"keep": True})[0] == 200
    assert (pair.pc.projects / "Done/.phantom-keep").exists() and [k["id"] for k in pair.laptop.get("/api/storage")["kept"]] == ["Done"]
    pair.down()
    wait(lambda: not pair.link()["online"])
    assert pair.laptop.get("/api/storage")["freed"] == 9
    for call in (("PATCH", "/api/storage", {"on": False}), ("POST", "/api/projects/Done/keep", {"keep": False})):
        status, answer = pair.laptop.ask(*call)
        assert status in (409, 503) and "PC is off" in answer["error"]
