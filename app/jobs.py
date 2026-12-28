"""
The job queue: everything slow the app does runs here as its own process.

A job must outlive the engine (an engine restart in the middle of a 6 minute render would
otherwise throw it away). So each one runs in its own session with stdin closed, writes to a log
file, and a small wrapper writes its exit code to a file. After a restart the engine finds the
process again by pid and start time, or reads the exit code if it ended meanwhile.

On disk, one folder per job in <data dir>/jobs/<id>/: job.json, log, pid, exit, prompt (Claude).
Keys starting with "_" in job.json are the queue's own and never leave the engine.
"""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from app import claude_jobs
from shared.jsonio import write_json_atomic, write_text_atomic
from shared.paths import REPO_ROOT

LANES = {"heavy": 1, "publish": 1, "claude": 1, "light": 3}
ACTIVE = ("queued", "waiting_pc", "running")
FINISHED = ("done", "failed", "cancelled")
KEEP_FINISHED = 200
KILL_AFTER = 5.0          # seconds between asking a job to stop and forcing it
POLL_SECONDS = 0.7        # how often a running job's log is looked at for progress
LOG_CHUNK = 256 * 1024
ERROR_CHARS = 400

# Runs the job ("$@") and records its pid and exit code. The script is fixed and the command
# comes in as separate arguments, so nothing from a request is ever read by the shell.
WRAPPER = 'd=$1; shift; echo $$ > "$d/pid"; "$@"; c=$?; echo $c > "$d/exit.tmp"; mv "$d/exit.tmp" "$d/exit"; exit $c'

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
STEP = re.compile(r"\[Step (\d+)/(\d+)\]\s*(.*)")
STEP_ENDED = re.compile(r"\[(?:DONE|SKIP)\] Step (\d+)")
PERCENT = re.compile(r"(?<![\d.])(\d{1,3})(?:\.\d+)?\s?%")


class JobError(ValueError):
    """A job that can't be started or changed, worded for the user."""


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def _stat_fields(pid: int | str) -> Optional[list[str]]:
    """/proc/<pid>/stat after the name: [0] state, [2] process group, [19] start time. None if gone or a zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        fields = stat[stat.rindex(")") + 2:].split()
        return None if fields[0] == "Z" else fields
    except (OSError, ValueError, IndexError):
        return None


def start_time(pid: int) -> Optional[int]:
    """When the process started, in clock ticks since boot: with the pid it names one process for good."""
    fields = _stat_fields(pid)
    return int(fields[19]) if fields else None


class Progress:
    """Reads a command's output as it grows and says how far it is.

    Understands the processing pipeline's "[Step 3/8] title" and "[DONE] Step 3" lines (steps can
    finish in the background, out of order), and percentages.
    """

    def __init__(self) -> None:
        self.progress: Optional[float] = None
        self.text = ""
        self.ended: set[int] = set()
        self.total = 0

    def feed(self, line: str) -> None:
        line = ANSI.sub("", line).strip()
        if not re.search(r"\w", line):
            return
        if m := STEP.search(line):
            self.total = max(1, int(m[2]))
            self.text = m[3].strip(" -:") or line
        elif m := STEP_ENDED.search(line):
            self.ended.add(int(m[1]))
        elif not self.total:   # inside the pipeline only its step titles are worth showing
            self.text = line[:160]
            if (m := PERCENT.search(line)) and int(m[1]) <= 100:
                self.progress = int(m[1]) / 100
        if self.total:
            self.progress = min(1.0, len(self.ended) / self.total)


class Jobs:
    """
    ``command_for(job)`` gives (argv, cwd, env, prompt text or None), so demo mode and the tests can
    swap in harmless scripts. ``on_event(event, data)`` publishes. ``on_finished(job)`` runs when a
    job ends, also one that ended while the engine was down; after a crash it can run twice.
    ``is_pc`` False makes jobs that need the PC wait for it. ``may_start`` False holds the queue.
    """

    def __init__(self, folder: Path, command_for: Callable, machine: str = "",
                 on_event: Callable = lambda *a: None, on_finished: Callable = lambda job: None,
                 is_pc: Callable[[], bool] = lambda: True):
        self.folder = folder
        self.command_for = command_for
        self.machine = machine
        self.on_event = on_event
        self.on_finished = on_finished
        self.is_pc = is_pc
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}
        self.started = False
        self.stopping = False
        folder.mkdir(parents=True, exist_ok=True)

    # ── Loading ───────────────────────────────────────────────────────────────

    def load(self) -> None:
        """Read the saved jobs, without starting or reporting anything yet."""
        for path in sorted(self.folder.glob("*/job.json")):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                self.jobs[job["id"]] = job
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def start(self) -> None:
        """Pick running jobs up again, report those that ended meanwhile, and start what was queued."""
        self.started = True
        for job in list(self.jobs.values()):
            if job["status"] == "running":
                self._recover(job)
            elif job["status"] not in ACTIVE and not job.get("_reported"):
                self._report(job)
        self._pump()

    def stop(self) -> None:
        """Stop watching. Running jobs carry on and are found again at the next start."""
        self.stopping = True

    def _recover(self, job: dict) -> None:
        pid = job.get("_pid") or self._saved_pid(job)
        if pid and self._exit_code(job) is None and self._is_ours(job, pid):
            job["_pid"], job["_started_ticks"] = pid, start_time(pid)
            self._save(job)
            threading.Thread(target=self._watch, args=(job, pid, None), daemon=True).start()
            if job.get("_cancelled"):
                threading.Thread(target=self._kill_group, args=(pid,), daemon=True).start()
        else:
            self._finish(job)

    def _saved_pid(self, job: dict) -> Optional[int]:
        try:
            return int((self._dir(job) / "pid").read_text())
        except (OSError, ValueError):
            return None

    def _is_ours(self, job: dict, pid: int) -> bool:
        ticks = start_time(pid)
        if ticks is None:
            return False
        if job.get("_started_ticks"):
            return ticks == job["_started_ticks"]
        # The engine died before it could note the start time: the wrapper's arguments name this job
        try:
            return str(self._dir(job)).encode() in Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False

    # ── Reading ───────────────────────────────────────────────────────────────

    def _dir(self, job: dict) -> Path:
        return self.folder / job["id"]

    @staticmethod
    def public(job: dict) -> dict:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def list(self) -> list[dict]:
        """Every job the user should see, newest first."""
        with self.lock:
            shown = [j for j in self.jobs.values() if not j["_hidden"] or j["status"] == "failed"]
            return [self.public(j) for j in sorted(shown, key=lambda j: (j["created"], j["id"]), reverse=True)]

    def get(self, job_id: str) -> Optional[dict]:
        with self.lock:
            job = self.jobs.get(job_id)
            return self.public(job) if job else None

    def _need(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    def meta(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        return job["_meta"] if job else {}

    def active(self, project: Optional[str] = None, lane: Optional[str] = None) -> list[dict]:
        """Queued, waiting and running jobs, with the queue's own keys."""
        with self.lock:
            return [j for j in self.jobs.values() if j["status"] in ACTIVE
                    and (project is None or j["project"] == project) and (lane is None or j["lane"] == lane)]

    def heavy_running(self) -> bool:
        return any(j["status"] == "running" for j in self.active(lane="heavy"))

    def log(self, job_id: str, start: int = 0) -> dict:
        """The log from byte ``start``. Claude's JSON lines come back as readable text."""
        job = self._need(job_id)
        ended = job["status"] not in ACTIVE
        start = max(0, start)
        try:
            with open(self._dir(job) / "log", "rb") as f:
                f.seek(start)
                data = f.read(LOG_CHUNK)
                at_end = not f.read(1)
        except OSError:
            return {"text": "", "next": 0, "done": ended}
        if not (ended and at_end):
            # Stop at a line end, so a character or a JSON line is never cut in half
            cut = data.rfind(b"\n") + 1
            if cut or len(data) < LOG_CHUNK:
                data = data[:cut]
        text = data.decode("utf-8", "replace")
        if job["kind"] == "claude":
            text = "".join(claude_jobs.readable(line) for line in text.splitlines())
        return {"text": ANSI.sub("", text), "next": start + len(data), "done": ended and at_end}

    # ── Changing ──────────────────────────────────────────────────────────────

    def submit(self, *, kind: str, title: str, project: Optional[str], lane: str, command: str, spec: dict,
               meta: Optional[dict] = None, job_id: Optional[str] = None, hidden: bool = False,
               quiet: bool = False, needs_pc: bool = False) -> dict:
        """
        Queue a job. ``spec`` says what to run and is what the PC is sent if it has to wait for it;
        ``meta`` is the app's own note, read in on_finished. ``hidden`` jobs show only if they fail,
        ``quiet`` ones finish without a notification.
        """
        waits = needs_pc and not self.is_pc()
        job = {
            "id": job_id or new_id(), "kind": kind, "title": title, "project": project,
            "status": "waiting_pc" if waits else "queued",
            "lane": lane, "command": command, "created": now(), "started": None, "finished": None,
            "progress": None, "progress_text": "Waiting for the PC" if waits else "", "result": "",
            "question": None, "error": None, "machine": self.machine,
            "_spec": spec, "_meta": meta or {}, "_hidden": hidden, "_quiet": quiet, "_needs_pc": needs_pc,
        }
        with self.lock:
            self.jobs[job["id"]] = job
            self._save(job)
            self._prune()
        self._changed(job)
        self._pump()
        return self.public(job)

    def waiting_for_pc(self) -> list[dict]:
        with self.lock:
            return [{"id": j["id"], "spec": j["_spec"]} for j in sorted(self.jobs.values(), key=lambda j: j["created"])
                    if j["status"] == "waiting_pc"]

    def handed_over(self, job_id: str) -> None:
        """The PC took this waiting job, so it leaves the laptop's queue."""
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job["status"] != "waiting_pc":
                return
            job["status"] = "handed_over"
            self._remove(job)
        self.on_finished(job)
        self.on_event("change", {"what": ["jobs", "today"]})

    def cancel(self, job_id: str) -> dict:
        with self.lock:
            job = self._need(job_id)
            running = job["status"] == "running"
            if running:
                job["_cancelled"] = True
            elif job["status"] in ("queued", "waiting_pc", "needs_answer"):
                job.update(status="cancelled", finished=now(), question=None, progress_text="Stopped", _reported=False)
            else:
                raise JobError("This job has already ended.")
            self._save(job)
        if running and job.get("_pid"):
            threading.Thread(target=self._kill_group, args=(job["_pid"],), daemon=True).start()
        elif not running:
            self._changed(job)
            self._report(job)
        return self.public(job)

    def _kill_group(self, pid: int) -> None:
        """The job leads its own session, so its pid is also the group of everything it started."""
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if not self._group_alive(pid):
                return
            try:
                os.killpg(pid, sig)
            except ProcessLookupError:
                return
            deadline = time.monotonic() + KILL_AFTER
            while time.monotonic() < deadline and self._group_alive(pid):
                time.sleep(0.1)

    @staticmethod
    def _group_alive(group: int) -> bool:
        pids = [name for name in os.listdir("/proc") if name.isdigit()]
        return any((fields := _stat_fields(pid)) and int(fields[2]) == group for pid in pids)

    def retry(self, job_id: str) -> dict:
        """Run a failed or cancelled job again, as a new job."""
        with self.lock:
            old = self._need(job_id)
            if old["status"] not in ("failed", "cancelled"):
                raise JobError("Only a failed or stopped job can be run again.")
            self._remove(old)
        return self.submit(kind=old["kind"], title=old["title"], project=old["project"], lane=old["lane"],
                           command=old["command"], spec=old["_spec"], meta=old["_meta"], hidden=old["_hidden"],
                           quiet=old["_quiet"], needs_pc=old["_needs_pc"])

    def answer(self, job_id: str, text: str) -> dict:
        """Reply to Claude's question: the same job continues the same session."""
        if not text.strip():
            raise JobError("Write an answer first.")
        with self.lock:
            job = self._need(job_id)
            if job["status"] != "needs_answer":
                raise JobError("This job isn't waiting for an answer.")
            job.update(status="queued", question=None, finished=None, progress_text="Answer sent", _answer=text.strip(), _reported=False)
            self._save(job)
        self._changed(job)
        self._pump()
        return self.public(job)

    def delete(self, job_id: str) -> None:
        with self.lock:
            job = self._need(job_id)
            if job["status"] == "running":
                raise JobError("Stop the job first.")
            dropped = job["status"] in ("queued", "waiting_pc")
            if dropped:
                job["status"] = "cancelled"
            self._remove(job)
        if dropped:
            self.on_finished(job)
        self._changed(job)

    def _remove(self, job: dict) -> None:
        self.jobs.pop(job["id"], None)
        shutil.rmtree(self._dir(job), ignore_errors=True)

    def _prune(self) -> None:
        ended = sorted((j for j in self.jobs.values() if j["status"] in FINISHED and j.get("_reported")), key=lambda j: j["created"])
        for job in ended[:-KEEP_FINISHED]:
            self._remove(job)

    def _save(self, job: dict) -> None:
        write_json_atomic(self._dir(job) / "job.json", job)

    def _changed(self, job: dict) -> None:
        if job["project"]:
            self.on_event("change", {"what": ["jobs", "today", "projects"], "id": job["project"]})
        else:
            self.on_event("change", {"what": ["jobs", "today"]})

    def _tell_progress(self, job: dict) -> None:
        self.on_event("job", {k: job[k] for k in ("id", "progress", "progress_text", "status")})

    # ── Running ───────────────────────────────────────────────────────────────

    def _pump(self) -> None:
        """Start queued jobs, oldest first, wherever a lane has room."""
        starting = []
        with self.lock:
            if not self.started or self.stopping:
                return
            running = {lane: 0 for lane in LANES}
            for job in self.jobs.values():
                if job["status"] == "running":
                    running[job["lane"]] += 1
            for job in sorted(self.jobs.values(), key=lambda j: (j["created"], j["id"])):
                if job["status"] != "queued" or running[job["lane"]] >= LANES[job["lane"]]:
                    continue
                running[job["lane"]] += 1
                # Saved as running before the process exists: a crash in between must never run it twice
                for name in ("pid", "exit"):
                    (self._dir(job) / name).unlink(missing_ok=True)
                job.update(status="running", started=job["started"] or now(), progress=None, error=None, progress_text="Starting",
                           _pid=None, _started_ticks=None, _cancelled=False, _reported=False)
                self._save(job)
                starting.append(job)
        for job in starting:
            self._changed(job)
            threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def _run(self, job: dict) -> None:
        folder = self._dir(job)
        try:
            argv, cwd, env, prompt = self.command_for(job)
            source = os.devnull
            if prompt is not None:
                source = folder / "prompt"
                write_text_atomic(source, prompt, mode=0o600)
            with open(folder / "log", "ab") as log, open(source, "rb") as stdin:
                proc = subprocess.Popen(["/bin/sh", "-c", WRAPPER, "phantom-job", str(folder), *argv], cwd=cwd, env=env,
                                        stdin=stdin, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except Exception as e:
            self._finish(job, error=f"It could not start: {e}")
            return
        with self.lock:
            job["_pid"], job["_started_ticks"] = proc.pid, start_time(proc.pid)
            self._save(job)
            cancelled = job["_cancelled"]
        if cancelled:   # asked to stop before there was a process to stop
            threading.Thread(target=self._kill_group, args=(proc.pid,), daemon=True).start()
        self._watch(job, proc.pid, proc)

    def _watch(self, job: dict, pid: int, proc: Optional[subprocess.Popen]) -> None:
        """Follow the log for progress until the process ends."""
        reader = claude_jobs.Reader() if job["kind"] == "claude" else Progress()
        offset = job.get("_log_from", 0)
        try:
            handle = os.pidfd_open(pid)
        except OSError:
            handle = None   # already gone
        ended = handle is None
        if handle is not None:
            poller = select.poll()
            poller.register(handle, select.POLLIN)
            while not ended and not self.stopping:
                ended = bool(poller.poll(POLL_SECONDS * 1000))
                offset = self._read_progress(job, offset, reader)
            os.close(handle)
        if not ended:
            return   # the engine is stopping, the job isn't
        if proc:
            proc.wait()
        self._finish(job)

    def _read_progress(self, job: dict, offset: int, reader) -> int:
        try:
            with open(self._dir(job) / "log", "rb") as f:
                f.seek(offset)
                data = f.read(4 * 1024 * 1024)
        except OSError:
            return offset
        cut = max(data.rfind(b"\n"), data.rfind(b"\r")) + 1
        if not cut:
            return offset
        for line in re.split(r"[\r\n]+", data[:cut].decode("utf-8", "replace")):
            reader.feed(line)
        progress = round(reader.progress, 3) if reader.progress is not None else None
        text = reader.text or job["progress_text"]
        if (progress, text) != (job["progress"], job["progress_text"]):
            job["progress"], job["progress_text"] = progress, text
            self._tell_progress(job)
        session = getattr(reader, "session", None)
        if session and session != job.get("_session"):
            with self.lock:
                job["_session"] = session
                self._save(job)
        return offset + cut

    def _exit_code(self, job: dict) -> Optional[int]:
        try:
            return int((self._dir(job) / "exit").read_text())
        except (OSError, ValueError):
            return None

    def _finish(self, job: dict, error: Optional[str] = None) -> None:
        code = self._exit_code(job)
        with self.lock:
            if job["status"] != "running" or job["id"] not in self.jobs:
                return
            if job["_cancelled"]:
                job.update(status="cancelled", progress_text="Stopped")
            elif error or code is None:
                job.update(status="failed", error=error or "It was cut off before it finished. The computer may have been restarted.")
            elif job["kind"] == "claude":
                job.update(claude_jobs.outcome(self._attempt_log(job), code))
            elif code:
                job.update(status="failed", error=last_error(self.tail(job["id"])) or "It ended with an error. The log has the details.")
            else:
                job.update(status="done", progress=1.0, result=last_line(self.tail(job["id"])), progress_text="Done")
            job["finished"] = None if job["status"] == "needs_answer" else now()
            try:
                job["_log_from"] = (self._dir(job) / "log").stat().st_size   # a continued session appends
            except OSError:
                pass
            self._save(job)
        self._tell_progress(job)
        self._changed(job)
        self._report(job)
        self._pump()

    def _report(self, job: dict) -> None:
        """Marked as reported only afterwards, so a crash in between repeats it instead of losing it."""
        try:
            self.on_finished(job)
        finally:
            with self.lock:
                if job["id"] in self.jobs and job["status"] not in ACTIVE:
                    job["_reported"] = True
                    self._save(job)

    def _attempt_log(self, job: dict) -> str:
        """What the latest run of the job wrote (an answered question runs again in the same log)."""
        try:
            with open(self._dir(job) / "log", "rb") as f:
                f.seek(job.get("_log_from", 0))
                return f.read().decode("utf-8", "replace")
        except OSError:
            return ""

    def tail(self, job_id: str, size: int = 64 * 1024) -> str:
        """The end of the log, without colours."""
        try:
            with open(self.folder / job_id / "log", "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - size))
                return ANSI.sub("", f.read().decode("utf-8", "replace"))
        except OSError:
            return ""


def _lines(text: str) -> list[str]:
    return [line.strip() for line in re.split(r"[\r\n]+", text) if re.search(r"\w", line)]


def last_line(text: str) -> str:
    lines = _lines(text)
    return lines[-1][:ERROR_CHARS] if lines else ""


def last_error(text: str) -> str:
    """The line that says what went wrong: the last one marked as an error, else the last one."""
    lines = _lines(text)
    marked = [line for line in lines if line.startswith("❌") or re.match(r"\[?(\w*Error|Failed)\b", line, re.I)]
    line = (marked or lines or [""])[-1]
    return re.sub(r"^(❌\s*)?(\[?Error\]?:?\s*)?", "", line, flags=re.I)[:ERROR_CHARS]


def job_environment() -> dict:
    """The environment jobs run in. A systemd service gets a bare PATH, without uv, claude or ~/.local/bin."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"}
    home = Path.home()
    path = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    extra = (home / ".local/bin", home / ".cargo/bin", home / ".npm-global/bin", Path("/usr/local/bin"), Path("/usr/bin"), Path("/bin"))
    env["PATH"] = os.pathsep.join(path + [str(p) for p in extra if str(p) not in path])
    env.update(desktop_environment())
    return env


DESKTOP_VARIABLES = {"DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "SSH_AUTH_SOCK"}


def desktop_environment() -> dict:
    """The desktop session's variables as systemd knows them now. The engine starts before the desktop,
    so its own copy lacks them, and the Chrome that posts and scrapes couldn't open."""
    try:
        shown = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {}
    pairs = (line.split("=", 1) for line in shown.stdout.splitlines() if "=" in line) if shown.returncode == 0 else ()
    return {k: v for k, v in pairs if k in DESKTOP_VARIABLES and not v.startswith("$'")}


def phantom_argv(argv: list[str]) -> list[str]:
    return [str(REPO_ROOT / "phantom"), *argv]
