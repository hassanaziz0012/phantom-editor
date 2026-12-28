"""File sync between two project folders (app/sync.py): nothing is lost, whatever happens."""

import hashlib
import io
import os
import shutil
import time
from pathlib import Path
from urllib.parse import quote

import pytest

from app import sync

OLD = 3600  # seconds: well past the settle time


class Pc:
    """The PC's /api/peer/ routes, called without a network."""

    def __init__(self, root: Path, home: Path):
        self.root, self.home = root, home
        self.hashes = sync.HashCache()
        self.calls = []
        self.before = None      # hook(method, path): change things or fail, mid-sync
        self.changed = []
        self.clock = 0          # how far the PC's clock is off

    def call(self, method, path, body=None, headers=None, timeout=60):
        self.calls.append((method, path))
        if self.before:
            body = self.before(method, path, body) or body
        stream = io.BytesIO(body) if isinstance(body, (bytes, type(None))) else body
        headers = {**(headers or {}), "Content-Length": str(len(body) if isinstance(body, bytes) else 0)}
        real = time.time
        if self.clock:
            sync.time.time = lambda: real() + self.clock
        try:
            status, got, chunks = sync.serve(method, path, headers, stream, self.root, self.hashes,
                                             self.home / "backups", self.changed.append)
            data = b"".join(chunks)
        finally:
            sync.time.time = real
        return status, {k.lower(): v for k, v in got.items()}, io.BytesIO(data)


class Pair:
    def __init__(self, tmp: Path):
        self.laptop = tmp / "laptop" / "YT Projects"
        self.pc = tmp / "pc" / "YT Projects"
        self.data = tmp / "laptop" / "data"
        for folder in (self.laptop, self.pc):
            folder.mkdir(parents=True)
        self.remote = Pc(self.pc, tmp / "pc" / "data")
        self.syncer = self.new_syncer()

    def new_syncer(self):
        return sync.Syncer(self.laptop, self.data, self.data / "cache", self.remote, "hassan-laptop", "arch")

    def sync(self, expect=True):
        assert self.syncer.sync() is expect
        return self.syncer.state


def write(root: Path, rel: str, text, age: float = OLD) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


def tree(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != sync.MARKER}


def conflicts(root: Path) -> dict:
    return {k: v for k, v in tree(root).items() if sync.CONFLICT_RE.search(k)}


def everywhere(pair: Pair) -> set:
    """Every content that exists somewhere, backups included."""
    found = set()
    for folder in (pair.laptop, pair.pc, pair.data / "sync-backups", pair.remote.home / "backups"):
        if folder.exists():
            found.update(tree(folder).values())
    return found


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


def synced(pair: Pair, rel="video/outline.md", text="base"):
    write(pair.pc, "video/metadata.json", "{}")
    write(pair.pc, rel, text)
    pair.sync()
    assert (pair.laptop / rel).read_text() == text


# --- the matrix: what happened to a synced file on each side ---------------------------------

MATRIX = [
    # laptop,    pc,        laptop ends,  pc ends,   conflict on
    ("same",     "same",    "base",       "base",    None),
    ("changed",  "same",    "L",          "L",       None),
    ("same",     "changed", "P",          "P",       None),
    ("changed",  "changed", "L",          "L",       "pc"),      # the laptop's is newer
    ("deleted",  "same",    None,         "base",    None),
    ("same",     "deleted", "base",       None,      None),
    ("deleted",  "changed", None,         "P",       None),
    ("changed",  "deleted", "L",          None,      None),
    ("deleted",  "deleted", None,         None,      None),
]


@pytest.mark.parametrize("on_laptop,on_pc,laptop_ends,pc_ends,conflict", MATRIX,
                         ids=[f"{a}-{b}" for a, b, *_ in MATRIX])
def test_matrix(pair, on_laptop, on_pc, laptop_ends, pc_ends, conflict):
    rel = "video/outline.md"
    synced(pair)
    for root, what, text, age in ((pair.laptop, on_laptop, "L", 100), (pair.pc, on_pc, "P", 200)):
        if what == "changed":
            write(root, rel, text, age)
        elif what == "deleted":
            (root / rel).unlink()
    for _ in range(3):  # settles and stays settled
        state = pair.sync()
    for root, ends in ((pair.laptop, laptop_ends), (pair.pc, pc_ends)):
        assert (root / rel).exists() is (ends is not None)
        if ends:
            assert (root / rel).read_text() == ends
    assert bool(conflicts(pair.pc)) is (conflict == "pc")
    assert bool(conflicts(pair.laptop)) is (conflict == "laptop")
    listed = [d["path"] for d in state["deleted"]]
    one_side = (on_laptop == "deleted") != (on_pc == "deleted")
    assert (rel in listed) is one_side


def test_both_changed_pc_newer(pair):
    synced(pair)
    write(pair.laptop, "video/outline.md", "L", 500)
    write(pair.pc, "video/outline.md", "P", 100)
    state = pair.sync()
    assert (pair.laptop / "video/outline.md").read_text() == "P"
    (name, lost), = conflicts(pair.laptop).items()
    assert lost == b"L" and name.startswith("video/outline.md.conflict-hassan-laptop-")
    assert not conflicts(pair.pc)
    assert [c["side"] for c in state["conflicts"]] == ["laptop"]
    pair.sync()
    assert not conflicts(pair.pc), "a conflict copy is never synced"
    (pair.laptop / name).unlink()
    assert pair.sync()["conflicts"] == []


@pytest.mark.parametrize("on_laptop,on_pc", [("x", None), (None, "x"), ("x", "x"), ("L", "P")],
                         ids=["laptop-only", "pc-only", "same", "differ"])
def test_new_files(pair, on_laptop, on_pc):
    synced(pair)
    if on_laptop:
        write(pair.laptop, "video/notes.txt", on_laptop, 100)
    if on_pc:
        write(pair.pc, "video/notes.txt", on_pc, 200)
    pair.sync()
    expected = on_laptop or on_pc
    assert (pair.laptop / "video/notes.txt").read_text() == expected
    assert (pair.pc / "video/notes.txt").read_text() == expected
    assert bool(conflicts(pair.pc)) is (on_laptop == "L")


def test_first_sync_merges_and_overwrites_nothing(pair):
    write(pair.laptop, "video/outline.md", "laptop", 100)
    write(pair.pc, "video/outline.md", "pc", 200)
    write(pair.laptop, "mine/outline.md", "mine")
    write(pair.pc, "theirs/shorts/plan.json", "[]")
    pair.sync()
    assert tree(pair.laptop).keys() >= {"mine/outline.md", "theirs/shorts/plan.json"}
    assert tree(pair.pc).keys() >= {"mine/outline.md", "theirs/shorts/plan.json"}
    assert set(conflicts(pair.pc).values()) == {b"pc"}


def test_deleted_then_made_again(pair):
    synced(pair)
    (pair.laptop / "video/outline.md").unlink()
    (pair.pc / "video/outline.md").unlink()
    pair.sync()
    write(pair.laptop, "video/outline.md", "again")
    pair.sync()
    assert (pair.pc / "video/outline.md").read_text() == "again"


def test_a_replaced_file_is_backed_up(pair):
    synced(pair)
    write(pair.laptop, "video/outline.md", "")   # emptied by accident
    pair.sync()
    assert (pair.pc / "video/outline.md").read_text() == ""
    assert b"base" in everywhere(pair)


# --- whole projects --------------------------------------------------------------------------

@pytest.mark.parametrize("side", ["laptop", "pc", "both"])
def test_removed_project_is_not_brought_back_or_removed(pair, side):
    synced(pair)
    write(pair.pc, "other/outline.md", "o")
    pair.sync()
    gone = [pair.laptop, pair.pc] if side == "both" else [getattr(pair, side)]
    for root in gone:
        shutil.rmtree(root / "video")
    for _ in range(3):
        state = pair.sync()
    for root in (pair.laptop, pair.pc):
        assert (root / "video").exists() is (root not in gone)
    assert any(d["project"] for d in state["deleted"]) is (side != "both")


def test_reused_name_after_removal_never_overwrites(pair):
    synced(pair, text="the old script")
    shutil.rmtree(pair.laptop / "video")
    pair.sync()
    write(pair.laptop, "video/outline.md", "a fresh template", 100)
    write(pair.pc, "video/metadata.json", "{}")
    pair.sync()
    assert {(pair.pc / "video/outline.md").read_bytes(), *conflicts(pair.pc).values()} >= {
        b"a fresh template", b"the old script"}


@pytest.mark.parametrize("side", ["laptop", "pc"])
def test_new_empty_project_folder(pair, side):
    synced(pair)
    (getattr(pair, side) / "fresh idea").mkdir()
    pair.sync()
    pair.sync()
    assert (pair.laptop / "fresh idea").is_dir() and (pair.pc / "fresh idea").is_dir()


def test_project_removed_while_syncing_is_not_recreated(pair):
    synced(pair)
    write(pair.laptop, "video/outline.md", "L", 100)
    write(pair.laptop, "video/extra.txt", "x")

    def cleanup(method, path, body):
        if method == "PUT" and (pair.pc / "video").exists():
            shutil.rmtree(pair.pc / "video")

    pair.remote.before = cleanup
    pair.sync()
    assert not (pair.pc / "video").exists()
    assert pair.syncer.state["problems"]


@pytest.mark.parametrize("side", ["laptop", "pc"])
@pytest.mark.parametrize("how", ["missing", "empty mount point", "another disk"])
def test_unmounted_projects_dir_stops_everything(pair, side, how):
    synced(pair)
    root = getattr(pair, side)
    away = root.with_name("away")
    root.rename(away)
    if how != "missing":
        root.mkdir()
    if how == "another disk":
        write(root, "something/outline.md", "else")
    before = {p: tree(p) for p in (pair.laptop, pair.pc) if p.exists()}
    pair.sync(expect=False)
    assert pair.syncer.problem and "projects folder" in pair.syncer.problem
    assert {p: tree(p) for p in before} == before
    shutil.rmtree(root, ignore_errors=True)
    away.rename(root)
    pair.sync()
    assert not pair.syncer.state["deleted"]


def test_empty_new_laptop_gets_everything(tmp_path):
    pair = Pair(tmp_path)
    pair.laptop.rmdir()
    write(pair.pc, "video/outline.md", "o")
    pair.sync()
    assert tree(pair.laptop) == tree(pair.pc)


def test_damaged_state_never_overwrites(pair):
    synced(pair)
    write(pair.laptop, "video/outline.md", "L", 100)
    (pair.data / "sync-state.json").write_text("{broken")
    pair.syncer = pair.new_syncer()
    pair.sync()
    assert b"base" in conflicts(pair.pc).values()


# --- names, filters and attacks ---------------------------------------------------------------

def test_what_is_synced(pair):
    keep = ["p/outline.md", "p/metadata.json", "p/cuts.txt", "p/thumbnail.png", "p/shorts/a/words.json"]
    skip = ["p/final.mp4", "p/raw-audio.wav", "p/.env", "p/.cache/x", "p/node_modules/a.js", "p/broll/scene.html",
            "p/x.part", "p/x.tmp", "p/outline.md.conflict-arch-20260101-101010", "loose.txt"]
    for rel in keep + skip:
        write(pair.pc, rel, rel)
    write(pair.pc, "p/huge.png", b"0" * (sync.MAX_FILE + 1))
    pair.sync()
    assert sorted(tree(pair.laptop)) == sorted(keep)


ODD = ["Ünïcode 🎬/outline.md", "a b & c=d?e#f%20/thumb nail+1.png", "new\nline/notes.txt", "-rf/outline.md",
       "p/café.md", "p/cafe\u0301.md", "x" * 200 + "/" + "y" * 240 + ".md"]


@pytest.mark.parametrize("rel", ODD, ids=range(len(ODD)))
def test_odd_names(pair, rel):
    write(pair.pc, rel, "pc")
    pair.sync()
    assert (pair.laptop / rel).read_text() == "pc"
    write(pair.laptop, rel, "L", 100)
    write(pair.pc, rel, "P", 50)
    pair.sync()
    assert (pair.laptop / rel).read_text() == "P"
    assert list(conflicts(pair.laptop).values()) == [b"L"]


def test_symlinks_are_neither_read_nor_written(pair, tmp_path):
    secret = write(tmp_path, "outside/secret.txt", "secret")
    synced(pair)
    (pair.pc / "video/link.txt").symlink_to(secret)
    (pair.pc / "linked").symlink_to(secret.parent)
    (pair.pc / "video/sub").symlink_to(secret.parent)
    pair.sync()
    assert b"secret" not in tree(pair.laptop).values()
    for rel in ("video/sub/new.txt", "linked/new.txt", "video/link.txt"):
        write(pair.laptop, rel, "mine")
    pair.sync()
    assert sorted(p.name for p in secret.parent.iterdir()) == ["secret.txt"]
    assert secret.read_text() == "secret"
    for rel in ("video/link.txt", "video/sub/secret.txt", "linked/secret.txt"):
        status, _, _ = pair.remote.call("GET", f"/api/peer/file?path={quote(rel)}")
        assert status in (400, 404)


BAD = ["../x", "p/../../x", "/etc/passwd", "p//x", "p/./x", "p", "", ".hidden/x", "p/.ssh", "p/a\0b", "p\\..\\x",
       "p/final.mp4", "p/node_modules/x"]


@pytest.mark.parametrize("rel", BAD, ids=range(len(BAD)))
def test_bad_paths_are_refused(pair, rel):
    synced(pair)
    digest = hashlib.sha256(b"x").hexdigest()
    before = sorted(pair.pc.parent.rglob("*"))
    status, _, _ = pair.remote.call(
        "PUT", f"/api/peer/file?path={quote(rel, safe='')}&hash={digest}&expected=&new_project=1", body=b"x")
    assert status == 400
    assert sorted(pair.pc.parent.rglob("*")) == before


@pytest.mark.parametrize("name", ["..", ".x", "a/b", ""])
def test_bad_folder_names_are_refused(pair, name):
    status, _, _ = pair.remote.call("PUT", f"/api/peer/mkdir?name={quote(name, safe='')}", body=b"")
    assert status == 400


def test_put_refuses_a_file_that_changed(pair):
    synced(pair)
    new = hashlib.sha256(b"new").hexdigest()
    for expected in ("", "0" * 64):
        status, _, _ = pair.remote.call(
            "PUT", f"/api/peer/file?path=video/outline.md&hash={new}&expected={expected}", body=b"new")
        assert status == 409
    assert (pair.pc / "video/outline.md").read_text() == "base"


def test_changed_between_listing_and_sending(pair):
    synced(pair)
    write(pair.laptop, "video/outline.md", "L", 100)

    def edit(method, path, body):
        if method == "PUT":
            write(pair.pc, "video/outline.md", "edited on the PC just now", 0)

    pair.remote.before = edit
    pair.sync()
    assert (pair.pc / "video/outline.md").read_text() == "edited on the PC just now"
    pair.remote.before = None
    write(pair.pc, "video/outline.md", "edited on the PC just now", 20)
    pair.sync()
    assert b"L" in everywhere(pair) and (pair.laptop / "video/outline.md").read_text().startswith("edited")
    assert b"L" in conflicts(pair.laptop).values()


def test_files_being_written_wait(pair):
    synced(pair)
    write(pair.laptop, "video/outline.md", "half", age=2)
    write(pair.laptop, "video/new.txt", "half", age=2)
    pair.sync()
    assert (pair.pc / "video/outline.md").read_text() == "base" and not (pair.pc / "video/new.txt").exists()
    assert pair.syncer.busy


@pytest.mark.parametrize("skew", [-86400, -3600, 3600, 86400])
@pytest.mark.parametrize("newer", ["laptop", "pc"])
def test_newer_wins_whatever_the_clocks_say(pair, skew, newer):
    synced(pair)
    pair.remote.clock = skew
    write(pair.laptop, "video/outline.md", "L", 100 if newer == "laptop" else 900)
    # A file the PC wrote 500 s ago carries the PC's idea of the time.
    write(pair.pc, "video/outline.md", "P", 500 - skew)
    pair.sync()
    winner = "L" if newer == "laptop" else "P"
    assert (pair.laptop / "video/outline.md").read_text() == winner
    assert (pair.pc / "video/outline.md").read_text() == winner


# --- crashes ---------------------------------------------------------------------------------

class Cut(io.BytesIO):
    def read(self, n=-1):
        if self.tell():
            raise ConnectionResetError("cable pulled")
        return super().read(3)


@pytest.mark.parametrize("direction", ["push", "pull"])
def test_cut_mid_transfer_leaves_the_old_file(pair, direction):
    synced(pair)
    source = pair.laptop if direction == "push" else pair.pc
    target = pair.pc if direction == "push" else pair.laptop
    write(source, "video/outline.md", "a much longer new version", 100)
    real = pair.remote.call
    if direction == "push":
        pair.remote.before = lambda method, path, body: Cut(body) if method == "PUT" else None
    else:
        def call(method, path, **kw):
            status, headers, response = real(method, path, **kw)
            return status, headers, Cut(response.read()) if "file?" in path else response
        pair.remote.call = call
    try:
        pair.syncer.sync()
    except OSError:
        pass
    assert (target / "video/outline.md").read_text() == "base"
    assert not list(pair.pc.parent.rglob("*.part")) and not list(pair.laptop.rglob("*.part"))
    pair.remote.call, pair.remote.before = real, None
    pair.syncer = pair.new_syncer()
    pair.sync()
    assert (target / "video/outline.md").read_text() == "a much longer new version"
    assert not conflicts(pair.laptop) and not conflicts(pair.pc)


def test_killed_before_the_state_was_saved(pair):
    synced(pair)
    saved = (pair.data / "sync-state.json").read_bytes()
    write(pair.laptop, "video/outline.md", "L", 100)
    pair.sync()
    (pair.data / "sync-state.json").write_bytes(saved)
    pair.syncer = pair.new_syncer()
    pair.sync()
    assert not conflicts(pair.pc) and (pair.pc / "video/outline.md").read_text() == "L"


# --- raw recordings ----------------------------------------------------------------------------

@pytest.fixture
def small_pieces(monkeypatch):
    monkeypatch.setattr(sync, "RAW_CHUNK", 1000)


RAW = os.urandom(4500)


def pieces(pair):
    return [p for m, p in pair.remote.calls if m == "PUT" and "raw=1" in p]


def test_raw_is_sent_once_and_stays_on_both(pair, small_pieces):
    synced(pair)
    write(pair.laptop, "video/raw.mp4", RAW)
    write(pair.laptop, "video/mistakes.txt", "0:10")
    pair.sync()
    assert (pair.pc / "video/raw.mp4").read_bytes() == RAW
    assert (pair.laptop / "video/raw.mp4").read_bytes() == RAW
    assert len(pieces(pair)) == 5 and not list(pair.pc.rglob("*.part"))
    pair.sync()
    assert len(pieces(pair)) == 5
    (pair.pc / "video/raw.mp4").unlink()   # cleaned up on the PC
    pair.sync()
    assert not (pair.pc / "video/raw.mp4").exists()


def test_raw_still_recording_waits(pair, small_pieces):
    synced(pair)
    write(pair.laptop, "video/raw.mp4", RAW, age=20)
    pair.sync()
    assert not pieces(pair)


def test_raw_waits_for_its_list_of_mistakes(pair, small_pieces):
    synced(pair)
    write(pair.laptop, "video/raw.mp4", RAW)
    write(pair.laptop, "video/mistakes.txt", "0:10", age=2)
    pair.sync()
    assert not pieces(pair)
    write(pair.laptop, "video/mistakes.txt", "0:10", age=20)
    pair.sync()
    assert (pair.pc / "video/raw.mp4").exists() and (pair.pc / "video/mistakes.txt").exists()


def test_raw_resumes(pair, small_pieces):
    synced(pair)
    write(pair.laptop, "video/raw.mp4", RAW)

    def cut(method, path, body):
        if "offset=2000" in path and method == "PUT":
            raise OSError_remote()

    class OSError_remote(OSError):
        remote = True

    pair.remote.before = cut
    with pytest.raises(OSError):
        pair.syncer.sync()
    assert not (pair.pc / "video/raw.mp4").exists()
    pair.remote.before = None
    pair.remote.calls.clear()
    pair.syncer = pair.new_syncer()
    pair.sync()
    assert (pair.pc / "video/raw.mp4").read_bytes() == RAW
    assert "offset=2000" in pieces(pair)[0]


def test_raw_never_replaces_another(pair, small_pieces):
    synced(pair)
    write(pair.laptop, "video/raw.mp4", RAW)
    write(pair.pc, "video/raw.mp4", b"the PC's own take")
    pair.sync()
    assert (pair.pc / "video/raw.mp4").read_bytes() == b"the PC's own take"
    digest = hashlib.sha256(RAW).hexdigest()
    status, _, _ = pair.remote.call(
        "PUT", f"/api/peer/file?path=video/raw.mp4&raw=1&hash={digest}&size={len(RAW)}&offset=0", body=RAW)
    assert status == 409


def test_raw_of_a_new_project(pair, small_pieces):
    synced(pair)
    write(pair.laptop, "recorded away/raw.mp4", RAW)
    pair.sync()
    assert (pair.pc / "recorded away/raw.mp4").read_bytes() == RAW
    pair.sync()
    assert not pair.syncer.state["problems"]


def test_raw_damaged_on_the_way(pair, small_pieces):
    synced(pair)
    write(pair.laptop, "video/raw.mp4", RAW)
    pair.remote.before = lambda method, path, body: b"\0" * len(body) if "offset=3000" in path and method == "PUT" \
        else None
    pair.sync()
    assert not (pair.pc / "video/raw.mp4").exists() and not list(pair.pc.rglob("*.part"))


def test_conflict_copies_are_not_project_files():
    from projects.current_pipeline import is_raw_video_file, is_thumbnail_file
    for name in ("thumbnail.png", "raw.mp4", "final.mp4", "metadata.json"):
        copy = sync.conflict_path(Path("/nowhere") / name, "arch.local")
        assert not is_raw_video_file(copy) and not is_thumbnail_file(copy)
        assert copy.name != "metadata.json" and copy.stem.lower() != "final"
        assert sync.CONFLICT_RE.search(copy.name)
