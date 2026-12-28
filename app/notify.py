"""
Desktop notifications, through notify-send.

Every notification has a key and is shown once: the keys are kept on disk, so a restart never
repeats one. The page gets the same message as a "toast" event; the laptop shows the PC's
events with show_remote.
"""

from __future__ import annotations

import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from shared.jsonio import read_cache, write_cache

APP_NAME = "Phantom"
KEEP_KEYS_DAYS = 90
REPACKAGE_NEWS = timedelta(days=3)   # an older check isn't news (the first start would announce every old one)
STATUS_WORDS = {"done": ("Done", "success"), "failed": ("Failed", "error"), "needs_answer": ("Needs your answer", "warning")}


def notify_send(title: str, body: str, urgent: bool = False) -> None:
    """Shows it, or does nothing on a machine without notify-send or a desktop."""
    try:
        subprocess.run(["notify-send", "--app-name", APP_NAME, "--icon", "phantom",
                        "--urgency", "critical" if urgent else "normal", "--", title, body],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


class Notifier:
    def __init__(self, file: Path, settings: Callable[[], dict], publish: Callable[[str, dict], None],
                 show: Callable[..., None] = notify_send):
        self.file, self.settings, self.publish, self.show = file, settings, publish, show
        self.lock = threading.Lock()
        self.sent: dict[str, float] = read_cache(file)

    def _first_time(self, key: str) -> bool:
        with self.lock:
            if key in self.sent:
                return False
            oldest = time.time() - KEEP_KEYS_DAYS * 86400
            self.sent = {k: t for k, t in self.sent.items() if isinstance(t, (int, float)) and t > oldest}
            self.sent[key] = time.time()
            write_cache(self.file, self.sent)
            return True

    def send(self, key: str, title: str, body: str = "", route: Optional[str] = None, level: str = "info") -> bool:
        """Show it on the desktop and in the page, unless this key was shown before."""
        if not self._first_time(key):
            return False
        self.publish("toast", {"title": title, "body": body, "route": route, "level": level, "key": key, "desktop": True})
        threading.Thread(target=self.show, args=(title, body, level == "error"), daemon=True).start()
        return True

    def show_remote(self, data: dict) -> None:
        """A notification of the other computer: only shown, since that computer's page event is passed on by itself."""
        if self._first_time(f"remote:{data.get('key') or data.get('title')}"):
            threading.Thread(target=self.show, args=(str(data.get("title") or APP_NAME), str(data.get("body") or ""),
                                                     data.get("level") == "error"), daemon=True).start()

    def toast(self, title: str, body: str = "", route: Optional[str] = None, level: str = "info") -> None:
        """Only in the page."""
        self.publish("toast", {"title": title, "body": body, "route": route, "level": level})

    # ── What's worth a notification ───────────────────────────────────────────

    def job_ended(self, job: dict) -> None:
        """``job`` with the queue's own keys: quiet and hidden jobs only speak up when they fail."""
        if job["status"] not in STATUS_WORDS or (job["status"] == "done" and (job.get("_quiet") or job.get("_hidden"))):
            return
        words, level = STATUS_WORDS[job["status"]]
        title = f"{words}: {job['title']}"
        body = job["project"] or ""
        detail = {"failed": job["error"], "needs_answer": job["question"]}.get(job["status"])
        if detail:
            body = f"{body}\n{detail}".strip()[:300]
        route = f"/jobs/{job['id']}"
        if self.settings()["notify"]["jobs"]:
            # A job that asks twice notifies twice: the log position tells the questions apart
            self.send(f"job:{job['id']}:{job['status']}:{job.get('_log_from', 0)}", title, body, route, level)
        else:
            self.toast(title, body, route, level)

    def check(self, items: list[dict], at: Optional[datetime] = None) -> None:
        """Called every minute with the Today list."""
        at = at or datetime.now().astimezone()
        wants = self.settings()["notify"]
        for item in items:
            route = item["action"].get("route") if item["action"] else "/today"
            if item["kind"] == "upload_window" and wants["upload_window"]:
                self.send(f"upload_window:{item['since']}", item["title"], item["detail"], route or "/today")
            elif item["kind"] == "announce" and wants["jobs"]:
                self.send(f"announce:{item['project']}:{item['since']}", item["title"], item["detail"], route or "/today")
            elif item["kind"] == "repackage" and wants["underperforming"] and item["since"]:
                if at - datetime.fromisoformat(item["since"]) < REPACKAGE_NEWS:
                    self.send(f"repackage:{item['project']}:{item['since']}", item["title"], item["detail"], route, "warning")
        if wants["daily"] and items and at.strftime("%H:%M") >= wants["daily_at"]:
            n = len(items)
            self.send(f"daily:{at.date().isoformat()}", f"{n} {'thing is' if n == 1 else 'things are'} waiting on you",
                      "\n".join(item["title"] for item in items[:4]), "/today")
