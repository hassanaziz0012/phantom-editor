"""
The app's fast local copy of the 'Ideas' and 'Short Videos' tabs.

The sheet stays the shared store (the phone app and the phantom commands use it too). An edit
shows at once: it's kept in a queue on disk, laid over the copy, and written to the sheet a
moment later by a short-lived worker (app/sheets_worker.py), which finds the row by its key.
Approving or rejecting a Short is different: `phantom shorts status` does it, since that also
checks the render, updates the clip's folder and cleans up Drive.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote

from app.jobs import ANSI, job_environment, now
from app.library import media_url
from shared.jsonio import read_cache, write_json_atomic
from shared.paths import REPO_ROOT
from shared.timecodes import parse_timestamp

FLUSH_AFTER = 2.0           # wait this long after an edit, so quick edits go out together
RETRY_AFTER = (30, 60, 300, 600)
WORKER_TIMEOUT = 180
MAX_TRIES = 5               # for one edit the sheet accepts but that doesn't show up afterwards
DECISIONS = {"shorts": ("", "Selected", "Discarded"), "ideas": ("", "Yes", "No", "Maybe")}
SHORT_FIELDS = {"decision": "decision", "title": "title", "notes": "notes"}
VERDICTS = ("Approved", "Rejected")


class SheetsError(ValueError):
    """An edit that can't be made, worded for the user."""


def run_worker(request: dict) -> dict:
    """One trip to Google in its own process, so the memory of Google's libraries is given back."""
    done = subprocess.run([sys.executable, "-P", "-m", "shared.launch", "app.sheets_worker"], input=json.dumps(request),
                          capture_output=True, text=True, timeout=WORKER_TIMEOUT, env=job_environment(), cwd=REPO_ROOT)
    try:
        reply = json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        lines = done.stderr.strip().splitlines()
        reply = {"error": lines[-1] if lines else "The sheet worker gave no answer."}
    if reply.get("error"):
        raise RuntimeError(reply["error"])
    return reply


def idea_id(idea: str, source: str) -> str:
    return hashlib.sha1(f"{idea.strip()}\n{source.strip()}".encode()).hexdigest()[:16]


def number(value: Any) -> Optional[float]:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return int(n) if n.is_integer() else n


def segments_from(text: str) -> list[dict]:
    """ "00:05.0-00:12.5, 01:00.0-01:20.0" as [{"start","end"}] in seconds."""
    out = []
    for part in (text or "").split(","):
        start, _, end = part.strip().partition("-")
        try:
            if end:
                out.append({"start": parse_timestamp(start), "end": parse_timestamp(end)})
        except ValueError:
            continue
    return out


class Sheets:
    """
    ``worker(request)`` talks to the sheet. ``set_status(project, approve, reject)`` starts the job that
    approves and rejects Shorts, and calls ``status_done`` when it ends.
    """

    def __init__(self, cache_file: Path, queue_file: Path, projects_dir: Path, worker: Callable[[dict], dict] = run_worker,
                 set_status: Callable = lambda *a: None, on_change: Callable[[list], None] = lambda what: None,
                 toast: Callable = lambda *a, **k: None):
        self.cache_file, self.queue_file, self.projects_dir = cache_file, queue_file, projects_dir
        self.worker, self.set_status, self.on_change, self.toast = worker, set_status, on_change, toast
        self.lock = threading.RLock()
        self.trip = threading.Lock()       # one trip to the sheet at a time, so a read can't race a write
        self.wake: Optional[threading.Timer] = None
        self.failures = 0
        self.edits_seen = 0
        self.verdicts_seen = 0
        self.stopping = False
        saved = read_cache(cache_file)
        self.rows = {"shorts": saved.get("shorts") or [], "ideas": saved.get("ideas") or []}
        self.synced_at: Optional[str] = saved.get("synced_at")
        self.error: Optional[str] = None
        self.failing_since: Optional[str] = None
        self.problems: dict[str, str] = saved.get("problems") or {}   # "project/clip" -> why it wasn't approved
        queue = read_cache(queue_file).get("edits")
        self.queue: list[dict] = queue if isinstance(queue, list) else []

    # ── Reading ───────────────────────────────────────────────────────────────

    @staticmethod
    def _matches(edit: dict, row: dict) -> bool:
        return all(str(row.get(k, "")).strip() == v for k, v in edit["key"].items())

    def _rows(self, tab: str) -> list[dict]:
        """The copy with the waiting edits laid over it."""
        with self.lock:
            rows = [dict(r) for r in self.rows[tab]]
            edits = [e for e in self.queue if e["tab"] == tab]
        for edit in edits:
            for row in rows:
                if self._matches(edit, row):
                    row[edit["field"]] = edit["value"]
        return rows

    def _envelope(self) -> dict:
        with self.lock:
            return {"synced_at": self.synced_at, "pending_writes": len(self.queue), "error": self.error}

    def clips(self) -> list[dict]:
        clips = [self._clip(r) for r in self._rows("shorts") if r.get("project") and r.get("clip id")]
        return sorted(clips, key=lambda c: (c["project"].lower(), c["rank"] is None, c["rank"] or 0))

    def shorts(self) -> dict:
        return {"clips": self.clips(), **self._envelope()}

    def _clip(self, row: dict) -> dict:
        project, clip = row["project"], row["clip id"]
        folder = self._clip_folder(project, clip)
        short = folder / "short.mp4" if folder else None
        final = self.projects_dir / project / "final.mp4"
        return {
            "id": clip, "project": project, "rank": number(row.get("rank")), "score": number(row.get("score")),
            "verdict": row.get("verdict", ""), "duration": number(row.get("duration (s)")),
            "decision": row.get("decision", ""), "status": row.get("status", ""), "title": row.get("title", ""),
            "hook_line": row.get("hook line", ""),
            "scores": {"hook": number(row.get("hook")), "alone": number(row.get("alone")),
                       "payoff": number(row.get("payoff")), "pull": number(row.get("pull"))},
            "idea": row.get("idea", ""), "reason": row.get("reason", ""), "transcript": row.get("transcript", ""),
            "source_times": row.get("source times", ""), "broll": row.get("b-roll", ""),
            "long_url": row.get("long video url", ""),
            "posted_urls": re.findall(r"https?://[^\s,]+", row.get("posted urls", "")),
            "publish_date": row.get("publish date", ""), "notes": row.get("notes", ""),
            "media": self._media(project, short), "source_media": self._media(project, final),
            "segments": segments_from(row.get("source times", "")),
            "problem": self.problems.get(f"{project}/{clip}"),
        }

    def _clip_folder(self, project: str, clip: str) -> Optional[Path]:
        if "/" in project or "/" in clip or project.startswith(".") or not re.fullmatch(r"[\w-]+", clip):
            return None
        shorts = self.projects_dir / project / "shorts"
        found = sorted(shorts.glob(f"{clip}-*"))
        return found[0] if found else None

    def _media(self, project: str, path: Optional[Path]) -> Optional[str]:
        try:
            if path and path.is_file():
                return f"{media_url(project, str(path.relative_to(self.projects_dir / project)))}?v={int(path.stat().st_mtime)}"
        except OSError:
            pass
        return None

    def idea_list(self) -> list[dict]:
        out = []
        for row in self._rows("ideas"):
            text, source = row.get("idea", "").strip(), row.get("source", "").strip()
            if not text:
                continue
            link = re.search(r"https?://[^\s)>\]]+", source)
            out.append({"id": idea_id(text, source), "idea": text, "source": source, "source_url": link[0] if link else None,
                        "source_type": row.get("source type", ""), "score": number(row.get("score")),
                        "formats": [f.strip() for f in row.get("formats", "").split(",") if f.strip()],
                        "decision": row.get("decision", ""), "reason": row.get("reason", "")})
        return out

    def ideas(self) -> dict:
        return {"ideas": self.idea_list(), **self._envelope()}

    # ── Editing ───────────────────────────────────────────────────────────────

    def edit_short(self, project: str, clip: str, changes: Any) -> None:
        if not isinstance(changes, dict) or not changes:
            raise SheetsError("Nothing to change.")
        row = next((r for r in self._rows("shorts") if r.get("project") == project and r.get("clip id") == clip), None)
        if row is None:
            raise KeyError(clip)
        for field, value in changes.items():
            if field != "status" and field not in SHORT_FIELDS:
                raise SheetsError(f"{field} can't be changed here.")
            if value is not None and not isinstance(value, str):
                raise SheetsError(f"{field} must be text.")
        if (changes.get("decision") or "") not in DECISIONS["shorts"]:
            raise SheetsError("Pick or discard, nothing else.")
        if "status" in changes:
            if changes["status"] not in VERDICTS:
                raise SheetsError("A Short can only be approved or rejected here.")
            if row.get("status") not in ("Rendered", *VERDICTS):
                raise SheetsError("Only a finished Short that isn't scheduled yet can be approved or rejected.")
        key = {"project": project, "clip id": clip}
        with self.lock:
            self.problems.pop(f"{project}/{clip}", None)
            for field, value in changes.items():
                self._add("shorts", key, field, (value or "").strip(), old=row.get(field, ""))
        self._edited("shorts")

    def edit_idea(self, idea: str, changes: Any) -> None:
        if not isinstance(changes, dict) or not changes or set(changes) - {"decision", "reason"}:
            raise SheetsError("Only the decision and the reason can be changed.")
        if any(v is not None and not isinstance(v, str) for v in changes.values()):
            raise SheetsError("The decision and the reason must be text.")
        if (changes.get("decision") or "") not in DECISIONS["ideas"]:
            raise SheetsError("Choose Yes, No or Maybe.")
        row = next((r for r in self._rows("ideas") if idea_id(r.get("idea", ""), r.get("source", "")) == idea), None)
        if row is None:
            raise KeyError(idea)
        key = {"idea": row["idea"].strip(), "source": row.get("source", "").strip()}
        with self.lock:
            for field, value in changes.items():
                self._add("ideas", key, field, (value or "").strip(), old=row.get(field, ""))
        self._edited("ideas")

    def _add(self, tab: str, key: dict, field: str, value: str, old: str) -> None:
        """Queue one cell. A newer edit of the same cell replaces one that hasn't left yet."""
        self.queue = [e for e in self.queue if e.get("sent") or not (e["tab"] == tab and e["key"] == key and e["field"] == field)]
        self.queue.append({"id": uuid.uuid4().hex, "tab": tab, "key": key, "field": field, "value": value, "old": old, "tries": 0})
        self.edits_seen += 1

    def _edited(self, tab: str) -> None:
        self._save_queue()
        self.on_change([tab, "today"])
        self.flush_soon()

    def _save_queue(self) -> None:
        with self.lock:
            write_json_atomic(self.queue_file, {"edits": self.queue})

    def _save_cache(self) -> None:
        with self.lock:
            write_json_atomic(self.cache_file, {**self.rows, "synced_at": self.synced_at, "problems": self.problems}, indent=None)

    # ── Syncing ───────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Edits left over from last time go out; one that was with a job is asked for again (it's safe to repeat)."""
        with self.lock:
            for edit in self.queue:
                if edit["field"] != "status":
                    edit.pop("sent", None)
        if self.queue:
            self.flush_soon()

    def stop(self) -> None:
        self.stopping = True
        if self.wake:
            self.wake.cancel()

    def flush_soon(self, delay: float = FLUSH_AFTER) -> None:
        with self.lock:
            if self.stopping:
                return
            if self.wake:
                self.wake.cancel()
            self.wake = threading.Timer(delay, self.sync)
            self.wake.daemon = True
            self.wake.start()

    def refresh(self) -> None:
        threading.Thread(target=self.sync, daemon=True).start()

    def sync(self) -> None:
        """Write the waiting edits and read both tabs again, in one trip."""
        with self.trip:
            self._send_statuses()
            with self.lock:
                edits = [e for e in self.queue if e["field"] != "status"]
                for edit in edits:
                    edit["sent"] = True
                seen, verdicts = self.edits_seen, self.verdicts_seen
            try:
                reply = self.worker({"edits": [{k: e[k] for k in ("id", "tab", "key", "field", "value")} for e in edits]})
            except Exception as e:
                self._failed(edits, e)
                return
            written, missing = set(reply.get("written") or []), set(reply.get("missing") or [])
            lost = [e for e in edits if e["id"] in missing]
            with self.lock:
                for edit in edits:
                    edit.pop("sent", None)
                    edit["tries"] += 1
                    if edit["id"] not in written | missing and edit["tries"] >= MAX_TRIES:
                        lost.append(edit)
                gone = written | {e["id"] for e in lost}
                self.queue = [e for e in self.queue if e["id"] not in gone]
                before = json.dumps([self.rows, self.error])
                # An approval that landed during this trip may be missing from what it read
                self.rows = {"shorts": reply["shorts"] if verdicts == self.verdicts_seen else self.rows["shorts"], "ideas": reply["ideas"]}
                self.synced_at, self.error, self.failing_since, self.failures = now(), None, None, 0
                changed = bool(edits) or before != json.dumps([self.rows, self.error])
                waiting = any(e["field"] != "status" for e in self.queue) or self.edits_seen != seen
            self._save_queue()
            self._save_cache()
        for edit in lost:
            what = "idea" if edit["tab"] == "ideas" else "Short"
            self.toast("Change not saved", f"That {what} is no longer in the sheet: {next(iter(edit['key'].values()))[:80]}",
                       route="/ideas" if edit["tab"] == "ideas" else "/shorts/pick", level="warning")
        if changed:
            self.on_change(["shorts", "ideas", "today"])
        if waiting:
            self.flush_soon()

    def _failed(self, edits: list[dict], error: Exception) -> None:
        with self.lock:
            for edit in edits:
                edit.pop("sent", None)
            first = self.error is None
            self.error = plain_error(error)
            self.failing_since = self.failing_since or now()
            delay = RETRY_AFTER[min(self.failures, len(RETRY_AFTER) - 1)]
            self.failures += 1
            waiting = bool(self.queue)
        self._save_queue()
        if first:
            self.on_change(["shorts", "ideas", "today"])
        if waiting:
            self.flush_soon(delay)

    # ── Approve / reject ──────────────────────────────────────────────────────

    def _send_statuses(self) -> None:
        """One job per project for the approvals waiting. A project whose job still runs waits its turn."""
        with self.lock:
            busy = {e["key"]["project"] for e in self.queue if e["field"] == "status" and e.get("sent")}
            groups: dict[str, dict[str, list[str]]] = {}
            for edit in self.queue:
                project = edit["key"].get("project")
                if edit["field"] == "status" and not edit.get("sent") and project not in busy:
                    edit["sent"] = True
                    groups.setdefault(project, {v: [] for v in VERDICTS})[edit["value"]].append(edit["key"]["clip id"])
        self._save_queue()
        for project, verdicts in groups.items():
            self.set_status(project, verdicts["Approved"], verdicts["Rejected"])

    def status_done(self, project: str, clips: list[str], ok: bool, output: str, error: str = "") -> None:
        """The job ended: keep what it changed, put back what it refused, and say why."""
        refused = refusals(output)
        told = []
        with self.lock:
            for edit in [e for e in self.queue if e["field"] == "status" and e.get("sent") and e["key"]["project"] == project]:
                clip = edit["key"]["clip id"]
                if clip not in clips:
                    continue
                self.queue.remove(edit)
                newer = any(e["key"] == edit["key"] and e["field"] == "status" for e in self.queue)
                if ok and clip not in refused:
                    for row in self.rows["shorts"]:
                        if self._matches(edit, row):
                            row["status"] = edit["value"]
                elif not newer:
                    why = refused.get(clip) or error or "It could not be saved."
                    self.problems[f"{project}/{clip}"] = why
                    told.append((clip, edit["value"], why))
            self.edits_seen += 1
            self.verdicts_seen += 1
        self._save_queue()
        self._save_cache()
        self.on_change(["shorts", "today"])
        for clip, verdict, why in told:
            title = next((c["title"] for c in self.clips() if c["project"] == project and c["id"] == clip), clip)
            self.toast(f"Not {verdict.lower()}: {title}", why, route=f"/shorts/approve/{quote(clip)}", level="error")
        self.flush_soon()

    def status_jobs_lost(self, alive: set[str]) -> None:
        """After a restart: approvals whose job no longer exists are sent again."""
        with self.lock:
            for edit in self.queue:
                if edit["field"] == "status" and edit.get("sent") and edit["key"]["project"] not in alive:
                    edit.pop("sent")


def refusals(output: str) -> dict[str, str]:
    """{clip: why} from the "❌ <clip> not approved: ..." blocks of `phantom shorts status`."""
    out: dict[str, str] = {}
    clip = None
    for line in ANSI.sub("", output).splitlines():
        if m := re.match(r"❌ (\S+)\s+not approved", line):
            clip = m[1]
            out[clip] = ""
        elif clip and line.startswith("     ") and line.strip():
            reason = re.sub(r"\s*\[[^\]]*\]$", "", line.strip())
            out[clip] = f"{out[clip]}; {reason}" if out[clip] else reason
        else:
            clip = None
    return {k: v or "The video check found a problem." for k, v in out.items()}


def plain_error(error: Exception) -> str:
    text = str(error)
    if isinstance(error, subprocess.TimeoutExpired) or re.search(r"timed? ?out", text, re.I):
        return "Google Sheets took too long to answer."
    if re.search(r"resolve|connection|unreachable|network|getaddrinfo", text, re.I):
        return "No connection to Google Sheets."
    if "missing" in text and ("Spreadsheet" in text or "Google Service Account" in text):
        return "Google Sheets isn't set up on this computer."
    if re.search(r"\b(403|401)\b|permission|invalid_grant", text, re.I):
        return "Google Sheets refused access."
    return f"Google Sheets gave an error: {text[:160]}"


def minutes_since(when: Optional[str]) -> float:
    if not when:
        return float("inf")
    return (time.time() - datetime.fromisoformat(when).timestamp()) / 60
