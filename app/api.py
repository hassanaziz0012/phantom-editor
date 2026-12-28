"""
The app's routes: JSON in, JSON out, as listed in docs/app-plan.md.

`handle(engine, method, path, query, body)` knows nothing about sockets; app/server.py does the
HTTP side and the security checks. It also holds what the app knows about the `phantom`
commands (which queue each belongs in, which ones publish), read from the script's own table.
"""

from __future__ import annotations

import json
import re
import subprocess
from functools import lru_cache
from typing import Any, Callable, Optional
from urllib.parse import unquote

from app import claude_jobs, library
from app.config import SettingsError
from app.jobs import JobError
from app.library import EditError
from app.sheets import SheetsError
from shared.paths import REPO_ROOT

MAX_JSON = 2 * 1024 * 1024
MAX_IMAGE = 30 * 1024 * 1024

# ── The phantom commands ──────────────────────────────────────────────────────

HEAVY_GROUPS = {"edit"}
HEAVY = {("projects", "process"), ("shorts", "make"), ("qc", "check")}
LIGHT = {("edit", "inspect-video"), ("edit", "review-repetition"), ("edit", "transcribe-cloud")}
PUBLISHES = {("shorts post", "yt"), ("yt", "add-to-playlist"), ("yt", "endscreen")}
NOT_PUBLISHING = {("publish", "yap")}   # writes a draft to a sheet
INTERACTIVE = {("meta", "manual"), ("studio", "login"), ("shorts drive", "login"), ("docs", "open"),
               ("research reddit", "serve")}
# These work on the videos or keep the shared sheet in step with them, so only the PC may run them
PC_GROUPS = {"projects", "edit", "shorts", "shorts drive", "shorts post", "qc"}
TITLES = {
    ("projects", "process"): "Edit the recording", ("projects", "status"): "Check videos", ("projects", "cleanup"): "Clean up files",
    ("shorts", "make"): "Make Shorts", ("shorts post", "yt"): "Schedule Shorts", ("shorts", "sync"): "Update the Shorts sheet",
    ("meta", "create"): "Write the details", ("meta", "titles"): "Think of titles", ("meta", "desc"): "Write the description",
    ("meta", "tweet"): "Write the post", ("meta", "timestamps"): "Make the chapters", ("meta", "resources"): "Check the links",
    ("meta", "recommend"): "Pick videos to watch next", ("ideas", "archive"): "Archive the ideas you decided on",
    ("qc", "check"): "Check the video", ("publish", "yt"): "Upload to YouTube", ("publish", "x"): "Post to X",
    ("publish", "substack"): "Post to Substack", ("publish", "email"): "Send the email",
}


@lru_cache(maxsize=1)
def commands() -> list[dict]:
    """Every command in the COMMANDS table of the `phantom` script, except the app's own."""
    script = (REPO_ROOT / "phantom").read_text(encoding="utf-8")
    table = script.split("COMMANDS=(", 1)[1].split("\n)", 1)[0]
    out = []
    for line in table.splitlines():
        line = line.strip()
        if not line.startswith('"'):
            continue
        group, names, flags, _, usage = re.sub(r"\\(.)", r"\1", line[1:-1]).split(";", 4)
        if group == "app":
            continue
        name, *aliases = names.split(",")
        key = (group, name)
        publishes = (group == "publish" or key in PUBLISHES) and key not in NOT_PUBLISHING
        heavy = (group in HEAVY_GROUPS or key in HEAVY) and key not in LIGHT
        out.append({"group": group, "name": name, "usage": usage, "needs_args": "r" in flags or usage.startswith(("<", "--title <")),
                    "lane": "publish" if publishes else "heavy" if heavy else "light",
                    "interactive": key in INTERACTIVE, "publishes": publishes, "aliases": aliases})
    return out


def find_command(argv: list[str]) -> dict:
    for command in commands():
        words = command["group"].split()
        if argv[:len(words)] == words and len(argv) > len(words) and argv[len(words)] in (command["name"], *command["aliases"]):
            return command
    raise JobError("There is no such command.")


def check_command(argv: Any, internal: bool = False) -> dict:
    """The command a request may run, or JobError. ``internal`` for the app's own upload and posts."""
    if not isinstance(argv, list) or not argv or len(argv) > 100 or not all(isinstance(a, str) and "\0" not in a for a in argv):
        raise JobError("The command must be a list of words.")
    if sum(len(a) for a in argv) > 100_000:
        raise JobError("The command is too long.")
    command = find_command(argv)
    if command["interactive"]:
        raise JobError("This one asks questions, so it only works in a terminal.")
    if (command["group"], command["name"]) == ("publish", "yt") and not internal and not any(a.startswith("--set-thumbnail-for") for a in argv):
        raise JobError("Upload from the video's own page, so nothing goes out twice.")
    return command


def describe_command(command: dict, argv: list[str]) -> tuple[str, str]:
    """(title in plain words, the command line to show)."""
    title = TITLES.get((command["group"], command["name"])) or command["name"].replace("-", " ").capitalize()
    shown = " ".join(a if re.fullmatch(r"[\w./:=@,-]+", a) else json.dumps(a, ensure_ascii=False) for a in argv)
    return title, f"phantom {shown}"[:500]


# ── Routes ────────────────────────────────────────────────────────────────────

class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class Request:
    """``read(limit)`` gives the raw body; ``json()`` parses it."""

    def __init__(self, engine: Any, query: dict[str, str], read: Callable[[int], bytes]):
        self.engine, self.query, self.read = engine, query, read

    def json(self) -> dict:
        raw = self.read(MAX_JSON)
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise HttpError(400, "The request isn't valid JSON.") from None
        if not isinstance(data, dict):
            raise HttpError(400, "The request must be a JSON object.")
        return data


ROUTES: list[tuple[str, re.Pattern, Callable]] = []


def route(method: str, pattern: str) -> Callable:
    """``<name>`` matches one path part and is passed on decoded."""
    regex = re.compile("^" + re.sub(r"<(\w+)>", r"(?P<\1>[^/]+)", pattern) + "$")

    def add(function: Callable) -> Callable:
        ROUTES.append((method, regex, function))
        return function
    return add


def handle(engine: Any, method: str, path: str, query: dict[str, str], read: Callable[[int], bytes]) -> tuple[int, Any]:
    """(status, JSON-ready reply) for one request. ``path`` is still URL-encoded."""
    known = False
    for wanted, regex, function in ROUTES:
        if not (m := regex.match(path)):
            continue
        known = True
        if wanted != method:
            continue
        try:
            reply = function(Request(engine, query, read), **{k: unquote(v) for k, v in m.groupdict().items()})
            return 200, {"ok": True} if reply is None else reply
        except HttpError as e:
            return e.status, {"error": e.message}
        except EditError as e:
            return e.status, {"error": str(e)}
        except (JobError, SheetsError, SettingsError) as e:
            return 400, {"error": str(e)}
        except KeyError:
            return 404, {"error": "That isn't there any more."}
    return (405, {"error": "That isn't possible here."}) if known else (404, {"error": "There is nothing at this address."})


@route("GET", "/api/state")
def get_state(r: Request):
    return r.engine.state()


@route("GET", "/api/projects")
def get_projects(r: Request):
    return {"projects": r.engine.library.list()}


@route("POST", "/api/projects")
def new_project(r: Request):
    body = r.json()
    notes = ""
    if body.get("idea_id"):
        idea = next((i for i in r.engine.sheets.idea_list() if i["id"] == body["idea_id"]), None)
        if not idea:
            raise HttpError(404, "That idea isn't in the list any more.")
        notes = "\n\n".join(p for p in (idea["idea"], idea["source"]) if p)
    if not isinstance(body.get("name"), str):
        raise HttpError(400, "Give the video a name.")
    return get_project(r, r.engine.library.create(body["name"], notes))


@route("GET", "/api/projects/<id>")
def get_project(r: Request, id: str):
    return {**r.engine.library.detail(id), "announcements": r.engine.publisher.describe(id)}


@route("PATCH", "/api/projects/<id>/metadata")
def edit_metadata(r: Request, id: str):
    r.engine.library.edit_metadata(id, r.json())
    return get_project(r, id)


@route("PUT", "/api/projects/<id>/outline")
def save_outline(r: Request, id: str):
    body = r.json()
    return {"mtime": r.engine.library.save_outline(id, body.get("text"), body.get("base_mtime"))}


@route("PUT", "/api/projects/<id>/cuts")
def save_cuts(r: Request, id: str):
    body = r.json()
    process = body.get("process", False)
    if not isinstance(process, bool):
        raise HttpError(400, "process must be true or false.")
    project = r.engine.library.project(id)
    if process:
        if not project.raw_files:
            raise HttpError(409, "There is no recording yet.")
        r.engine.check_can_process(id)
    r.engine.library.save_cuts(id, body.get("cuts"), approved=process)
    job = r.engine.submit(library.process_spec(id)) if process else None
    return {"cuts": library.read_cuts(project.path), "draft": not process, "job": job}


@route("POST", "/api/projects/<id>/thumbnail")
def add_thumbnail(r: Request, id: str):
    r.engine.library.folder(id)
    return {"name": r.engine.library.add_thumbnail(id, r.read(MAX_IMAGE), r.query.get("name", ""))}


@route("POST", "/api/projects/<id>/skip-repackage")
def skip_repackage(r: Request, id: str):
    r.engine.library.skip_repackage(id)
    return get_project(r, id)


@route("POST", "/api/projects/<id>/upload")
def upload(r: Request, id: str):
    return r.engine.publisher.upload(id, r.json())


@route("POST", "/api/announcements/<id>/<channel>")
def announce(r: Request, id: str, channel: str):
    body = r.json()
    r.engine.publisher.act(id, channel, body.get("action"), checked=body.get("checked") is True)
    return {"announcements": r.engine.publisher.describe(id)}


@route("POST", "/api/projects/<id>/open")
def open_project(r: Request, id: str):
    project = r.engine.library.project(id)
    raw = next((f for f in project.raw_files if f.name == "raw.mp4"), project.raw_files[0] if project.raw_files else None)
    targets = {"folder": project.path, "final": project.final_file, "raw": raw}
    what = r.json().get("what")
    if what not in targets:
        raise HttpError(400, "Open the folder, the finished video or the recording.")
    if not targets[what]:
        raise HttpError(404, "That video isn't on this computer.")
    r.engine.open_file(targets[what])


@route("GET", "/api/shorts")
def get_shorts(r: Request):
    return r.engine.sheets.shorts()


@route("PATCH", "/api/shorts/<project>/<clip>")
def edit_short(r: Request, project: str, clip: str):
    r.engine.sheets.edit_short(project, clip, r.json())
    return next(c for c in r.engine.sheets.clips() if (c["project"], c["id"]) == (project, clip))


@route("GET", "/api/ideas")
def get_ideas(r: Request):
    return r.engine.sheets.ideas()


@route("PATCH", "/api/ideas/<id>")
def edit_idea(r: Request, id: str):
    r.engine.sheets.edit_idea(id, r.json())
    return next(i for i in r.engine.sheets.idea_list() if i["id"] == id)


@route("GET", "/api/channel")
def get_channel(r: Request):
    return r.engine.channel.get()


@route("GET", "/api/jobs")
def get_jobs(r: Request):
    return {"jobs": r.engine.jobs.list()}


@route("POST", "/api/jobs")
def new_job(r: Request):
    return r.engine.submit(r.json())


@route("GET", "/api/jobs/<id>/log")
def get_log(r: Request, id: str):
    try:
        start = int(r.query.get("from") or 0)
    except ValueError:
        raise HttpError(400, "from must be a number.") from None
    return r.engine.jobs.log(id, start)


@route("POST", "/api/jobs/<id>/cancel")
def cancel_job(r: Request, id: str):
    return r.engine.jobs.cancel(id)


@route("POST", "/api/jobs/<id>/retry")
def retry_job(r: Request, id: str):
    return r.engine.retry(id)


@route("POST", "/api/jobs/<id>/answer")
def answer_job(r: Request, id: str):
    text = r.json().get("text")
    return r.engine.jobs.answer(id, text if isinstance(text, str) else "")


@route("DELETE", "/api/jobs/<id>")
def delete_job(r: Request, id: str):
    r.engine.jobs.delete(id)


@route("GET", "/api/commands")
def get_commands(r: Request):
    return {"commands": [{k: v for k, v in c.items() if k != "aliases"} for c in commands()]}


@route("GET", "/api/settings")
def get_settings(r: Request):
    return r.engine.config.settings()


@route("PATCH", "/api/settings")
def edit_settings(r: Request):
    settings = r.engine.config.update(r.json())
    r.engine.publish("change", {"what": ["settings", "today"]})
    return settings


@route("GET", "/api/recordings")
def get_recordings(r: Request):
    return {"recordings": r.engine.recordings(), "candidates": [
        p["id"] for p in r.engine.library.list() if not p["raw_files"] and not p["final_file"] and not p["yt_url"]]}


@route("POST", "/api/recordings/assign")
def assign_recording(r: Request):
    body = r.json()
    if not isinstance(body.get("project"), str):
        raise HttpError(400, "Pick a video for this recording.")
    r.engine.assign_recording(body.get("file"), body["project"])
    return get_project(r, body["project"])


@route("POST", "/api/refresh")
def refresh(r: Request):
    r.engine.refresh(r.json().get("what"))


def open_with_desktop(target) -> None:
    try:
        subprocess.Popen(["xdg-open", str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        raise HttpError(500, "This computer can't open files from here.") from None


def build_claude(spec: dict) -> Optional[str]:
    """What's wrong with a Claude job request, or None."""
    task = spec.get("task")
    if task not in claude_jobs.TASKS:
        return "There is no such task for Claude."
    if claude_jobs.TASKS[task][1] and not spec.get("project"):
        return "Pick a video for this."
    if not isinstance(spec.get("prompt") or "", str) or len(spec.get("prompt") or "") > 50_000:
        return "The prompt must be text."
    if task == "custom" and not (spec.get("prompt") or "").strip():
        return "Write what Claude should do."
    return None
