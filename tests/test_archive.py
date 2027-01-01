"""phantom projects archive / restore: what goes, what stays, and when (projects/archive.py)."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from projects import archive as a
from projects.current_pipeline import analyze_project

NOW = datetime.now().astimezone()
ID = "abcdefghij1"


def video(path: Path, seconds: int = 4, colour: str = "gray", sounds: int = 1, size: str = "640x360", quality: int = 12) -> Path:
    """Grain all over, so there's something to make smaller."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={seconds},noise=alls=12:allf=t"]
    for n in range(sounds):
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={220 * (n + 1)}:duration={seconds}"]
    cmd += ["-map", "0:v", *[x for n in range(sounds) for x in ("-map", f"{n + 1}:a")]]
    subprocess.run([*cmd, "-c:v", "libx264", "-preset", "ultrafast", "-crf", str(quality), "-pix_fmt", "yuv420p", "-c:a", "aac", "-metadata", "comment=phantom-encode/relit=0", str(path)], check=True)
    return path


def put(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def age(folder: Path, days: float = 10) -> None:
    t = int(NOW.timestamp() - days * 86400)
    for root, _, files in os.walk(folder):
        for f in files:
            os.utime(os.path.join(root, f), (t, t), follow_symlinks=False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    projects = tmp_path / "Videos" / "YT Projects"
    projects.mkdir(parents=True)
    monkeypatch.setattr(a, "YT_PROJECTS_DIR", projects)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PHANTOM_APP_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("PHANTOM_ARCHIVE_DIR", raising=False)
    return tmp_path


@pytest.fixture(scope="session")
def films(tmp_path_factory):
    """Made once: the encodes are the slow part."""
    d = tmp_path_factory.mktemp("films")
    return {"raw": video(d / "raw.mp4", 5, sounds=2), "face": video(d / "face.mp4", 4), "final": video(d / "final.mp4", 4, quality=10)}


def project(home: Path, films: dict, name: str = "A video", shorts: bool = True, **meta) -> Path:
    p = home / "Videos" / "YT Projects" / name
    (p / "broll/renders/win").mkdir(parents=True)
    copy = lambda src, to: (to.parent.mkdir(parents=True, exist_ok=True), to.write_bytes(src.read_bytes()))
    for src, names in (("raw", ["raw.mp4"]), ("face", ["final-face.mp4", "broll/assets/video/face.mp4"]), ("final", ["final.mp4", "broll/renders/broll.mp4"])):
        for n in names:
            copy(films[src], p / n)
    for n in ("raw-audio.wav", "processed-audio.wav", "broll/renders/packed.mp4", "broll/renders/win/1.mp4", "broll/assets/video/pip.mp4"):
        put(p / n, "made again")
    for n in ("outline.md", "thumbnail.png", "cuts.txt", "voice-over.wav", "clip to talk over.mp4", "broll/scripts/scenes.py", "broll/assets/video/demo.mp4", "broll/assets/audio/voice.m4a", "trimmed-1word.srt"):
        put(p / n, f"his {n}")
    if shorts:
        for n in ("plan.json", "b1/short.mp4", "b1/broll/renders/broll.mp4", "b1/broll/renders/fx.m4a", "b1/broll/scripts/scenes.py"):
            put(p / "shorts" / n, "{}")
        put(p / "shorts/b1/broll/renders/win/2.mp4")
    os.symlink("/nowhere/kit", p / "broll/scripts/node")
    put(p / "metadata.json", json.dumps({"title": name, "url": f"https://youtu.be/{ID}", **meta}))
    put(p / ".pipeline-state.json", json.dumps({"version": 1, "steps": {"speech": {"inputs": {"raw": a.file_fingerprint(p / "raw.mp4")}}, "x": {"inputs": {"raw": {"name": "other"}}}}}))
    age(p)
    state = json.loads((p / ".pipeline-state.json").read_text())
    state["steps"]["speech"]["inputs"]["raw"] = a.file_fingerprint(p / "raw.mp4")
    put(p / ".pipeline-state.json", json.dumps(state))
    age(p)
    return p


def listed(days: float = 40, **more) -> dict:
    return {"video_id": ID, "title": "A video", "privacy": "public", "published": (datetime.now() - timedelta(days=days)).isoformat(timespec="minutes"), "length_sec": 4, **more}


def row(name: str = "A video", **more) -> dict:
    return {"project": name, "clip id": "b1", "verdict": "keep", "decision": "Selected", "status": "Posted", **more}


def files(folder: Path) -> set[str]:
    return {str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file() or p.is_symlink()} - {a.NOTE}


COPIES = {"raw-audio.wav", "processed-audio.wav", "broll/renders/broll.mp4", "broll/renders/packed.mp4", "broll/renders/win/1.mp4",
          "broll/assets/video/face.mp4", "broll/assets/video/pip.mp4", "shorts/b1/broll/renders/win/2.mp4"}


# ── What goes ─────────────────────────────────────────────────────────────────

def test_only_copies_go_and_everything_comes_back(home, films):
    p = project(home, films)
    had = {f: (p / f).read_bytes() for f in files(p) if not (p / f).is_symlink()}
    where, freed = a.archive(a.Plan.make(p, a.KEEP), listed())
    assert not p.exists() and where == home / "Videos/YT Archive/A video"
    assert files(where) == (set(had) | {"broll/scripts/node"}) - COPIES
    assert freed == sum(len(had[f]) for f in COPIES)
    note = json.loads((where / a.NOTE).read_text())
    assert note["youtube"]["id"] == ID and note["freed"] == freed and "deleted" not in note and "smaller" not in note

    back = a.restore("A video")
    assert back == p.resolve() and not where.exists()
    assert {f: (p / f).read_bytes() for f in files(p) if not (p / f).is_symlink()} == {f: b for f, b in had.items() if f not in COPIES}


def test_a_copy_stays_when_what_it_is_made_from_is_gone(home, films):
    p = project(home, films)
    (p / "raw.mp4").unlink()                           # his voice, cleaned up, is only in the wavs now
    (p / "broll/scripts/scenes.py").unlink()           # the scenes can't be drawn again
    (p / "broll/renders/broll.mp4").write_text("a cut that was never delivered")
    gone = {str(x.relative_to(p)) for x in a.removable(p)}
    assert gone == {"broll/assets/video/face.mp4", "broll/assets/video/pip.mp4", "shorts/b1/broll/renders/win"}


def test_nothing_goes_without_a_finished_video(home, films):
    p = project(home, films)
    for n in ("final.mp4", "final-face.mp4"):
        (p / n).unlink()
    assert {str(x.relative_to(p)) for x in a.removable(p)} == {"broll/renders/packed.mp4", "broll/renders/win", "shorts/b1/broll/renders/win"}
    plan = a.Plan.make(p, a.DELETE)
    assert not plan.gone and not plan.small


def test_smaller_copies(home, films):
    p = project(home, films)
    (p / "final.mov").write_bytes(films["final"].read_bytes())   # a name Phantom doesn't make: one of them is enough
    before = {n: (p / n).stat() for n in ("raw.mp4", "final.mp4", "final-face.mp4")}
    his = (p / "clip to talk over.mp4").read_bytes()
    where, freed = a.archive(a.Plan.make(p, a.SMALL), listed())
    for n, st in before.items():
        now = (where / n).stat()
        assert now.st_size < 0.8 * st.st_size and now.st_mtime_ns == st.st_mtime_ns
    was, got = a._streams(films["raw"]), a._streams(where / "raw.mp4")
    assert got["video"][0]["codec_name"] == "hevc" and len(got["audio"]) == 2
    assert got["video"][0]["nb_read_packets"] == was["video"][0]["nb_read_packets"] == "150"
    assert "phantom-encode/relit=0" in subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=comment", str(where / "raw.mp4")], capture_output=True, text=True).stdout
    assert (where / "clip to talk over.mp4").read_bytes() == his
    steps = json.loads((where / ".pipeline-state.json").read_text())["steps"]
    assert steps["speech"]["inputs"]["raw"] == a.file_fingerprint(where / "raw.mp4") and steps["x"]["inputs"]["raw"] == {"name": "other"}
    assert not list(where.glob(".*.small*")) and freed > 0


def test_a_bad_copy_never_replaces_the_original(home, films, monkeypatch):
    p = project(home, films)
    raw = (p / "raw.mp4").read_bytes()
    monkeypatch.setattr(a, "likeness", lambda *_: 0.5)
    with pytest.raises(a.ArchiveError, match="looks too different"):
        a.archive(a.Plan.make(p, a.SMALL), listed())
    assert p.exists() and (p / "raw.mp4").read_bytes() == raw and not list(p.glob(".*.small*"))


def test_a_cut_short_copy_is_noticed(home, films, monkeypatch):
    p = project(home, films)
    real = a._ffmpeg
    monkeypatch.setattr(a, "_ffmpeg", lambda *args: real(*args[:-1], "-t", "2", args[-1]) if "libx265" in args else real(*args))
    with pytest.raises(a.ArchiveError, match="isn't complete"):
        a.shrink(p / "raw.mp4")
    assert (p / "raw.mp4").read_bytes() == films["raw"].read_bytes()


def test_a_different_picture_is_noticed(films, tmp_path):
    assert a.likeness(films["face"], films["face"]) == 1
    other = tmp_path / "other.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(films["face"]), "-vf", "negate", "-c:a", "copy", str(other)], check=True)
    assert a.likeness(other, films["face"]) < a.ALIKE


def test_without_the_recording(home, films):
    p = project(home, films)
    where, _ = a.archive(a.Plan.make(p, a.DELETE), listed())
    assert not (where / "raw.mp4").exists() and not (where / "final-face.mp4").exists()
    assert (where / "final.mp4").stat().st_size < films["final"].stat().st_size and (where / "voice-over.wav").exists()
    assert json.loads((where / a.NOTE).read_text())["deleted"] == ["raw.mp4", "final-face.mp4"]


def test_cut_off_and_run_again(home, films, monkeypatch):
    """A power cut after the first smaller copy: it isn't encoded a second time, and the end is the same."""
    p = project(home, films)
    size = a.folder_size(p)
    real, made = a.shrink, []

    def dies(path):
        if made:
            raise KeyboardInterrupt
        made.append(path.name)
        return real(path)
    monkeypatch.setattr(a, "shrink", dies)
    with pytest.raises(KeyboardInterrupt):
        a.archive(a.Plan.make(p, a.SMALL), listed())
    assert p.exists() and made == ["raw.mp4"]
    monkeypatch.setattr(a, "shrink", lambda path: (made.append(path.name), real(path))[1])
    where, freed = a.archive(a.Plan.make(p, a.SMALL), listed())
    assert made == ["raw.mp4", "final.mp4", "final-face.mp4"]
    assert abs(size - a.folder_size(where) - freed) < 2000


# ── Another disk ──────────────────────────────────────────────────────────────

@pytest.fixture
def two_disks(monkeypatch):
    def rename(x, y, real=os.rename):
        if "/YT " in str(x) and Path(x).parent != Path(y).parent:
            raise OSError(18, "Invalid cross-device link")
        real(x, y)
    monkeypatch.setattr(a.os, "rename", rename)


def test_to_another_disk(home, films, two_disks):
    p = project(home, films)
    where, _ = a.archive(a.Plan.make(p, a.KEEP), listed())
    assert not p.exists() and (where / "raw.mp4").read_bytes() == films["raw"].read_bytes() and os.readlink(where / "broll/scripts/node") == "/nowhere/kit"
    assert a.restore("A video") == p.resolve() and not where.exists()


def test_cut_off_while_the_old_folder_is_removed(home, films, two_disks, monkeypatch):
    p = project(home, films)
    real = a.shutil.rmtree
    monkeypatch.setattr(a.shutil, "rmtree", lambda d, *x: ((Path(d) / "raw.mp4").unlink(), (_ for _ in ()).throw(KeyboardInterrupt())) if Path(d) == p else real(d, *x))
    with pytest.raises(KeyboardInterrupt):
        a.archive(a.Plan.make(p, a.KEEP), listed())
    monkeypatch.setattr(a.shutil, "rmtree", real)
    where, _ = a.archive(a.Plan.make(p, a.KEEP), listed())
    assert not p.exists() and [d.name for d in where.parent.iterdir()] == ["A video"]
    assert (where / "raw.mp4").read_bytes() == films["raw"].read_bytes()


def test_a_bad_copy_to_another_disk_moves_nothing(home, films, two_disks, monkeypatch):
    p = project(home, films)
    real = a.shutil.copytree
    monkeypatch.setattr(a.shutil, "copytree", lambda s, d, *x, **k: (real(s, d, *x, **k), (Path(d) / "outline.md").write_text("HIS outline.md") if Path(s) == p else None)[0])
    with pytest.raises(a.ArchiveError, match="isn't the same"):
        a.archive(a.Plan.make(p, a.KEEP), listed())
    assert (p / "raw.mp4").exists() and not list((home / "Videos/YT Archive").iterdir())


def test_nothing_in_the_archive_is_overwritten(home, films):
    put(home / "Videos/YT Archive/A video/outline.md", "an older one")
    where, _ = a.archive(a.Plan.make(project(home, films), a.KEEP), listed())
    assert where.name == "A video (2)" and (where.parent / "A video/outline.md").read_text() == "an older one"


def test_next_to_projects_on_another_disk(home, monkeypatch, tmp_path_factory):
    disk = tmp_path_factory.mktemp("harddrive") / "YT Projects"
    disk.mkdir()
    link = home / "Videos" / "Linked"
    link.symlink_to(disk)
    monkeypatch.setattr(a, "YT_PROJECTS_DIR", link)
    monkeypatch.setattr(a, "_disk", lambda p: 1 if disk in (p, p.resolve()) else 2)
    assert a.archive_dirs() == [disk.parent / "YT Archive", home / "Videos/YT Archive"]
    monkeypatch.setenv("PHANTOM_ARCHIVE_DIR", "/else/where")
    assert a.archive_dirs() == [Path("/else/where")]


# ── When ──────────────────────────────────────────────────────────────────────

def why(p: Path, channel=None, rows=None, days=30) -> str:
    return a.stays(analyze_project(p), [listed()] if channel is None else channel, [row()] if rows is None else rows, days, NOW)


def test_finished_and_old_enough(home, films):
    p = project(home, films)
    assert why(p) == ""
    assert "it's due on" in why(p, [listed(29)]) and "30 days after it went public" in why(p, [listed(29)])
    assert why(p, [listed(29)], days=14) == ""


def test_youtube_has_to_agree(home, films):
    p = project(home, films)
    assert why(p, []) == "its video isn't on the channel"
    assert why(p, [listed(video_id="otherotherx")]) == "its video isn't on the channel"
    assert why(p, [listed(length_sec=9)]) == "the video on YouTube has another length than final.mp4"
    assert why(p, [listed(length_sec=None)]) == "the video on YouTube has another length than final.mp4"
    for privacy in ("private", "unlisted", None):
        assert why(p, [listed(privacy=privacy)]) == "its video isn't public"
    assert why(p, [listed(published=None)]) == "its video isn't public"
    (p / "final.mp4").unlink()
    assert "no final.mp4" in why(p)


def test_an_upload_that_was_never_written_down(home, films):
    p = project(home, films, url="", previousTitles=["The title on YouTube"])
    age(p)
    assert why(p, [listed(title="the title on youtube ")]) == ""
    assert "isn't on YouTube yet" in why(p, [listed(title="Something else")])
    assert "isn't on YouTube yet" in why(p, [listed(title="A video"), listed(title="A video", video_id="otherotherx")])
    assert "another length" in why(p, [listed(title="A video", length_sec=60)])


def test_shorts_and_a_new_title_get_more_time(home, films):
    p = project(home, films)
    assert "still waits for Shorts" in why(p, rows=[row(decision="", status="Candidate")])
    assert why(p, [listed(91)], [row(decision="", status="Candidate")]) == ""
    assert why(p, rows=[row(decision="", status="Candidate", verdict="drop")]) == ""
    for left in ({"status": "Candidate"}, {"status": "Rendered"}, {"status": "Approved"}, {"status": "Approved", "decision": ""}):
        assert why(p, [listed(900)], [row(**left)]) == "a Short you picked isn't posted yet"
    for over in ("Posted", "Scheduled", "Rejected"):
        assert why(p, rows=[row(status=over)]) == ""
    assert why(p, rows=[row(), row("Another", status="Approved")]) == ""
    assert a.stays(analyze_project(p), [listed()], None, 30, NOW) == "the Shorts sheet couldn't be read"
    never = project(home, films, "Never any Shorts", shorts=False)
    assert "still waits for Shorts" in why(never) and why(never, [listed(91)]) == ""
    low = project(home, films, "Low", performanceCheck={"needs_repackaging": True})
    assert "a new title and thumbnail" in why(low, rows=[row("Low")]) and why(low, [listed(91)], [row("Low")]) == ""


def test_not_while_someone_works_on_it(home, films):
    p = project(home, films)
    put(p / "notes.md")
    assert why(p) == "its files changed in the last two days"
    age(p)
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=p / "broll")
    try:
        assert why(p) == "a program is using its files"
    finally:
        worker.kill()
        worker.wait()
    assert why(p) == ""


def test_brought_back_starts_counting_again(home, films):
    p = project(home, films)
    a.archive(a.Plan.make(p, a.KEEP), listed())
    a.restore("A video")
    assert "30 days after you brought it back" in why(p, [listed(400)])
    note = json.loads((p / a.NOTE).read_text())
    put(p / a.NOTE, json.dumps({**note, "restored_at": (NOW - timedelta(days=31)).isoformat()}))
    assert why(p, [listed(400)]) == ""


# ── The command ───────────────────────────────────────────────────────────────

def test_auto_takes_the_oldest_and_says_what_is_left(home, films, monkeypatch, capsys):
    for name in ("One", "Two", "Three"):
        project(home, films, name, url=f"https://youtu.be/{name.lower():x<11}")
    channel = [listed(d, video_id=f"{n:x<11}", title=n) for n, d in (("one", 40), ("two", 50), ("three", 5))]
    monkeypatch.setattr(a, "read_channel", lambda: channel)
    monkeypatch.setattr(a, "read_shorts", lambda: [row(n) for n in ("One", "Two", "Three")])
    there = lambda: sorted(d.name for d in a.YT_PROJECTS_DIR.iterdir())
    a.auto(30, a.KEEP, dry_run=True)
    said = capsys.readouterr().out
    assert "Archives  One" in said and "Stays     Three: it's due" in said and "2 to archive, 1 stay." in said and len(there()) == 3
    a.auto(30, a.KEEP, False)
    assert 'Archived "Two"' in (said := capsys.readouterr().out) and "1 more to do." in said and there() == ["One", "Three"]
    real = a.archive
    monkeypatch.setattr(a, "archive", lambda *x: (_ for _ in ()).throw(a.ArchiveError("no room")))
    with pytest.raises(a.ArchiveError, match="One: no room"):
        a.auto(30, a.KEEP, False)
    monkeypatch.setattr(a, "archive", real)
    a.auto(30, a.KEEP, False)
    assert "more to do" not in capsys.readouterr().out.split("Archived", 1)[1] and there() == ["Three"]
    a.auto(30, a.KEEP, False)
    assert capsys.readouterr().out == "Nothing to archive.\n"


def test_auto_needs_youtube_and_the_pc(home, films, monkeypatch):
    p = project(home, films)
    monkeypatch.setattr(a, "read_shorts", lambda: [row()])
    monkeypatch.setattr(a, "read_channel", lambda: [])
    with pytest.raises(a.ArchiveError, match="listed no videos"):
        a.auto(30, a.DELETE, False)
    put(home / "config/app.json", json.dumps({"peer": {"role": "laptop"}}))
    with pytest.raises(a.ArchiveError, match="on the PC"):
        a.auto(30, a.DELETE, False)
    assert (p / "raw.mp4").exists()


def run(home: Path, *args: str, module: str = "projects.archive", answer: str = "", env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-P", "-m", module, *args], input=answer, capture_output=True, text=True, cwd=home,
                          env={**os.environ, "HOME": str(home), "PHANTOM_PROJECTS_DIR": str(home / "Videos/YT Projects"), "PHANTOM_APP_CONFIG_DIR": str(home / "config"), "PYTHONPATH": str(Path(__file__).parent.parent), **(env or {})})


def test_by_hand(home, films):
    p = project(home, films)
    for answer in ("n\n", ""):
        r = run(home, "A video", answer=answer)
        assert r.returncode == 0 and "Cancelled" in r.stdout and "Deleted for good" not in r.stdout and p.exists()
    put(home / "config/app.json", json.dumps({"storage": {"recordings": "delete"}}))
    assert "Deleted for good" in run(home, "A video", "--dry-run").stdout and p.exists()
    r = run(home, str(p / "broll"), "--full", "--yes")     # as `cleanup --full` was called
    assert r.returncode == 0 and not p.exists() and (home / "Videos/YT Archive/A video/raw.mp4").exists(), r.stderr
    r = run(home, "A video", module="projects.restore")
    assert r.returncode == 0 and "Brought back" in r.stdout and p.exists()
    for wrong in ("../A video", "Nothing", ".hidden"):
        assert run(home, wrong, module="projects.restore").returncode == 1


def test_by_hand_without_a_link_keeps_the_recording(home, films):
    project(home, films, url="")
    r = run(home, "A video", "--recordings", "delete", "--yes")
    assert r.returncode == 0 and "no YouTube link" in r.stdout and (home / "Videos/YT Archive/A video/raw.mp4").exists(), r.stderr


def test_only_video_folders(home):
    for wrong in (str(home), str(home / "Videos/YT Projects"), "/etc"):
        r = run(home, wrong, "--yes")
        assert r.returncode == 1 and "isn't a video in" in r.stderr
