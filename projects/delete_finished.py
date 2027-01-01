#!/usr/bin/env python3
"""
Delete the folders of finished videos, so the disk doesn't fill up.

    phantom projects delete-finished              start the countdowns, and delete what has waited long enough
    phantom projects delete-finished --dry-run    only say what it would do, and why every other video stays

The app runs this every few hours on the PC. A video keeps its whole folder until it's on YouTube and its Shorts are
too. DAYS days after Phantom first sees that, the whole folder is deleted for good: nothing is kept and there's no
trash. Until then the app shows the day and a Keep button, which leaves a KEEP file in the folder.

Finished means all of this. Anything that's missing, unclear or can't be checked keeps the folder:
  - the long video is public in YouTube Studio, under the link in metadata.json, as long as the folder's final.mp4
  - at least one of its Shorts is public there too
  - every Short that was picked, rendered or approved in the Short Videos tab is public, rejected or discarded, and
    every rendered Short in the folder has a row there
  - it doesn't wait for a new title and thumbnail
  - its posts and email went out in the app, or were dismissed there

With "Delete finished videos" off in the app's Settings (or settings that can't be read), this only reports.

The countdown starts when Phantom sees it, not when the last Short went out, so a video that was finished long ago
gets the same days as a new one. If a video stops being finished (one more Short is picked), it starts over. So it does when
the folder wasn't seen for SEEN_GAP: it may have been archived and brought back.

What can be deleted is one folder directly inside YT Projects, see `delete_folder`.
"""

import argparse
import fcntl
import json
import os
import re
import secrets
import shutil
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from projects.current_pipeline import REPACKAGE_STAGE, VideoProject, get_all_projects
from shared.jsonio import read_cache, read_json, write_json_atomic
from shared.media import probe_duration
from shared.paths import YT_PROJECTS_DIR
from youtube_api.video_id import video_id_or_none

DAYS = 7
# In the project's folder: {"since": when the countdown started, "undecided": clips nobody decided on, "seen": the last
# look at it}. The app shows it (app/native/src/engine/finished.rs).
NOTE = ".phantom-finished.json"
# His Keep: the app makes this file. To let go, it removes NOTE first and then this, so the days start over. Only the app
# writes this one and only this script writes NOTE, so neither can undo what the other just did.
KEEP = ".phantom-keep"
# A folder on its way out has this name: out of sight at once, and finished off by the next run after a power cut
DELETING = ".phantom-deleting-"
# Not seen for this long, a countdown starts over
SEEN_GAP = timedelta(days=2)
# Someone still works on it
QUIET = timedelta(days=2)
LENGTH_TOLERANCE = 2.0   # seconds; YouTube gives whole ones
# The app is told that a check fails only when none has worked for this long: being offline for a day is normal
PATIENCE = timedelta(days=3)
NETWORK_DISKS = re.compile(r"^(fuse\.(sshfs|rclone|gvfsd.*)|nfs\d?|cifs|smb\d?|smbfs|9p|davfs|afs|ceph)$")


class Unsafe(Exception):
    """This isn't a folder that may be deleted."""


class CantTell(Exception):
    """YouTube or the sheet didn't answer."""


# ── Files ─────────────────────────────────────────────────────────────────────

def app_dir(variable: str, usual: str) -> Path:
    return Path(os.environ.get(variable) or usual).expanduser()


def record_file() -> Path:
    """{"checked_at": the last check that worked, "deleted": [{name, title, url, at, size}]}, shown in the app's Settings."""
    return app_dir("PHANTOM_APP_DATA_DIR", "~/.local/share/phantom-app") / "finished.json"


def app_settings() -> tuple[str, bool]:
    """(this computer's role, whether finished videos may be deleted), from the app's settings. Without the file they may,
    like in the app; with one that's damaged or says something unknown they may not."""
    file = app_dir("PHANTOM_APP_CONFIG_DIR", "~/.config/phantom") / "app.json"
    try:
        settings = json.loads(file.read_text(encoding="utf-8"))
        role = settings.get("peer", {}).get("role", "pc")
        on = settings.get("storage", {}).get("delete_finished", True)
    except FileNotFoundError:
        return "pc", not os.path.lexists(file)
    except (OSError, ValueError, AttributeError):
        return "pc", False
    return role, on is True and role in ("pc", "laptop")


def unsent_posts(project: VideoProject, long_id: str) -> bool:
    """Whether the app still has a post or email about this video that's neither sent nor dismissed, or can't tell.
    The records are Publisher's (app/native/src/engine/autopilot.rs), by the folder's name at the upload."""
    try:
        records = read_json(app_dir("PHANTOM_APP_DATA_DIR", "~/.local/share/phantom-app") / "announcements.json", default={})
        return any(
            r["state"] != "up" or any(c["state"] not in ("sent", "dismissed") for c in r["channels"].values())
            for name, r in records.items()
            if name == project.name or video_id_or_none(r["url"]) in (long_id, None)
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return True


def mounts() -> list[tuple[str, str]]:
    """(where, kind) of everything that's mounted."""
    out = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        left, right = line.split(" - ", 1)
        out.append((re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), left.split()[4]), right.split()[0]))
    return out


def projects_root() -> Path:
    """The real YT Projects folder, on a disk of this computer."""
    root = YT_PROJECTS_DIR.resolve()
    if not root.is_dir():
        raise Unsafe(f"{YT_PROJECTS_DIR} isn't there (is the drive connected?)")
    if root in (Path("/"), Path.home().resolve()) or root in Path.home().resolve().parents:
        raise Unsafe(f"{root} can't be the projects folder")
    _, kind = max(((where, kind) for where, kind in mounts() if root == Path(where) or Path(where) in root.parents), key=lambda m: len(m[0]))
    if NETWORK_DISKS.match(kind):
        raise Unsafe("the projects are on another computer, which looks after them itself")
    return root


def folder_size(folder: Path) -> int:
    seen = {}
    for base, _, files in os.walk(folder):
        for name in files:
            try:
                st = os.lstat(os.path.join(base, name))
            except OSError:
                continue
            seen[(st.st_dev, st.st_ino)] = st.st_size
    return sum(seen.values())


def delete_folder(root: Path, name: str, inode: int) -> int:
    """Delete one project's folder for good. Returns its size.

    Only a real folder (no link) directly in ``root``, still the same one (``inode``) that was looked at, with no other
    disk mounted anywhere in it. Links inside it are removed as links: what they point to isn't touched.
    """
    if not name or name in (".", "..") or "/" in name or "\0" in name or name.startswith("."):
        raise Unsafe(f"{name!r} isn't the name of a video's folder")
    path = root / name
    st = os.lstat(path)
    if os.path.islink(path) or not path.is_dir() or path.resolve() != path or path.parent != root:
        raise Unsafe("it's a link, not a folder")
    if st.st_ino != inode:
        raise Unsafe("it isn't the folder that was checked")
    if st.st_dev != os.stat(root).st_dev or any(path == Path(w) or path in Path(w).parents for w, _ in mounts()):
        raise Unsafe("another disk is connected inside it")
    size = folder_size(path)
    gone = root / f"{DELETING}{secrets.token_hex(4)}"
    os.rename(path, gone)   # out of Videos in one step, whatever happens next
    try:
        _remove(gone)
    except OSError as e:
        print(f"Part of {name} is still there, the next run tries again: {e}")
    return size


def _remove(gone: Path) -> None:
    """``gone`` is always DELETING + 8 letters, made by `delete_folder`. rmtree never follows a link."""
    if not re.fullmatch(re.escape(DELETING) + "[0-9a-f]{8}", gone.name) or gone.is_symlink() or not gone.is_dir():
        raise Unsafe(f"{gone.name} isn't a folder that was on its way out")
    shutil.rmtree(gone)


def finish_off(root: Path) -> None:
    """Remove what a power cut left of a folder that was being deleted."""
    for entry in root.iterdir():
        if entry.name.startswith(DELETING):
            try:
                _remove(entry)
            except (OSError, Unsafe) as e:
                print(f"Left behind: {entry.name}: {e}")


def in_use(folder: Path) -> bool:
    """Whether a program works in the folder or has one of its files open (only what this user can see)."""
    top = str(folder)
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
            if to == top or to.startswith(top + "/"):
                return True
    return False


def last_change(folder: Path) -> datetime:
    newest = 0.0
    for base, _, files in os.walk(folder):
        for name in files:
            if name != NOTE:
                try:
                    newest = max(newest, os.lstat(os.path.join(base, name)).st_mtime)
                except OSError:
                    pass
    return datetime.fromtimestamp(newest).astimezone()


# ── Is it finished? ───────────────────────────────────────────────────────────

def _when(text: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(text)).astimezone()
    except ValueError:
        return None


def is_public(video: Optional[dict], now: datetime) -> bool:
    """A record from Studio. A scheduled video is private until its time."""
    return bool(video) and video.get("privacy") == "public" and not video.get("draft") and (at := _when(video.get("published"))) is not None and at <= now


def unfinished(project: VideoProject, channel: dict[str, dict], rows: list[dict], now: datetime) -> tuple[str, int]:
    """(why this project still needs its folder, or "" when it's finished; how many clips nobody decided on)."""
    if project.metadata_file is None or project.metadata_error:
        return "it has no readable metadata.json", 0
    meta = read_cache(project.metadata_file)
    long_id = video_id_or_none(meta.get("url")) or video_id_or_none(meta.get("videoId"))
    if not long_id:
        return "it isn't on YouTube yet", 0
    if not is_public(channel.get(long_id), now):
        return "its video isn't public on the channel", 0
    final = project.path / "final.mp4"
    try:
        seconds = probe_duration(final)
    except RuntimeError:
        return "it has no final.mp4 to compare with YouTube", 0
    if channel[long_id].get("length_sec") is None or abs(channel[long_id]["length_sec"] - seconds) > LENGTH_TOLERANCE:
        return "the video on YouTube has another length than final.mp4", 0

    public, undecided, settled = 0, 0, set()
    for row in (r for r in rows if r.get("project") == project.name):
        status, decision = row.get("status", "").lower(), row.get("decision", "").lower()
        clip = row.get("title") or row.get("clip id") or "a Short"
        if status in ("scheduled", "posted"):
            ids = {video_id_or_none(t) for t in re.split(r"[\s,]+", row.get("posted urls", ""))} - {None}
            if not any(is_public(channel.get(i), now) for i in ids):
                return f"its Short \"{clip}\" isn't public on YouTube yet", 0
            if video_id_or_none(row.get("long video url")) != long_id:
                continue   # of an earlier video whose folder had this name
            public += 1
        elif status == "rejected" or decision == "discarded":
            pass
        elif status in ("", "candidate") and not decision:
            undecided += row.get("verdict", "").lower() not in ("replaced", "drop")
        else:   # picked, rendered or approved, or something this doesn't know
            return f"its Short \"{clip}\" isn't posted yet", 0
        settled.add(row.get("clip id"))
    if not public:
        return "it has no Shorts on YouTube yet", 0
    shorts = project.path / "shorts"
    for short in sorted(shorts.glob("*/short.mp4")) if shorts.is_dir() else []:
        if read_cache(short.parent / "meta.json").get("id") not in settled:
            return f"its Short {short.parent.name} isn't in the sheet", 0
    if project.stage_num == REPACKAGE_STAGE:
        return "it waits for a new title and thumbnail", 0
    if unsent_posts(project, long_id):
        return "it has posts or an email that aren't sent yet", 0
    return "", undecided


def read_channel() -> dict[str, dict]:
    """Everything on the channel, by video ID: long videos and Shorts, from YouTube Studio."""
    from youtube_api.studio import content
    from youtube_api.studio.session import Studio
    found = {v["video_id"]: v for v in content.list_videos(Studio(), "all")}
    if not found:
        raise CantTell("YouTube Studio listed no videos")
    return found


def read_shorts() -> list[dict]:
    """The rows of the Short Videos tab."""
    from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id
    from shorts.drive import NEEDED_COLUMNS
    from shorts.sheet import SHEET_NAME, _key, _read_headers, read_rows
    service, sheet_id = get_sheets_service(), get_spreadsheet_id(None)
    headers = _read_headers(service, sheet_id)
    missing = [c for c in (*NEEDED_COLUMNS, "posted urls", "long video url") if c not in {_key(h) for h in headers}]
    if missing:
        raise CantTell(f"the {SHEET_NAME} tab has no column {', '.join(missing)}")
    return [r for _, r in read_rows(service, sheet_id, headers)]


# ── The run ───────────────────────────────────────────────────────────────────

@contextmanager
def _one_at_a_time():
    lock = Path.home() / ".cache" / "phantom-editor" / "delete_finished.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Unsafe("another run is going right now") from None
        yield


def _set_since(note: Path, since: Optional[str], undecided: int, now: datetime) -> None:
    want = {"since": since, "undecided": undecided, "seen": now.isoformat(timespec="seconds")} if since else {}
    if want == read_cache(note):
        return
    if want:
        write_json_atomic(note, want)
    else:
        note.unlink(missing_ok=True)


def run(now: datetime, skip: set[str] = frozenset(), dry_run: bool = False) -> None:
    root = projects_root()
    role, on = app_settings()
    if role == "laptop":
        raise Unsafe("the videos are on the PC, which looks after them itself")
    if not on:
        print("Deleting finished videos is off in the app's Settings (or they can't be read): this only reports.")
        dry_run = True
    if not dry_run:
        finish_off(root)
    # Links among them aren't looked at: what they point to isn't Phantom's
    projects = [p for p in get_all_projects(root) if not p.path.is_symlink()]
    inodes = {p.name: os.lstat(p.path).st_ino for p in projects}
    # Most videos aren't out yet, and need no answer from YouTube
    asked = any(p.metadata_file and not p.metadata_error and p.final_file for p in projects)
    try:
        channel, rows = (read_channel(), read_shorts()) if asked else ({}, [])
    except Exception as e:
        raise CantTell(f"{type(e).__name__}: {e}" if not isinstance(e, CantTell) else str(e)) from e

    record = read_cache(record_file())
    for p in projects:
        note, keep = p.path / NOTE, p.path / KEEP
        kept = os.path.lexists(keep)   # before the note, see KEEP
        said = read_cache(note)
        why, undecided = unfinished(p, channel, rows, now)
        since, seen = _when(said.get("since")), _when(said.get("seen"))
        if why:
            print(f"Stays     {p.name}: {why}.")
            if not dry_run:
                _set_since(note, None, 0, now)
            continue
        if kept:
            print(f"Stays     {p.name}: you keep it.")
            continue
        if not on:
            print(f"Stays     {p.name}: it's finished, but deleting is off.")
            continue
        if since is None or since > now or seen is None or not now - SEEN_GAP <= seen <= now:
            print(f"Countdown {p.name}: starts now, deleted in {DAYS} days.")
            if not dry_run:
                _set_since(note, now.isoformat(timespec="seconds"), undecided, now)
            continue
        if not dry_run:
            try:
                _set_since(note, said["since"], undecided, now)
            except OSError as e:   # a full disk mustn't stop what makes room; at worst the days start over
                print(f"Couldn't note the look at {p.name}: {e}")
        if since + timedelta(days=DAYS) > now:
            print(f"Countdown {p.name}: deleted on {since + timedelta(days=DAYS):%a %b %-d}.")
            continue
        busy = "Phantom is working on it" if p.name in skip else "a program is using its files" if in_use(p.path) else "its files changed in the last two days" if last_change(p.path) + QUIET > now else ""
        if busy:
            print(f"Waits     {p.name}: {busy}.")
            continue
        if dry_run:
            print(f"Deletes   {p.name}")
            continue
        if os.path.lexists(keep):   # pressed a moment ago
            print(f"Stays     {p.name}: you keep it.")
            continue
        if not app_settings()[1]:   # the same
            print(f"Stays     {p.name}: deleting was just switched off.")
            continue
        try:
            size = delete_folder(root, p.name, inodes[p.name])
        except (OSError, Unsafe) as e:
            print(f"Not deleted: {p.name}: {e}")
            continue
        record.setdefault("deleted", []).append({"name": p.name, "title": p.title or p.name, "url": p.yt_url, "at": now.isoformat(timespec="seconds"), "size": size})
        write_json_atomic(record_file(), record)
        print(f"Deleted   {p.name}: {size / 1e9:.1f} GB.")
    if not dry_run:
        record["checked_at"] = now.isoformat(timespec="seconds")
        write_json_atomic(record_file(), record)


def main() -> None:
    parser = argparse.ArgumentParser(prog="phantom projects delete-finished", description=f"Delete the folders of finished videos, {DAYS} days after their Shorts are out")
    parser.add_argument("--dry-run", action="store_true", help="Only say what would happen")
    parser.add_argument("--skip", action="append", default=[], metavar="NAME", help="Leave this video alone for now (the app names the ones it's working on)")
    args = parser.parse_args()
    now = datetime.now().astimezone()
    try:
        with _one_at_a_time():
            run(now, set(args.skip), args.dry_run)
    except Unsafe as e:
        print(f"Nothing was deleted: {e}.")
    except CantTell as e:
        print(f"Nothing was deleted, because it couldn't be checked: {e}", file=sys.stderr)
        worked = _when(read_cache(record_file()).get("checked_at"))
        if worked is None or worked + PATIENCE < now or args.dry_run:
            sys.exit(1)


if __name__ == "__main__":
    main()
