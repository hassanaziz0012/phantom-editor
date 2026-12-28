"""
The Today list: what needs Hassan now, each with the button that deals with it.

Built from what the engine already knows, so it's cheap enough to make for every page load. At
most one item per project and kind.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional
from urllib.parse import quote

from app.library import cuts_are_draft, job_action, open_action, page, process_spec
from app.sheets import minutes_since

FAILED_SHOWN = timedelta(days=7)
SHEETS_ERROR_AFTER_MINUTES = 60
SKIPPED_VERDICTS = ("drop", "replaced")


def call_action(label: str, method: str, path: str, body: Optional[dict] = None) -> dict:
    return {"label": label, "type": "call", "method": method, "path": path, "body": body or {}}


def count(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def item(kind: str, priority: int, title: str, detail: str, action: Optional[dict], *, project: Optional[str] = None,
         secondary: Optional[dict] = None, since: Optional[str] = None, key: str = "") -> dict:
    return {"id": ":".join(p for p in (kind, project or key) if p), "kind": kind, "priority": priority, "title": title,
            "detail": detail, "project": project, "action": action, "secondary": secondary, "since": since}


def undecided(clip: dict) -> bool:
    return not clip["decision"] and clip["status"] in ("", "Candidate") and clip["verdict"] not in SKIPPED_VERDICTS


def build(engine: Any) -> list[dict]:
    projects = engine.library.list()
    clips = engine.sheets.clips()
    items = [*_jobs(engine), *_recordings(engine), *_projects(engine, projects), *_shorts(engine, clips),
             *_ideas(engine), *_channel(engine, projects), *_trouble(engine)]
    unique = {i["id"]: i for i in reversed(items)}   # the first of a kind wins
    return sorted(unique.values(), key=lambda i: (i["priority"], i["since"] or "9", i["id"]))


def _jobs(engine) -> list[dict]:
    out = []
    jobs = engine.jobs.list()
    oldest = (datetime.now().astimezone() - FAILED_SHOWN).isoformat()
    for n, job in enumerate(jobs):
        route = f"/jobs/{job['id']}"
        about = job["project"] or job["id"]
        if job["status"] == "needs_answer":
            out.append({**item("claude_question", 1, f"Claude has a question: {job['title']}", (job["question"] or "")[:200],
                               open_action("Answer", route), project=job["project"], since=job["started"]), "id": f"claude_question:{about}"})
        elif job["status"] == "failed" and (job["finished"] or "") > oldest:
            # A later run of the same thing settles it, and a failed post has its own item
            newer = any(j["title"] == job["title"] and j["project"] == job["project"] for j in jobs[:n])
            if newer or engine.jobs.meta(job["id"]).get("type") == "announce":
                continue
            out.append({**item("job_failed", 1, f"Failed: {job['title']}", job["error"] or "", open_action("See what happened", route),
                               project=job["project"], since=job["finished"],
                               secondary=call_action("Dismiss", "DELETE", f"/api/jobs/{job['id']}")), "id": f"job_failed:{about}"})
    return out


def _recordings(engine) -> list[dict]:
    found = [r for r in engine.recordings() if not r["writing"]]
    if not found or engine.jobs.active(lane="claude"):
        return []
    return [item("recording_unsorted", 1, f"{count(len(found), 'new recording')} to sort", "Put each one in its video.",
                 open_action("Sort", "/today"), since=found[-1]["recorded_at"],
                 secondary=job_action("Let Claude match them", {"type": "claude", "task": "organize"}))]


def _projects(engine, projects: list[dict]) -> list[dict]:
    out = []
    for p in projects:
        name, stage = p["id"], p["stage_num"]
        if p["job"]:
            continue   # being worked on
        add = lambda kind, priority, title, detail, action, **more: out.append(
            item(kind, priority, title, detail, action, project=name, since=more.pop("since", p["updated"]), **more))
        if stage == 4:
            draft = cuts_are_draft(engine.projects_dir / name)
            if p["has_mistakes"] and not p["has_cuts"]:
                add("needs_cuts", 1, f"Mark the cuts: {name}", "You noted mistakes while recording.", open_action("Mark cuts", page(name, "cuts")))
            elif draft:
                add("needs_cuts", 1, f"Check the cuts: {name}", "They're saved. Start the edit when they're right.",
                    job_action("Start the edit", process_spec(name)), secondary=open_action("See cuts", page(name, "cuts")))
        if stage == 5 and not p["has_metadata"]:
            add("metadata_gaps", 2, f"Fill in details: {name}", p["next"], open_action("Fill in details", page(name, "details")))
        elif stage == 5:
            add("metadata_gaps", 2, f"Add a thumbnail: {name}", "Everything else is ready.", open_action("Add a thumbnail", page(name, "package")))
        if stage in (5, 6, 7) and p["title"] and not p["title_reviewed"]:
            add("approve_title", 2, f"Pick a title: {name}", f"Now: {p['title']}", open_action("Pick a title", page(name, "package")))
        elif stage in (6, 7):
            when = f"Set to go public {_day(p['public_at'])}." if p["public_at"] else "The video, details and thumbnail are done."
            add("ready_to_upload", 1, f"Ready to upload: {p['title'] or name}", when, open_action("Review and upload", page(name, "upload")))
        if stage == 9:
            check = p["performance_check"] or {}
            ours, usual = (check.get("video") or {}).get("ctr"), (check.get("channel_28d") or {}).get("ctr")
            numbers = f"{ours:.1f}% of people click it. Your usual is {usual:.1f}%." if ours is not None and usual is not None else "Fewer people click it than usual."
            add("repackage", 1, f"Underperforming: {p['title'] or name}", numbers,
                open_action("Change title and thumbnail", page(name, "package")), since=check.get("checked_at"),
                secondary=call_action("Leave it", "POST", f"/api/projects/{quote(name, safe='')}/skip-repackage"))
        if stage == 10 and not p["shorts_planned"]:
            add("shorts_pick", 3, f"Turn into Shorts: {p['title'] or name}", "Claude finds the best moments.", p["action"])
    for project, record in engine.publisher.due():
        out.append(_announcement(engine, project, record))
    return out


def _announcement(engine, project: str, record: dict) -> dict:
    from app.autopilot import CHANNELS
    path = f"/api/announcements/{quote(project, safe='')}"
    waiting = [c for c, v in record["channels"].items() if v["state"] == "pending"]
    if waiting:
        names = " and ".join(filter(None, (", ".join(CHANNELS[c] for c in waiting[:-1]), CHANNELS[waiting[-1]])))
        return item("announce", 1, f"Tell people: {record['title']}", f"The video is public. Send to {names}?",
                    call_action("Send", "POST", f"{path}/{waiting[0] if len(waiting) == 1 else 'all'}", {"action": "send"}),
                    secondary=open_action("Choose", page(project, "upload")), project=project, since=record.get("publish_at") or record["created"])
    failed = next(c for c, v in record["channels"].items() if v["state"] == "failed")
    return item("announce", 1, f"Check {CHANNELS[failed]}: {record['title']}", "Sending failed, but it may have gone out. Look first, then send again if it's not there.",
                call_action("Not there, send again", "POST", f"{path}/{failed}", {"action": "send", "checked": True}),
                secondary=call_action("It's there", "POST", f"{path}/{failed}", {"action": "dismiss"}), project=project,
                since=record["channels"][failed].get("at"))


def _shorts(engine, clips: list[dict]) -> list[dict]:
    out = []
    by_project: dict[str, list[dict]] = {}
    for clip in clips:
        by_project.setdefault(clip["project"], []).append(clip)
    for project, mine in by_project.items():
        if any(j["_meta"].get("type") != "short_status" for j in engine.jobs.active(project=project)):
            continue
        since = engine.sheets.synced_at
        chosen = [c for c in mine if c["decision"] == "Selected" and c["status"] in ("", "Candidate")]
        fresh = [c for c in mine if undecided(c)]
        if chosen:
            out.append(item("shorts_pick", 2, f"Make {count(len(chosen), 'Short')}: {project}", "You picked them. Claude cuts them and adds B-roll.",
                            job_action("Make them", {"type": "claude", "task": "shorts_broll", "project": project}), project=project, since=since,
                            secondary=open_action("See picks", "/shorts/pick")))
        elif fresh:
            out.append(item("shorts_pick", 2, f"Pick Shorts: {project}", f"{count(len(fresh), 'clip')} to look at.",
                            open_action("Pick clips", "/shorts/pick"), project=project, since=since))
        rendered = [c for c in mine if c["status"] == "Rendered"]
        if rendered:
            out.append(item("shorts_review", 2, f"Watch {count(len(rendered), 'Short')}: {project}", "Approve or reject each one.",
                            open_action("Watch", f"/shorts/approve/{quote(rendered[0]['id'])}"), project=project, since=since))
        approved = [c for c in mine if c["status"] == "Approved"]
        if approved:
            out.append(item("shorts_post", 2, f"Schedule {count(len(approved), 'Short')}: {project}", "They go to YouTube, one a day.",
                            job_action("Schedule", {"type": "command", "argv": ["shorts", "post", "yt", project], "project": project}),
                            project=project, since=since, secondary=open_action("See them", "/shorts/approve")))
    return out


def _ideas(engine) -> list[dict]:
    n = sum(1 for i in engine.sheets.idea_list() if not i["decision"])
    return [item("ideas_review", 3, f"{count(n, 'idea')} to look at", "Yes, no or maybe.", open_action("Look at ideas", "/ideas"),
                 since=engine.sheets.synced_at)] if n else []


def _channel(engine, projects: list[dict]) -> list[dict]:
    advice = engine.channel.data.get("next_upload") or {}
    ready = next((p for p in projects if p["stage_num"] in (6, 7)), None)
    if advice.get("verdict") == "upload_now" and not engine.publisher.uploading():
        last = advice.get("last_video") or {}
        action = open_action("Review and upload", page(ready["id"], "upload")) if ready else open_action("See videos", "/videos")
        detail = f"YouTube has stopped pushing \"{last.get('title', 'your last video')}\"."
        detail += f" {ready['title'] or ready['id']} is ready." if ready else " No video is ready yet."
        return [item("upload_window", 1, "Good time to upload", detail, action, since=last.get("published"))]
    goal = engine.config.settings()["schedule_goal_per_week"]
    now = datetime.now().astimezone()
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    week = [p for p in projects if p["yt_url"] and p["public_at"]
            and monday <= datetime.fromisoformat(p["public_at"]) < monday + timedelta(days=7)]
    missing = goal - len(week)
    if missing > 0 and projects:
        return [item("schedule_gap", 3, f"{count(missing, 'more video')} to reach your goal this week", f"{len(week)} of {goal} so far.",
                     open_action("See videos", "/videos"), since=monday.isoformat())]
    return []


def _trouble(engine) -> list[dict]:
    out = []
    sheets = engine.sheets
    if sheets.error and minutes_since(sheets.failing_since) > SHEETS_ERROR_AFTER_MINUTES or (sheets.error and sheets.queue):
        waiting = f" {count(len(sheets.queue), 'change')} waiting to be saved." if sheets.queue else ""
        out.append(item("sheets_error", 2, "Google Sheets isn't updating", f"{sheets.error}{waiting}",
                        call_action("Try again", "POST", "/api/refresh", {"what": "sheets"}), since=sheets.failing_since))
    peer = engine.peer_status()
    if engine.config.role == "laptop" and peer and not peer.get("online"):
        out.append(item("peer_offline", 3, f"{peer.get('name') or 'The PC'} is offline", "Edits are kept here and sent when it's back.",
                        open_action("Settings", "/settings"), since=peer.get("last_seen")))
    return out


def _day(iso: str) -> str:
    moment = datetime.fromisoformat(iso)
    return f"{moment:%A} {moment.day} {moment:%B, %H:%M}"
