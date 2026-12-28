"""
The video projects: what the page shows for each folder, and the small edits it can make.

Stages come from projects.current_pipeline, so the app and `phantom projects status` always agree.
A folder is only read again when a cheap signature of it (names, sizes and times) has changed.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import quote

import config as repo_config
from metadata.check_resource_links import blank_resources
from metadata.read_metadata import DEFAULT_TWEET_TEMPLATE, read_metadata, write_metadata_json
from metadata.skip_repackage import skip_repackage
from projects.current_pipeline import (
    OUTLINE_CTA_MARKER, VideoProject, analyze_project, is_thumbnail_file, publish_moment, sort_by_actionability,
)
from projects.newvideo import sanitize_project_name
from projects.pipeline.cuts import CUTS_FILENAME, load_cuts
from shared.jsonio import write_text_atomic
from shared.media import VIDEO_EXTENSIONS
from shared.timecodes import format_timestamp, parse_timestamp
from youtube_api import upload_video as uploader

EDITABLE = {"title": str, "description": str, "tweetTemplate": str, "publishDate": str, "resources": list, "timestamps": list}
IMAGE_TYPES = {b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}
# First line of a cuts.txt he saved but hasn't approved. The pipeline ignores comments; autopilot waits.
DRAFT_CUTS = "# draft: saved in the app, not approved yet"
OUTLINE_TEMPLATE = f"""# Hook



# Outline

-

{OUTLINE_CTA_MARKER}
"""
KEY_NAMES = {"title": "title", "titles": "title ideas", "description": "description", "tweetTemplate": "post text",
             "recommendations": "videos to watch next", "timestamps": "chapters", "resources": "links"}
STEPS = (("new", "Started"), ("script", "Outline"), ("thumbnail", "Thumbnail"), ("record", "Recording"),
         ("review", "Edit"), ("ready", "Ready"), ("schedule", "Date"), ("upload", "Uploaded"))


class EditError(ValueError):
    """An edit that can't be made, worded for the user. ``status`` is the HTTP code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds).astimezone().isoformat(timespec="microseconds")


def media_url(project_id: str, path: str) -> str:
    return f"/media/{quote(project_id, safe='')}/{quote(path)}"


def page(project_id: str, tab: str = "") -> dict:
    """An "open" action for a project page."""
    return f"/video/{quote(project_id, safe='')}" + (f"/{tab}" if tab else "")


def open_action(label: str, route: str) -> dict:
    return {"label": label, "type": "open", "route": route}


def job_action(label: str, spec: dict) -> dict:
    return {"label": label, "type": "job", "spec": spec}


def process_spec(project_id: str, raw: str = "raw.mp4") -> dict:
    return {"type": "command", "argv": ["projects", "process", "--raw", raw, "-y"], "project": project_id}


# ── Media length ──────────────────────────────────────────────────────────────

def mp4_duration(path: Path) -> Optional[float]:
    """Seconds, from the file's movie header, without starting ffprobe. None if there isn't one (yet)."""
    try:
        with open(path, "rb") as f:
            end = os.fstat(f.fileno()).st_size
            position = 0
            while position + 8 <= end:
                f.seek(position)
                header = f.read(16)
                size, kind, start = int.from_bytes(header[:4], "big"), header[4:8], position + 8
                if size == 1:
                    size, start = int.from_bytes(header[8:16], "big"), position + 16
                elif size == 0:
                    size = end - position
                if size < 8:
                    return None
                if kind == b"moov":
                    position = start   # step inside: mvhd is one of its children
                elif kind == b"mvhd":
                    f.seek(start)
                    body = f.read(32)
                    scale, length = (body[20:24], body[24:32]) if body[0] == 1 else (body[12:16], body[16:20])
                    scale = int.from_bytes(scale, "big")
                    return round(int.from_bytes(length, "big") / scale, 2) if scale else None
                else:
                    position += size
    except (OSError, IndexError):
        pass
    return None


# ── Reading small files ───────────────────────────────────────────────────────

def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def read_raw_metadata(folder: Path) -> dict:
    """metadata.json as it is on disk ({} if missing). Raises EditError if it's damaged, so it's never overwritten."""
    path = folder / "metadata.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise EditError(f"metadata.json can't be read: {e}", 409) from e
    if not isinstance(data, dict):
        raise EditError("metadata.json isn't in the right format.", 409)
    return data


def parse_mistakes(text: str) -> list[dict]:
    """The lines of mistakes.txt ("Mistake #1: 02:17") as [{"label", "time" in seconds}]."""
    out = []
    for line in text.splitlines():
        if m := re.match(r"\s*(.*?)\s*[:\-]?\s*(\d{1,2}(?::\d{2}){1,2}(?:\.\d+)?)\s*$", line):
            out.append({"label": m[1].rstrip(":- ") or "Mistake", "time": parse_timestamp(m[2])})
    return out


def read_cuts(folder: Path) -> list[dict]:
    path = folder / CUTS_FILENAME
    if not path.is_file():
        return []
    try:
        return [{"start": a, "end": b} for a, b in load_cuts(path, 0)]
    except Exception:   # a hand-written file with a bad line: the page shows none and he can write new ones
        return []


def cuts_are_draft(folder: Path) -> bool:
    return read_text(folder / CUTS_FILENAME).startswith(DRAFT_CUTS)


_TIME = r"[\d:]+(?:\.\d+)?"
_REVIEW = re.compile(rf"- (Audio|Video): (.+?) @ ({_TIME})-({_TIME}) \((.*)\)(?: \((.*)\))?$")
_REPEAT = re.compile(rf"- ({_TIME})-({_TIME})(?: repeats ({_TIME})-({_TIME}))? \[(\w+)\](?:: (.*))?$")


def parse_summary(text: str) -> Optional[dict]:
    """summary.md, as projects/pipeline/summary.py writes it, or None if there is none."""
    if not text.strip():
        return None
    sections: dict[str, list[str]] = {}
    lines = sections.setdefault("", [])
    for line in text.splitlines():
        if line.startswith("## "):
            lines = sections.setdefault(line[3:].strip(), [])
        else:
            lines.append(line.strip())

    def seconds(value: Optional[str]) -> Optional[float]:
        return parse_timestamp(value) if value else None

    def notes(name: str) -> str:
        body = [line for line in sections.get(name, []) if line and line != "none" and not line.startswith("- ")]
        return " ".join(body).removeprefix("Note: ")

    review, repetition = [], []
    for line in sections.get("Review flags", []):
        if m := _REVIEW.match(line):
            review.append({"start": seconds(m[3]), "end": seconds(m[4]), "kind": m[1].lower(),
                           "text": " ".join(p for p in (m[2], f"({m[5]})", m[6] and f"({m[6]})") if p),
                           "original_start": None, "original_end": None})
    for line in sections.get("Repetition flags", []):
        if m := _REPEAT.match(line):
            repetition.append({"start": seconds(m[1]), "end": seconds(m[2]), "kind": m[5], "text": m[6] or "",
                               "original_start": seconds(m[3]), "original_end": seconds(m[4])})
    length = re.search(rf"-> final\.mp4 \(({_TIME})\)", text)
    total = re.search(r"total ([\dhms.]+)", "\n".join(sections.get("Timing", [])))
    return {"review": review, "repetition": repetition, "review_note": notes("Review flags"),
            "repetition_note": notes("Repetition flags"), "runtime": total[1] if total else None,
            "final_length": seconds(length[1]) if length else None}


def file_kind(name: str) -> str:
    path = Path(name)
    if path.suffix.lower() in VIDEO_EXTENSIONS:
        return "video"
    if is_thumbnail_file(path):
        return "thumbnail"
    if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"):
        return "image"
    if path.suffix.lower() in (".wav", ".mp3", ".m4a", ".aac", ".flac"):
        return "audio"
    if path.suffix.lower() in (".md", ".txt", ".json", ".srt", ".vtt"):
        return "text"
    return "other"


# ── Upload rules ──────────────────────────────────────────────────────────────

def upload_thumbnail(folder: Path) -> tuple[Optional[Path], Optional[str]]:
    """(the thumbnail the upload would use, what's wrong). Same choice as youtube_api.upload_video.find_thumbnail,
    which would stop to ask in the cases that are a problem here."""
    found = sorted(f for f in folder.iterdir() if f.is_file() and is_thumbnail_file(f) and uploader.is_uploadable_thumbnail(f))
    if not found:
        return None, "Add a thumbnail."
    if len(found) == 1:
        return found[0], None
    for name in uploader.DEFAULT_THUMBNAIL_NAMES:
        for f in found:
            if f.name.lower() == name:
                return f, None
    return None, "There are several thumbnails. Rename the one to use to thumbnail.png."


def upload_info(project: VideoProject) -> dict:
    """What the review screen shows, and every reason the upload would stop. The upload runs with no
    terminal, so anything it would ask about has to be settled here first."""
    folder = project.path
    problems: list[str] = []
    warnings: list[str] = []
    info = {"ready": False, "problems": problems, "warnings": warnings, "publish_at": None, "thumbnail": None,
            "description_preview": "", "post_text": "", "post_length": 0}
    if project.yt_url:
        problems.append("This video is already on YouTube.")
    if not project.final_file:
        problems.append("There is no finished video yet.")
    thumbnail, trouble = upload_thumbnail(folder)
    if trouble:
        problems.append(trouble)
    else:
        info["thumbnail"] = media_url(folder.name, thumbnail.name)
    if project.metadata_file is None:
        problems.append("The title and description haven't been written yet.")
        return info
    if project.metadata_error:
        problems.append(f"metadata.json can't be read: {project.metadata_error}")
        return info

    metadata = read_metadata(project.metadata_file)
    description = metadata.description.strip()
    chapters = uploader.format_timestamps_for_description(metadata.timestamps)
    watch_next = uploader.format_recommendations_for_description(metadata.recommendations)
    resources = metadata.raw_data.get("resources")
    links = uploader.format_resources_for_description(resources)
    full = uploader.build_description(description, chapters, watch_next, links)
    title = metadata.title.strip()
    if not title:
        problems.append("Pick a title.")
    if not description:
        problems.append("Write a description.")
    if not chapters:
        problems.append("The chapters are missing.")
    if not watch_next:
        problems.append("The videos to watch next are missing.")
    if blank := blank_resources(resources):
        problems.append(f"Add the link for: {', '.join(blank)}.")
    if len(title) > uploader.YOUTUBE_MAX_TITLE_CHARS:
        problems.append(f"The title has {len(title)} characters. YouTube allows {uploader.YOUTUBE_MAX_TITLE_CHARS}.")
    size = len(full.encode("utf-8"))
    if size > uploader.YOUTUBE_MAX_DESCRIPTION_BYTES:
        problems.append(f"The full description is {size - uploader.YOUTUBE_MAX_DESCRIPTION_BYTES} characters too long for YouTube.")
    for name, text in (("title", title), ("description", full)):
        if "<" in text or ">" in text:
            problems.append(f"Remove < and > from the {name}. YouTube doesn't allow them.")
    if not problems:
        try:   # the upload's own check has the last word, should its rules ever grow
            uploader.validate_metadata_for_upload(metadata)
        except ValueError as e:
            problems.append(str(e).splitlines()[0])

    if metadata.publish_date:
        try:
            moment = uploader.parse_publish_date(metadata.publish_date)
            info["publish_at"] = moment.isoformat(timespec="minutes")
            if moment <= datetime.now(timezone.utc):
                warnings.append("The publish date has passed. Pick a new one, or publish now.")
        except ValueError:
            warnings.append("The publish date can't be read. Pick a new one.")
    info["description_preview"] = full
    info["post_text"] = metadata.tweet_template or DEFAULT_TWEET_TEMPLATE
    info["post_length"] = len(uploader.render_tweet(info["post_text"], uploader.get_share_url("x" * 11), title))
    if info["post_length"] > 280:
        warnings.append(f"The post has {info['post_length']} characters. X allows 280.")
    info["ready"] = not problems
    return info


def write_publish_date(folder: Path, publish_at: Optional[str]) -> None:
    data = read_raw_metadata(folder)
    if publish_at:
        data["publishDate"] = publish_at
    else:
        data.pop("publishDate", None)
        data.pop("publish_date", None)
    write_metadata_json(folder / "metadata.json", data)


# ── The library ───────────────────────────────────────────────────────────────

class Library:
    """``on_change(ids)`` is called when folders changed. ``running_job(project_id)`` gives a job id or None."""

    def __init__(self, projects_dir: Path, on_change: Callable[[list], None] = lambda ids: None,
                 running_job: Callable[[str], Optional[str]] = lambda project_id: None,
                 on_write: Callable[[], None] = lambda: None):
        self.dir = projects_dir
        self.on_change = on_change
        self.running_job = running_job
        self.on_write = on_write
        self.lock = threading.RLock()
        self.edit_lock = threading.RLock()   # metadata.json edits are read, change, write
        self.signatures: dict[str, tuple] = {}
        self.entries: dict[str, tuple[VideoProject, dict]] = {}
        self.durations: dict[tuple, Optional[float]] = {}

    # ── Finding ───────────────────────────────────────────────────────────────

    def folder(self, project_id: str) -> Path:
        """The project's folder. Raises KeyError unless it's a plain name of a folder that exists."""
        if not project_id or project_id.startswith(".") or "/" in project_id or "\0" in project_id:
            raise KeyError(project_id)
        path = self.dir / project_id
        if not path.is_dir():
            raise KeyError(project_id)
        return path

    def file(self, project_id: str, relative: str) -> Path:
        """An existing file inside the project. Links that lead outside the folder count as missing."""
        base = self.folder(project_id).resolve()
        if "\0" in relative:
            raise KeyError(relative)
        path = (base / relative).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise KeyError(relative)
        return path

    @staticmethod
    def _signature(folder: Path) -> tuple:
        out = []

        def add(directory: str) -> None:
            for entry in os.scandir(directory):
                if entry.name.startswith("."):
                    continue
                stat = entry.stat()
                out.append((entry.path, stat.st_mtime_ns, stat.st_size))
                # A folder's own time covers what appears in it. Only shorts/ is looked into, for its clip
                # folders; B-roll builds and node_modules are not.
                if entry.name == "shorts" and entry.is_dir():
                    add(entry.path)

        add(str(folder))
        return tuple(sorted(out))

    def scan(self) -> list[str]:
        """Read the folders that changed. Returns their ids (also the ones that are gone)."""
        changed = []
        with self.lock:
            try:
                names = {e.name for e in os.scandir(self.dir) if e.is_dir() and not e.name.startswith(".")}
            except OSError:
                names = set()
            for name in names:
                try:
                    signature = self._signature(self.dir / name)
                    if self.signatures.get(name) == signature:
                        continue
                    project = analyze_project(self.dir / name)
                    self.entries[name] = (project, self._describe(project))
                    self.signatures[name] = signature
                    changed.append(name)
                except (OSError, EditError):
                    continue   # being moved or half written right now: the next scan gets it
            for name in set(self.entries) - names:
                self.entries.pop(name)
                self.signatures.pop(name, None)
                changed.append(name)
        if changed:
            self.on_change(changed)
        return changed

    def invalidate(self, project_id: Optional[str] = None) -> None:
        """Files were written: read the folders again and tell the page."""
        with self.lock:
            if project_id is None:
                self.signatures.clear()
            else:
                self.signatures.pop(project_id, None)
        self.scan()

    def projects(self) -> list[VideoProject]:
        self.scan()
        with self.lock:
            return sort_by_actionability([p for p, _ in self.entries.values()])

    def list(self) -> list[dict]:
        return [self._entry(p.name) for p in self.projects()]

    def _entry(self, name: str) -> dict:
        with self.lock:
            entry = copy.copy(self.entries[name][1])
        entry["job"] = self.running_job(name)
        return entry

    def project(self, project_id: str) -> VideoProject:
        self.folder(project_id)
        self.scan()
        with self.lock:
            return self.entries[project_id][0]

    # ── Describing ────────────────────────────────────────────────────────────

    def duration(self, path: Optional[Path]) -> Optional[float]:
        if not path:
            return None
        try:
            stat = path.stat()
        except OSError:
            return None
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if key not in self.durations:
            self.durations[key] = mp4_duration(path)
        return self.durations[key]

    def _describe(self, project: VideoProject) -> dict:
        folder, name = project.path, project.name
        thumbnail = self._thumbnail(project)
        titles = []
        if project.metadata_file and not project.metadata_error:
            titles = read_raw_metadata(folder).get("titles") or []
        updated = max([folder.stat().st_mtime] + [f.stat().st_mtime for f in folder.iterdir() if not f.name.startswith(".")])
        action, step = self._next(project)
        goes_public = publish_moment(project) if project.scheduled_date or project.uploaded_date else None
        return {
            **project.to_dict(), "id": name, "next": step, "action": action,
            "thumb": f"/thumb/{quote(name, safe='')}/{quote(thumbnail.name)}?w=480&v={int(thumbnail.stat().st_mtime)}" if thumbnail else None,
            "duration": self.duration(project.final_file or (project.raw_files[0] if project.raw_files else None)),
            "has_mistakes": (folder / "mistakes.txt").is_file(),
            "has_cuts": (folder / CUTS_FILENAME).is_file(),
            "titles_count": len(titles) if isinstance(titles, list) else 0,
            "updated": iso(updated), "job": None, "steps": self._steps(project),
            "public_at": goes_public.isoformat(timespec="minutes") if goes_public else None,
        }

    @staticmethod
    def _thumbnail(project: VideoProject) -> Optional[Path]:
        files = sorted(project.thumbnail_files)
        for name in uploader.DEFAULT_THUMBNAIL_NAMES:
            for f in files:
                if f.name.lower() == name:
                    return f
        return files[0] if files else None

    @staticmethod
    def _steps(p: VideoProject) -> list[dict]:
        """The 8 stages, each checked by its own files, like the bar of `phantom projects status`."""
        n = p.stage_num
        done = {
            "new": n > 1 or bool(p.script_files or p.outline_file or p.raw_files or p.final_file),
            "script": p.is_scripted or n > 2,
            "thumbnail": bool(p.thumbnail_files),
            "record": n > 4 or bool(p.raw_files or p.final_file),
            "review": n > 5 or bool(p.final_file and p.has_metadata),
            "ready": n > 6 or bool(p.final_file and p.has_metadata and p.thumbnail_files),
            "schedule": n > 7 or bool(p.yt_url or p.uploaded_date),
            "upload": bool(p.yt_url),
        }
        # Stage N means step N is reached and the one after it is what's being worked on
        current = STEPS[min(n, 7)][0] if n < 8 else None
        return [{"key": key, "label": label, "done": done[key], "current": key == current} for key, label in STEPS]

    def _next(self, p: VideoProject) -> tuple[Optional[dict], str]:
        """(the action button, the next step in plain words)."""
        name, folder = p.name, p.path
        n = p.stage_num
        if n == 9:
            return open_action("Change title and thumbnail", page(name, "package")), "Fewer people click it than usual. Try a new title or thumbnail."
        if n == 10:
            if p.shorts_planned:
                return open_action("Pick clips", "/shorts/pick"), "Pick which clips become Shorts."
            return job_action("Find Shorts", {"type": "claude", "task": "shorts_plan", "project": name}), "Turn it into Shorts."
        if n == 8:
            return None, "Done."
        if n in (6, 7):
            step = "Review it and upload." if p.title_reviewed else "Pick a title, then upload it."
            return open_action("Review and upload", page(name, "upload")), step
        if n == 5:
            if not p.has_metadata:
                if p.metadata_error:
                    return open_action("Open details", page(name, "details")), "The video details can't be read. Fix them."
                missing = [KEY_NAMES.get(k, k) for k in p.metadata_missing_keys]
                missing += [f"link for {k}" for k in p.metadata_blank_resources]
                what = ", ".join(missing[:3]) + (" and more" if len(missing) > 3 else "")
                return open_action("Fill in details", page(name, "details")), f"Fill in: {what}." if what else "Fill in the video details."
            return open_action("Add a thumbnail", page(name, "package")), "Add a thumbnail."
        if n == 4:
            if (folder / "mistakes.txt").is_file() and not (folder / CUTS_FILENAME).is_file():
                return open_action("Mark cuts", page(name, "cuts")), "Mark what to cut out of the recording."
            if cuts_are_draft(folder):
                return open_action("Check cuts", page(name, "cuts")), "Check the cuts, then start the edit."
            raw = next((f.name for f in p.raw_files if f.name == "raw.mp4"), p.raw_files[0].name)
            return job_action("Start the edit", process_spec(name, raw)), "Edit the recording."
        if n == 3:
            return open_action("Open outline", page(name, "outline")), "Record the video."
        if n == 2:
            return open_action("Add a thumbnail", page(name, "package")), "Design the thumbnail before you record."
        if p.outline_file and not p.outline_missing_sections:
            return open_action("Open outline", page(name, "outline")), f"Add {OUTLINE_CTA_MARKER} to the outline."
        return open_action("Write outline", page(name, "outline")), "Write the outline."

    def detail(self, project_id: str) -> dict:
        project = self.project(project_id)
        folder = project.path
        try:
            metadata = read_raw_metadata(folder)
        except EditError:
            metadata = {}
        titles = [{"rank": t.get("rank"), "title": t.get("title"), "total": t.get("total")}
                  for t in metadata.get("titles") or [] if isinstance(t, dict)] if isinstance(metadata.get("titles"), list) else []
        outline = folder / "outline.md"
        raw = next((f for f in project.raw_files if f.name == "raw.mp4"), project.raw_files[0] if project.raw_files else None)
        files = []
        for entry in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
            if not entry.name.startswith(".") and entry.is_file():
                stat = entry.stat()
                files.append({"name": entry.name, "size": stat.st_size, "mtime": iso(stat.st_mtime), "kind": file_kind(entry.name)})

        def versioned(path: Optional[Path]) -> Optional[str]:   # a re-render must not show the cached old video
            return f"{media_url(project_id, path.name)}?v={int(path.stat().st_mtime)}" if path and path.exists() else None

        return {
            **self._entry(project_id),
            "outline": read_text(outline), "outline_mtime": iso(outline.stat().st_mtime) if outline.is_file() else None,
            "metadata": metadata, "titles": titles,
            "mistakes": parse_mistakes(read_text(folder / "mistakes.txt")),
            "cuts": read_cuts(folder), "cuts_draft": cuts_are_draft(folder),
            "raw_duration": self.duration(raw),
            "summary": parse_summary(read_text(folder / "summary.md")),
            "files": files, "media": {"raw": versioned(raw), "final": versioned(project.final_file)},
            "upload": upload_info(project),
        }

    # ── Editing ───────────────────────────────────────────────────────────────

    def _written(self, project_id: str) -> None:
        self.invalidate(project_id)
        self.on_write()

    def create(self, name: str, notes: str = "") -> str:
        try:
            name = sanitize_project_name(name)
        except ValueError as e:
            raise EditError(str(e)) from e
        if name.startswith(".") or len(name.encode()) > 200 or re.search(r"[\x00-\x1f]", name):
            raise EditError("That name can't be used for a folder.")
        if any(p.name.lower() == name.lower() for p in self.dir.iterdir()) if self.dir.is_dir() else False:
            raise EditError("There is already a video with that name.", 409)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).mkdir()
        # Notes sit above "# Hook", so they don't count as a written outline
        text = f"Notes:\n{notes.strip()}\n\n{OUTLINE_TEMPLATE}" if notes.strip() else OUTLINE_TEMPLATE
        write_text_atomic(self.dir / name / "outline.md", text, mode=0o644)
        self._written(name)
        return name

    def edit_metadata(self, project_id: str, changes: Any) -> None:
        folder = self.folder(project_id)
        if not isinstance(changes, dict) or not changes:
            raise EditError("Nothing to change.")
        for key, value in changes.items():
            if key not in EDITABLE:
                raise EditError(f"{key} can't be changed here.")
            if value is not None and not isinstance(value, EDITABLE[key]):
                raise EditError(f"{key} has the wrong kind of value.")
        title = changes.get("title")
        if "title" in changes:
            title = (title or "").strip()
            if not title:
                raise EditError("The title can't be empty.")
            if len(title) > uploader.YOUTUBE_MAX_TITLE_CHARS:
                raise EditError(f"That title has {len(title)} characters. YouTube allows {uploader.YOUTUBE_MAX_TITLE_CHARS}.")
        if changes.get("publishDate"):
            try:
                uploader.parse_publish_date(changes["publishDate"])
            except ValueError:
                raise EditError("That date can't be read.") from None
        for key in ("resources", "timestamps"):
            if not all(isinstance(item, (dict, str) if key == "timestamps" else dict) for item in changes.get(key) or []):
                raise EditError(f"{key} has the wrong kind of value.")
        with self.edit_lock:
            data = read_raw_metadata(folder)
            for key, value in changes.items():
                if value is None or (key == "publishDate" and not value):
                    data.pop(key, None)
                else:
                    data[key] = value
            if "title" in changes:
                data["title"], data["titleReviewed"] = title, True
            write_metadata_json(folder / "metadata.json", data)
        self._written(project_id)

    def set_publish_date(self, project_id: str, publish_at: Optional[str]) -> None:
        with self.edit_lock:
            write_publish_date(self.folder(project_id), publish_at)
        self._written(project_id)

    def save_uploaded(self, project_id: str, url: str) -> None:
        """The video is on YouTube but the upload couldn't note it: without this it would be uploaded again."""
        with self.edit_lock:
            data = read_raw_metadata(self.folder(project_id))
            data.update(url=url, uploadedDate=datetime.now().strftime("%Y-%m-%d"))
            write_metadata_json(self.folder(project_id) / "metadata.json", data)
        self._written(project_id)

    def save_outline(self, project_id: str, text: Any, base_mtime: Optional[str]) -> str:
        if not isinstance(text, str):
            raise EditError("The outline must be text.")
        path = self.folder(project_id) / "outline.md"
        with self.edit_lock:
            current = iso(path.stat().st_mtime) if path.is_file() else None
            if current != base_mtime:
                raise EditError("The outline was changed somewhere else since you opened it.", 409)
            write_text_atomic(path, text, mode=0o644)
            saved = iso(path.stat().st_mtime)
        self._written(project_id)
        return saved

    def save_cuts(self, project_id: str, cuts: Any, approved: bool) -> None:
        folder = self.folder(project_id)
        raw = next(iter(sorted(folder.glob("raw.*"))), None)
        length = self.duration(raw) or 0
        lines = []
        if not isinstance(cuts, list):
            raise EditError("The cuts must be a list.")
        for cut in cuts:
            try:
                start, end = float(cut["start"]), float(cut["end"])
            except (TypeError, KeyError, ValueError):
                raise EditError("Each cut needs a start and an end.") from None
            if not 0 <= start < end < 360000:   # also refuses NaN
                raise EditError("Each cut must end after it starts.")
            if length and start >= length:
                raise EditError(f"A cut starts after the recording ends ({format_timestamp(length)}).")
            lines.append(f"{_cut_time(start)}-{_cut_time(end)}")
            if parse_timestamp(_cut_time(end)) <= parse_timestamp(_cut_time(start)):
                raise EditError("A cut is too short.")
        text = ("" if approved else DRAFT_CUTS + "\n") + ("\n".join(lines) if lines else "# nothing to cut") + "\n"
        write_text_atomic(folder / CUTS_FILENAME, text, mode=0o644)
        self._written(project_id)

    def approve_cuts(self, project_id: str) -> None:
        """Starting the edit by hand approves the cuts that are there."""
        folder = self.folder(project_id)
        if cuts_are_draft(folder):
            text = read_text(folder / CUTS_FILENAME).split("\n", 1)
            write_text_atomic(folder / CUTS_FILENAME, text[1] if len(text) > 1 else "", mode=0o644)
            self._written(project_id)

    def add_thumbnail(self, project_id: str, data: bytes, name: str = "") -> str:
        folder = self.folder(project_id)
        suffix = next((ext for magic, ext in IMAGE_TYPES.items() if data.startswith(magic)), None)
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            suffix = ".webp"
        if not suffix:
            raise EditError("Use a PNG, JPG or WebP image.")
        # Any other thumbnail.<ext> would compete with the new one, so all of them step aside
        with self.edit_lock:
            for old in sorted(folder.glob("thumbnail.*")):
                if old.is_file():
                    old.rename(_free_name(folder, "thumbnail-old", old.suffix))
            target = folder / f"thumbnail{suffix}"
            part = folder / f".{target.name}.part"
            part.write_bytes(data)
            os.replace(part, target)
        self._written(project_id)
        return target.name

    def skip_repackage(self, project_id: str) -> None:
        with self.edit_lock:
            try:
                skip_repackage(str(self.folder(project_id)))
            except (ValueError, OSError) as e:
                raise EditError(str(e), 409) from e
        self._written(project_id)


def _cut_time(seconds: float) -> str:
    text = format_timestamp(seconds, decimals=2)
    return text[:-3] if text.endswith(".00") else text


def _free_name(folder: Path, stem: str, suffix: str) -> Path:
    n = 1
    while (path := folder / f"{stem}{'' if n == 1 else f'-{n}'}{suffix}").exists():
        n += 1
    return path


# ── Recordings (OBS files in ~/Videos) ────────────────────────────────────────

RECORDING_NAME = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2})-(\d{2})-(\d{2})\.mp4")


def open_for_writing() -> set[str]:
    """Files this user's processes have open to write, like `fuser`. OBS holds its recording open."""
    found = set()
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
                if target.startswith("/") and os.lstat(f"/proc/{pid}/fd/{fd}").st_mode & 0o200:
                    found.add(target)
            except OSError:
                continue   # this one was closed meanwhile: the process's other files still count
    return found


def list_recordings(videos_dir: Path) -> list[dict]:
    names: Iterable[str] = os.listdir(videos_dir) if videos_dir.is_dir() else []
    matches = sorted((m for m in map(RECORDING_NAME.fullmatch, names) if m), key=lambda m: m[0], reverse=True)
    if not matches:
        return []
    busy = open_for_writing()
    out = []
    for m in matches:
        path = videos_dir / m[0]
        try:
            stat = path.stat()
            recorded = datetime.fromisoformat(f"{m[1]}T{m[2]}:{m[3]}:{m[4]}").astimezone()
        except (OSError, ValueError):
            continue
        out.append({"file": m[0], "recorded_at": recorded.isoformat(), "size": stat.st_size,
                    "has_mistakes": path.with_suffix(".txt").is_file(), "duration": mp4_duration(path),
                    "writing": str(path.resolve()) in busy or datetime.now().timestamp() - stat.st_mtime < 10})
    return out


def assign_recording(videos_dir: Path, folder: Path, file: Any) -> None:
    """Move a recording (and its mistakes file) into the project. Same rules as the organize-recordings skill."""
    if not isinstance(file, str) or not RECORDING_NAME.fullmatch(file) or not (videos_dir / file).is_file():
        raise EditError("That recording isn't there any more.", 404)
    if any(r["writing"] for r in list_recordings(videos_dir) if r["file"] == file):
        raise EditError("That recording is still being written.", 409)
    source, notes = videos_dir / file, (videos_dir / file).with_suffix(".txt")
    if any(folder.glob("raw.*")):
        raise EditError("This video already has a recording.", 409)
    if notes.is_file() and (folder / "mistakes.txt").exists():
        raise EditError("This video already has a list of mistakes.", 409)
    if notes.is_file():
        _move(notes, folder / "mistakes.txt")   # first: with raw.mp4 alone, the edit could start without the cuts
    try:
        _move(source, folder / "raw.mp4")
    except OSError as e:
        if not notes.exists() and (folder / "mistakes.txt").exists():
            _move(folder / "mistakes.txt", notes)
        raise EditError(f"The recording could not be moved: {e.strerror}.", 500) from e


def _move(source: Path, target: Path) -> None:
    """Rename that fails instead of overwriting: link() refuses an existing name."""
    try:
        os.link(source, target)
    except FileExistsError:
        raise EditError(f"{target.name} is already there.", 409) from None
    os.unlink(source)
