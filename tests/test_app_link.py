"""
The laptop and the PC (app/native/src/engine/peer.rs, sync.rs, previews.rs): two real engines on this computer with a line
between them that can be watched and cut. Nothing is lost, whatever happens.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from urllib.parse import quote

import pytest

from tests.app_support import CONFLICT, Machine, Wire, needs_engine, wait, write

pytestmark = needs_engine


class Pair:
    def __init__(self, tmp):
        self.wire = Wire()
        self.pc = Machine(tmp, "arch", "pc")
        self.wire.to = self.pc.port
        self.laptop = Machine(tmp, "hassan-laptop", "laptop", self.wire.url)
        wait(lambda: self.link()["online"] and self.link()["last_sync"] and not self.link()["syncing"])

    def link(self) -> dict:
        return self.laptop.get("/api/state")["machine"]["peer"]

    def sync(self) -> dict:
        """One whole round, and how it went."""
        state = self.laptop.home / "data" / "sync-state.json"
        for _ in range(2):   # one that was already going may have looked before the change
            asked = len([c for c in self.wire.calls if c[1] == "/api/peer/manifest"])
            self.laptop.ask("POST", "/api/refresh", {"what": "sync"})
            wait(lambda: len([c for c in self.wire.calls if c[1] == "/api/peer/manifest"]) > asked)
            wait(lambda: not self.link()["syncing"])
        return json.loads(state.read_text())

    def stop(self):
        for machine in (self.laptop, self.pc):
            machine.stop()

    def everywhere(self) -> set:
        """Every content that exists somewhere, backups included."""
        return {p.read_bytes() for m in (self.laptop, self.pc) for r in (m.projects, m.home / "data" / "sync-backups") for p in r.rglob("*") if p.is_file()}

    def peer(self, method: str, path: str, body: bytes = b""):
        return self.pc.ask(method, path, body if method != "GET" else None)


@pytest.fixture
def pair(tmp_path):
    pair = Pair(tmp_path)
    yield pair
    pair.stop()


# laptop, pc, laptop ends, pc ends, conflict on
MATRIX = [("same", "same", "base", "base", None), ("changed", "same", "L", "L", None), ("same", "changed", "P", "P", None),
          ("changed", "changed", "L", "L", "pc"), ("changed", "newer", "P", "P", "laptop"), ("deleted", "same", None, "base", None),
          ("same", "deleted", "base", None, None), ("deleted", "changed", None, "P", None), ("changed", "deleted", "L", None, None),
          ("deleted", "deleted", None, None, None), ("new", "none", "L", "L", None), ("none", "new", "P", "P", None),
          ("new", "new", "L", "L", "pc"), ("emptied", "same", "", "", None)]


def test_what_happens_to_a_file(pair):
    for on_laptop, on_pc, *_ in MATRIX:
        project = f"{on_laptop} {on_pc}"
        write(pair.pc.projects / project / "metadata.json", "{}")
        if "new" not in (on_laptop, on_pc):
            write(pair.pc.projects / project / "outline.md", "base")
    pair.sync()
    for on_laptop, on_pc, *_ in MATRIX:
        for machine, what, text, age in ((pair.laptop, on_laptop, "L", 100), (pair.pc, on_pc, "P", 200)):
            file = machine.projects / f"{on_laptop} {on_pc}" / "outline.md"
            if what in ("changed", "new", "newer", "emptied"):
                write(file, "" if what == "emptied" else text, 50 if what == "newer" else age)
            elif what == "deleted":
                file.unlink()
    for _ in range(3):   # settles and stays settled
        state = pair.sync()
    deleted = [d["path"] for d in state["deleted"]]
    for on_laptop, on_pc, laptop_ends, pc_ends, conflict in MATRIX:
        rel = f"{on_laptop} {on_pc}/outline.md"
        for machine, ends, side in ((pair.laptop, laptop_ends, "laptop"), (pair.pc, pc_ends, "pc")):
            file = machine.projects / rel
            assert (file.read_text() if file.exists() else None) == ends, rel
            lost = [(k, v) for k, v in machine.conflicts().items() if k.startswith(rel)]
            assert bool(lost) is (conflict == side), rel
            if lost:   # the losing version, named after the machine it came from
                assert lost[0][1] == (b"P" if side == "pc" else b"L") and f".conflict-{machine.name}-" in lost[0][0]
        assert (rel in deleted) is ((on_laptop == "deleted") != (on_pc == "deleted")), rel
    assert b"base" in pair.everywhere(), "a replaced file is kept in the backups"
    assert pair.link()["conflicts"] == 3 and len(pair.link()["conflict_files"]) == 3
    for machine in (pair.laptop, pair.pc):
        for name in machine.conflicts():
            (machine.projects / name).unlink()
    assert pair.sync()["conflicts"] == []


def test_projects_removed_or_new(pair):
    for name in ("gone here", "gone there", "gone", "reused", "stays"):
        write(pair.pc.projects / name / "outline.md", f"old {name}")
    pair.sync()
    for machine, names in ((pair.laptop, ("gone here", "gone", "reused")), (pair.pc, ("gone there", "gone"))):
        for name in names:
            shutil.rmtree(machine.projects / name)
    (pair.laptop.projects / "fresh here").mkdir()
    (pair.pc.projects / "fresh there").mkdir()
    for _ in range(3):
        state = pair.sync()
    here, there = ({p.name for p in m.projects.iterdir() if p.is_dir()} for m in (pair.laptop, pair.pc))
    assert here == {"gone there", "stays", "fresh here", "fresh there"} and there == {"gone here", "reused", "stays", "fresh here", "fresh there"}
    assert {(d["path"], d["on"]) for d in state["deleted"]} == {("gone here", "laptop"), ("reused", "laptop"), ("gone there", "pc")}
    write(pair.laptop.projects / "reused/outline.md", "a fresh template", 100)   # an old name used again overwrites nothing
    pair.sync()
    assert {b"a fresh template", b"old reused"} <= {v for k, v in pair.pc.tree().items() if k.startswith("reused/")}


@pytest.mark.parametrize("side", ["laptop", "pc"])
def test_a_folder_that_is_not_there_stops_everything(pair, side):
    write(pair.pc.projects / "video/outline.md", "base")
    pair.sync()
    root = getattr(pair, side).projects
    away = root.with_name("away")
    for how in ("missing", "empty mount point", "another disk"):
        root.rename(away)
        if how != "missing":
            root.mkdir()
        if how == "another disk":
            write(root / "something/outline.md", "else")
        before = pair.laptop.tree(), pair.pc.tree()
        pair.sync()
        assert "projects folder" in pair.link()["problem"], how
        assert (pair.laptop.tree(), pair.pc.tree()) == before
        shutil.rmtree(root, ignore_errors=True)
        away.rename(root)
        assert not pair.sync()["deleted"] and not pair.link()["problem"]


def test_a_new_laptop_and_a_damaged_state(pair):
    write(pair.pc.projects / "video/outline.md", "pc", 200)
    write(pair.laptop.projects / "video/outline.md", "laptop", 100)
    write(pair.laptop.projects / "mine/outline.md", "mine")
    write(pair.pc.projects / "theirs/shorts/plan.json", "[]")
    pair.sync()
    for machine in (pair.laptop, pair.pc):
        assert machine.tree().keys() >= {"mine/outline.md", "theirs/shorts/plan.json"}
    assert set(pair.pc.conflicts().values()) == {b"pc"}
    pair.laptop.stop("kill")
    (pair.laptop.home / "data/sync-state.json").write_text("{broken")
    write(pair.laptop.projects / "mine/outline.md", "changed", 100)
    pair.laptop.start()
    wait(lambda: pair.link()["online"])
    pair.sync()
    assert b"mine" in pair.pc.conflicts().values(), "with no memory of the last sync nothing is overwritten"


ODD = ["Ünïcode 🎬/outline.md", "a b & c=d?e#f%20/thumb nail+1.png", "new\nline/notes.txt", "-rf/outline.md", "p/café.md", "p/cafe\u0301.md",
       "x" * 200 + "/" + "y" * 240 + ".md"]


def test_names(pair, tmp_path):
    keep = ["p/outline.md", "p/metadata.json", "p/cuts.txt", "p/thumbnail.png", "p/shorts/a/words.json"]
    skip = ["p/final.mp4", "p/raw-audio.wav", "p/.env", "p/.cache/x", "p/node_modules/a.js", "p/broll/scene.html", "p/x.part", "p/x.tmp",
            "p/outline.md.conflict-arch-20260101-101010", "loose.txt"]
    for rel in keep + skip + ODD:
        write(pair.pc.projects / rel, rel)
    write(pair.pc.projects / "p/huge.png", b"0" * (20 * 1024 * 1024 + 1))
    secret = write(tmp_path / "outside/secret.txt", "secret")
    (pair.pc.projects / "p/link.txt").symlink_to(secret)
    (pair.pc.projects / "p/sub").symlink_to(secret.parent)
    (pair.pc.projects / "linked").symlink_to(secret.parent)
    pair.sync()
    assert sorted(pair.laptop.tree()) == sorted(keep + ODD)
    for rel in ODD:
        write(pair.laptop.projects / rel, "L", 100)
        write(pair.pc.projects / rel, "P", 50)
    for rel in ("p/sub/new.txt", "linked/new.txt", "p/link.txt"):
        write(pair.laptop.projects / rel, "mine")
    pair.sync()
    for rel in ODD:
        assert (pair.laptop.projects / rel).read_text() == "P"
    assert list(pair.laptop.conflicts().values()) == [b"L"] * len(ODD)
    assert [p.name for p in secret.parent.iterdir()] == ["secret.txt"] and secret.read_text() == "secret"


def test_the_pc_refuses_what_it_should(pair):
    write(pair.pc.projects / "video/outline.md", "base")
    write(pair.pc.projects / "p/x.md", "x")
    digest = hashlib.sha256(b"x").hexdigest()
    before = pair.pc.tree(), sorted(pair.pc.projects.parent.iterdir())
    for rel in ("../x", "p/../../x", "/etc/passwd", "p//x", "p/./x", "p", "", ".hidden/x", "p/.ssh", "p/a\0b", "p\\..\\x", "p/final.mp4", "p/node_modules/x"):
        assert pair.peer("PUT", f"/api/peer/file?path={quote(rel, safe='')}&hash={digest}&expected=&new_project=1", b"x")[0] == 400, rel
        assert pair.peer("GET", f"/api/peer/file?path={quote(rel, safe='')}")[0] == 400, rel
    for name in ("..", ".x", "a/b", ""):
        assert pair.peer("PUT", f"/api/peer/mkdir?name={quote(name, safe='')}")[0] == 400
    for expected in ("", "0" * 64):   # it isn't the file the sync saw
        assert pair.peer("PUT", f"/api/peer/file?path=video/outline.md&hash={digest}&expected={expected}", b"x")[0] == 409
    assert pair.peer("PUT", f"/api/peer/file?path=video/new.md&hash={digest}&expected=", b"y")[0] == 400, "damaged"
    assert pair.peer("PUT", f"/api/peer/file?path=removed/x.md&hash={digest}&expected=", b"x")[0] == 409, "that project was removed"
    for method, path in (("POST", "/api/settings"), ("PATCH", "/api/peer/run"), ("GET", "/api/jobs")):
        assert pair.pc.ask("POST", "/api/peer/run", {"key": "k", "method": method, "path": path})[0] == 400
    assert (pair.pc.tree(), sorted(pair.pc.projects.parent.iterdir())) == before


def test_changes_while_syncing(pair):
    for project in ("video", "cleaned"):
        write(pair.pc.projects / project / "outline.md", "base")
    pair.sync()
    write(pair.laptop.projects / "video/outline.md", "L", 100)
    write(pair.laptop.projects / "cleaned/outline.md", "L", 100)
    write(pair.laptop.projects / "video/half.txt", "half", 2)

    def edit(method, path, body):
        if method == "PUT" and "cleaned" in path:
            shutil.rmtree(pair.pc.projects / "cleaned", ignore_errors=True)
        elif method == "PUT":
            write(pair.pc.projects / "video/outline.md", "edited on the PC just now", 0)

    pair.wire.on = edit
    state = pair.sync()
    assert (pair.pc.projects / "video/outline.md").read_text() == "edited on the PC just now"
    assert not (pair.pc.projects / "video/half.txt").exists(), "still being written"
    assert not (pair.pc.projects / "cleaned").exists() and state["deleted"]
    pair.wire.on = None
    write(pair.pc.projects / "video/outline.md", "edited on the PC just now", 20)
    pair.sync()
    assert (pair.laptop.projects / "video/outline.md").read_text().startswith("edited")
    assert b"L" in pair.laptop.conflicts().values()


@pytest.mark.parametrize("cut", ["before", "after", "half"])
def test_the_line_is_cut_mid_way(pair, cut):
    for name in ("up", "down"):
        write(pair.pc.projects / name / "outline.md", "base")
    pair.sync()
    long = "a much longer new version " * 9000
    write(pair.laptop.projects / "up/outline.md", long, 100)
    write(pair.pc.projects / "down/outline.md", long, 100)
    pair.wire.on = lambda method, path, body: cut if path.startswith("/api/peer/file") else None
    pair.laptop.ask("POST", "/api/refresh", {"what": "sync"})
    wait(lambda: any("/api/peer/file" in c[1] for c in pair.wire.calls))
    time.sleep(1)
    for machine in (pair.laptop, pair.pc):
        assert {v for k, v in machine.tree().items()} <= {b"base", long.encode()}, "no half files"
    pair.laptop.stop("kill")   # and the laptop dies before it could note anything
    pair.wire.on = None
    pair.laptop.start()
    wait(lambda: pair.link()["online"])
    pair.sync()
    assert pair.laptop.tree() == pair.pc.tree() == {"up/outline.md": long.encode(), "down/outline.md": long.encode()}


def test_recordings_go_to_the_pc(pair):
    raw = os.urandom(20 << 20)
    write(pair.pc.projects / "video/outline.md", "o")
    write(pair.pc.projects / "other/raw.mp4", b"the PC's own take")
    pair.sync()
    write(pair.laptop.projects / "video/raw.mp4", raw, 20)   # still recording
    write(pair.laptop.projects / "other/raw.mp4", raw)
    pair.sync()
    pieces = lambda: [c[1] for c in pair.wire.calls if c[0] == "PUT" and "raw=1" in c[1]]
    assert not pieces() and (pair.pc.projects / "other/raw.mp4").read_bytes() == b"the PC's own take"
    write(pair.laptop.projects / "video/raw.mp4", raw)
    write(pair.laptop.projects / "video/mistakes.txt", "0:10", 2)
    pair.sync()
    assert not pieces(), "the PC would edit it without the list of mistakes"
    write(pair.laptop.projects / "video/mistakes.txt", "0:10")
    pair.wire.on = lambda method, path, body: "before" if "offset=8388608" in path else None
    pair.laptop.ask("POST", "/api/refresh", {"what": "sync"})
    wait(lambda: any("offset=8388608" in p for p in pieces()))
    assert not (pair.pc.projects / "video/raw.mp4").exists()
    pair.wire.on = lambda method, path, body: b"\0" * len(body) if "offset=16777216" in path else None   # damaged on the way
    pair.wire.calls.clear()
    wait(lambda: pair.link()["online"])
    pair.sync()
    assert "offset=8388608" in pieces()[0], "it goes on where it stopped"
    assert not (pair.pc.projects / "video/raw.mp4").exists()
    pair.wire.on = None
    pair.sync()
    for machine in (pair.laptop, pair.pc):
        assert (machine.projects / "video/raw.mp4").read_bytes() == raw and not list(machine.projects.rglob("*.part"))
    (pair.pc.projects / "video/raw.mp4").unlink()   # cleaned up there: not sent again
    pair.wire.calls.clear()
    pair.sync()
    assert not pieces()
    write(pair.laptop.projects / "recorded away/raw.mp4", raw)
    assert not pair.sync()["problems"] and (pair.pc.projects / "recorded away/raw.mp4").exists()


# ── The window on the laptop ─────────────────────────────────────────────────

def test_online_it_shows_the_pc_and_acts_there(pair):
    write(pair.pc.projects / "video/outline.md", "on the pc")
    write(pair.pc.projects / "video/final.mp4", b"0123456789")
    write(pair.pc.projects.parent / "2026-01-01 10-00-00.mp4", b"pc")
    write(pair.laptop.projects.parent / "2026-01-02 10-00-00.mp4", b"laptop")
    write(pair.laptop.projects / "mine/raw.mp4", b"laptop", 5)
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
    assert pair.laptop.ask("GET", "/media/mine/raw.mp4", raw=True)[1] == b"laptop"
    found = pair.laptop.get("/api/recordings")["recordings"]
    assert sorted(r["file"] for r in found) == ["2026-01-01 10-00-00.mp4", "2026-01-02 10-00-00.mp4"]
    for name in ("2026-01-02 10-00-00.mp4", "2026-01-01 10-00-00.mp4"):
        pair.sync()
        project = "filed " + name[9]
        assert pair.laptop.ask("POST", "/api/projects", {"name": project})[0] == 200
        write(pair.pc.projects / project / "outline.md", "x")
        pair.sync()
        assert pair.laptop.ask("POST", "/api/recordings/assign", {"file": name, "project": project})[0] == 200
    assert (pair.laptop.projects / "filed 2/raw.mp4").exists() and (pair.pc.projects / "filed 1/raw.mp4").exists()


def test_broll_renders_of_both_machines(pair):
    """broll/ isn't synced: the PC tells the laptop of its renders, and the laptop adds its own."""
    def note(machine, video, text):
        write(machine.projects / video / "broll/research/progress.json", json.dumps({"state": "running", "text": text, "share": 0.5, "left": 9, "at": time.time()}), 0)

    for video in ("on the pc", "on the laptop"):
        write(pair.pc.projects / video / "outline.md", "x")
    pair.sync()
    note(pair.pc, "on the pc", "P")
    note(pair.laptop, "on the laptop", "L")
    seen = lambda machine: {p["id"]: (p["render"] or {}).get("text") for p in machine.get("/api/projects")["projects"]}
    assert seen(pair.laptop) == {"on the pc": "P", "on the laptop": "L"}
    assert seen(pair.pc) == {"on the pc": "P", "on the laptop": None}
    one = lambda video: pair.laptop.get(f"/api/projects/{quote(video)}")["render"]
    assert (one("on the pc")["text"], one("on the laptop")["text"]) == ("P", "L")
    pair.wire.down()
    wait(lambda: seen(pair.laptop) == {"on the pc": None, "on the laptop": "L"})
    assert one("on the pc") is None and one("on the laptop")["text"] == "L"


def test_each_machine_answers_for_its_own_version(pair):
    write(pair.laptop.home / "data/update.json", json.dumps({"checked": time.time(), "found": {"version": "99.0.0", "notes": "", "published": ""}}))
    pair.laptop.stop()
    pair.laptop.start()
    wait(lambda: pair.link()["online"])
    for look in (lambda m: m.get("/api/update"), lambda m: m.get("/api/state")["machine"]["app"]):
        assert (look(pair.laptop)["next"] or {}).get("version") == "99.0.0" and look(pair.pc)["next"] is None
    assert not [c for c in pair.wire.calls if c[1] == "/api/update"]


def test_offline_shows_the_last_known_with_edits_made_since(pair):
    row = {"project": "video", "clip id": "c1", "decision": "", "status": "Candidate", "title": "A clip", "score": "90", "rank": "1"}
    (pair.pc.fake / "sheet.json").write_text(json.dumps({"shorts": [row], "ideas": []}))
    pair.pc.ask("POST", "/api/refresh", {"what": "sheets"})
    wait(lambda: pair.pc.get("/api/shorts")["clips"])
    write(pair.pc.projects / "video/outline.md", "first")
    write(pair.pc.projects / "video/final.mp4", b"0123456789")
    write(pair.pc.projects / "a b & c/outline.md", "never opened")
    wait(lambda: len(pair.pc.get("/api/projects")["projects"]) == 2)
    pair.sync()
    copied = lambda: any(c[1] == "/api/projects/a%20b%20%26%20c" for c in pair.wire.calls)
    wait(lambda: copied() or pair.sync() and copied())   # copies of every page, seen or not
    shutil.copy(next(p for p in (__import__("pathlib").Path(__file__).parent.parent).rglob("*.png")), pair.pc.projects / "video/late.png")
    picture = pair.laptop.ask("GET", "/thumb/video/late.png?w=64", raw=True)[1]
    pair.wire.down()
    assert pair.laptop.get("/api/projects/video")["stale"] and not pair.link()["online"]
    base = pair.laptop.get("/api/projects/video")["outline_mtime"]
    assert pair.laptop.ask("PUT", "/api/projects/video/outline", {"text": "written on the train", "base_mtime": base})[0] == 200
    video = pair.laptop.get("/api/projects/video")
    assert video["outline"] == "written on the train" and video["final_file"]
    assert pair.laptop.ask("PATCH", "/api/shorts/video/c1", {"decision": "Selected"})[0] in (200, 404)
    write(pair.laptop.projects / "new one/outline.md", "x")
    wait(lambda: {"video", "new one"} <= {p["id"] for p in pair.laptop.get("/api/projects")["projects"]})
    assert pair.laptop.get("/api/projects/a%20b%20%26%20c")["stale"]
    assert pair.laptop.ask("GET", "/thumb/video/late.png?w=64", raw=True)[1] == picture
    assert pair.laptop.ask("GET", "/media/video/final.mp4")[0] == 503
    waiting = pair.laptop.ask("POST", "/api/jobs", {"type": "command", "argv": ["qc", "check"], "project": "video"})[1]
    assert waiting["status"] == "waiting_pc"
    assert "offline" in pair.laptop.ask("POST", "/api/jobs", {"type": "command", "argv": ["publish", "x", "hello"], "project": "video"})[1]["error"]
    write(pair.laptop.projects / "video/outline.md", "written on the train", 30)
    time.sleep(1)
    assert not pair.pc.ran()
    pair.wire.up = True
    pair.laptop.ask("POST", "/api/refresh", {"what": "sync"})
    wait(lambda: pair.pc.ran(), 40)
    assert (pair.pc.projects / "video/outline.md").read_text() == "written on the train", "files go before the jobs that need them"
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
    pair.sync()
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
    pair.laptop.ask("POST", "/api/refresh", {"what": "sync"})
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
    pair.sync()
    pair.wire.down()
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

    pair.wire.on, pair.wire.up = lose, True
    for _ in range(4):
        pair.laptop.ask("POST", "/api/refresh", {"what": "sync"})
        time.sleep(1.5)
    wait(lambda: not any(j["status"] == "waiting_pc" for j in pair.laptop.get("/api/jobs")["jobs"]), 60)
    assert len(lost) == 2 and [line.split("|")[1] for line in pair.pc.ran()].count("qc check") == 1


def test_the_pc_goes_away_mid_request(pair):
    write(pair.pc.projects / "video/outline.md", "x")
    pair.sync()
    pair.wire.on = lambda method, path, body: "after" if method == "POST" and path == "/api/projects" else None
    status, answer = pair.laptop.ask("POST", "/api/projects", {"name": "Made once"})
    assert status == 502 and "Check" in answer["error"]
    assert (pair.pc.projects / "Made once").is_dir() and not (pair.laptop.projects / "Made once").exists()
    pair.wire.on = lambda method, path, body: "before"
    assert pair.laptop.get("/api/shorts") is not None


def test_previews(pair):
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    for rel, size in (("video/final.mp4", "1920x1080"), ("video/shorts/c1/short.mp4", "1080x1920")):
        file = pair.pc.projects / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30", "-f", "lavfi", "-i", "sine", "-t", "1",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", file], check=True)
        os.utime(file, (time.time() - 3600,) * 2)
    before = sorted(pair.pc.projects.rglob("*"))
    made = pair.pc.home / "cache" / "previews"
    wait(lambda: len(list(made.glob("*.json"))) == 2 and not list(made.glob("*.part")), 90)   # one every 20 seconds
    assert sorted(p for p in pair.pc.projects.rglob("*") if p.name != ".phantom-sync") == before, "nothing is written into a project"
    pair.laptop.stop()
    pair.laptop.start()   # it looks 20 seconds after it starts, and then every five minutes
    here = pair.laptop.home / "cache" / "previews"
    wait(lambda: len(list(here.glob("*.mp4"))) == 2, 60)
    sizes = {subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height", "-of", "csv=p=0", f],
                            capture_output=True, text=True).stdout.strip() for f in here.glob("*.mp4")}
    assert sizes == {"960,540", "540,960"}
    pair.wire.down()
    status, data = pair.laptop.ask("GET", "/media/video/final.mp4", headers={"Range": "bytes=0-99"}, raw=True)
    assert status == 206 and len(data) == 100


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
        laptop.ask("POST", "/api/refresh", {"what": "sync"})
        wait(lambda: (laptop.projects / "video/outline.md").exists())
        first = int(tunnels()[0].split()[0])
        os.kill(first, 9)
        laptop.ask("POST", "/api/refresh", {"what": "sync"})
        wait(lambda: len(tunnels()) > 1 and laptop.get("/api/state")["machine"]["peer"]["online"], 40)
        second = int(tunnels()[-1].split()[0])
        laptop.stop("kill")
        wait(lambda: not alive(second))   # it dies with the engine
    finally:
        laptop.stop()
        pc.stop()
