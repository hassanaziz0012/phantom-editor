"""
The channel's numbers: a local copy of what YouTube Studio says, read by a short-lived worker
(app/channel_worker.py). Every part can fail on its own; an old part is kept until a new one arrives.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from app.jobs import job_environment, now
from app.sheets import minutes_since
from shared.jsonio import read_cache, write_json_atomic
from shared.paths import REPO_ROOT
from youtube_api.video_id import video_id_or_none

STALE_AFTER_MINUTES = 6 * 60   # two missed refreshes
WORKER_TIMEOUT = 600
PARTS = ("totals", "previous", "daily", "videos", "next_upload", "comments")
TOTALS = ("impressions", "ctr", "views", "avg_view_duration_ms", "watch_time_hours", "subscribers")


def run_worker(thumbs_dir: Path) -> dict:
    done = subprocess.run([sys.executable, "-P", "-m", "shared.launch", "app.channel_worker", str(thumbs_dir)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=WORKER_TIMEOUT,
                          env=job_environment(), cwd=REPO_ROOT)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        lines = done.stderr.strip().splitlines()
        return {"errors": {"all": lines[-1] if lines else "no answer"}}


class Channel:
    """``projects()`` gives the library's VideoProjects, to match videos with their folders."""

    def __init__(self, cache_file: Path, thumbs_dir: Path, worker: Callable[[Path], dict] = run_worker,
                 projects: Callable[[], list] = list, on_change: Callable[[list], None] = lambda what: None):
        self.cache_file, self.thumbs_dir = cache_file, thumbs_dir
        self.worker, self.projects, self.on_change = worker, projects, on_change
        self.lock = threading.Lock()
        self.trip = threading.Lock()
        self.data = read_cache(cache_file)
        self.error: Optional[str] = self.data.get("error")

    @property
    def fetched_at(self) -> Optional[str]:
        return self.data.get("fetched_at")

    def refresh(self) -> None:
        threading.Thread(target=self.fetch, daemon=True).start()

    def fetch(self) -> None:
        if not self.trip.acquire(blocking=False):
            return   # one is already on its way
        try:
            try:
                reply = self.worker(self.thumbs_dir)
            except Exception as e:
                reply = {"errors": {"all": str(e)}}
            errors = reply.get("errors") or {}
            got = {k: reply[k] for k in PARTS if reply.get(k) is not None}
            with self.lock:
                self.data = {**self.data, **got}
                if got:
                    self.data["fetched_at"] = now()
                self.error = self.data["error"] = plain_error(errors) if errors else None
                write_json_atomic(self.cache_file, self.data, indent=None)
        finally:
            self.trip.release()
        self.on_change(["channel", "today"])

    def _videos(self) -> list[dict]:
        by_video = {video_id_or_none(p.yt_url): p for p in self.projects() if p.yt_url}
        out = []
        for video in self.data.get("videos") or []:
            project = by_video.get(video["video_id"])
            thumb = self.thumbs_dir / f"{video['video_id']}.jpg"
            out.append({**video, "thumb": f"/thumb/_channel/{thumb.name}" if thumb.is_file() else None,
                        "project": project.name if project else None,
                        "check": project.performance_check if project else None})
        return out

    def get(self) -> dict:
        d = self.data
        return {
            "fetched_at": self.fetched_at, "stale": minutes_since(self.fetched_at) > STALE_AFTER_MINUTES, "error": self.error,
            "totals": d.get("totals") or dict.fromkeys(TOTALS), "previous": d.get("previous"),
            "daily": d.get("daily") or [], "videos": self._videos(), "next_upload": d.get("next_upload"),
            "comments": d.get("comments") or [],
        }

    def brief(self) -> dict:
        d = self.data
        advice = d.get("next_upload") or {}
        videos = [v for v in self._videos() if v.get("published")]
        return {
            "fetched_at": self.fetched_at, "stale": minutes_since(self.fetched_at) > STALE_AFTER_MINUTES, "error": self.error,
            "totals": d.get("totals") or dict.fromkeys(TOTALS), "previous": d.get("previous"),
            "next_upload": {k: advice.get(k) for k in ("verdict", "ready_at", "suggested_slot")} if advice else None,
            "newest_video": max(videos, key=lambda v: v["published"]) if videos else None,
        }

    def video(self, video_id: Optional[str]) -> Optional[dict]:
        return next((v for v in self.data.get("videos") or [] if v["video_id"] == video_id), None)

    def fetched_after(self, moment: datetime) -> bool:
        return bool(self.fetched_at) and datetime.fromisoformat(self.fetched_at) > moment


def plain_error(errors: dict) -> str:
    text = " ".join(str(v) for v in errors.values()).lower()
    if "login" in text or "session" in text or "cookie" in text or "signed out" in text:
        return "YouTube Studio is signed out. Sign in again to refresh the numbers."
    if any(w in text for w in ("resolve", "connection", "timed out", "timeout", "unreachable")):
        return "No connection to YouTube Studio."
    return "YouTube Studio didn't give all the numbers."
