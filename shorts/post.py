#!/usr/bin/env python3
"""
Post Shorts: upload every Approved row of the 'Short Videos' tab to YouTube, scheduled
=====================================================================================
    phantom shorts post yt [<project> ...] [--start YYYY-MM-DD] [--time HH:MM[-HH:MM][,...]] [--every <days>]
                           [--long-video <id|url>] [--limit <n>] [--dry-run] [--test] [--reschedule]

The sheet is the queue: rows with Status = Approved, ordered by project, then rank. Each
Short (<project>/shorts/<id>-<slug>/short.mp4) is uploaded private with a publishAt, one per
--time window per --every days, at a random minute of the window (default two a day,
13:00-13:30 and 18:00-18:30, local), so YouTube makes them public on their own; nothing has
to run later.
Title from the sheet's Title column (else meta.json), description and hashtags from meta.json.

Right after each upload the Short's "Related video" is set to the project's long video
(metadata.json `videoId`) on Studio's edit page (youtube_api/studio/related.py; neither the
Data API nor plain HTTP can set it), then read back to check. The long video must be public
or unlisted: Studio's picker skips private and scheduled videos. Then the row gets
Status = Scheduled, Publish date and Posted URLs, and meta.json gets status "scheduled"
plus a `youtube` block.

Shorts announce nothing: no X, Substack, email or LinkedIn post. This calls upload_video()
directly, never `phantom publish yt`.

Re-running is safe: Scheduled/Posted rows are skipped, a Short whose meta.json already has a
video ID is never uploaded again (only its sheet row and link are fixed), and a missing or
failed related-video link is retried. The next free slot follows the latest Publish date
already in the tab, so a resumed batch keeps filling every window.

--reschedule moves every Scheduled Short that isn't public yet onto the current windows, in
publish order, from the first free slot after now (or --start): it changes each video's
publishAt on YouTube, its Publish date in the sheet and meta.json. A Short already in its new
day's window keeps its time. Use it after changing the windows.

--test uploads the first queued Short as private with no schedule, links it, reads the link
back, then deletes the video. Nothing is written to the sheet or meta.json.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from shorts import plan as plans
from shorts import sheet as sheets

APPROVED = "Approved"
SCHEDULED = "Scheduled"
DEFAULT_TIME = "13:00-13:30,18:00-18:30"   # a random minute in each window every day, so the times look less automated
LEAD = timedelta(minutes=30)   # a window must open at least this long from now (uploading and linking take minutes)
DEFAULT_EVERY = 1
MAX_TITLE = 100
LINK_TRIES = 8        # Studio may not take the link until the upload is processed as a Short
LINK_WAIT = 15        # seconds between tries
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


@dataclass
class Short:
    row: int
    project: Path
    clip_id: str
    rank: int
    folder: Path | None
    title: str
    meta: dict = field(default_factory=dict)

    @property
    def video(self) -> Path | None:
        return self.folder / "short.mp4" if self.folder else None

    @property
    def description(self) -> str:
        text = (self.meta.get("description") or "").strip()
        tags = " ".join(self.meta.get("hashtags") or [])
        return f"{text}\n\n{tags}".strip()

    @property
    def tags(self) -> list[str]:
        return [h.lstrip("#") for h in self.meta.get("hashtags") or []]

    @property
    def youtube(self) -> dict:
        return self.meta.get("youtube") or {}

    def save_meta(self) -> None:
        (self.folder / "meta.json").write_text(json.dumps(self.meta, indent=2, ensure_ascii=False))


# ---------------------------------------------------------------- inputs

def parse_video_id(text: str) -> str:
    """A video ID from an ID or any youtube.com / youtu.be URL."""
    text = text.strip()
    m = re.search(r"(?:v=|youtu\.be/|shorts/|/video/)([A-Za-z0-9_-]{11})", text)
    vid = m.group(1) if m else text
    if not VIDEO_ID_RE.match(vid):
        raise ValueError(f"not a YouTube video ID or URL: {text!r}")
    return vid


def long_video_id(project: Path) -> str | None:
    """The project's own upload: metadata.json `videoId`, else the ID in the top-level `url`.

    `url` is what `phantom publish yt` writes after uploading (youtube_api/upload_video.py).
    Nested fields (recommendations' `video_id`, etc.) are other videos and are never used.
    """
    path = project / "metadata.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    if data.get("videoId"):
        return data["videoId"]
    from youtube_api.video_id import video_id_or_none
    return video_id_or_none(data.get("url"))


def store_long_video_id(project: Path, video_id: str) -> None:
    path = project / "metadata.json"
    data = json.loads(path.read_text()) if path.is_file() else {}
    data["videoId"] = video_id
    path.write_text(json.dumps(data, indent=4, ensure_ascii=False) + "\n")


def find_folder(project: Path, clip_id: str) -> Path | None:
    try:   # the plan's clip["dir"] also covers legacy NN-slug folders
        plan = plans.load_plan(project)
    except (OSError, ValueError):
        plan = None
    for _, clip in plans.all_clips(plan) if plan else []:
        if clip.get("id") == clip_id and (folder := plans.find_clip_dir(project, clip)):
            return folder
    found = sorted((project / "shorts").glob(f"{clip_id}-*"))
    return next((f for f in found if f.is_dir()), None)


def _rank(text: str) -> int:
    try:
        return int(float(text))
    except ValueError:
        return 10 ** 6


def load_queue(rows: list[tuple[int, dict]], only: set[str] | None) -> list[Short]:
    """Approved rows, by project then rank."""
    out = []
    for n, r in rows:
        if r.get("status") != APPROVED or (only and r.get("project") not in only):
            continue
        project = sheets.resolve_project(r["project"])
        folder = find_folder(project, r["clip id"])
        meta = json.loads((folder / "meta.json").read_text()) if folder and (folder / "meta.json").is_file() else {}
        out.append(Short(n, project, r["clip id"], _rank(r.get("rank", "")), folder,
                         (r.get("title") or meta.get("title") or "").strip(), meta))
    return sorted(out, key=lambda s: (s.project.name, s.rank))


def publish_time(r: dict) -> datetime | None:
    """A row's Publish date ('YYYY-MM-DD HH:MM', local) as an aware datetime."""
    text = (r.get("publish date") or "").strip()
    try:
        return datetime.fromisoformat(text).astimezone() if text else None
    except ValueError:
        return None


def latest_publish_time(rows: list[tuple[int, dict]]) -> datetime | None:
    times = [t for _, r in rows if r.get("status") in (SCHEDULED, "Posted") and (t := publish_time(r))]
    return max(times, default=None)


def parse_window(text: str) -> tuple[int, int]:
    """'HH:MM' or 'HH:MM-HH:MM' -> (first, last) minute of the day. Raises ValueError."""
    parts = text.split("-")
    if len(parts) > 2 or not all(re.fullmatch(r"\d{1,2}:\d{2}", p.strip()) for p in parts):
        raise ValueError(f"--time must be HH:MM or HH:MM-HH:MM, not {text!r}")
    first, last = ((int(h) * 60 + int(m)) for h, m in (p.strip().split(":") for p in (parts[0], parts[-1])))
    if not 0 <= first <= last < 24 * 60:
        raise ValueError(f"--time window {text!r} must be within one day, earliest first")
    return first, last


def parse_windows(text: str) -> list[tuple[int, int]]:
    """Comma-separated windows, e.g. '13:00-13:30,18:00-18:30', sorted. Raises ValueError on overlap."""
    windows = sorted(parse_window(w) for w in text.split(",") if w.strip())
    if not windows:
        raise ValueError("--time needs at least one window")
    if any(a[1] >= b[0] for a, b in zip(windows, windows[1:])):
        raise ValueError(f"--time windows {text!r} overlap")
    return windows


def _at(day: date, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, minute // 60, minute % 60).astimezone()


def slot_windows(start: date, windows: list[tuple[int, int]], every: int, after: datetime):
    """(day, window) pairs, one per window on every --every'th day from start, whose window
    opens after `after` (so a window that already holds a Short, or has begun, is skipped)."""
    day = start
    while True:
        for w in windows:
            if _at(day, w[0]) > after:
                yield day, w
        day += timedelta(days=every)


def slots(start: date, windows: list[tuple[int, int]], every: int, after: datetime):
    """One publish moment per free window, at a random minute of it."""
    for day, w in slot_windows(start, windows, every, after):
        yield _at(day, random.randint(*w))


def first_slot(args, rows: list[tuple[int, dict]], exclude: set[int] = frozenset()) -> tuple[date, datetime]:
    """(start day, time every slot must open after): --start, else after now and the latest
    Publish date in the tab (rows in `exclude` aside)."""
    now = datetime.now().astimezone() + LEAD
    if args.start:
        start = date.fromisoformat(args.start)
        return start, max(now, _at(start, 0) - timedelta(minutes=1))
    latest = latest_publish_time([(n, r) for n, r in rows if n not in exclude])
    after = max(now, latest) if latest else now
    return after.date(), after


def problems(s: Short, long_ids: dict[Path, str | None], long_issues: dict[Path, str]) -> list[str]:
    out = []
    if not s.video or not s.video.is_file():
        out.append(f"no short.mp4 in {s.project / 'shorts'}/{s.clip_id}-*")
    if not s.title:
        out.append("no title")
    elif len(s.title) > MAX_TITLE:
        out.append(f"title is {len(s.title)} chars (max {MAX_TITLE})")
    if not s.meta.get("description"):
        out.append("meta.json has no description")
    if not long_ids.get(s.project):
        out.append("no long video ID (metadata.json videoId, else the ID in its url): pass --long-video <id|url>")
    elif s.project in long_issues:
        out.append(long_issues[s.project])
    return out


# ---------------------------------------------------------------- YouTube / Studio

def link_related(studio, video_id: str, related_id: str, related_title: str | None = None) -> bool:
    """Set the Short's related video in Studio and read it back. Retries while the upload is processing."""
    from youtube_api.studio.content import get_related_video
    from youtube_api.studio.related import set_related_video
    from youtube_api.studio.session import StudioError

    last = None
    for attempt in range(1, LINK_TRIES + 1):
        try:
            if get_related_video(studio, video_id) != related_id:
                set_related_video(video_id, related_id, related_title)
            got = get_related_video(studio, video_id)
            if got == related_id:
                print(f"   🔗 related video: {related_id} (read back OK)")
                return True
            last = f"read back {got!r}"
        except StudioError as e:
            last = str(e)
        if attempt < LINK_TRIES:
            print(f"   … related video not set yet ({last[:200]}); retrying in {LINK_WAIT}s")
            time.sleep(LINK_WAIT)
    print(f"   ❌ related video NOT set on {video_id}: {last}. Re-run to retry.")
    return False


def long_video_problems(studio, long_ids: dict) -> tuple[dict[str, str], dict[Path, str]]:
    """({long video ID: title}, {project: problem}) from Studio. The picker skips private videos."""
    from youtube_api.studio.content import get_videos
    from youtube_api.studio.session import StudioError

    found = {}
    for vid in sorted({v for v in long_ids.values() if v}):
        try:
            found.update({v["video_id"]: v for v in get_videos(studio, [vid])})
        except StudioError:
            pass
    titles, issues = {}, {}
    for project, vid in long_ids.items():
        if not vid:
            continue
        v = found.get(vid)
        if not v:
            issues[project] = f"long video {vid} isn't on the channel"
        elif v.get("privacy") == "private":
            issues[project] = (f"long video {vid} is private" + (" (scheduled)" if v.get("scheduled") else "")
                               + ": Studio only links Shorts to public or unlisted videos")
        else:
            titles[vid] = v.get("title")
    return titles, issues


def upload(youtube, s: Short, publish_at: datetime | None, category_id: str | None, private: bool = False) -> str:
    from youtube_api.upload_video import upload_video

    metadata = {"title": s.title, "tags": s.tags, "madeForKids": False}
    if category_id:
        metadata["categoryId"] = category_id
    if private:
        metadata["privacyStatus"] = "private"
    return upload_video(youtube, s.video, metadata, s.description, publish_at)


def category_of(project: Path) -> str | None:
    path = project / "metadata.json"
    return json.loads(path.read_text()).get("categoryId") if path.is_file() else None


# ---------------------------------------------------------------- sheet writes

def write_row(service, sheet_id: str, headers: list[str], s: Short, values: dict) -> None:
    col = {sheets._key(h): i for i, h in enumerate(headers)}
    data = [{"range": sheets._a1(s.row, col[k]), "values": [[v]]} for k, v in values.items() if k in col]
    service.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
        "valueInputOption": "RAW", "data": data,
    }).execute()


def short_url(video_id: str) -> str:
    return f"https://youtube.com/shorts/{video_id}"


# ---------------------------------------------------------------- main

def print_plan(s: Short, when: datetime | None, related: str | None, issues: list[str]) -> None:
    print(f"\n#{s.rank}  {s.project.name} / {s.clip_id}   (sheet row {s.row})")
    print(f"   file:        {s.video}")
    print(f"   title:       {s.title}")
    print("   description: " + s.description.replace("\n", "\n                "))
    print(f"   tags:        {s.tags}")
    print(f"   publishAt:   {when.isoformat(timespec='minutes') if when else 'none (private)'}")
    print(f"   related:     {related or 'MISSING'}")
    for p in issues:
        print(f"   ⚠️  {p}")


def main() -> None:
    p = argparse.ArgumentParser(description="Upload the Approved Shorts in the 'Short Videos' tab to YouTube, one per day.")
    p.add_argument("platform", choices=["yt", "youtube"], help="Only YouTube for now")
    p.add_argument("projects", nargs="*", help="Project folders or names (default: every project with Approved rows)")
    p.add_argument("--start", help="First publish day, YYYY-MM-DD (default: the first free window after now "
                                   "and after the latest Publish date already in the tab)")
    p.add_argument("--time", default=DEFAULT_TIME,
                   help=f"Local times they go public, comma-separated, one Short per window: HH:MM, or "
                        f"HH:MM-HH:MM for a random minute in that window (default {DEFAULT_TIME})")
    p.add_argument("--every", type=int, default=DEFAULT_EVERY, help="Days between publishing days (default 1)")
    p.add_argument("--reschedule", action="store_true",
                   help="Move every Scheduled Short that isn't public yet onto the --time windows (YouTube "
                        "publishAt, sheet, meta.json); uploads nothing. With --dry-run, only prints the plan.")
    p.add_argument("--long-video", help="The long video's ID or URL; saved to metadata.json as videoId (one project only)")
    p.add_argument("--limit", type=int, help="Upload at most this many")
    p.add_argument("--dry-run", action="store_true", help="Print what would be uploaded; change nothing")
    p.add_argument("--test", action="store_true",
                   help="Upload the first queued Short private with no schedule, set and read back its related "
                        "video, then delete it. Writes nothing.")
    p.add_argument("--sheet-id", default=None, help="Google Sheets ID (default: CONTENT_CALENDAR_SHEET_ID)")
    args = p.parse_args()

    try:
        windows = parse_windows(args.time)
    except ValueError as e:
        sys.exit(str(e))
    if args.every < 1:
        sys.exit("--every must be at least 1")

    from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id

    only = {sheets.resolve_project(x).name for x in args.projects} or None
    sheet_id = get_spreadsheet_id(args.sheet_id)
    service = get_sheets_service()
    headers = sheets._read_headers(service, sheet_id)
    rows = sheets.read_rows(service, sheet_id, headers)
    if args.reschedule:
        return reschedule(args, service, sheet_id, headers, rows, only, windows)
    queue = load_queue(rows, only)

    # Already uploaded but the sheet row wasn't updated (a crash between the two): never upload again
    resumed = [s for s in queue if s.youtube.get("video_id")]
    queue = [s for s in queue if not s.youtube.get("video_id")]
    # Scheduled rows whose link didn't take
    unlinked = []
    for n, r in rows:
        if r.get("status") == SCHEDULED and (not only or r.get("project") in only):
            project = sheets.resolve_project(r["project"])
            folder = find_folder(project, r["clip id"])
            meta = json.loads((folder / "meta.json").read_text()) if folder and (folder / "meta.json").is_file() else {}
            yt = meta.get("youtube") or {}
            if yt.get("video_id") and not yt.get("related_linked"):
                unlinked.append(Short(n, project, r["clip id"], _rank(r.get("rank", "")), folder, r.get("title", ""), meta))

    long_ids: dict[Path, str | None] = {}
    for s in queue + resumed + unlinked:
        if s.project not in long_ids:
            long_ids[s.project] = long_video_id(s.project)
            if long_ids[s.project] and not args.long_video and not args.dry_run and not args.test:
                data = json.loads((s.project / "metadata.json").read_text())
                if not data.get("videoId"):
                    store_long_video_id(s.project, long_ids[s.project])
                    print(f"💾 {s.project.name}: metadata.json videoId = {long_ids[s.project]} (from its url)")
    if args.long_video:
        projects = {s.project for s in queue + resumed + unlinked} or {sheets.resolve_project(x) for x in args.projects}
        if len(projects) != 1:
            sys.exit("--long-video needs exactly one project (name it on the command line).")
        project = projects.pop()
        vid = parse_video_id(args.long_video)
        if long_ids.get(project) and long_ids[project] != vid:
            print(f"⚠️  {project.name}: metadata.json videoId {long_ids[project]} is replaced by {vid}")
        long_ids[project] = vid
        if not args.dry_run and not args.test:
            store_long_video_id(project, vid)
            print(f"💾 {project.name}: metadata.json videoId = {vid}")

    if args.limit is not None:
        queue = queue[:args.limit]

    start, after = first_slot(args, rows)
    when = slots(start, windows, args.every, after)

    if not queue and not resumed and not unlinked:
        print("Nothing to post: no Approved rows" + (f" for {', '.join(sorted(only))}" if only else "") + ".")
        return

    from youtube_api.studio.session import Studio

    studio = Studio()
    long_titles, long_issues = long_video_problems(studio, long_ids)

    # ---------------------------------------------------------------- dry run
    if args.dry_run or args.test:
        planned = [(s, None if args.test else next(when)) for s in queue[:1 if args.test else None]]
        bad = 0
        print(f"{'TEST (private, no schedule, deleted after)' if args.test else 'DRY RUN'}: "
              f"{len(planned)} Short(s) to upload" + (f", from {after:%Y-%m-%d %H:%M} in {args.time}, every {args.every} day(s)" if not args.test else ""))
        for s, t in planned:
            issues = problems(s, long_ids, long_issues)
            bad += bool(issues)
            print_plan(s, t, long_ids.get(s.project), issues)
        for s in resumed:
            print(f"\n↻ {s.project.name} / {s.clip_id}: already uploaded as {s.youtube['video_id']}; "
                  "would only update the sheet row and check the link")
        for s in unlinked:
            print(f"\n🔗 {s.project.name} / {s.clip_id}: scheduled as {s.youtube['video_id']}, related video not "
                  f"confirmed; would retry the link to {long_ids.get(s.project) or 'MISSING'}")
        if args.dry_run:
            print(f"\n{len(planned) - bad} ready, {bad} with problems. Nothing was changed.")
            return
        if bad or not planned:
            sys.exit("\nFix the problems above first.")
        first = planned[0][0]
        return run_test(studio, first, long_ids[first.project], long_titles.get(long_ids[first.project]))

    # ---------------------------------------------------------------- real run
    blocked = {s.clip_id: problems(s, long_ids, long_issues) for s in queue}
    blocked.update({s.clip_id: [long_issues[s.project]] for s in resumed + unlinked if s.project in long_issues})
    if any(blocked.values()):
        for cid, issues in blocked.items():
            for i in issues:
                print(f"❌ {cid}: {i}")
        sys.exit("Nothing uploaded. Fix the problems above (or check them with --dry-run).")

    from youtube_api.upload_video import get_authenticated_service

    youtube = get_authenticated_service()

    def link(s: Short) -> bool:
        related = long_ids[s.project]
        return link_related(studio, s.youtube["video_id"], related, long_titles.get(related))

    def finish(s: Short, publish_at: str) -> None:
        vid = s.youtube["video_id"]
        write_row(service, sheet_id, headers, s, {
            "status": SCHEDULED,
            "publish date": publish_at[:16].replace("T", " "),
            "posted urls": short_url(vid),
            "long video url": f"https://youtu.be/{long_ids[s.project]}",
        })
        if not s.youtube.get("related_linked"):
            s.meta["youtube"]["related_linked"] = link(s)
            s.save_meta()

    for s in resumed:
        print(f"\n↻ {s.clip_id}: already uploaded as {s.youtube['video_id']}; updating the sheet")
        finish(s, s.youtube.get("publish_at", ""))

    failed = 0
    done: list[tuple[Short, datetime]] = []
    for s in queue:
        publish_at = next(when)
        print(f"\n#{s.rank} {s.clip_id}: {s.title}  →  {publish_at:%Y-%m-%d %H:%M}")
        vid = upload(youtube, s, publish_at, category_of(s.project))
        s.meta["status"] = "scheduled"
        s.meta["youtube"] = {
            "video_id": vid,
            "url": short_url(vid),
            "publish_at": publish_at.isoformat(timespec="minutes"),
            "related_video_id": long_ids[s.project],
            "related_linked": False,
        }
        s.meta["source_video_id"] = long_ids[s.project]
        s.save_meta()   # first, so a crash after the upload never leads to a second upload
        finish(s, s.youtube["publish_at"])
        failed += not s.youtube["related_linked"]
        done.append((s, publish_at))

    for s in unlinked:
        print(f"\n🔗 {s.clip_id}: retrying the related video on {s.youtube['video_id']}")
        s.meta["youtube"]["related_linked"] = link(s)
        s.save_meta()
        failed += not s.meta["youtube"]["related_linked"]

    if done:
        print("\nSummary:")
        for s, t in done:
            print(f"  #{s.rank} {s.clip_id}  {t:%Y-%m-%d %H:%M}  {s.youtube['video_id']}  {s.youtube['url']}  {s.title}")
    print(f"\n✅ {len(queue)} uploaded and scheduled" + (f", {len(resumed)} resumed" if resumed else "")
          + (f". ⚠️ {failed} without a confirmed related video: re-run to retry." if failed else "."))


def reschedule(args, service, sheet_id, headers, rows, only, windows) -> None:
    """Move the not-yet-public Scheduled Shorts onto the windows, keeping their order."""
    now = datetime.now().astimezone() + LEAD
    pending = []
    for n, r in rows:
        t = publish_time(r)
        if r.get("status") == SCHEDULED and t and t > now and (not only or r.get("project") in only):
            project = sheets.resolve_project(r["project"])
            folder = find_folder(project, r["clip id"])
            meta = json.loads((folder / "meta.json").read_text()) if folder and (folder / "meta.json").is_file() else {}
            s = Short(n, project, r["clip id"], _rank(r.get("rank", "")), folder, r.get("title", ""), meta)
            vid = s.youtube.get("video_id") or parse_video_id(r.get("posted urls") or "")
            pending.append((t, s, vid))
    if not pending:
        print("Nothing to reschedule: no Scheduled Short publishes after " + f"{now:%Y-%m-%d %H:%M}.")
        return
    pending.sort(key=lambda x: x[0])
    start, after = first_slot(args, rows, exclude={s.row for _, s, _ in pending})

    from youtube_api.upload_video import get_authenticated_service

    youtube = get_authenticated_service()
    status = {}
    ids = [vid for _, _, vid in pending]
    for i in range(0, len(ids), 50):
        for item in youtube.videos().list(part="status", id=",".join(ids[i:i + 50])).execute().get("items", []):
            status[item["id"]] = item["status"]

    plan = []
    for (old, s, vid), (day, w) in zip(pending, slot_windows(start, windows, args.every, after)):
        st = status.get(vid)
        if not st:
            sys.exit(f"❌ {s.clip_id}: video {vid} isn't on the channel. Nothing was changed.")
        if st.get("privacyStatus") != "private" or not st.get("publishAt"):
            sys.exit(f"❌ {s.clip_id}: video {vid} is {st.get('privacyStatus')} with no publishAt. Nothing was changed.")
        keep = old.date() == day and w[0] <= old.hour * 60 + old.minute <= w[1]
        plan.append((s, vid, st, old, old if keep else _at(day, random.randint(*w))))

    print(f"{'DRY RUN: ' if args.dry_run else ''}{len(plan)} Scheduled Short(s) onto {args.time}:")
    for s, vid, _, old, new in plan:
        print(f"  {s.project.name[:30]:30}  {s.clip_id:16} {vid}  {old:%a %Y-%m-%d %H:%M}  →  "
              + (f"{new:%a %Y-%m-%d %H:%M}" if new != old else "unchanged"))
    if args.dry_run:
        print("\nNothing was changed.")
        return

    moved = 0
    for s, vid, st, old, new in plan:
        if new == old:
            continue
        body = {k: v for k, v in st.items() if k not in ("uploadStatus", "failureReason", "rejectionReason", "madeForKids")}
        body["publishAt"] = new.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        youtube.videos().update(part="status", body={"id": vid, "status": body}).execute()
        stamp = new.isoformat(timespec="minutes")
        if s.folder and s.meta.get("youtube"):
            s.meta["youtube"]["publish_at"] = stamp
            s.save_meta()
        write_row(service, sheet_id, headers, s, {"publish date": stamp[:16].replace("T", " ")})
        moved += 1
        print(f"  ✅ {s.clip_id} {vid}  →  {new:%Y-%m-%d %H:%M}")
    print(f"\n✅ {moved} rescheduled, {len(plan) - moved} unchanged.")


def run_test(studio, s: Short, related: str, related_title: str | None) -> None:
    from youtube_api.upload_video import get_authenticated_service

    youtube = get_authenticated_service()
    test = Short(s.row, s.project, s.clip_id, s.rank, s.folder, f"[TEST] {s.title}"[:MAX_TITLE], s.meta)
    vid = upload(youtube, test, None, category_of(s.project), private=True)
    ok = False
    try:
        ok = link_related(studio, vid, related, related_title)
    finally:
        delete_video(vid)
    sys.exit(0 if ok else 1)


def delete_video(video_id: str) -> None:
    """Delete an upload, on a fresh connection (a long-idle one can time out), retrying a few times."""
    from youtube_api.upload_video import get_authenticated_service

    for attempt in range(1, 4):
        try:
            get_authenticated_service().videos().delete(id=video_id).execute()
            print(f"🗑  deleted test video {video_id}")
            return
        except Exception as e:
            print(f"⚠️  deleting {video_id} failed ({e}); retrying" if attempt < 3 else
                  f"❌ couldn't delete test video {video_id}: delete it in Studio. ({e})")
            time.sleep(5)

if __name__ == "__main__":
    main()
