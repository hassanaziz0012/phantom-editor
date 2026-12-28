"""
The engine: one light process that holds everything together and serves the page.

Standard library only. It never imports Google, Playwright, torch and the like: work that needs
them runs as a separate process, so its memory is given back (tests/test_app_light.py checks this).

Listens on 127.0.0.1. Any web page can send requests to a local port, so it also refuses a Host
that isn't its own (DNS rebinding), a foreign Origin, and writes without the X-Phantom header
(which other sites can't add without a permission this server never gives).
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import queue
import signal
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qsl, unquote, urlsplit

from app import api, attention, claude_jobs, library
from app.autopilot import Autopilot, Publisher, Scheduler
from app.channel import Channel
from app.config import Config
from app.jobs import JobError, Jobs, job_environment, phantom_argv
from app.notify import Notifier
from app.sheets import Sheets
from shared.jsonio import write_text_atomic
from shared.media import VIDEO_EXTENSIONS
from shared.paths import REPO_ROOT, YT_PROJECTS_DIR

WEB_DIR = Path(__file__).resolve().parent / "web"
HEARTBEAT = 25                       # seconds between signs of life on a quiet event stream
DRAIN = 200 * 1024 * 1024            # a too big body is read (and dropped) up to this size, then the line is cut
THUMB_WIDTHS = range(16, 2561)
PAGE_POLICY = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; " \
              "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
# Project files are shown, never run: a stray .html or .svg must not act with the page's rights
FILE_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"


def peer_module() -> Optional[Any]:
    """app/peer.py, the link to the other computer, if this install has it."""
    try:
        from app import peer
        return peer
    except ImportError:
        return None


class Hub:
    """Hands every event to every open event stream."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.streams: set[queue.Queue] = set()

    def open(self) -> queue.Queue:
        stream: queue.Queue = queue.Queue(maxsize=500)
        with self.lock:
            self.streams.add(stream)
        return stream

    def close(self, stream: queue.Queue) -> None:
        with self.lock:
            self.streams.discard(stream)

    def listening(self) -> bool:
        return bool(self.streams)

    def publish(self, event: str, data: dict) -> None:
        with self.lock:
            for stream in list(self.streams):
                try:
                    stream.put_nowait((event, data))
                except queue.Full:   # a page that stopped reading; it reconnects and starts fresh
                    self.streams.discard(stream)


class Engine:
    """Everything the routes, the autopilot and app/peer.py work with.

    ``demo`` (app/demo.py) replaces whatever touches the outside: the sheet and Studio workers, the
    commands that jobs run, desktop notifications and opening files.
    """

    def __init__(self, config: Config, projects_dir: Path = YT_PROJECTS_DIR, demo: Optional[Any] = None):
        self.config = config
        self.projects_dir = projects_dir
        self.videos_dir = projects_dir.parent
        self.demo = demo
        self.hub = Hub()
        self.publish = self.hub.publish
        swap: dict[str, dict] = demo.replacements() if demo else {}
        data = config.data_dir
        self.notify = Notifier(data / "notified.json", config.settings, self.publish, **swap.get("notify", {}))
        self.jobs = Jobs(data / "jobs", demo.command_for if demo else self.command_for, machine=config.machine_name,
                         on_event=self.publish, on_finished=self._job_finished, is_pc=lambda: config.role == "pc")
        self.library = library.Library(projects_dir, on_change=self._projects_changed, running_job=self._running_job,
                                       on_write=self._written_locally)
        self.sheets = Sheets(config.cache_dir / "sheets.json", data / "sheets_queue.json", projects_dir, set_status=self._set_short_status,
                             on_change=lambda what: self.publish("change", {"what": what}), toast=self.notify.toast, **swap.get("sheets", {}))
        self.channel = Channel(config.cache_dir / "channel.json", config.cache_dir / "channel-thumbs", projects=self.library.projects,
                               on_change=lambda what: self.publish("change", {"what": what}), **swap.get("channel", {}))
        self.publisher = Publisher(self, data / "announcements.json")
        self.autopilot = Autopilot(self, data / "autopilot.json")
        self.scheduler = Scheduler()
        self.open_file: Callable = swap.get("open_file") or api.open_with_desktop

    # ── Life ──────────────────────────────────────────────────────────────────

    def start(self) -> None:
        self.library.scan()
        self.jobs.load()
        self.sheets.status_jobs_lost({j["project"] for j in self.jobs.jobs.values()
                                      if j["_meta"].get("type") == "short_status" and not j.get("_reported")})
        self.jobs.start()
        self.publisher.recover()
        self.sheets.start()
        self.autopilot.schedule(self.scheduler)
        self.scheduler.start()
        peer = peer_module()
        if peer and not self.demo:
            peer.start(self)

    def stop(self) -> None:
        peer = peer_module()
        if peer and not self.demo and hasattr(peer, "stop"):
            peer.stop()
        self.scheduler.stop()
        self.sheets.stop()
        self.jobs.stop()

    # ── What's going on ───────────────────────────────────────────────────────

    def peer_status(self) -> Optional[dict]:
        if self.demo:
            return self.demo.peer_status()
        peer = peer_module()
        return peer.status() if peer else None

    def today(self) -> list[dict]:
        return attention.build(self)

    def state(self) -> dict:
        today = self.today()
        jobs = self.jobs.list()
        clips = self.sheets.clips()
        return {
            "machine": {"role": self.config.role, "name": self.config.machine_name, "demo": self.config.demo, "peer": self.peer_status()},
            "today": today, "jobs": jobs,
            "counts": {"today": len(today), "videos": sum(1 for p in self.library.projects() if p.stage_num != 8),
                       "shorts": sum(1 for c in clips if attention.undecided(c) or c["status"] == "Rendered"),
                       "ideas": sum(1 for i in self.sheets.idea_list() if not i["decision"]),
                       "jobs": sum(1 for j in jobs if j["status"] in ("queued", "running", "waiting_pc", "needs_answer"))},
            "channel": self.channel.brief(), "settings": self.config.settings(),
        }

    def recordings(self) -> list[dict]:
        return library.list_recordings(self.videos_dir)

    def _running_job(self, project: str) -> Optional[str]:
        shown = [j for j in self.jobs.active(project=project) if not j["_hidden"]]
        return min(shown, key=lambda j: j["status"] != "running")["id"] if shown else None

    def _projects_changed(self, ids: list[str]) -> None:
        data = {"what": ["projects", "today", "shorts"]}
        self.publish("change", {**data, "id": ids[0]} if len(ids) == 1 else data)

    def _written_locally(self) -> None:
        peer = peer_module()
        if peer and not self.demo and hasattr(peer, "local_changed"):
            peer.local_changed()

    # ── Doing things ──────────────────────────────────────────────────────────

    def submit(self, spec: dict, *, meta: Optional[dict] = None, job_id: Optional[str] = None, hidden: bool = False,
               quiet: bool = False, internal: bool = False) -> dict:
        """Queue the job a POST /api/jobs body describes. ``internal``: the app's own upload and posts."""
        project = spec.get("project") or None
        if project is not None:
            if not isinstance(project, str):
                raise JobError("The video must be a name.")
            self.library.folder(project)
        if spec.get("where", "pc") not in ("pc", "local"):
            raise JobError("A job runs on the PC or here.")
        title = spec.get("title") if isinstance(spec.get("title"), str) else None
        if spec.get("type") == "claude":
            if trouble := api.build_claude(spec):
                raise JobError(trouble)
            kind = lane = "claude"
            title = title or claude_jobs.TASKS[spec["task"]][0]
            command, needs_pc = f"claude: {spec['task']}", True
        elif spec.get("type") == "command":
            found = api.check_command(spec.get("argv"), internal)
            kind, lane = "command", found["lane"]
            usual, command = api.describe_command(found, spec["argv"])
            title, needs_pc = title or usual, found["group"] in api.PC_GROUPS
            if lane == "publish" and self.config.role == "laptop" and spec.get("where") != "local":
                raise JobError("The PC is offline. Publish when it's back.")
            if (found["group"], found["name"]) == ("projects", "process") and project:
                self.check_can_process(project)
                self.library.approve_cuts(project)
                self.autopilot.tried(project)
        else:
            raise JobError("A job is a command or a task for Claude.")
        return self.jobs.submit(kind=kind, title=title[:200], project=project, lane=lane, command=command, spec=spec, meta=meta,
                                job_id=job_id, hidden=hidden, quiet=quiet, needs_pc=needs_pc and spec.get("where") != "local")

    def check_can_process(self, project: str) -> None:
        if any(j["_spec"].get("argv", [])[:2] == ["projects", "process"] for j in self.jobs.active(project=project)):
            raise JobError("This video is already being edited.")

    def retry(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if not job:
            raise KeyError(job_id)
        kind = self.jobs.meta(job_id).get("type")
        if kind == "announce":
            raise JobError("It may already have gone out. Check it on the video's upload page.")
        if kind == "upload":
            if job["status"] not in ("failed", "cancelled"):
                raise JobError("Only a failed or stopped job can be run again.")
            again = self.publisher.upload(job["project"], self.jobs.meta(job_id)["body"])   # all checks again
            self.jobs.delete(job_id)
            return again
        if job["lane"] == "publish" and job["started"] and job["command"].startswith("phantom publish"):
            raise JobError("It may already have gone out. Check first, then start it again from All commands.")
        if job["project"] and job["title"] == api.TITLES[("projects", "process")]:
            self.check_can_process(job["project"])
        return self.jobs.retry(job_id)

    def command_for(self, job: dict) -> tuple[list[str], Path, dict, Optional[str]]:
        """(argv, folder, environment, prompt) of a real job."""
        spec = job["_spec"]
        folder = self.projects_dir / job["project"] if job["project"] else None
        env = job_environment()
        if spec["type"] == "command":
            return phantom_argv(spec["argv"]), folder or (self.projects_dir if self.projects_dir.is_dir() else REPO_ROOT), env, None
        settings = self.config.settings()["claude"]
        if job.get("_answer"):
            if not job.get("_session"):
                raise JobError("Claude's session is gone. Start the task again.")
            prompt = claude_jobs.answer_prompt(job["_answer"])
        else:
            prompt = claude_jobs.build_prompt(spec["task"], folder, self.projects_dir, spec.get("prompt") or "")
        # Recordings lie next to the projects, so sorting them needs the folder above too
        folders = [self.videos_dir if spec["task"] == "organize" else self.projects_dir]
        argv = claude_jobs.build_argv(settings, folders, job.get("_session") if job.get("_answer") else None)
        return argv, REPO_ROOT, claude_jobs.without_keys(env), prompt

    def _set_short_status(self, project: str, approve: list[str], reject: list[str]) -> None:
        """Approve or reject through the command, which also checks the render and cleans up Drive."""
        if self.config.role == "laptop":
            for clip, status in [(c, "Approved") for c in approve] + [(c, "Rejected") for c in reject]:
                self.jobs.submit(kind="command", title=f"{'Approve' if status == 'Approved' else 'Reject'} a Short", project=project, lane="light",
                                 command="", needs_pc=True, meta={"type": "short_status", "clips": [clip]},
                                 spec={"method": "PATCH", "path": f"/api/shorts/{library.quote(project, safe='')}/{library.quote(clip, safe='')}",
                                       "body": {"status": status}})
            return
        argv = ["shorts", "status", str(self.projects_dir / project)]
        argv += [f"--approve={','.join(approve)}"] if approve else []
        argv += [f"--reject={','.join(reject)}"] if reject else []
        self.jobs.submit(kind="command", title="Save your Shorts decisions", project=project, lane="light", command=api.describe_command(
            api.find_command(argv), argv)[1], spec={"type": "command", "argv": argv, "project": project}, hidden=True,
            meta={"type": "short_status", "clips": approve + reject})

    def _job_finished(self, job: dict) -> None:
        """After a job ends. Can run twice for one job if the engine is killed right here, so every step allows that."""
        meta = job["_meta"]
        output = self.jobs.tail(job["id"], 512 * 1024)
        if meta.get("type") == "short_status":
            self.sheets.status_done(job["project"], meta["clips"], job["status"] in ("done", "handed_over"), output, job["error"] or "")
            if job["status"] == "failed":
                return   # status_done said why, clip by clip
        self.publisher.job_ended(job, output)
        if job["project"]:
            self.library.invalidate(job["project"])
        else:
            self.library.scan()
        argv = job["_spec"].get("argv") or []
        if job["status"] == "done" and (argv[:1] in (["shorts"], ["ideas"]) or job["_spec"].get("task") in ("shorts_plan", "shorts_broll")):
            self.sheets.refresh()
        self.notify.job_ended(job)

    def assign_recording(self, file: Any, project: str) -> None:
        library.assign_recording(self.videos_dir, self.library.folder(project), file)
        self.library.invalidate(project)
        self._written_locally()

    def refresh(self, what: Any) -> None:
        if what == "sheets":
            self.sheets.refresh()
        elif what == "channel":
            self.channel.refresh()
        elif what == "status":
            if self.config.role == "laptop":
                raise api.HttpError(409, "The PC does this check. It's offline right now.")
            self.autopilot.run_status()
        elif what == "sync":
            self._written_locally()
        else:
            raise api.HttpError(400, "Refresh sheets, channel, status or sync.")


# ── HTTP ──────────────────────────────────────────────────────────────────────

class Body:
    """The request body as a file that ends where the request does."""

    def __init__(self, source: Any, length: int):
        self.source, self.left = source, length

    def read(self, size: int = -1) -> bytes:
        size = self.left if size is None or size < 0 else min(size, self.left)
        data = self.source.read(size) if size else b""
        self.left -= len(data)
        return data


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "Phantom", ""
    timeout = 120   # an idle connection gives its thread back
    engine: Engine

    def log_message(self, *args: Any) -> None:
        pass

    # ── Checks ────────────────────────────────────────────────────────────────

    def _refusal(self) -> Optional[str]:
        own = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if self.headers.get("Host") not in own:
            return "This address isn't allowed."
        if self.command not in ("GET", "HEAD"):
            origin = self.headers.get("Origin")
            if origin is not None and origin not in {f"http://{host}" for host in own}:
                return "Requests from other sites aren't allowed."
            if self.headers.get("X-Phantom") != "1":
                return "This request didn't come from the app."
        return None

    def _handle(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        self.body = Body(self.rfile, max(0, length))
        if length < 0 or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return self._json(400, {"error": "The request has no length."})
        if refusal := self._refusal():
            self.close_connection = True
            return self._json(403, {"error": refusal})
        try:
            self._dispatch()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as e:
            print(f"{self.command} {self.path}: {type(e).__name__}: {e}", flush=True)
            self.close_connection = True
            if not getattr(self, "sent_headers", False):
                self._json(500, {"error": "Something went wrong in the app. The details are in its log."})
        finally:
            if self.body.left:   # an unread body would be taken for the next request
                self.close_connection = True

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

    def _dispatch(self) -> None:
        self.sent_headers = False
        parts = urlsplit(self.path)
        path = parts.path
        query = dict(parse_qsl(parts.query))
        shared = path.startswith(("/api/", "/media/", "/thumb/"))
        peer = None if self.engine.demo or not shared else peer_module()
        if peer:
            call = peer.api if path.startswith("/api/peer/") else peer.gateway
            reply = call(self.command, self.path, dict(self.headers.items()), self.body)
            if reply is not None:
                return self._relay(*reply)
        if path == "/api/events" and self.command == "GET":
            return self._events()
        if path.startswith("/api/"):
            return self._json(*api.handle(self.engine, self.command, path, query, self._read_body))
        if self.command not in ("GET", "HEAD"):
            return self._json(405, {"error": "That isn't possible here."})
        if path.startswith("/media/") or path.startswith("/thumb/"):
            _, kind, project, *rest = path.split("/", 3)
            try:
                file = self._project_file(unquote(project), unquote(rest[0] if rest else ""))
                if kind == "thumb":
                    file = thumbnail(self.engine.config.cache_dir / "thumbs", file, query.get("w", "480"))
            except KeyError:
                return self._json(404, {"error": "That file isn't there."})
            return self._file(file, FILE_POLICY, "private, max-age=31536000, immutable" if "v" in query else "no-cache")
        self._static(path)

    def _project_file(self, project: str, relative: str) -> Path:
        if project == "_channel":   # thumbnails of videos on YouTube, kept by the channel worker
            file = self.engine.channel.thumbs_dir / relative
            if "/" in relative or not relative.endswith(".jpg") or not file.is_file():
                raise KeyError(relative)
            return file
        return self.engine.library.file(project, relative)

    def _read_body(self, limit: int) -> bytes:
        if self.body.left > limit:
            while self.body.left <= DRAIN and self.body.read(1024 * 1024):
                pass   # a browser only shows the reply once it has sent everything
            raise api.HttpError(413, "That is too big.")
        wanted = self.body.left
        data = self.body.read()
        if len(data) < wanted:
            raise ConnectionResetError
        return data

    # ── Replies ───────────────────────────────────────────────────────────────

    def _start(self, status: int, headers: dict) -> None:
        self.sent_headers = True
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, str(value))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        self._start(status, {"Content-Type": "application/json; charset=utf-8", "Content-Length": len(body), "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff"})
        if self.command != "HEAD":
            self.wfile.write(body)

    def _relay(self, status: int, headers: dict, body: Any) -> None:
        """A reply from the other computer, as it comes in."""
        skip = {"connection", "transfer-encoding", "keep-alive", "date", "server"}
        headers = {k: v for k, v in headers.items() if k.lower() not in skip}
        if not any(k.lower() == "content-length" for k in headers):
            self.close_connection = True
        try:
            self._start(status, headers)
            for chunk in body or ():
                self.wfile.write(chunk)
        finally:
            if hasattr(body, "close"):
                body.close()

    def _events(self) -> None:
        self.close_connection = True
        stream = self.engine.hub.open()
        try:
            self._start(200, {"Content-Type": "text/event-stream", "Cache-Control": "no-store"})
            self.wfile.write(b": hello\n\n")
            while True:
                try:
                    event, data = stream.get(timeout=HEARTBEAT)
                    message = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    message = ": still here\n\n"
                self.wfile.write(message.encode())
                if stream not in self.engine.hub.streams:
                    return   # it fell behind; the page reconnects
        finally:
            self.engine.hub.close(stream)

    def _static(self, path: str) -> None:
        relative = unquote(path).lstrip("/")
        base = WEB_DIR.resolve()
        file = (base / relative).resolve() if "\0" not in relative else base
        if relative and not Path(relative).suffix:   # a page address such as /video/<id>, opened directly
            file = base / "index.html"
        elif not relative:
            file = base / "index.html"
        if not file.is_relative_to(base) or not file.is_file():
            return self._json(404, {"error": "There is nothing at this address."})
        self._file(file, PAGE_POLICY, "no-cache")

    def _file(self, file: Path, policy: str, cache: str) -> None:
        with open(file, "rb") as f:
            stat = os.fstat(f.fileno())
            tag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
            kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if file.suffix == ".js":
                kind = "text/javascript"
            headers = {"ETag": tag, "Cache-Control": cache, "Accept-Ranges": "bytes", "Content-Security-Policy": policy,
                       "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
            if self.headers.get("If-None-Match") == tag:
                return self._start(304, headers)
            headers["Content-Type"] = f"{kind}; charset=utf-8" if kind.startswith("text/") else kind
            start, end, status = 0, stat.st_size - 1, 200
            wanted = self.headers.get("Range")
            if wanted and self.headers.get("If-Range") in (None, tag):
                found = byte_range(wanted, stat.st_size)
                if found == "unsatisfiable":
                    return self._start(416, {"Content-Range": f"bytes */{stat.st_size}", "Content-Length": 0})
                if found:
                    start, end = found
                    status = 206
                    headers["Content-Range"] = f"bytes {start}-{end}/{stat.st_size}"
            headers["Content-Length"] = end - start + 1
            self._start(status, headers)
            if self.command == "HEAD" or not stat.st_size:
                return
            self.wfile.flush()
            self.connection.sendfile(f, start, end - start + 1)


def byte_range(header: str, size: int) -> tuple[int, int] | str | None:
    """(first, last) of a single "bytes=a-b" range, "unsatisfiable", or None to send everything."""
    unit, _, spec = header.partition("=")
    if unit.strip() != "bytes" or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    if not dash or not (first or last) or not (first or "0").isdigit() or not (last or "0").isdigit():
        return None
    if not first:
        start, end = max(0, size - int(last)), size - 1
        return (start, end) if int(last) and size else "unsatisfiable"
    start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start >= size:
        return "unsatisfiable"
    return (start, end) if start <= end else None


thumb_lock = threading.Lock()   # one image at a time: a page full of new thumbnails shouldn't fill the memory


def thumbnail(folder: Path, file: Path, width: str) -> Path:
    """A small JPEG of an image (or of a video's first seconds), made once and kept. Falls back to the image itself."""
    try:
        w = int(width)
    except ValueError:
        w = 480
    w = min(max(w, THUMB_WIDTHS.start), THUMB_WIDTHS.stop - 1)
    if file.suffix.lower() == ".svg":
        return file
    stat = file.stat()
    target = folder / f"{hashlib.sha1(f'{file}|{stat.st_mtime_ns}|{stat.st_size}|{w}'.encode()).hexdigest()}.jpg"
    if target.is_file():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(f".{threading.get_ident()}.part")
    is_video = file.suffix.lower() in VIDEO_EXTENSIONS
    with thumb_lock:
        try:
            if is_video:
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(file), "-frames:v", "1", "-vf", f"scale={w}:-2",
                                "-f", "mjpeg", str(part)], stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=True)
            else:
                from PIL import Image
                with Image.open(file) as image:
                    image.draft("RGB", (w * 2, w * 2))   # JPEGs can be read at a smaller size straight away
                    image.thumbnail((w, w * 4))
                    image.convert("RGB").save(part, "JPEG", quality=85)
            os.replace(part, target)
            return target
        except Exception:
            part.unlink(missing_ok=True)
            if is_video or not (mimetypes.guess_type(file.name)[0] or "").startswith("image/"):
                raise KeyError(file.name) from None
            return file


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass   # a browser closing a video mid-way is not news


def make_server(engine: Engine, port: int) -> Server:
    """Bind the port and point ``engine.config.port`` at it (0 picks a free one)."""
    handler = type("EngineHandler", (Handler,), {"engine": engine})
    server = Server(("127.0.0.1", port), handler)
    engine.config.port = server.server_port
    return server


def serve(demo: bool = False, port: Optional[int] = None) -> int:
    threading.stack_size(512 * 1024)   # many threads, all shallow
    staged = None
    if demo:
        from app.demo import Demo
        staged = Demo()
        config = Config(demo=True, port=port, root=staged.root)
        engine = Engine(config, staged.projects_dir, demo=staged)
    else:
        config = Config(port=port)
        engine = Engine(config)
    try:
        server = make_server(engine, config.port)
    except OSError as e:
        print(f"Can't use port {config.port}: {e.strerror}. Is the app already running?", flush=True)
        if staged:
            staged.remove()
        return 1
    if staged:
        staged.prepare(engine)
    write_text_atomic(config.data_dir / "port", f"{config.port}\n")

    def quit_(*_: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()
        try:   # serve_forever sleeps until a connection comes (nothing to wake up for when idle), so make one
            socket.create_connection(("127.0.0.1", config.port), 1).close()
        except OSError:
            pass

    signal.signal(signal.SIGTERM, quit_)
    signal.signal(signal.SIGINT, quit_)
    threading.Thread(target=engine.start, daemon=True).start()   # the page can already load meanwhile
    print(f"Phantom app on http://127.0.0.1:{config.port}{' (demo)' if demo else ''}", flush=True)
    try:
        server.serve_forever(poll_interval=3600)
    finally:
        engine.stop()
        server.server_close()
        if staged:
            staged.stop(engine)
    return 0
