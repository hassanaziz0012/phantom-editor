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
plus a `youtube` block, and the Short's private Drive copy (shorts/drive.py) is deleted.

Shorts announce nothing: no X, Substack, email or LinkedIn post. This calls upload_video()
directly, never `phantom publish yt`.

Re-running is safe: Scheduled/Posted rows are skipped, a Short whose meta.json already has a
video ID is never uploaded again (only its sheet row and link are fixed), and a missing or
failed related-video link is retried. The next free slot follows the latest Publish date
already in the tab (or in meta.json, for an upload the sheet doesn't have yet), so a resumed batch
keeps filling every window. Two runs at once take turns (shorts/sheet.py sheet_lock).

An Approved Short that was rendered again since its approval isn't uploaded: its row goes back to Rendered.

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
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from shared.jsonio import write_json_atomic
from shorts import drive
from shorts import plan as plans
from shorts import sheet as sheets
from shorts.locks import Busy

APPROVED = "Approved"
SCHEDULED = "Scheduled"
POSTED = "Posted"
DEFAULT_TIME = "13:00-13:30,18:00-18:30"   # a random minute in each window every day, so the times look less automated
LEAD = timedelta(minutes=30)   # a window must open at least this long from now (uploading and linking take minutes)
DEFAULT_EVERY = 1
MAX_TITLE = 100
LINK_TRIES = 8        # Studio may not take the link until the upload is processed as a Short
LINK_WAIT = 15        # seconds between tries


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

    @property
    def key(self) -> sheets.Key:
        return self.project.name, self.clip_id

    def update_meta(self, **fields) -> None:
        self.meta = plans.update_meta(self.folder, **fields)


# ---------------------------------------------------------------- inputs

def parse_video_id(text: str) -> str:
    """A video ID from an ID or any youtube.com / youtu.be URL."""
    from youtube_api.video_id import video_id_or_none
    vid = video_id_or_none(text)
    if not vid:
        raise ValueError(f"not a YouTube video ID or URL: {text.strip()!r}")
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
    write_json_atomic(path, data, indent=4)


def _rank(text: str) -> int:
    try:
        return int(float(text))
    except ValueError:
        return 10 ** 6


def load_queue(rows: list[tuple[int, dict]], only: set[str] | None) -> list[Short]:
    """Approved rows, by project then rank. A Short with several rows is queued once."""
    out = []
    seen: set[sheets.Key] = set()
    handled = {sheets.row_key(r) for _, r in rows if r.get("status") in (SCHEDULED, POSTED)}
    for n, r in rows:
        key = sheets.row_key(r)
        if r.get("status") != APPROVED or (only and r.get("project") not in only) or key in seen:
            continue
        seen.add(key)
        project = sheets.resolve_project(r["project"])
        folder = plans.find_folder(project, r["clip id"])
        meta = plans.load_meta(folder)
        if key in handled and not plans.uploaded_id(meta):
            print(f"⚠️  {r['clip id']}: skipped, another row of this Short is already Scheduled or Posted")
            continue
        out.append(Short(n, project, r["clip id"], _rank(r.get("rank", "")), folder,
                         (r.get("title") or meta.get("title") or "").strip(), meta))
    return sorted(out, key=lambda s: (s.project.name, s.rank))


def _moment(text: str | None) -> datetime | None:
    text = (text or "").strip()
    try:
        return datetime.fromisoformat(text).astimezone() if text else None
    except ValueError:
        return None


def publish_time(r: dict) -> datetime | None:
    """A row's Publish date ('YYYY-MM-DD HH:MM', local) as an aware datetime."""
    return _moment(r.get("publish date"))


def taken_times(rows: list[tuple[int, dict]], exclude: set[sheets.Key] = frozenset()) -> list[datetime]:
    """When every uploaded Short goes (or went) public, the clips in `exclude` aside. An upload whose row
    wasn't updated yet still says Approved: its time is only in meta.json."""
    out = []
    for _, r in rows:
        status = r.get("status")
        if status not in (APPROVED, SCHEDULED, POSTED) or sheets.row_key(r) in exclude:
            continue
        t = publish_time(r) if status != APPROVED else None
        if not t:
            meta = plans.load_meta(plans.find_folder(sheets.resolve_project(r["project"]), r["clip id"]))
            t = _moment(meta["youtube"].get("publish_at")) if plans.uploaded_id(meta) else None
        if t:
            out.append(t)
    return out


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


def slot_windows(start: date, windows: list[tuple[int, int]], every: int, after: datetime,
                 taken: list[datetime] = ()):
    """(day, window) pairs, one per window on every --every'th day from start, whose window
    opens after `after` and holds none of the `taken` times."""
    day = start
    while True:
        for w in windows:
            if _at(day, w[0]) > after and not any(_at(day, w[0]) <= t <= _at(day, w[1]) for t in taken):
                yield day, w
        day += timedelta(days=every)


def slots(start: date, windows: list[tuple[int, int]], every: int, after: datetime,
          taken: list[datetime] = ()):
    """One publish moment per free window, at a random minute of it."""
    for day, w in slot_windows(start, windows, every, after, taken):
        yield _at(day, random.randint(*w))


def first_slot(args, taken: list[datetime]) -> tuple[date, datetime]:
    """(start day, time every slot must open after): --start, else after now and the latest `taken` time."""
    now = datetime.now().astimezone() + LEAD
    if args.start:
        start = date.fromisoformat(args.start)
        return start, max(now, _at(start, 0) - timedelta(minutes=1))
    latest = max(taken, default=None)
    after = max(now, latest) if latest else now
    return after.date(), after


# --skip-qc: upload Shorts whose render QC fails (set from the command line).
SKIP_QC = False


def qc_problems(s: Short) -> list[str]:
    """The render QC's failures for this Short (stale render, A/V drift, flashes, black frames, captions over a
    cut or the mouth, B-roll in the hook...: qc/suite.py short_checks). Cached per file."""
    from qc import suite
    cache = suite.Cache(s.project)
    try:
        results = suite.short_checks(s.folder, s.project, cache)
    finally:
        cache.save()
    return [f"QC {r.check}: {r.detail} [{', '.join(r.issues)}]" for r in results if r.failed]


def problems(s: Short, long_ids: dict[Path, str | None], long_issues: dict[Path, str]) -> list[str]:
    out = []
    if not s.video or not s.video.is_file():
        out.append(f"no short.mp4 in {s.project / 'shorts'}/{s.clip_id}-*")
    elif not SKIP_QC:
        out += qc_problems(s)
    if not s.title:
        out.append("no title")
    elif len(s.title) > MAX_TITLE:
        out.append(f"title is {len(s.title)} chars (max {MAX_TITLE})")
    if not s.meta.get("description"):
        out.append("meta.json has no description")
    if issue := long_problem(s, long_ids, long_issues):
        out.append(issue)
    return out


def long_problem(s: Short, long_ids: dict[Path, str | None], long_issues: dict[Path, str]) -> str | None:
    """Why this Short can't be linked to / written against its long video (missing ID, or a problem Studio reported)."""
    if not long_ids.get(s.project):
        return "no long video ID (metadata.json videoId, else the ID in its url): pass --long-video <id|url>"
    return long_issues.get(s.project)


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


def link_many(studio, items: list[tuple[str, str, str | None]], on_done=None) -> dict[str, bool]:
    """Link several Shorts to their long videos with one Chrome. Returns {video_id: linked}.

    items are (video_id, related_id, related_title). Studio may not take a link until the upload is
    processed as a Short, so the ones that fail are retried in the same Chrome, waiting longer
    each round. on_done(video_id, ok) is called as soon as a Short is settled (linked, or out of tries).
    """
    from youtube_api.studio.content import get_related_video
    from youtube_api.studio.related import RelatedLinker
    from youtube_api.studio.session import StudioError

    pending = {vid: (related, title) for vid, related, title in items}
    status: dict[str, bool] = {}
    last: dict[str, str] = {}

    def settle(vid: str, ok: bool) -> None:
        pending.pop(vid, None)
        status[vid] = ok
        if on_done:
            on_done(vid, ok)

    def read_back(vid: str, related: str) -> bool:
        try:
            got = get_related_video(studio, vid)
        except StudioError as e:
            last[vid] = str(e)
            return False
        if got == related:
            print(f"   🔗 {vid}: related video {related} (read back OK)")
            return True
        last[vid] = f"read back {got!r}"
        return False

    with RelatedLinker() as linker:
        for attempt in range(1, LINK_TRIES + 1):
            to_set = []
            for vid, (related, title) in list(pending.items()):
                if read_back(vid, related):   # already linked (an earlier run, or Studio kept it)
                    settle(vid, True)
                else:
                    to_set.append((vid, related, title))
            if to_set:
                errors = linker.set_many(to_set)
                for vid, related, _ in to_set:
                    if errors.get(vid):
                        last[vid] = str(errors[vid])
                    elif read_back(vid, related):
                        settle(vid, True)
            if not pending:
                break
            if attempt < LINK_TRIES:
                wait = min(LINK_WAIT * attempt, 45)
                print(f"   … related video not set yet on {len(pending)} Short(s) "
                      f"({next(iter(last.values()), '')[:150]}); retrying in {wait}s")
                time.sleep(wait)
        for vid in list(pending):
            print(f"   ❌ related video NOT set on {vid}: {last.get(vid)}. Re-run to retry.")
            settle(vid, False)
    return status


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

def write_row(service, sheet_id: str, s: Short, values: dict) -> None:
    if sheets.write_values(service, sheet_id, {s.key: values}):
        print(f"   ⚠️  {s.clip_id}: its row is gone from the sheet, so this wasn't saved there: "
              + ", ".join(f"{k} = {v}" for k, v in values.items()))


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
    p = argparse.ArgumentParser(description="Upload the Approved Shorts in the 'Short Videos' tab to YouTube, scheduled.")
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
    p.add_argument("--skip-qc", action="store_true", help="Upload even if a Short fails the render QC")
    p.add_argument("--test", action="store_true",
                   help="Upload the first queued Short private with no schedule, set and read back its related "
                        "video, then delete it. Writes nothing.")
    p.add_argument("--sheet-id", help="Google Sheets ID (default: CONTENT_CALENDAR_SHEET_ID)")
    args = p.parse_args()

    global SKIP_QC
    SKIP_QC = args.skip_qc
    try:
        windows = parse_windows(args.time)
    except ValueError as e:
        sys.exit(str(e))
    if args.every < 1:
        sys.exit("--every must be at least 1")

    try:
        # Held from reading the rows to the last link, so a second run sees what this one uploaded
        with nullcontext() if args.dry_run else sheets.sheet_lock():
            run(args, windows)
    except Busy as e:
        sys.exit(f"❌ {e}")


def run(args, windows: list[tuple[int, int]]) -> None:
    from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id

    only = {sheets.resolve_project(x).name for x in args.projects} or None
    sheet_id = get_spreadsheet_id(args.sheet_id)
    service = get_sheets_service()
    headers = sheets._read_headers(service, sheet_id)
    rows = sheets.read_rows(service, sheet_id, headers)
    if args.reschedule:
        return reschedule(args, service, sheet_id, rows, only, windows)
    queue = load_queue(rows, only)

    # Already uploaded but the sheet row wasn't updated (a crash between the two): never upload again
    resumed = [s for s in queue if s.youtube.get("video_id")]
    queue = [s for s in queue if not s.youtube.get("video_id")]
    # Rendered again after the approval: nobody has seen the new version
    unseen = [s for s in queue if s.meta.get("rerendered")]
    queue = [s for s in queue if not s.meta.get("rerendered")]
    for s in unseen:
        print(f"⚠️  {s.clip_id}: not uploaded, it was rendered again after you approved it. "
              "Watch the new version and approve it again")
    if unseen and not args.dry_run and not args.test:   # the mark stays until the sheet sync or the next approval
        sheets.write_values(service, sheet_id, {s.key: {"status": "Rendered"} for s in unseen})
    # Scheduled rows whose link didn't take
    unlinked = []
    for n, r in rows:
        if r.get("status") == SCHEDULED and (not only or r.get("project") in only):
            project = sheets.resolve_project(r["project"])
            folder = plans.find_folder(project, r["clip id"])
            meta = plans.load_meta(folder)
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

    taken = taken_times(rows)
    start, after = first_slot(args, taken)
    when = slots(start, windows, args.every, after, taken)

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
    # a resumed / unlinked Short writes the long video's URL into the sheet: never with a missing ID (youtu.be/None)
    blocked.update({s.clip_id: [issue] for s in resumed + unlinked if (issue := long_problem(s, long_ids, long_issues))})
    if any(blocked.values()):
        for cid, issues in blocked.items():
            for i in issues:
                print(f"❌ {cid}: {i}")
        sys.exit("Nothing uploaded. Fix the problems above (or check them with --dry-run).")

    from youtube_api.upload_video import get_authenticated_service

    youtube = get_authenticated_service()
    run_real(studio, youtube, service, sheet_id, queue, resumed, unlinked, when, long_ids, long_titles)


def run_real(studio, youtube, service, sheet_id, queue, resumed, unlinked, when, long_ids, long_titles) -> None:
    """Upload and schedule every queued Short first, then link them all to their long videos in one go.

    Phase 1 (uploads) stores each Short's video ID in meta.json with related_linked = false before anything
    else, so a crash or Ctrl-C in either phase is picked up by the next run: a Short with a video ID is never
    uploaded twice, and one without a confirmed link is linked again.
    """
    def finish(s: Short, publish_at: str) -> None:
        vid = s.youtube["video_id"]
        write_row(service, sheet_id, s, {
            "status": SCHEDULED,
            "publish date": publish_at[:16].replace("T", " "),
            "posted urls": short_url(vid),
            "long video url": f"https://youtu.be/{long_ids[s.project]}",
        })

    for s in resumed:
        print(f"\n↻ {s.clip_id}: already uploaded as {s.youtube['video_id']}; updating the sheet")
        finish(s, s.youtube.get("publish_at", ""))

    done: list[tuple[Short, datetime]] = []
    for s in queue:
        publish_at = next(when)
        print(f"\n#{s.rank} {s.clip_id}: {s.title}  →  {publish_at:%Y-%m-%d %H:%M}")
        vid = upload(youtube, s, publish_at, category_of(s.project))
        # first, so a crash after the upload never leads to a second upload
        s.update_meta(status="scheduled", source_video_id=long_ids[s.project], rerendered=None, youtube={
            "video_id": vid,
            "url": short_url(vid),
            "publish_at": publish_at.isoformat(timespec="minutes"),
            "related_video_id": long_ids[s.project],
            "related_linked": False,
        })
        finish(s, s.youtube["publish_at"])
        done.append((s, publish_at))

    # Scheduled Shorts need no phone review any more
    drive.cleanup_clips(service, sheet_id, {s.key for s in [*resumed, *(d[0] for d in done)]})

    # Phase 2: every Short whose link isn't confirmed (just uploaded, resumed, or left over from an earlier run)
    by_video = {s.youtube["video_id"]: s for s in [*resumed, *(d[0] for d in done), *unlinked]
                if not s.youtube.get("related_linked")}
    failed = 0
    if by_video:
        print(f"\n🔗 Linking {len(by_video)} Short(s) to their long videos...")

        def saved(vid: str, ok: bool) -> None:
            s = by_video[vid]
            s.update_meta(youtube={**s.youtube, "related_linked": ok})

        items = [(vid, long_ids[s.project], long_titles.get(long_ids[s.project])) for vid, s in by_video.items()]
        status = link_many(studio, items, on_done=saved)
        failed = sum(not ok for ok in status.values())

    if done:
        print("\nSummary:")
        for s, t in done:
            print(f"  #{s.rank} {s.clip_id}  {t:%Y-%m-%d %H:%M}  {s.youtube['video_id']}  {s.youtube['url']}  {s.title}")
    print(f"\n✅ {len(queue)} uploaded and scheduled" + (f", {len(resumed)} resumed" if resumed else "")
          + (f". ⚠️ {failed} without a confirmed related video: re-run to retry." if failed else "."))


def reschedule(args, service, sheet_id, rows, only, windows) -> None:
    """Move the not-yet-public Scheduled Shorts onto the windows, keeping their order."""
    now = datetime.now().astimezone() + LEAD
    pending = []
    moving: set[sheets.Key] = set()
    for n, r in rows:
        t = publish_time(r)
        if (r.get("status") == SCHEDULED and t and t > now and (not only or r.get("project") in only)
                and sheets.row_key(r) not in moving):
            moving.add(sheets.row_key(r))
            project = sheets.resolve_project(r["project"])
            folder = plans.find_folder(project, r["clip id"])
            meta = plans.load_meta(folder)
            s = Short(n, project, r["clip id"], _rank(r.get("rank", "")), folder, r.get("title", ""), meta)
            vid = s.youtube.get("video_id") or parse_video_id(r.get("posted urls") or "")
            pending.append((t, s, vid))
    if not pending:
        print("Nothing to reschedule: no Scheduled Short publishes after " + f"{now:%Y-%m-%d %H:%M}.")
        return
    pending.sort(key=lambda x: x[0])
    taken = taken_times(rows, exclude=moving)
    start, after = first_slot(args, taken)

    from youtube_api.upload_video import get_authenticated_service

    youtube = get_authenticated_service()
    status = {}
    ids = [vid for _, _, vid in pending]
    for i in range(0, len(ids), 50):
        for item in youtube.videos().list(part="status", id=",".join(ids[i:i + 50])).execute().get("items", []):
            status[item["id"]] = item["status"]

    plan = []
    for (old, s, vid), (day, w) in zip(pending, slot_windows(start, windows, args.every, after, taken)):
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
            s.update_meta(youtube={**s.youtube, "publish_at": stamp})
        write_row(service, sheet_id, s, {"publish date": stamp[:16].replace("T", " ")})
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
