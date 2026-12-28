"""
Work the app does by itself, and publishing.

- Scheduler: one thread that sleeps until the next thing is due.
- Autopilot: keeps numbers fresh and starts the edit of a new recording. Nothing it starts publishes.
- Publisher: the upload of a video and the posts and email about it. What has been asked for and
  how far it got is on disk before anything starts, so nothing is ever sent twice.
"""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.jobs import new_id, now
from app.library import EditError, cuts_are_draft, process_spec, upload_info
from shared.jsonio import read_json, write_json_atomic
from youtube_api import upload_video as uploader
from youtube_api.video_id import video_id_or_none

MINUTE, HOUR = 60, 3600
SHEETS_EVERY, CHANNEL_EVERY, STATUS_EVERY, IDEAS_EVERY = 10 * MINUTE, 3 * HOUR, 3 * HOUR, 24 * HOUR
SETTLED_SECONDS = 60          # a recording must be unchanged this long before its edit starts
LOW_BATTERY = 30
CLAUDE_BUSY = ("organize", "shorts_broll", "long_broll")   # these move recordings or render: no edit next to them
CHANNELS = {"x": "X", "substack": "Substack", "email": "email"}


class Scheduler:
    """Named tasks that repeat. One thread, asleep until the next one is due."""

    def __init__(self) -> None:
        self.tasks: dict[str, list] = {}   # name -> [due (monotonic), every, function]
        self.changed = threading.Condition()
        self.stopping = False

    def every(self, name: str, seconds: float, function: Callable[[], None], first: float = 0) -> None:
        with self.changed:
            self.tasks[name] = [time.monotonic() + max(0, first), seconds, function]
            self.changed.notify()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="scheduler", daemon=True).start()

    def stop(self) -> None:
        with self.changed:
            self.stopping = True
            self.changed.notify()

    def _loop(self) -> None:
        while True:
            with self.changed:
                if self.stopping:
                    return
                name, task = min(self.tasks.items(), key=lambda t: t[1][0], default=(None, None))
                wait = task[0] - time.monotonic() if task else None
                if wait is None or wait > 0:
                    self.changed.wait(wait)
                    continue
                task[0] = time.monotonic() + task[1]
            try:
                task[2]()
            except Exception as e:   # one bad round must not end all scheduled work
                print(f"scheduled task {name} failed: {type(e).__name__}: {e}", flush=True)


def battery_low(root: Path = Path("/sys/class/power_supply")) -> bool:
    """Running on a battery below LOW_BATTERY percent."""
    try:
        for supply in root.iterdir():
            if (supply / "type").read_text().strip() == "Battery" and (supply / "status").read_text().strip() == "Discharging" \
                    and int((supply / "capacity").read_text()) < LOW_BATTERY:
                return True
    except (OSError, ValueError):
        pass
    return False


def file_in_use(path: Path) -> bool:
    """Whether a process has the file open for writing (OBS, a copy)."""
    from app.library import open_for_writing
    return str(path.resolve()) in open_for_writing()


def edit_running_elsewhere() -> bool:
    """An edit started from a terminal or by Claude: two at once would fight for the processor."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"projects.process_video" in words:
            return True
    return False


class Autopilot:
    def __init__(self, engine: Any, file: Path):
        self.engine = engine
        self.file = file
        self.state = read_json(file, {}) if file.exists() else {}
        self.seen: dict[str, tuple] = {}   # project -> (raw.mp4 size and time, when first seen like that)
        self.last_today = None

    def _save(self) -> None:
        write_json_atomic(self.file, self.state)

    def schedule(self, scheduler: Scheduler) -> None:
        scheduler.every("files", MINUTE, self.files, first=2)
        scheduler.every("sheets", SHEETS_EVERY, self.sheets, first=1)
        scheduler.every("channel", CHANNEL_EVERY / 12, self.channel, first=5)
        scheduler.every("status", STATUS_EVERY / 12, self.status, first=20)
        scheduler.every("extras", HOUR, self.extras, first=5 * MINUTE)
        scheduler.every("today", MINUTE, self.today, first=10)

    def _on(self, name: str) -> bool:
        return self.engine.config.role == "pc" and self.engine.config.settings()["autopilot"][name] and not battery_low()

    def _due(self, name: str, every: float) -> bool:
        """Whether ``name`` last ran ``every`` seconds ago or more, also counting time before a restart."""
        return time.time() - self.state.get("last", {}).get(name, 0) >= every

    def _ran(self, name: str) -> None:
        self.state.setdefault("last", {})[name] = time.time()
        self._save()

    # ── Keeping things fresh ──────────────────────────────────────────────────

    def files(self) -> None:
        processing = self._on("process")
        if processing or self.engine.hub.listening():
            self.engine.library.scan()
        if processing:
            self.process()

    def sheets(self) -> None:
        if self._on("refresh"):
            self.engine.sheets.refresh()

    def channel(self) -> None:
        if self._on("refresh") and self._due("channel", CHANNEL_EVERY):
            self._ran("channel")
            self.engine.channel.refresh()

    def status(self) -> None:
        """The 48 hour check of new videos, and the project rows of the sheet. Never on the laptop."""
        if self._on("refresh") and self._due("status", STATUS_EVERY):
            self.run_status()

    def run_status(self) -> None:
        if any(j["_meta"].get("type") == "status" for j in self.engine.jobs.active()):
            return
        self._ran("status")
        self.engine.submit({"type": "command", "argv": ["projects", "status", "--less"], "title": "Check videos"},
                           meta={"type": "status"}, hidden=True)

    def extras(self) -> None:
        if self._on("fetch_ideas") and self._due("ideas", IDEAS_EVERY):
            self._ran("ideas")
            self.engine.submit({"type": "command", "argv": ["ideas", "from-x"], "title": "Look for ideas"}, quiet=True)
        if self._on("plan_shorts") and not self.engine.jobs.active(lane="claude"):
            planned = self.state.setdefault("planned", [])
            for p in self.engine.library.list():
                if p["stage_num"] == 10 and not p["shorts_planned"] and p["id"] not in planned:
                    planned.append(p["id"])
                    self._save()
                    self.engine.submit({"type": "claude", "task": "shorts_plan", "project": p["id"]})
                    return   # one at a time

    def today(self) -> None:
        """Things become due with time alone (a video goes public, 10:30 passes), so look once a minute."""
        items = self.engine.today()
        if items != self.last_today:
            self.last_today = items
            self.engine.publish("change", {"what": ["today"]})
        if self.engine.config.role == "pc":   # the laptop shows the PC's notifications
            self.engine.notify.check(items)

    # ── Editing new recordings ────────────────────────────────────────────────

    def process(self) -> None:
        rendering = any(j["_spec"].get("task") in CLAUDE_BUSY for j in self.engine.jobs.active(lane="claude"))
        if self.engine.jobs.active(lane="heavy") or rendering or edit_running_elsewhere():
            return
        for project in self.engine.library.projects():
            if self.refusal(project) is None:
                self.engine.submit(process_spec(project.name))   # submit() notes the attempt
                return   # one at a time

    def refusal(self, project: Any) -> Optional[str]:
        """Why this project's edit isn't started by itself, or None to start it. Same rules as organize-recordings."""
        folder = project.path
        raw, final = folder / "raw.mp4", folder / "final.mp4"
        try:
            stat = raw.stat()
        except OSError:
            self.seen.pop(project.name, None)
            return "no recording"
        if project.yt_url:
            return "already on YouTube"
        if project.final_file and project.final_file.stat().st_mtime >= stat.st_mtime:
            return "already edited"
        if (folder / "mistakes.txt").exists() and not (folder / "cuts.txt").exists():
            return "waiting for cuts"
        if cuts_are_draft(folder):
            return "cuts not approved"
        if self.state.get("tried", {}).get(project.name) == self._recording(raw):
            return "already tried"
        if self.engine.jobs.active(project=project.name):
            return "busy"
        looks, since = self.seen.get(project.name, (None, 0))
        if looks != self._recording(raw):
            self.seen[project.name] = (self._recording(raw), time.monotonic())
            return "just appeared"
        if time.monotonic() - since < SETTLED_SECONDS * 0.9 or time.time() - stat.st_mtime < SETTLED_SECONDS or file_in_use(raw):
            return "still changing"
        return None

    @staticmethod
    def _recording(raw: Path) -> list[int]:
        stat = raw.stat()
        return [stat.st_size, stat.st_mtime_ns]

    def tried(self, project: str) -> None:
        """An edit of this recording was started, by hand or not: if it fails, only he starts it again."""
        try:
            self.state.setdefault("tried", {})[project] = self._recording(self.engine.projects_dir / project / "raw.mp4")
            self._save()
        except OSError:
            pass


# ── Publishing ────────────────────────────────────────────────────────────────

class Publisher:
    """
    One record per upload: {"job", "state": "uploading" | "up", "publish_at", "url", "title", "text",
    "description", "created", "channels": {channel: {"state", "job", "at", "error"}}}.

    A channel goes pending -> sending -> sent, or failed / dismissed. "sending" is on disk before its
    job exists, so after a crash the worst case is a post that wasn't sent and asks him to check.
    """

    def __init__(self, engine: Any, file: Path):
        self.engine = engine
        self.file = file
        self.lock = threading.RLock()
        self.records: dict[str, dict] = read_json(file, {})

    def _save(self) -> None:
        write_json_atomic(self.file, self.records)

    def uploading(self) -> bool:
        with self.lock:
            return any(r["state"] == "uploading" for r in self.records.values())

    # ── Upload ────────────────────────────────────────────────────────────────

    def upload(self, project_id: str, body: Any) -> dict:
        """Start the upload. Raises EditError with the reasons if it can't go out as it is."""
        engine = self.engine
        project = engine.library.project(project_id)
        announce = body.get("announce") if isinstance(body, dict) else None
        if not isinstance(announce, dict) or set(announce) - set(CHANNELS) or not all(isinstance(v, bool) for v in announce.values()):
            raise EditError("Say for each post whether it should go out.")
        if not isinstance(body.get("keep_checks", True), bool):
            raise EditError("keep_checks must be true or false.")
        playlist = body.get("playlist") or ""
        if not isinstance(playlist, str) or len(playlist) > 200:
            raise EditError("That playlist name can't be used.")
        publish_at = self._moment(body.get("publish_at"))
        if engine.config.role == "laptop":
            raise EditError("The PC is offline. Upload when it's back: the finished video is there.", 409)
        info = upload_info(project)
        if info["problems"]:
            raise EditError(" ".join(info["problems"]), 409)
        if announce.get("x") and info["post_length"] > 280:
            raise EditError(f"The post has {info['post_length']} characters. X allows 280.", 409)

        with self.lock:
            if self.records.get(project_id, {}).get("state") == "uploading" or engine.jobs.active(project=project_id):
                raise EditError("Something is already running for this video. Wait until it's done.", 409)
            engine.library.set_publish_date(project_id, publish_at)
            job_id = new_id()
            self.records[project_id] = {
                "job": job_id, "state": "uploading", "publish_at": publish_at, "url": None, "title": project.title, "text": "",
                "description": "", "created": now(), "channels": {c: {"state": "waiting"} for c in CHANNELS if announce.get(c)},
            }
            self._save()
        argv = ["publish", "yt", str(project.final_file), "--keep-title", "--skip-socials", "--skip-email"]
        if playlist.strip():
            argv.append(f"--playlist={playlist.strip()}")
        if not body.get("keep_checks", True):
            argv.append("--skip-qc")
        try:
            return engine.submit({"type": "command", "argv": argv, "project": project_id, "title": "Upload to YouTube"},
                                 meta={"type": "upload", "body": body}, job_id=job_id, internal=True)
        except Exception:
            with self.lock:
                del self.records[project_id]
                self._save()
            raise

    @staticmethod
    def _moment(value: Any) -> Optional[str]:
        if value in (None, ""):
            return None
        try:
            moment = uploader.parse_publish_date(value)
        except (ValueError, AttributeError):
            raise EditError("That date can't be read.") from None
        if moment <= datetime.now(timezone.utc) + timedelta(minutes=5):
            raise EditError("Pick a time that hasn't passed yet.")
        return moment.isoformat(timespec="minutes")

    def _upload_ended(self, project_id: str, job_id: str, output: str) -> None:
        """However the job ended, what counts is whether the video is on YouTube."""
        with self.lock:
            record = self.records.get(project_id)
            if not record or record["state"] != "uploading" or record["job"] != job_id:
                return   # already dealt with
        try:
            self.engine.library.invalidate(project_id)
            url = self.engine.library.project(project_id).yt_url
        except KeyError:
            url = None
        if not url and (video_id := self._uploaded_id(output)):
            url = uploader.get_share_url(video_id)
            try:
                self.engine.library.save_uploaded(project_id, url)
            except (KeyError, ValueError, OSError):
                pass
        with self.lock:
            if not url:
                del self.records[project_id]
                self._save()
                return
            meta = self._metadata(project_id)
            title = str(meta.get("title") or record["title"] or project_id)
            record.update(state="up", url=url, title=title, description=str(meta.get("description") or ""),
                          private=not record["publish_at"] and str(meta.get("privacyStatus") or "public") != "public",
                          text=uploader.render_tweet(str(meta.get("tweetTemplate") or uploader.DEFAULT_TWEET_TEMPLATE), url, title))
            for channel in record["channels"].values():
                channel["state"] = "pending"
            # Public already, so the switches he left on go out right away
            record["send_now"] = not record["publish_at"] and not record["private"]
            self._save()
        self._send_now()
        self.engine.publish("change", {"what": ["today", "projects"], "id": project_id})

    def _metadata(self, project_id: str) -> dict:
        try:
            data = read_json(self.engine.projects_dir / project_id / "metadata.json", {})
            return data if isinstance(data, dict) else {}
        except (ValueError, OSError):
            return {}

    @staticmethod
    def _uploaded_id(output: str) -> Optional[str]:
        """The video id from the upload's own output, when metadata.json didn't get it."""
        for line in reversed(output.splitlines()):
            for mark in ("Share URL: ", "Upload complete — video ID: "):
                if mark in line:
                    return video_id_or_none(line.split(mark, 1)[1].strip())
        return None

    # ── Posts and email ───────────────────────────────────────────────────────

    def is_public(self, record: dict) -> bool:
        if record["state"] != "up":
            return False
        moment = datetime.fromisoformat(record["publish_at"]) if record["publish_at"] else None
        if moment and moment > datetime.now().astimezone():
            return False
        video = self.engine.channel.video(video_id_or_none(record["url"]))
        if video and self.engine.channel.fetched_after(moment or datetime.fromisoformat(record["created"])):
            return video.get("privacy") == "public"   # Studio knows if the date was changed there
        return not record.get("private")

    def due(self) -> list[tuple[str, dict]]:
        """Records with something for him to send, or to check after a failure."""
        with self.lock:
            return [(project, record) for project, record in self.records.items()
                    if any(c["state"] == "failed" for c in record["channels"].values())
                    or (any(c["state"] == "pending" for c in record["channels"].values()) and self.is_public(record)
                        and not record.get("send_now"))]

    def describe(self, project_id: str) -> list[dict]:
        """The posts of one video, for its page."""
        with self.lock:
            record = self.records.get(project_id)
            if not record:
                return []
            return [{"channel": name, "label": CHANNELS[name], "state": c["state"], "error": c.get("error"), "at": c.get("at"),
                     "job": c.get("job"), "can_send": c["state"] in ("pending", "failed") and self.is_public(record),
                     "text": record["description"] if name == "email" else record["text"]} for name, c in record["channels"].items()]

    def act(self, project_id: str, channel: str, action: Any, checked: bool = False) -> None:
        """His click on one post, or on "all" the pending ones."""
        if channel != "all" and channel not in CHANNELS:
            raise KeyError(channel)
        if action not in ("send", "dismiss"):
            raise EditError("Send or dismiss, nothing else.")
        with self.lock:
            record = self.records.get(project_id)
            if not record or (channel != "all" and channel not in record["channels"]):
                raise KeyError(channel)
            names = [c for c, v in record["channels"].items() if v["state"] == "pending"] if channel == "all" else [channel]
            if not names:
                raise EditError("There is nothing left to send.", 409)
            for name in names:
                state = record["channels"][name]["state"]
                if state == "sending":
                    raise EditError(f"It's already being sent to {CHANNELS[name]}.", 409)
                if state in ("sent", "dismissed"):
                    raise EditError(f"That was already {state}.", 409)
                if action == "send" and state == "failed" and not checked:
                    raise EditError(f"It may already have gone out. Look at {CHANNELS[name]} first, then send again.", 409)
                if action == "send" and not self.is_public(record):
                    raise EditError("The video isn't public yet, so the link wouldn't work.", 409)
            if action == "dismiss":
                for name in names:
                    record["channels"][name].update(state="dismissed", at=now())
                self._save()
        if action == "send":
            for name in names:
                self._send(project_id, name)
        self.engine.publish("change", {"what": ["today", "projects"], "id": project_id})

    def _send_now(self) -> None:
        """Send what was switched on for videos that are public already."""
        with self.lock:
            wanted = [(p, c) for p, r in self.records.items() if r.get("send_now")
                      for c, v in r["channels"].items() if v["state"] == "pending"]
        for project_id, channel in wanted:
            self._send(project_id, channel)

    def _send(self, project_id: str, channel: str) -> None:
        with self.lock:
            record = self.records[project_id]
            entry = record["channels"][channel]
            if entry["state"] not in ("pending", "failed"):
                return
            job_id = new_id()
            entry.update(state="sending", job=job_id, at=now(), error=None)
            self._save()   # before the job exists: from here on it's never sent again by itself
            argv = self.argv(channel, record)
        self.engine.submit({"type": "command", "argv": argv, "project": project_id, "title": f"Send to {CHANNELS[channel]}"},
                           meta={"type": "announce", "channel": channel}, job_id=job_id, internal=True)

    @staticmethod
    def argv(channel: str, record: dict) -> list[str]:
        """Same as the upload command would run. Written so a text that starts with a dash isn't read as an option."""
        if channel == "x":
            return ["publish", "x", "--", record["text"]]
        if channel == "substack":
            return ["publish", "substack", f"--text={record['text']}"]
        return ["publish", "email", f"--title={record['title']}", f"--description={record['description']}", f"--url={record['url']}"]

    def _announce_ended(self, project_id: str, channel: str, job: dict) -> None:
        with self.lock:
            entry = self.records.get(project_id, {}).get("channels", {}).get(channel)
            if not entry or entry["state"] != "sending" or entry.get("job") != job["id"]:
                return
            if job["status"] == "done":
                entry.update(state="sent", at=now())
            elif job["status"] == "cancelled" and not job["started"]:
                entry["state"] = "pending"       # stopped before it ran
                self.records[project_id]["send_now"] = False
            else:
                entry.update(state="failed", at=now(), error=job["error"] or "It was stopped.")
            self._save()

    # ── Following the jobs ────────────────────────────────────────────────────

    def job_ended(self, job: dict, output: str) -> None:
        if job["_meta"].get("type") == "upload":
            self._upload_ended(job["project"], job["id"], output)
        elif job["_meta"].get("type") == "announce":
            self._announce_ended(job["project"], job["_meta"]["channel"], job)

    def recover(self) -> None:
        """After a restart: settle records whose job never got to exist, and send what was still to go."""
        for project_id, record in list(self.records.items()):
            if record["state"] == "uploading" and not self.engine.jobs.get(record["job"]):
                self._upload_ended(project_id, record["job"], "")
        with self.lock:
            for record in self.records.values():
                for entry in record["channels"].values():
                    if entry["state"] == "sending" and not self.engine.jobs.get(entry.get("job") or ""):
                        entry.update(state="failed", at=now(), error="The app was closed at that moment.")
            self._save()
        self._send_now()
