#!/usr/bin/env python3
"""
Archive finished videos, so their files don't pile up.

    phantom projects archive <project>     archive one video now: shows what happens and asks once (--yes skips it)
    phantom projects archive --auto        the next finished video that's old enough, without asking (the app runs this)
    phantom projects archive --auto --dry-run     what --auto would do, and why every other video stays
    phantom projects restore <name>        bring one back to YT Projects, ready to work on

What archiving does to a project:
  1. Deletes the files that are copies or can be made again from what stays (`removable`).
  2. Keeps the recording and the finished videos as they are, or swaps them for smaller copies, or deletes the
     recording (--recordings keep | small | delete, by default what the app's Settings say).
  3. Moves the folder to YT Archive. The Sheets sync then marks the project's row Archived.
Every other file is kept as it is, also videos Phantom doesn't know: a clip or a voice-over that was put there by hand
can't be made again.

--auto only takes a video that YouTube Studio itself lists as public for --days days, with the length of the
project's final.mp4: project folders don't always say whether a video went up, and a wrong link in metadata.json must
never cost a recording. `stays` has the other reasons to leave one alone.

It can be cut off anywhere and run again: a file is replaced only by a finished and checked one, and the folder is
moved in one step (or copied, compared and only then removed, when YT Archive is on another disk).
"""

import argparse
import errno
import fcntl
import filecmp
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from projects.current_pipeline import REPACKAGE_STAGE, VideoProject, analyze_project, get_all_projects
from projects.pipeline.state import STATE_FILENAME, file_fingerprint
from shared.jsonio import read_cache, write_json_atomic
from shared.media import VIDEO_EXTENSIONS, probe_duration
from shared.paths import YT_PROJECTS_DIR
from youtube_api.video_id import extract_video_id

ARCHIVE_DIRNAME = "YT Archive"
# In the project's folder: what was done to it, and when it was archived or brought back
NOTE = ".phantom-archive.json"
KEEP, SMALL, DELETE = "keep", "small", "delete"
AFTER_DAYS = 30
# A video that still waits for something only Hassan decides (Shorts, a new title and thumbnail) gets this many times longer
PATIENCE = 3
# Nothing is archived while its files are still being worked on
QUIET = timedelta(days=2)
# YouTube gives whole seconds
LENGTH_TOLERANCE = 2.0
# A Short with one of these in the sheet needs its files no longer
SHORT_SETTLED = {"rejected", "scheduled", "posted"}

# The smaller copies: HEVC, every frame and sound track kept. On a talking head with screen recordings about a fifth of
# the size or less. Slow, so it runs at the lowest priority.
SMALL_ARGS = ["-c:v", "libx265", "-preset", "fast", "-crf", "25", "-tag:v", "hvc1", "-x265-params", "log-level=error"]
SMALL_CODECS = {"hevc", "av1", "vp9"}   # small already
SMALL_CONTAINERS = {".mp4", ".mov", ".mkv", ".m4v"}
WORTH_IT = 0.8           # a copy bigger than this share of the original isn't used
ALIKE = 0.95             # lowest average SSIM a smaller copy may have against its original (see `likeness`)


class ArchiveError(Exception):
    pass


# ── Where things are ──────────────────────────────────────────────────────────

def _disk(path: Path) -> int:
    """The disk a path is on, or would be on."""
    while not path.exists():
        path = path.parent
    return path.stat().st_dev


def archive_dirs() -> list[Path]:
    """Where archived videos go (first) and where older ones may be.

    ~/Videos/YT Archive, unless the projects are on another disk: then next to them, so archiving never fills the
    system disk. PHANTOM_ARCHIVE_DIR (e.g. in .env) overrides both.
    """
    if os.environ.get("PHANTOM_ARCHIVE_DIR"):
        return [Path(os.environ["PHANTOM_ARCHIVE_DIR"]).expanduser()]
    usual = YT_PROJECTS_DIR.parent / ARCHIVE_DIRNAME
    beside = YT_PROJECTS_DIR.resolve().parent / ARCHIVE_DIRNAME
    if beside == usual.resolve() or _disk(usual) == _disk(YT_PROJECTS_DIR):
        return [usual]
    return [beside, usual]


def find_project(name: str | None) -> Path:
    """The project folder from a name, a path or the current directory; a path inside a project means that project."""
    root = YT_PROJECTS_DIR.resolve()
    if name and "/" not in name and (root / name).is_dir():
        return root / name
    path = Path(name).expanduser().resolve() if name else Path.cwd().resolve()
    if path == root or root not in path.parents or not path.is_dir():
        raise ArchiveError(f"{name or path} isn't a video in {YT_PROJECTS_DIR}.")
    return root / path.relative_to(root).parts[0]


def app_settings(part: str) -> dict:
    """A part of the app's settings on this computer (app.json)."""
    folder = os.environ.get("PHANTOM_APP_CONFIG_DIR") or "~/.config/phantom"
    saved = read_cache(Path(folder).expanduser() / "app.json").get(part)
    return saved if isinstance(saved, dict) else {}


def format_size(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB"):
        if num_bytes < 1000:
            return f"{num_bytes:.0f} {unit}"
        num_bytes /= 1000
    return f"{num_bytes:.1f} GB"


def folder_size(folder: Path) -> int:
    """Bytes on disk; a file with two names in the folder counts once, and the archive's own note doesn't."""
    seen = {}
    for root, _, files in os.walk(folder):
        for name in files:
            if name == NOTE:
                continue
            try:
                st = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            seen[(st.st_dev, st.st_ino)] = st.st_size
    return sum(seen.values())


# ── What can go ───────────────────────────────────────────────────────────────

def _real(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_size > 0


def _same(a: Path, b: Path) -> bool:
    return _real(a) and _real(b) and a.stat().st_size == b.stat().st_size and filecmp.cmp(a, b, shallow=False)


def removable(project: Path) -> list[Path]:
    """The files and folders in a project that are a copy of something that stays, or that Phantom makes again from it.

    By exact name only, and only when what they're made from is there.
    """
    out = []
    final, face = project / "final.mp4", project / "final-face.mp4"
    film = _real(final) or _real(face)
    # The edit's own sound files, made again from the recording
    if _real(project / "raw.mp4") and _real(final):
        out += [project / n for n in ("raw-audio.wav", "processed-audio.wav")]
    # A render or download that was cut off
    if _real(final):
        out += [project / n for n in ("final.part.mp4", "final.tmp.mp4", "raw-audio.part.wav", "processed-audio.part.wav")]

    shorts = project / "shorts"
    builds = [project / "broll"] + (sorted(d / "broll" for d in shorts.iterdir() if d.is_dir() and not d.is_symlink()) if shorts.is_dir() else [])
    for broll in builds:
        if not broll.is_dir() or broll.is_symlink():
            continue
        video, renders = broll / "assets" / "video", broll / "renders"
        if film:
            out += [video / n for n in ("face.mp4", "face.tmp.mp4", "pip.mp4", "pip.tmp.mp4")]
        if (broll / "scripts" / "scenes.py").is_file():   # what every scene is drawn from
            out += [renders / n for n in ("packed.mp4", "packed-test.mp4", "test.mp4", "win")]
        # render.sh delivers the B-roll cut by copying it to final.mp4. A Short's own broll.mp4 is a part of it, so it stays.
        if broll.parent == project and _same(renders / "broll.mp4", final):
            out.append(renders / "broll.mp4")
        out.append(broll / "node_modules")
    return [p for p in out if (p.is_file() or p.is_dir()) and not p.is_symlink()]


def videos(project: Path) -> dict[str, Path]:
    """The recording and the finished videos: what --recordings is about."""
    found = {}
    for stem in ("raw", "final", "final-face"):
        for p in sorted(project.glob(f"{stem}.*"), key=lambda p: (p.suffix != ".mp4", p.name)):   # .mp4 is what Phantom makes
            if p.stem == stem and p.suffix.lower() in VIDEO_EXTENSIONS and _real(p):
                found[stem] = p
                break
    return found


def delete(path: Path) -> None:
    shutil.rmtree(path) if path.is_dir() else path.unlink()


# ── Smaller copies ────────────────────────────────────────────────────────────

def _streams(path: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-count_packets", "-show_entries",
         "stream=codec_type,codec_name,nb_read_packets,width,height:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    if r.returncode:
        raise ArchiveError(f"{path.name} can't be read: {r.stderr.strip()[-300:]}")
    data = json.loads(r.stdout)
    of = lambda kind: [s for s in data["streams"] if s["codec_type"] == kind]
    return {"video": of("video"), "audio": of("audio"), "seconds": float(data["format"].get("duration") or 0)}


def _ffmpeg(*args: str) -> str:
    """Runs at the lowest priority for the processor and the disk. Returns what ffmpeg said."""
    quiet = ["nice", "-n", "19"] + (["ionice", "-c", "3"] if shutil.which("ionice") else [])
    r = subprocess.run([*quiet, "ffmpeg", "-nostdin", "-hide_banner", "-y", *args], capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise ArchiveError(f"ffmpeg failed: {r.stderr.strip()[-500:]}")
    return r.stderr


def likeness(copy: Path, original: Path) -> float:
    """Average SSIM of every frame at a quarter of the size (1 is identical), where a camera's grain doesn't count and a
    wrong, broken or shifted picture does. Decodes both files whole, so a damaged copy fails here too."""
    small = "scale=iw/4:-2:flags=area"
    said = _ffmpeg("-xerror", "-i", str(copy), "-i", str(original), "-lavfi", f"[0:v:0]{small}[a];[1:v:0]{small}[b];[a][b]ssim", "-f", "null", "-")
    found = re.findall(r"SSIM .*All:(-?[0-9.]+)", said)
    if not found:
        raise ArchiveError(f"the smaller copy couldn't be compared: {said.strip()[-300:]}")
    return float(found[-1])


def shrink(path: Path) -> Optional[Path]:
    """A smaller, checked copy beside ``path`` (not in its place yet), or None when it isn't worth it."""
    before = _streams(path)
    if path.suffix.lower() not in SMALL_CONTAINERS or len(before["video"]) != 1 or before["video"][0]["codec_name"] in SMALL_CODECS:
        return None
    if shutil.disk_usage(path.parent).free < path.stat().st_size:
        raise ArchiveError(f"there's no room on the disk to make a smaller copy of {path.name}")
    part = path.with_name(f".{path.stem}.small{path.suffix}")
    try:
        _ffmpeg("-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0", *SMALL_ARGS, "-fps_mode", "passthrough",
                "-c:a", "copy", *(["-movflags", "+faststart"] if path.suffix.lower() != ".mkv" else []), str(part))
        after = _streams(part)
        if part.stat().st_size > WORTH_IT * path.stat().st_size:
            part.unlink()
            return None
        frames = lambda s: [(v["width"], v["height"], int(v["nb_read_packets"])) for v in s["video"]] + [int(a["nb_read_packets"]) for a in s["audio"]]
        if frames(after) != frames(before) or abs(after["seconds"] - before["seconds"]) > 0.1:
            raise ArchiveError(f"the smaller copy of {path.name} isn't complete")
        if (alike := likeness(part, path)) < ALIKE:
            raise ArchiveError(f"the smaller copy of {path.name} looks too different ({alike:.3f})")
        st = path.stat()
        with open(part, "rb+") as f:
            os.fsync(f.fileno())
        os.utime(part, ns=(st.st_atime_ns, st.st_mtime_ns))   # stages go by which file is newer
        return part
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _tell_pipeline(project: Path, raw: Path, before: dict) -> None:
    """The edit's record of the recording follows the smaller copy, or a later run would take it for a new recording."""
    path = project / STATE_FILENAME
    state = read_cache(path)
    changed = False
    for step in (state.get("steps") or {}).values():
        inputs = step.get("inputs") if isinstance(step, dict) else None
        if isinstance(inputs, dict) and inputs.get("raw") == before:
            inputs["raw"], changed = file_fingerprint(raw), True
    if changed:
        write_json_atomic(path, state)


# ── When ──────────────────────────────────────────────────────────────────────

def _when(text: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(text)).astimezone()
    except ValueError:
        return None


def on_youtube(project: VideoProject, channel: list[dict]) -> tuple[Optional[dict], str]:
    """This project's video in Studio's list, or None and why not.

    By the link in metadata.json, else by a title it has or had (an upload isn't always written down). Either way the
    length has to match final.mp4.
    """
    final = project.path / "final.mp4"
    if not _real(final):
        return None, "it has no final.mp4 to compare with YouTube"
    found = None
    if project.yt_url:
        wanted = extract_video_id(project.yt_url)
        found = next((v for v in channel if v["video_id"] == wanted), None)
        if found is None:
            return None, "its video isn't on the channel"
    else:
        meta = read_cache(project.path / "metadata.json")
        ideas = [t.get("title") if isinstance(t, dict) else t for t in meta.get("titles") or []]
        names = {str(t).strip().casefold() for t in [meta.get("title"), *ideas, *(meta.get("previousTitles") or [])] if t}
        same = [v for v in channel if (v.get("title") or "").strip().casefold() in names]
        if len(same) != 1:
            return None, "it isn't on YouTube yet, as far as Phantom can tell"
        found = same[0]
    try:
        seconds = probe_duration(final)
    except RuntimeError:
        return None, "its final.mp4 can't be read"
    if found.get("length_sec") is None or abs(found["length_sec"] - seconds) > LENGTH_TOLERANCE:
        return None, "the video on YouTube has another length than final.mp4"
    return found, ""


def in_use(project: Path) -> bool:
    """Whether a program works in the project's folder or has one of its files open (only what this user can see)."""
    root = str(project.resolve())
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            links = [proc / "cwd", *(proc / "fd").iterdir()]
        except OSError:
            continue
        for link in links:
            try:
                to = os.readlink(link)
            except OSError:
                continue
            if to == root or to.startswith(root + "/"):
                return True
    return False


def last_change(project: Path) -> datetime:
    newest = 0.0
    for root, _, files in os.walk(project):
        for name in files:
            if name == NOTE:
                continue
            try:
                newest = max(newest, os.lstat(os.path.join(root, name)).st_mtime)
            except OSError:
                pass
    return datetime.fromtimestamp(newest).astimezone()


def shorts_left(project: VideoProject, rows: Optional[list[dict]]) -> tuple[bool, bool]:
    """(a Short was picked and isn't out yet, nobody has decided yet)."""
    if not project.shorts_planned and not project.shorts_built:
        return False, True
    mine = [r for r in rows or [] if r.get("project") == project.name and r.get("verdict", "").lower() != "replaced"]
    status = lambda r: r.get("status", "").lower()
    picked = any(status(r) in ("rendered", "approved") or (r.get("decision") == "Selected" and status(r) not in SHORT_SETTLED) for r in mine)
    asked = [r for r in mine if r.get("verdict", "").lower() != "drop" and not r.get("decision") and status(r) in ("", "candidate")]
    return picked, bool(asked)


def stays(project: VideoProject, channel: list[dict], rows: Optional[list[dict]], days: int, now: datetime) -> str:
    """Why --auto leaves this project alone, or "" to archive it. ``rows``: the Short Videos tab, None if it couldn't be read."""
    video, why = on_youtube(project, channel)
    if video is None:
        return why
    published = _when(video.get("published"))
    if video.get("privacy") != "public" or published is None:
        return "its video isn't public"
    if rows is None and project.shorts_planned:
        return "the Shorts sheet couldn't be read"
    picked, undecided = shorts_left(project, rows)
    if picked:
        return "a Short you picked isn't posted yet"
    back = _when(read_cache(project.path / NOTE).get("restored_at"))
    since = max(published, back) if back else published
    waiting = undecided or project.stage_num == REPACKAGE_STAGE
    due = since + timedelta(days=days * (PATIENCE if waiting else 1))
    if due > now:
        what = "you brought it back" if back and back >= published else "it went public"
        reason = f"{days * PATIENCE} days after {what}, because it still waits for {'Shorts' if undecided else 'a new title and thumbnail'}" if waiting else f"{days} days after {what}"
        return f"it's due on {due:%b %-d, %Y}: {reason}"
    if last_change(project.path) + QUIET > now:
        return "its files changed in the last two days"
    if in_use(project.path):
        return "a program is using its files"
    return ""


# ── Doing it ──────────────────────────────────────────────────────────────────

@dataclass
class Plan:
    project: Path
    recordings: str
    remove: list[Path] = field(default_factory=list)   # copies, and what can be made again
    small: list[Path] = field(default_factory=list)
    gone: list[Path] = field(default_factory=list)     # the recording, with --recordings delete

    @classmethod
    def make(cls, project: Path, recordings: str) -> "Plan":
        plan = cls(project, recordings, removable(project))
        found = videos(project)
        if recordings != KEEP and "final" in found:
            if recordings == DELETE:
                plan.gone = [found[k] for k in ("raw", "final-face") if k in found]
            plan.small = [p for p in found.values() if p not in plan.gone]
        return plan


@contextmanager
def _one_at_a_time():
    lock = Path.home() / ".cache" / "phantom-editor" / "archive.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ArchiveError("another archive is running right now") from None
        yield


def _free_name(folder: Path) -> Path:
    """``folder``, or "name (2)", "name (3)"... so nothing that's there is touched."""
    found, n = folder, 2
    while os.path.lexists(found):
        found, n = folder.with_name(f"{folder.name} ({n})"), n + 1
    return found


def _list(folder: Path) -> dict[str, tuple]:
    """Every file and link below a folder, with its size or target."""
    out = {}
    for root, dirs, files in os.walk(folder):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
            p = os.path.join(root, name)
            st = os.lstat(p)
            out[os.path.relpath(p, folder)] = ("link", os.readlink(p)) if os.path.islink(p) else ("file", st.st_size)
    return out


def move_folder(source: Path, target_dir: Path, name: str) -> Path:
    """Move a project's folder into ``target_dir``: renamed in one step on the same disk, else copied, compared, and only
    then removed. A copy that was finished before a cut-off (same NOTE id) isn't made twice."""
    target_dir.mkdir(parents=True, exist_ok=True)
    mine = read_cache(source / NOTE).get("id")
    target = _free_name(target_dir / name)
    try:
        os.rename(source, target)
        return target
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    done = next((d for d in sorted(target_dir.iterdir()) if d.is_dir() and not d.name.startswith(".") and mine and read_cache(d / NOTE).get("id") == mine), None)
    if done is None:
        part = target_dir / f".{name}.copying"
        if part.exists():
            shutil.rmtree(part)
        if shutil.disk_usage(target_dir).free < folder_size(source) * 1.02:
            raise ArchiveError(f"there's no room for it in {target_dir}")
        shutil.copytree(source, part, symlinks=True)
        if _list(source) != _list(part) or not all(filecmp.cmp(source / p, part / p, shallow=False) for p, kind in _list(source).items() if kind[0] == "file"):
            shutil.rmtree(part)
            raise ArchiveError("the copy on the other disk isn't the same, so nothing was moved")
        os.sync()
        done = _free_name(target_dir / name)
        os.rename(part, done)
    elif not _list(source).items() <= _list(done).items():
        raise ArchiveError(f"it is in {target_dir} already, and something changed in the project since")
    shutil.rmtree(source)
    return done


def archive(plan: Plan, video: Optional[dict] = None) -> tuple[Path, int]:
    """Carry a plan out. Returns where the project is now and how many bytes were freed."""
    project, path = plan.project, plan.project / NOTE
    note = read_cache(path)
    note.pop("restored_at", None)
    note.setdefault("id", secrets.token_hex(8))
    note.setdefault("size_before", folder_size(project))
    if video:
        note["youtube"] = {"id": video["video_id"], "title": video.get("title"), "published": video.get("published")}
    write_json_atomic(path, note)

    for p in plan.remove:
        print(f"Deleting a copy: {p.relative_to(project)}", flush=True)
        delete(p)
    for p in plan.small:
        if (note.get("smaller") or {}).get(p.name, {}).get("size") == p.stat().st_size:
            continue   # done before a cut-off
        print(f"Making a smaller copy of {p.name} ({format_size(p.stat().st_size)})", flush=True)
        part = shrink(p)
        if part is None:
            print(f"{p.name} is small enough as it is", flush=True)
            continue
        was = file_fingerprint(p)
        note.setdefault("smaller", {})[p.name] = {"size": part.stat().st_size, "was": p.stat().st_size}
        write_json_atomic(path, note)
        os.replace(part, p)
        if p.stem == "raw":
            _tell_pipeline(project, p, was)
    for p in plan.gone:
        print(f"Deleting {p.name}", flush=True)
        note.setdefault("deleted", []).append(p.name)
        write_json_atomic(path, note)
        delete(p)

    before = note.pop("size_before")
    size = folder_size(project)
    note.update(archived_at=datetime.now().astimezone().isoformat(timespec="seconds"), size=size, freed=max(0, before - size) + (note.get("freed") or 0))
    write_json_atomic(path, note)
    return move_folder(project, archive_dirs()[0], project.name), max(0, before - size)


def restore(name: str) -> Path:
    """Bring an archived project back to YT Projects, with what was kept of it."""
    if not name or "/" in name or name.startswith("."):
        raise ArchiveError(f"{name!r} isn't the name of an archived video.")
    source = next((d / name for d in archive_dirs() if (d / name).is_dir()), None)
    if source is None:
        raise ArchiveError(f"There's no archived video called {name}.")
    target = YT_PROJECTS_DIR.resolve() / name
    if os.path.lexists(target):
        raise ArchiveError(f"There's already a video called {name} in YT Projects.")
    note = read_cache(source / NOTE)
    note.setdefault("id", secrets.token_hex(8))
    note["restored_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    write_json_atomic(source / NOTE, note)
    return move_folder(source, target.parent, name)


# ── Commands ──────────────────────────────────────────────────────────────────

def read_channel() -> list[dict]:
    """Every long video on the channel, from YouTube Studio."""
    from youtube_api.studio import content
    from youtube_api.studio.session import Studio
    return content.list_videos(Studio(), "videos")


def read_shorts() -> list[dict]:
    """The rows of the Short Videos tab."""
    from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id
    from shorts.sheet import read_sheet_state
    _, rows = read_sheet_state(get_sheets_service(), get_spreadsheet_id(None), dry_run=True)
    return [r for _, r in rows]


def auto(days: int, recordings: str, dry_run: bool) -> None:
    """Archive one video that's due, the oldest first. One per run, so a long queue never holds the computer for a day."""
    if app_settings("peer").get("role") == "laptop":
        raise ArchiveError("The videos are on the PC, so they're archived there")
    projects = [p for p in get_all_projects(YT_PROJECTS_DIR) if p.final_file]
    if not projects:
        print("Nothing to archive.")
        return
    channel = read_channel()
    if not channel:
        raise ArchiveError("YouTube Studio listed no videos, so nothing was archived")
    rows: Optional[list[dict]] = []
    if any(p.shorts_planned for p in projects):
        try:
            rows = read_shorts()
        except Exception as e:
            print(f"The Shorts sheet couldn't be read ({e}), so videos with Shorts wait.")
            rows = None
    now = datetime.now().astimezone()
    due = []
    for p in projects:
        if why := stays(p, channel, rows, days, now):
            if dry_run:
                print(f"Stays     {p.name}: {why}")
        else:
            video = on_youtube(p, channel)[0]
            due.append((video["published"], p, video))
    due.sort(key=lambda d: d[0])
    if dry_run:
        for _, p, _ in due:
            plan = Plan.make(p.path, recordings)
            print(f"Archives  {p.name}: {describe(plan)}")
        print(f"{len(due)} to archive, {len(projects) - len(due)} stay.")
        return
    if not due:
        print("Nothing to archive.")
        return
    trouble = []
    for n, (_, p, video) in enumerate(due, 1):   # one that can't be archived doesn't hold up the others
        try:
            where, freed = archive(Plan.make(p.path, recordings), video)
        except (ArchiveError, OSError) as e:
            trouble.append(f"{p.name}: {e}")
            print(f"Not archived: {trouble[-1]}")
            continue
        left = f" {len(due) - n} more to do." if n < len(due) else ""
        print(f"Archived {json.dumps(where.name, ensure_ascii=False)}, {format_size(freed)} freed.{left}")
        return
    raise ArchiveError("; ".join(trouble))


def _size(paths: list[Path]) -> int:
    return sum(folder_size(p) if p.is_dir() else p.stat().st_size for p in paths)


def describe(plan: Plan) -> str:
    parts = [f"{format_size(_size(plan.remove))} of copies deleted"]
    if plan.small:
        parts.append(f"smaller copies of {', '.join(p.name for p in plan.small)} ({format_size(_size(plan.small))} now)")
    if plan.gone:
        parts.append(f"{', '.join(p.name for p in plan.gone)} deleted ({format_size(_size(plan.gone))})")
    return "; ".join(parts)


def confirm(prompt: str) -> bool:
    """y/N question; Ctrl-D or Ctrl-C count as no."""
    try:
        return input(prompt).strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def one(name: str | None, recordings: str, yes: bool, dry_run: bool) -> None:
    project = find_project(name)
    if in_use(project) and Path.cwd().resolve() != project:
        raise ArchiveError(f"A program is using the files of {project.name} right now.")
    info = analyze_project(project)
    if recordings != KEEP and not info.yt_url:
        print("This video has no YouTube link, so its recording stays as it is.")
        recordings = KEEP
    plan = Plan.make(project, recordings)
    print(f"{project.name} goes to {archive_dirs()[0]}")
    for title, paths in (("Deleted, a copy or made again when needed", plan.remove), ("Swapped for a smaller copy", plan.small), ("Deleted for good", plan.gone)):
        if paths:
            print(f"\n{title} ({format_size(_size(paths))}):")
            for p in paths:
                print(f"  {p.relative_to(project)}  ({format_size(_size([p]))})")
    print("\nEverything else is kept as it is.")
    if dry_run:
        return
    if not yes and not confirm("\nArchive it? [y/N] "):
        print("Cancelled. Nothing was changed.")
        return
    os.chdir(YT_PROJECTS_DIR)
    where, freed = archive(plan)
    print(f"Archived {json.dumps(where.name, ensure_ascii=False)}, {format_size(freed)} freed.\nBring it back with: phantom projects restore {json.dumps(where.name, ensure_ascii=False)}")


def days_number(text: str) -> int:
    if not text.isdigit() or not 7 <= int(text) <= 365:
        raise argparse.ArgumentTypeError("must be between 7 and 365")
    return int(text)


def main() -> None:
    saved = app_settings("storage")
    parser = argparse.ArgumentParser(prog="phantom projects archive", description="Archive finished videos, so their files don't pile up")
    parser.add_argument("project", nargs="?", help="Name or folder of the video (default: the one you're in)")
    parser.add_argument("--auto", action="store_true", help="The next finished video that's old enough, without asking")
    parser.add_argument("--days", type=days_number, default=saved.get("after_days") or AFTER_DAYS, help="With --auto: how long a video has to be public (default: the app's setting)")
    parser.add_argument("--recordings", choices=[KEEP, SMALL, DELETE], default=saved.get("recordings") or KEEP,
                        help="Keep the recording and finished videos as they are, swap them for smaller copies, or delete the recording (default: the app's setting)")
    parser.add_argument("--dry-run", action="store_true", help="Only say what would happen")
    parser.add_argument("-y", "--yes", action="store_true", help="Don't ask")
    parser.add_argument("--full", dest="recordings", action="store_const", const=KEEP, help=argparse.SUPPRESS)   # `cleanup --full`, as it was
    args = parser.parse_args()
    run(lambda: auto(args.days, args.recordings, args.dry_run) if args.auto else one(args.project, args.recordings, args.yes, args.dry_run))


def main_restore() -> None:
    parser = argparse.ArgumentParser(prog="phantom projects restore", description="Bring an archived video back to YT Projects")
    parser.add_argument("name", help="Its folder's name in YT Archive")
    args = parser.parse_args()

    def go() -> None:
        where = restore(args.name)
        note = read_cache(where / NOTE)
        print(f"Brought back {json.dumps(where.name, ensure_ascii=False)}.")
        if note.get("deleted"):
            print(f"Without {' and '.join(note['deleted'])}: that was deleted when it was archived.")
    run(go)


def run(work) -> None:
    try:
        with _one_at_a_time():
            work()
    except (ArchiveError, OSError) as e:
        print(f"❌ {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:   # YouTube or Google said no
        print(f"❌ {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
