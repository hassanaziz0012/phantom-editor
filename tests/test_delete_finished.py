"""phantom projects delete-finished: which folders go, when, and that nothing else does (projects/delete_finished.py)."""

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from projects import cleanup, delete_finished as d
from projects.current_pipeline import analyze_project

NOW = datetime.now().astimezone()
LONG, SHORT, OTHER = "abcdefghij1", "shortshort1", "shortshort2"
LATER = NOW + timedelta(days=d.DAYS, minutes=1)


def wait(since: datetime = NOW) -> None:
    """A look a day until the day before the week is over. The app looks more often."""
    for day in range(d.DAYS):
        d.run(since + timedelta(days=day))


def put(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def age(folder: Path, at: datetime = NOW - timedelta(days=10)) -> None:
    for base, _, files in os.walk(folder):
        for f in files:
            os.utime(os.path.join(base, f), (at.timestamp(),) * 2, follow_symlinks=False)


@pytest.fixture(scope="session")
def film(tmp_path_factory):
    f = tmp_path_factory.mktemp("film") / "final.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:r=10:d=3", "-c:v", "libx264", str(f)], check=True)
    return f


class World:
    """A projects folder, and what YouTube and the sheet say."""

    def __init__(self, home: Path, film: Path):
        self.home, self.film, self.root = home, film, home / "Videos" / "YT Projects"
        self.root.mkdir(parents=True)
        self.channel, self.rows, self.asked, self.down = {}, [], 0, None
        self.out(LONG, 3)
        self.out(SHORT, 40)

    def out(self, video: str, seconds: float = 40, **more) -> None:
        self.channel[video] = {"video_id": video, "privacy": "public", "draft": False, "published": "2026-12-01T10:00:00", "length_sec": seconds} | more

    def project(self, name: str = "One", video: str = LONG, **meta) -> Path:
        p = self.root / name
        put(p / "metadata.json", json.dumps({"title": f"{name}, the title", "url": f"https://youtu.be/{video}"} | meta))
        put(p / "raw.mp4", "the recording")
        put(p / "outline.md")
        put(p / "thumbnails" / "1.png")
        shutil.copy(self.film, p / "final.mp4")
        age(p)
        return p

    def row(self, project: str = "One", clip: str = "c1", status: str = "Posted", decision: str = "Selected", urls: str = f"https://youtube.com/shorts/{SHORT}", **more) -> None:
        self.rows.append({"long video url": f"https://youtu.be/{LONG}", "project": project, "clip id": clip, "title": f"Clip {clip}", "status": status, "decision": decision, "posted urls": urls} | more)

    def ask(self, what):
        self.asked += 1
        if self.down:
            raise self.down
        return what

    def note(self, name: str = "One") -> dict:
        f = self.root / name / d.NOTE
        return json.loads(f.read_text()) if f.exists() else {}

    def posts(self, name: str = "One", video: str = LONG, state: str = "up", **channels) -> None:
        put(self.home / "data/announcements.json", json.dumps({name: {"state": state, "url": video and f"https://youtu.be/{video}", "channels": {c: {"state": s} for c, s in channels.items()}}}))

    def settings(self, text: str) -> None:
        put(self.home / "config/app.json", text)

    def record(self) -> dict:
        return json.loads((self.home / "data" / "finished.json").read_text())

    def files(self) -> list[str]:
        return sorted(str(p.relative_to(self.home)) for p in (self.home / "Videos").rglob("*"))


@pytest.fixture
def w(tmp_path, monkeypatch, film):
    world = World(tmp_path, film)
    monkeypatch.setattr(d, "YT_PROJECTS_DIR", world.root)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PHANTOM_APP_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PHANTOM_APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(d, "read_channel", lambda: world.ask(world.channel))
    monkeypatch.setattr(d, "read_shorts", lambda: world.ask(world.rows))
    return world


def why(w, name="One"):
    return d.unfinished(analyze_project(w.root / name), w.channel, w.rows, NOW)


# ── The week ─────────────────────────────────────────────────────────────────

def test_the_whole_folder_goes_seven_days_after_phantom_sees_it(w, capsys):
    p = w.project()
    put(p / "notes of my own.txt")
    w.project("Two", OTHER)
    w.row()
    d.run(NOW)
    assert p.is_dir() and w.note() == {"since": NOW.isoformat(timespec="seconds"), "undecided": 0, "seen": NOW.isoformat(timespec="seconds")} and not w.note("Two")
    wait()
    d.run(NOW + timedelta(days=6, hours=23))
    assert p.is_dir() and w.note()["since"] == NOW.isoformat(timespec="seconds")
    d.run(LATER)
    assert not p.exists() and [f.name for f in w.root.iterdir()] == ["Two"] and (w.root / "Two/raw.mp4").exists()
    gone = w.record()["deleted"]
    assert [(g["name"], g["title"], g["url"]) for g in gone] == [("One", "One, the title", f"https://youtu.be/{LONG}")] and gone[0]["size"] > 1000
    assert "Deleted   One" in capsys.readouterr().out


def test_a_video_finished_long_ago_gets_the_same_week(w):
    w.project()
    w.out(LONG, 3, published="2025-01-01T10:00:00")
    w.row()
    d.run(NOW)
    assert (w.root / "One/raw.mp4").exists()


def test_keep(w):
    p = w.project()
    w.row()
    wait()
    put(p / d.KEEP, "")
    d.run(LATER)
    d.run(LATER + timedelta(days=100))
    assert p.is_dir()
    (p / d.NOTE).unlink()       # not kept after all: a whole new week
    (p / d.KEEP).unlink()
    wait(LATER)
    assert p.is_dir()
    d.run(LATER + timedelta(days=d.DAYS, minutes=1))
    assert not p.exists()


def test_keep_pressed_while_it_runs(w, monkeypatch):
    p = w.project()
    w.row()
    wait()
    monkeypatch.setattr(d, "in_use", lambda folder: put(folder / d.KEEP, "") and False)
    d.run(LATER)
    assert p.is_dir() and (p / d.KEEP).exists()


def test_one_more_short_starts_the_week_again(w):
    p = w.project()
    w.row()
    wait()
    w.row(clip="c2", status="", urls="")
    d.run(LATER)
    assert p.is_dir() and w.note() == {}
    w.rows[-1] |= {"status": "Posted", "posted urls": f"https://youtube.com/shorts/{SHORT}"}
    d.run(LATER)
    assert w.note()["since"] == LATER.isoformat(timespec="seconds") and p.is_dir()


def test_a_clock_that_was_wrong(w):
    p = w.project()
    w.row()
    put(p / d.NOTE, json.dumps({"since": (NOW + timedelta(days=300)).isoformat()}))
    d.run(NOW)
    assert w.note()["since"] == NOW.isoformat(timespec="seconds")
    put(p / d.NOTE, json.dumps({"since": "nonsense"}))
    d.run(NOW)
    assert p.is_dir() and w.note()["since"] == NOW.isoformat(timespec="seconds")


# ── A folder that was away ───────────────────────────────────────────────────

def test_brought_back_after_a_while(w):
    p = w.project()
    w.row()
    wait()
    p.rename(w.home / "away")
    d.run(LATER)
    (w.home / "away").rename(p)
    back = LATER + timedelta(days=20)
    d.run(back)
    assert p.is_dir() and w.note()["since"] == back.isoformat(timespec="seconds"), "a whole new week"
    wait(back)
    assert p.is_dir()
    d.run(back + timedelta(days=d.DAYS, minutes=1))
    assert not p.exists()


@pytest.mark.parametrize("seen", [{}, {"seen": "nonsense"}, {"seen": (LATER + timedelta(days=1)).isoformat()}, {"seen": (LATER - timedelta(days=3)).isoformat()}])
def test_a_note_that_doesnt_say_the_folder_was_there(w, seen):
    p = w.project()
    w.row()
    put(p / d.NOTE, json.dumps({"since": NOW.isoformat(), "undecided": 0} | seen))
    d.run(LATER)
    assert p.is_dir() and w.note()["since"] == LATER.isoformat(timespec="seconds")


@pytest.mark.parametrize("full", [[], ["--full"]])
def test_the_archive_gets_no_countdown(w, monkeypatch, full):
    p = w.project()
    due(w)
    put(p / d.KEEP, "")
    monkeypatch.setattr(cleanup, "YT_PROJECTS_DIR", w.root)
    monkeypatch.setattr(cleanup, "YT_ARCHIVE_DIR", w.home / "Archive")
    monkeypatch.setattr("sys.argv", ["cleanup", str(p), "-y", *full])
    cleanup.main()
    away = w.home / "Archive/One"
    assert not p.exists() and (away / "metadata.json").exists() and (away / d.KEEP).exists() and not (away / d.NOTE).exists()


# ── Switched off ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("settings", [
    '{"storage": {"delete_finished": false}}', '{"storage": {"delete_finished": "yes"}}', '{"storage": {"delete_finished": null}}', '{"storage": true}',
    "[]", "null", "", '{"storage": {"delete_fin', '{"peer": {"role": "something"}}', '{"peer": "pc"}'])
def test_off_means_off(w, capsys, settings):
    p = w.project()
    due(w)
    half = put(w.root / f"{d.DELETING}0a1b2c3d/x")
    w.settings(settings)
    before, note = w.files(), w.note()
    d.run(LATER)
    assert p.is_dir() and half.exists() and w.files() == before and w.note() == note
    assert "deleting is off" in capsys.readouterr().out


@pytest.mark.parametrize("settings", [None, "{}", '{"storage": {"delete_finished": true}, "peer": {"role": "pc"}}', '{"peer": {"ssh_host": "x"}}'])
def test_on(w, settings):
    p = w.project()
    if settings:
        w.settings(settings)
    due(w)
    d.run(LATER)
    assert not p.exists()


def test_switched_off_while_it_runs(w, monkeypatch):
    p = w.project()
    due(w)
    monkeypatch.setattr(d, "in_use", lambda _: w.settings('{"storage": {"delete_finished": false}}'))
    d.run(LATER)
    assert p.is_dir()


# ── What counts as finished ──────────────────────────────────────────────────

def test_finished(w):
    w.project()
    w.row()
    assert why(w) == ("", 0)
    w.row(clip="c2", status="Rejected", urls="")
    w.row(clip="c3", status="Candidate", decision="Discarded", urls="")
    w.row(clip="c4", status="", decision="", urls="", verdict="DROP")
    w.row(clip="c5", status="Candidate", decision="", urls="")
    w.row(clip="c6", status="", decision="", urls="")
    w.row("Somebody else's", "c7", status="Approved", urls="")
    assert why(w) == ("", 2), "clips nobody decided on don't hold it, but are told"


@pytest.mark.parametrize("change, says", [
    (dict(), "no Shorts on YouTube"),
    (dict(status="Candidate", decision="", urls=""), "no Shorts on YouTube"),
    (dict(status="Rejected", urls=""), "no Shorts on YouTube"),
    (dict(status="", urls=""), "isn't posted yet"),
    (dict(status="Candidate", urls=""), "isn't posted yet"),
    (dict(status="Rendered", urls=""), "isn't posted yet"),
    (dict(status="Approved", urls=""), "isn't posted yet"),
    (dict(status="Something new", decision=""), "isn't posted yet"),
    (dict(status="Posted", urls=""), "isn't public"),
    (dict(status="Scheduled", urls="https://youtube.com/shorts/notyetnotye"), "isn't public"),
    (dict(status="Posted", urls="https://www.tiktok.com/@me/video/1"), "isn't public"),
])
def test_shorts_that_arent_out_keep_it(w, change, says):
    w.project()
    if change:
        w.row(**change)
    assert says in why(w)[0]
    if change and "no Shorts" not in says:
        w.row(clip="c2")
        assert says in why(w)[0], "one that is out doesn't make up for it"


@pytest.mark.parametrize("video", [
    {"privacy": "private"}, {"privacy": "unlisted"}, {"draft": True}, {"published": None}, {"published": (NOW + timedelta(days=1)).isoformat()}, {"privacy": None}])
def test_only_public_counts(w, video):
    w.project()
    w.row()
    w.out(SHORT, 40, **video)
    assert "isn't public" in why(w)[0]
    w.out(SHORT)
    w.out(LONG, 3, **video)
    assert "isn't public" in why(w)[0]


def test_the_long_video_has_to_be_this_one(w):
    p = w.project()
    w.row()
    w.out(LONG, 9)
    assert "another length" in why(w)[0]
    w.out(LONG, None)
    assert "another length" in why(w)[0]
    w.out(LONG, 4)
    assert not why(w)[0]
    del w.channel[LONG]
    assert "isn't public" in why(w)[0]
    w.out(LONG, 3)
    put(p / "metadata.json", json.dumps({"title": "x"}))
    assert "isn't on YouTube" in why(w)[0]
    put(p / "metadata.json", json.dumps({"title": "x", "videoId": LONG}))
    assert not why(w)[0]
    put(p / "metadata.json", "{half")
    assert "no readable metadata" in why(w)[0]
    (p / "metadata.json").unlink()
    assert "no readable metadata" in why(w)[0]


def test_no_finished_film(w):
    p = w.project()
    w.row()
    put(p / "final.mp4", "broken")
    assert "no final.mp4" in why(w)[0]


def test_a_rendered_short_nobody_wrote_down(w):
    p = w.project()
    w.row()
    put(p / "shorts/01-a/short.mp4")
    put(p / "shorts/01-a/meta.json", json.dumps({"id": "c1"}))
    assert not why(w)[0]
    put(p / "shorts/02-b/short.mp4")
    assert "02-b isn't in the sheet" in why(w)[0]


def test_shorts_of_an_earlier_video_with_this_name(w):
    w.project()
    w.row(**{"long video url": f"https://youtu.be/{OTHER}"})
    assert "no Shorts on YouTube" in why(w)[0]
    w.rows[0]["long video url"] = ""
    assert "no Shorts on YouTube" in why(w)[0]
    w.row(clip="c2", **{"long video url": f"https://www.youtube.com/watch?v={LONG}"})
    assert not why(w)[0]
    w.row(clip="c3", status="Approved", urls="", **{"long video url": f"https://youtu.be/{OTHER}"})
    assert "isn't posted yet" in why(w)[0], "one that waits holds it, whoever's it is"


@pytest.mark.parametrize("state", ["waiting", "pending", "sending", "failed", "something new", None])
def test_posts_that_arent_sent_keep_it(w, state):
    w.project()
    w.row()
    w.posts(x="sent", email=state)
    assert "posts or an email" in why(w)[0]
    w.posts("Its old name", x="sent", email=state)
    assert "posts or an email" in why(w)[0], "the video is the same"
    w.posts("Another", OTHER, x=state)
    assert not why(w)[0]


def test_posts_that_are_done(w):
    w.project()
    w.row()
    w.posts(x="sent", email="dismissed")
    assert not why(w)[0]
    w.posts()
    assert not why(w)[0]
    w.posts(state="uploading", video=None)
    assert "posts or an email" in why(w)[0]


@pytest.mark.parametrize("text", ["", "[]", "null", '{"One": {"sta', '{"One": {}}', '{"One": null}', '{"One": {"state": "up", "url": null, "channels": null}}', '{"Two": {"state": "up"}}'])
def test_posts_that_cant_be_read_keep_it(w, text):
    w.project()
    w.row()
    put(w.home / "data/announcements.json", text)
    assert "posts or an email" in why(w)[0]


def test_waiting_for_a_new_thumbnail(w):
    check = {"checked_at": "2026-12-04T10:00:00", "needs_repackaging": True, "title": "One, the title"}
    w.project(performanceCheck=check)
    w.row()
    p = analyze_project(w.root / "One")
    p.stage_num = d.REPACKAGE_STAGE
    assert "new title and thumbnail" in d.unfinished(p, w.channel, w.rows, NOW)[0]


# ── Answers that don't come ──────────────────────────────────────────────────

def test_no_answer_deletes_nothing_and_keeps_the_week(w, capsys, monkeypatch):
    p = w.project()
    w.row()
    wait()
    w.down = RuntimeError("signed out")
    with pytest.raises(d.CantTell):
        d.run(LATER)
    assert p.is_dir() and w.note()["since"]
    monkeypatch.setattr("sys.argv", ["x"])
    d.main()            # the last good look was today: not worth a word
    put(w.home / "data/finished.json", json.dumps({"checked_at": (NOW - timedelta(days=4)).isoformat()}))
    with pytest.raises(SystemExit):
        d.main()
    assert "signed out" in capsys.readouterr().err


def test_a_sheet_without_the_columns(monkeypatch):
    monkeypatch.setattr("projects.google_sheet_utils.get_sheets_service", lambda: None)
    monkeypatch.setattr("projects.google_sheet_utils.get_spreadsheet_id", lambda _: "x")
    monkeypatch.setattr("shorts.sheet._read_headers", lambda *_: ["Clip ID", "Project"])
    with pytest.raises(d.CantTell, match="has no column"):
        d.read_shorts()


def test_nothing_to_ask_about(w):
    put(w.root / "New" / "outline.md")
    d.run(NOW)
    assert not w.asked


# ── Only that folder ─────────────────────────────────────────────────────────

def due(w, name="One"):
    w.row(name)
    wait()


def test_odd_names(w):
    names = ["-rf *", "a 'b' \"c\" $(touch x)", "späte  Nacht 🎬", "x\ny", "..dots", "%2e%2e"]
    for n in names:
        if not n.startswith("."):
            w.project(n)
            w.row(n)
    w.project("Stays", OTHER)
    wait()
    d.run(LATER)
    assert [p.name for p in w.root.iterdir()] == ["Stays"]
    assert sorted(p.name for p in w.root.parent.iterdir()) == ["YT Projects"]


def test_links_inside_are_only_unlinked(w):
    outside = put(w.home / "Music/loop.mp3")
    folder = put(w.home / "Clips/a.mp4").parent
    p = w.project()
    (p / "music.mp3").symlink_to(outside)
    (p / "clips").symlink_to(folder)
    (p / "up").symlink_to(w.root)
    w.project("Two", OTHER)
    due(w)
    d.run(LATER)
    assert not p.exists() and outside.exists() and (folder / "a.mp4").exists() and (w.root / "Two/raw.mp4").exists()


def test_a_project_that_is_a_link_stays(w):
    p = w.project()
    real = w.home / "Elsewhere"
    p.rename(real)
    p.symlink_to(real)
    due(w)
    d.run(LATER)
    assert p.is_symlink() and (real / "raw.mp4").exists() and not (real / d.NOTE).exists()


def test_a_folder_that_was_swapped_meanwhile(w):
    p = w.project()
    inode = os.lstat(p).st_ino
    p.rename(w.home / "moved")
    put(p / "new.txt")
    with pytest.raises(d.Unsafe):
        d.delete_folder(w.root, "One", inode)
    assert (p / "new.txt").exists()


@pytest.mark.parametrize("name", ["", ".", "..", "../YT Projects", "a/b", "/", "/etc", ".hidden", "x\0y", "raw.txt", "link"])
def test_names_that_are_refused(w, name):
    w.project()
    put(w.root / "raw.txt")
    (w.root / "link").symlink_to(w.root / "One")
    before = w.files()
    with pytest.raises((d.Unsafe, OSError)):
        d.delete_folder(w.root, name, os.stat(w.root).st_ino)
    assert w.files() == before


def test_another_disk_inside(w, monkeypatch):
    p = w.project()
    due(w)
    real = d.mounts()
    monkeypatch.setattr(d, "mounts", lambda: [*real, (str(p / "broll"), "ext4")])
    d.run(LATER)
    assert p.is_dir()


def test_places_that_cant_be_the_projects_folder(w, monkeypatch):
    for bad, says in ((w.home / "not there", "connected"), (w.home, "can't be"), (Path("/"), "can't be"), (w.home.parent, "can't be")):
        monkeypatch.setattr(d, "YT_PROJECTS_DIR", bad)
        with pytest.raises(d.Unsafe, match=says):
            d.projects_root()
    monkeypatch.setattr(d, "YT_PROJECTS_DIR", w.root)
    for kind in ("fuse.sshfs", "nfs4", "cifs", "fuse.rclone"):
        monkeypatch.setattr(d, "mounts", lambda kind=kind: [("/", "ext4"), (str(w.root.parent), kind)])
        with pytest.raises(d.Unsafe, match="another computer"):
            d.projects_root()
    monkeypatch.setattr(d, "mounts", lambda: [("/", "ext4"), (str(w.root), "fuseblk")])
    assert d.projects_root() == w.root


def test_an_empty_folder_where_the_drive_goes(w):
    d.run(NOW)
    assert w.root.is_dir()


def test_not_on_the_laptop(w):
    p = w.project()
    due(w)
    put(w.home / "config/app.json", json.dumps({"peer": {"role": "laptop"}}))
    with pytest.raises(d.Unsafe, match="on the PC"):
        d.run(LATER)
    assert p.is_dir()


def test_work_in_progress_waits(w, capsys):
    p = w.project()
    due(w)
    d.run(LATER, skip={"One"})
    assert p.is_dir()
    with open(p / "raw.mp4"):
        other = subprocess.Popen(["sleep", "30"], cwd=p)
        d.run(LATER)
        other.kill()
        other.wait()
    assert p.is_dir()
    put(p / "broll/new.txt")
    os.utime(p / "broll/new.txt", (LATER.timestamp() - 3600,) * 2)
    d.run(LATER)
    assert p.is_dir()
    said = capsys.readouterr().out
    assert all(s in said for s in ("Phantom is working on it", "a program is using", "changed in the last two days"))
    d.run(LATER + timedelta(days=1))
    d.run(LATER + timedelta(days=2, hours=1))
    assert not p.exists()


def test_cut_off_while_deleting(w, monkeypatch):
    w.project()
    due(w)
    half = w.root / f"{d.DELETING}0a1b2c3d"
    with monkeypatch.context() as m:
        m.setattr(d.shutil, "rmtree", lambda _: (_ for _ in ()).throw(OSError("read-only")))
        d.run(LATER)
    left = [p for p in w.root.iterdir()]
    assert len(left) == 1 and left[0].name.startswith(d.DELETING) and w.record()["deleted"][0]["name"] == "One"
    left[0].rename(half)
    put(w.root / f"{d.DELETING}mine/x")
    (w.root / f"{d.DELETING}ffffffff").symlink_to(w.home)
    d.run(LATER)
    assert sorted(p.name for p in w.root.iterdir()) == [f"{d.DELETING}ffffffff", f"{d.DELETING}mine"] and w.home.is_dir()


def test_dry_run_changes_nothing(w, capsys):
    w.project()
    w.row()
    before = w.files()
    d.run(NOW, dry_run=True)
    assert w.files() == before and "starts now" in capsys.readouterr().out
    wait()
    before = w.files()
    d.run(LATER, dry_run=True)
    assert w.files() == before and "Deletes   One" in capsys.readouterr().out


def test_one_run_at_a_time(w, capsys, monkeypatch):
    monkeypatch.setattr("sys.argv", ["x"])
    with d._one_at_a_time():
        d.main()
    assert "another run is going" in capsys.readouterr().out
