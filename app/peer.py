"""
The laptop <-> PC link.

On the laptop it keeps an ssh tunnel to the PC's engine up, sends the page's requests there
(gateway), answers from the last known state while the PC is off, relays the PC's events,
runs the file sync (app/sync.py) and hands over jobs that waited. On the PC it serves
/api/peer/* (api). Which side this is comes from the settings (peer.role); PHANTOM_APP_PEER_URL
points straight at a PC engine without ssh (tests).

The engine calls: start(engine), stop(), status(), local_changed(), gateway(...), api(...).
"""

import hashlib
import http.client
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from app import previews, sync
from app.sync import reply
from shared.jsonio import read_cache, write_cache, write_json_atomic

log = logging.getLogger("phantom.peer")

PC_PORT = 8765
ONLINE_POLL = 15
BACKOFF_MIN, BACKOFF_MAX = 5, 120
SYNC_EVERY = 60
SHEETS_EVERY = 600
RUNS_KEPT_DAYS = 90
# Never sent to the PC: these are about the machine you sit at.
LOCAL_PATHS = ("/api/events", "/api/settings", "/api/commands")
CACHED_GETS = ("/api/state", "/api/projects", "/api/shorts", "/api/ideas", "/api/channel", "/api/jobs",
               "/api/recordings")
DROPPED_HEADERS = {"host", "origin", "referer", "connection", "content-length", "accept-encoding", "x-phantom",
                   "x-phantom-local", "x-phantom-peer", "transfer-encoding", "keep-alive", "expect"}
# Parts of a project that come from the laptop's own copies of the small files while the PC is off.
LOCAL_KEYS = ("title", "title_reviewed", "titles", "cuts", "has_cuts", "has_mistakes", "mistakes", "has_outline",
              "thumb", "thumbnails")
LOCAL_PREFIXES = ("outline", "metadata")


class PeerGone(OSError):
    """The PC can't be reached. ``sent`` = the request may have arrived there."""

    remote = True

    def __init__(self, message: str = "The PC is not reachable.", sent: bool = False):
        super().__init__(message)
        self.sent = sent


class Response:
    """An HTTP response whose connection errors say they are the PC's."""

    def __init__(self, conn: http.client.HTTPConnection, raw: http.client.HTTPResponse):
        self.conn, self.raw = conn, raw

    def read(self, n: int | None = None) -> bytes:
        try:
            data = self.raw.read(n) if n is not None else self.raw.read()
            if n is not None and not data and self.raw.length:
                raise PeerGone(sent=True)  # cut off before Content-Length
        except (OSError, http.client.HTTPException) as e:
            self.close()
            raise PeerGone(sent=True) from e
        if n is None or not data:
            self.close()
        return data

    def readline(self) -> bytes:
        try:
            return self.raw.readline()
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise PeerGone(sent=True) from e

    def chunks(self):
        try:
            while data := self.read(64 * 1024):
                yield data
        finally:
            self.close()

    def close(self) -> None:
        self.conn.close()


class Remote:
    """The PC's engine, seen from the laptop."""

    def __init__(self, port: int, me: str, host: str = "127.0.0.1", host_port: int | None = None):
        self.host, self.port, self.me = host, port, me
        self.host_header = f"127.0.0.1:{host_port or port}"

    def call(self, method: str, path: str, body=None, headers: dict | None = None, timeout: float = 60):
        """(status, headers with lower-case names, Response). Raises PeerGone."""
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        headers = dict(headers or {})
        headers.update({"Host": self.host_header, "X-Phantom-Peer": self.me})
        if method != "GET":
            headers["X-Phantom"] = "1"
        try:
            conn.connect()
        except OSError as e:
            conn.close()
            raise PeerGone() from e
        try:
            conn.request(method, path, body=body, headers=headers)
            raw = conn.getresponse()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            raise PeerGone(sent=True) from e
        return raw.status, {k.lower(): v for k, v in raw.getheaders()}, Response(conn, raw)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def in_use() -> bool | None:
    """Whether someone is at this machine, or None if the desktop doesn't tell (logind idle hint)."""
    try:
        out = subprocess.run(["loginctl", "show-user", str(os.getuid()), "-p", "IdleHint", "-p", "IdleSinceHint"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    values = dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)
    if values.get("IdleSinceHint", "0") in ("", "0"):
        return None  # never set: this desktop doesn't report idleness
    return values.get("IdleHint") == "no"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def route_stamp() -> str:
    """Changes when the network does."""
    try:
        return Path("/proc/net/route").read_text()
    except OSError:
        return ""


def lower(headers) -> dict:
    return {k.lower(): v for k, v in headers.items()}


class Peer:
    def __init__(self, engine):
        self.engine = engine
        self.online = False
        self.last_seen = None
        self.syncing = False
        self.outdated = True     # the copies kept for offline need fetching again
        self.sheets_at = -SHEETS_EVERY
        self.stopping = threading.Event()
        self.wake_link = threading.Event()
        self.wake_sync = threading.Event()
        self.sync_at = 0.0
        self.remote = None
        self.ssh = None
        self.ssh_key = None
        self.syncer = None
        self.threads = []
        self.lock = threading.Lock()
        self.runs_lock = threading.Lock()
        self.running_keys = set()
        config = engine.config
        self.data = Path(config.data_dir)
        self.cache = Path(config.cache_dir)
        (self.cache / "peer-cache").mkdir(parents=True, exist_ok=True)
        self.hashes = sync.HashCache(self.cache / "manifest-hashes.json")
        self.previews = previews.Previews(engine)
        self.seen_laptop = read_cache(self.data / "peer-laptop.json")

    # --- who am I --------------------------------------------------------------------------

    def url(self) -> str:
        return os.environ.get("PHANTOM_APP_PEER_URL", "")

    def laptop(self) -> bool:
        if self.url():
            return True
        if self.engine.config.demo:
            return False
        peer = self.engine.config.settings()["peer"]
        return peer["role"] == "laptop" and bool(peer["ssh_host"])

    def peer_name(self) -> str:
        return self.engine.config.settings()["peer"]["ssh_host"] or "PC"

    # --- life ------------------------------------------------------------------------------

    def start(self) -> None:
        for target in (self._link_loop, self._sync_loop, self._event_loop, self._preview_loop):
            thread = threading.Thread(target=target, daemon=True, name=f"peer{target.__name__}")
            thread.start()
            self.threads.append(thread)

    def stop(self) -> None:
        self.stopping.set()
        self.wake_link.set()
        self.wake_sync.set()
        self.previews.stop()
        self._stop_ssh()

    def refresh(self) -> None:
        """The user asked: try the PC now and sync."""
        self.wake_link.set()
        self.request_sync(0)

    def local_changed(self) -> None:
        # Files are copied once they have been still for a while.
        self.request_sync(sync.SETTLE + 1)

    def request_sync(self, delay: float) -> None:
        with self.lock:
            when = time.monotonic() + delay
            self.sync_at = min(self.sync_at, when) if self.sync_at else when
        self.wake_sync.set()

    # --- tunnel ----------------------------------------------------------------------------

    def _stop_ssh(self) -> None:
        if self.ssh and self.ssh.poll() is None:
            self.ssh.terminate()
            try:
                self.ssh.wait(5)
            except subprocess.TimeoutExpired:
                self.ssh.kill()
        self.ssh = self.ssh_key = None

    def ssh_command(self, host: str, port: int) -> list[str]:
        command = ["ssh", "-N", "-L", f"127.0.0.1:{port}:127.0.0.1:{PC_PORT}",
                   "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15",
                   "-o", "ServerAliveCountMax=2", "-o", "ExitOnForwardFailure=yes",
                   "-o", "ControlMaster=no", "-o", "ControlPath=none", "--", host]
        # The tunnel dies with the engine, even though the service only kills its main process.
        if shutil.which("setpriv"):
            command = ["setpriv", "--pdeathsig", "TERM", *command]
        return command

    def _connect(self) -> None:
        """Make sure there is something to talk to (start ssh if it isn't running)."""
        me = self.engine.config.machine_name
        if self.url():
            url = urlsplit(self.url())
            self.remote = Remote(url.port, me, url.hostname)
            return
        host = self.peer_name()
        if self.ssh and self.ssh.poll() is None and self.ssh_key == host:
            return
        self._stop_ssh()
        port = free_port()
        self.ssh = subprocess.Popen(self.ssh_command(host, port), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ssh_key = host
        self.remote = Remote(port, me, host_port=PC_PORT)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and self.ssh.poll() is None and not self.stopping.is_set():
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.25)

    def check(self) -> bool:
        """Ask the PC if it is there."""
        try:
            status, _, response = self.remote.call("GET", "/api/peer/hello", timeout=8)
            response.read()
            ok = status == 200
        except PeerGone:
            ok = False
        self._set_online(ok)
        return ok

    def _set_online(self, ok: bool) -> None:
        if ok:
            self.last_seen = now_iso()
        with self.lock:
            changed, self.online = ok != self.online, ok
        if changed:
            log.info("the PC is %s", "reachable" if ok else "not reachable")
            if ok:
                self.outdated = True
                self.request_sync(0)
            self._publish("change", {"what": ["peer", "projects", "shorts", "ideas", "channel", "jobs", "today"]})

    def _publish(self, event: str, data: dict) -> None:
        try:
            self.engine.publish(event, data)
        except Exception:
            log.exception("could not publish")

    def _link_loop(self) -> None:
        delay = BACKOFF_MIN
        while not self.stopping.is_set():
            try:
                if not self.laptop():
                    self._stop_ssh()
                    self.wake_link.wait(10)
                    self.wake_link.clear()
                    continue
                self._connect()
                if self.check():
                    delay = BACKOFF_MIN
                    self.wake_link.wait(ONLINE_POLL)
                    self.wake_link.clear()
                    continue
                self._refresh_sheets()
            except Exception:
                log.exception("peer link")
            # Off: wait longer each time, but start over when the network or the user says so.
            network, waited = route_stamp(), 0
            while waited < delay and not self.wake_link.wait(min(5, delay - waited)):
                waited += 5
                if route_stamp() != network:
                    break
            woken = self.wake_link.is_set() or waited < delay
            self.wake_link.clear()
            delay = BACKOFF_MIN if woken else min(BACKOFF_MAX, delay * 2)

    def _refresh_sheets(self) -> None:
        """While the PC is off this laptop reads the sheets itself, so Shorts and ideas can still be decided."""
        sheets = getattr(self.engine, "sheets", None)
        if sheets and time.monotonic() - self.sheets_at >= SHEETS_EVERY:
            self.sheets_at = time.monotonic()
            sheets.refresh()

    # --- events from the PC ----------------------------------------------------------------

    def _event_loop(self) -> None:
        while not self.stopping.is_set():
            if not (self.online and self.laptop()):
                self.stopping.wait(2)
                continue
            try:
                status, _, response = self.remote.call("GET", "/api/events", timeout=90)
                if status == 200:
                    self._relay(response)
                response.close()
            except PeerGone:
                pass
            except Exception:
                log.exception("peer events")
            self.stopping.wait(2)

    def _relay(self, response: Response) -> None:
        event, data = "message", []
        while not self.stopping.is_set():
            line = response.readline()
            if not line:
                return
            line = line.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
            elif not line and data:
                try:
                    self.on_event(event, json.loads("\n".join(data)))
                except ValueError:
                    pass
                event, data = "message", []

    def on_event(self, event: str, data: dict) -> None:
        if event not in ("change", "job", "toast") or not isinstance(data, dict):
            return
        if event == "change":
            self.outdated = True
            if "projects" in data.get("what", []):
                self.request_sync(sync.SETTLE + 1)
        if event == "toast" and data.get("desktop"):
            self._mirror(data)
        self._publish(event, data)

    def _mirror(self, data: dict) -> None:
        """A PC popup is shown here too, unless the PC says someone is using it right now."""
        try:
            status, _, response = self.remote.call("GET", "/api/peer/presence", timeout=8)
            present = json.loads(response.read()).get("in_use") if status == 200 else None
        except (PeerGone, ValueError):
            present = None
        if present is not True:
            try:
                self.engine.notify.show_remote(data)
            except Exception:
                log.exception("could not notify")

    # --- sync, waiting jobs, previews ------------------------------------------------------

    def keep_copies(self) -> None:
        """Fetch what the pages read, so there is something to show when the PC goes off, seen or not."""
        self.outdated = False
        projects = []
        for path in ("/api/state", "/api/projects", "/api/shorts", "/api/ideas", "/api/channel", "/api/jobs"):
            data = self._fetch(path)
            if path == "/api/projects" and data:
                projects = data.get("projects", [])
        for project in projects:
            path = f"/api/projects/{quote(project['id'], safe='')}"
            kept, _ = self._cached(path)
            if not kept or kept.get("updated") != project.get("updated"):
                self._fetch(path)

    def _fetch(self, path: str):
        status, _, response = self.remote.call("GET", path, timeout=60)
        raw = response.read()
        if status != 200:
            return None
        data = json.loads(raw)
        self._store(path, data)
        return data

    def _syncer(self) -> sync.Syncer:
        if self.syncer is None:
            self.syncer = sync.Syncer(self.engine.projects_dir, self.data, self.cache, self.remote,
                                      self.engine.config.machine_name, self.peer_name(), self._pulled)
        self.syncer.remote, self.syncer.pc = self.remote, self.peer_name()
        return self.syncer

    def _pulled(self, project: str) -> None:
        self.engine.library.invalidate(project)

    def sync_now(self) -> bool:
        syncer = self._syncer()
        self.syncing = True
        self._publish("change", {"what": ["peer"]})
        try:
            ran = syncer.sync()
        finally:
            self.syncing = False
            self._publish("change", {"what": ["peer"]})
        if ran and syncer.busy:
            self.request_sync(sync.SETTLE + 1)
        return ran

    def _sync_loop(self) -> None:
        while not self.stopping.is_set():
            now = time.monotonic()
            with self.lock:
                due = self.sync_at
                if due and due <= now:
                    self.sync_at = 0
            if not due or due > now:
                timeout = min(SYNC_EVERY, due - now) if due else SYNC_EVERY
                if self.wake_sync.wait(timeout):
                    self.wake_sync.clear()
                    continue
                if due:
                    continue
            if not (self.online and self.laptop()):
                continue
            try:
                # Waiting jobs go only once the PC has the files they were made with.
                if self.sync_now() and not self.syncer.busy:
                    self.hand_over()
                if self.outdated:
                    self.keep_copies()
            except PeerGone:
                self.wake_link.set()
            except Exception:
                log.exception("sync")

    def hand_over(self) -> None:
        """Send the jobs that waited for the PC. The PC drops a repeat of the same key."""
        jobs = getattr(self.engine, "jobs", None)
        if not hasattr(jobs, "waiting_for_pc"):
            return
        for job in jobs.waiting_for_pc():
            spec = dict(job["spec"])
            if "method" in spec and "path" in spec:
                request = {"method": spec["method"], "path": spec["path"], "body": spec.get("body")}
            else:
                spec.pop("where", None)
                request = {"method": "POST", "path": "/api/jobs", "body": spec}
            request["key"] = f"{self.engine.config.machine_name}:{job['id']}"
            status, _, response = self.remote.call(
                "POST", "/api/peer/run", body=json.dumps(request).encode(),
                headers={"Content-Type": "application/json"}, timeout=120)
            raw = response.read()
            if status != 200:
                log.warning("the PC did not take job %s: HTTP %s", job["id"], status)
                return
            result = json.loads(raw)
            if result.get("busy"):
                continue
            jobs.handed_over(job["id"])
            problem = None
            if result.get("unknown"):
                problem = "It may or may not have run. Check on the PC before trying again."
            elif result["status"] >= 300:
                problem = (result.get("body") or {}).get("error") or "The PC refused it."
            if problem:
                title = "A waiting job did not start"
                self._publish("toast", {"title": title, "body": problem, "route": None, "level": "error"})
                self.engine.notify.send(f"peer-handover:{job['id']}", title, problem, level="error")

    def _preview_loop(self) -> None:
        while not self.stopping.wait(20):
            try:
                if self.laptop():
                    if self.online:
                        self.previews.fetch(self.remote, self.stopping)
                    self.stopping.wait(280)
                elif self.previews.wanted():
                    self.previews.build_next()
            except PeerGone:
                pass
            except Exception:
                log.exception("previews")

    # --- status ----------------------------------------------------------------------------

    def status(self) -> dict | None:
        if self.laptop():
            state = self.syncer.state if self.syncer else read_cache(self.data / "sync-state.json")
            return {"name": self.peer_name(), "online": self.online, "last_seen": self.last_seen,
                    "last_sync": state.get("last_sync"), "syncing": self.syncing,
                    "conflicts": len(state.get("conflicts", [])),
                    "conflict_files": [f"{c['path']} ({c['side']})" for c in state.get("conflicts", [])],
                    "deleted": [f"{d['path']} (gone on the {d['on']})" for d in state.get("deleted", [])],
                    "problem": (self.syncer and self.syncer.problem) or next(iter(state.get("problems", [])), None)}
        configured = self.engine.config.settings()["peer"]["ssh_host"]
        name = self.seen_laptop.get("name") or configured
        if not name or self.engine.config.demo:
            return None
        seen = self.seen_laptop.get("at", 0)
        return {"name": name, "online": time.time() - seen < 3 * ONLINE_POLL,
                "last_seen": datetime.fromtimestamp(seen).astimezone().isoformat(timespec="seconds") if seen else None,
                "last_sync": None, "syncing": False, "conflicts": 0}

    # --- /api/peer/* (both machines) -------------------------------------------------------

    def _laptop_asked(self, name: str) -> None:
        now = time.time()
        old = self.seen_laptop
        self.seen_laptop = {"name": name, "at": now}
        if now - old.get("saved", 0) > 60 or old.get("name") != name:
            self.seen_laptop["saved"] = now
            write_cache(self.data / "peer-laptop.json", self.seen_laptop)
        else:
            self.seen_laptop["saved"] = old["saved"]

    def api(self, method: str, path_with_query: str, headers, body):
        headers = lower(headers)
        path = urlsplit(path_with_query).path
        if name := headers.get("x-phantom-peer"):
            self._laptop_asked(name[:64])
        if path == "/api/peer/hello" and method == "GET":
            return reply({"name": self.engine.config.machine_name, "time": time.time()})
        if path == "/api/peer/presence" and method == "GET":
            return reply({"in_use": in_use()})
        if path == "/api/peer/run" and method == "POST":
            return self._run(body.read(int(headers.get("content-length") or 0)))
        if method == "PUT":
            try:
                return self._files(method, path_with_query, headers, body)
            finally:
                # A refused upload still has to be read, or the laptop sees a broken pipe, not the reason.
                while body.read(64 * 1024):
                    pass
        if path in ("/api/peer/previews", "/api/peer/preview") and method == "GET":
            return self.previews.serve(path_with_query)
        return self._files(method, path_with_query, headers, body)

    def _files(self, method: str, path_with_query: str, headers: dict, body):
        def changed(project):
            self.engine.library.invalidate(project)

        return sync.serve(method, path_with_query, headers, body, self.engine.projects_dir, self.hashes,
                          self.data / "sync-backups", changed)

    def _run(self, raw: bytes):
        """Run a laptop's waiting request here, at most once per key."""
        try:
            request = json.loads(raw)
            key, method, path = str(request["key"]), request["method"], request["path"]
        except (ValueError, KeyError, TypeError):
            return reply({"error": "Bad request."}, 400)
        if method not in ("POST", "PUT", "PATCH") or \
                not path.startswith(("/api/jobs", "/api/projects", "/api/shorts/", "/api/ideas/", "/api/announcements/")):
            return reply({"error": "That can't be run for another machine."}, 400)
        store = self.data / "peer-runs.json"
        with self.runs_lock:
            try:
                runs = json.loads(store.read_text()) if store.exists() else {}
            except (OSError, ValueError):
                return reply({"error": "The record of past jobs is damaged, so nothing was run."}, 500)
            if key in runs:
                if "status" in runs[key]:
                    return reply(runs[key])
                return reply({"busy": True} if key in self.running_keys else {"unknown": True})
            cutoff = time.time() - RUNS_KEPT_DAYS * 86400
            runs = {k: v for k, v in runs.items() if v.get("at", 0) > cutoff}
            runs[key] = {"at": time.time()}
            write_json_atomic(store, runs)  # written first: a crash now must not run it twice
            self.running_keys.add(key)
        try:
            body = request.get("body")
            status, result = self._local(method, path, None if body is None else json.dumps(body).encode())
        except OSError:
            self.running_keys.discard(key)
            return reply({"unknown": True})
        record = {"at": time.time(), "status": status, "body": result}
        with self.runs_lock:
            runs = json.loads(store.read_text())
            runs[key] = record
            write_json_atomic(store, runs)
            self.running_keys.discard(key)
        return reply(record)

    # --- loopback to this machine's own engine ---------------------------------------------

    def _local_raw(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        port = self.engine.config.port
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        headers = {**(headers or {}), "Host": f"127.0.0.1:{port}", "X-Phantom-Local": "1"}
        if method != "GET":
            headers["X-Phantom"] = "1"
            headers.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        except http.client.HTTPException as e:
            raise OSError(str(e)) from e
        finally:
            conn.close()

    def _local(self, method: str, path: str, body: bytes | None = None):
        status, _, raw = self._local_raw(method, path, body)
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, None

    def _local_reply(self, method: str, path: str, body: bytes, headers: dict):
        """For a request whose body was already read: let this engine handle it after all."""
        status, got, raw = self._local_raw(method, path, body, {"Content-Type": headers.get("content-type", "")})
        return status, {"Content-Type": got.get("content-type", "application/json"),
                        "Content-Length": str(len(raw))}, [raw]

    # --- the laptop's gateway --------------------------------------------------------------

    def gateway(self, method: str, path_with_query: str, headers, body):
        headers = lower(headers)
        if "x-phantom-local" in headers or not self.laptop():
            return None
        path = urlsplit(path_with_query).path
        parts = path.strip("/").split("/")
        if path.startswith("/media/") or path.startswith("/thumb/"):
            return self._media(method, path_with_query, headers, parts)
        if not path.startswith("/api/") or path in LOCAL_PATHS or path.startswith("/api/peer/"):
            return None
        if parts[1] == "projects" and parts[-1] == "open":
            return None
        if parts[1] == "jobs" and len(parts) > 2 and self.engine.jobs.get(unquote(parts[2])):
            return None
        length = int(headers.get("content-length") or 0)
        if method == "GET" and path == "/api/recordings" and not self.online:
            return None   # recordings made on this laptop can be filed while the PC is off
        if method == "POST" and path in ("/api/refresh", "/api/jobs", "/api/recordings/assign"):
            raw = body.read(length)
            try:
                wanted = json.loads(raw or b"{}")
            except ValueError:
                wanted = {}
            if path == "/api/recordings/assign" and self._recorded_here(wanted.get("file")):
                answer = self._local_reply(method, path_with_query, raw, headers)
                self.local_changed()
                return answer
            if path == "/api/refresh":
                self.refresh()
                if wanted.get("what") == "sync" or (wanted.get("what") == "status" and not self.online):
                    return reply({"ok": True})
            if not self.online or (path == "/api/jobs" and wanted.get("where") == "local"):
                return self._local_reply(method, path_with_query, raw, headers)
            body = io.BytesIO(raw)
        if self.online and self.remote:
            try:
                return self._proxy(method, path_with_query, headers, body, length)
            except PeerGone as e:
                self.wake_link.set()
                self._set_online(False)
                if method != "GET":
                    if e.sent:
                        return reply({"error": "The PC went away. Check whether it happened before trying again."}, 502)
                    return reply({"error": "The PC just went offline. Try again."}, 503)
        if method == "GET":
            return self._offline(path_with_query, path, parts)
        if method == "PATCH" and len(parts) > 2 and parts[1] in ("shorts", "ideas"):
            raw = body.read(length)
            answer = self._local_reply(method, path_with_query, raw, headers)
            if answer[0] < 300:
                self._remember_patch(parts, raw)
            return answer
        self.local_changed()
        return None

    def _recorded_here(self, file) -> bool:
        videos = Path(self.engine.projects_dir).parent
        return isinstance(file, str) and file == os.path.basename(file) and (videos / file).is_file()

    def _forward_headers(self, headers: dict, length: int) -> dict:
        out = {k: v for k, v in headers.items() if k not in DROPPED_HEADERS}
        if length:
            out["Content-Length"] = str(length)
        return out

    def _proxy(self, method: str, path_with_query: str, headers: dict, body, length: int):
        status, got, response = self.remote.call(
            method, path_with_query, body=body.read(length) if length else None,
            headers=self._forward_headers(headers, length), timeout=120)
        path = urlsplit(path_with_query).path
        passed = {name: got[name.lower()] for name in
                  ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Cache-Control", "ETag",
                   "Last-Modified") if name.lower() in got}
        cacheable = method == "GET" and status == 200 and path.startswith(CACHED_GETS) \
            and got.get("content-type", "").startswith("application/json") and not path.endswith("/log")
        if method == "GET" and path == "/api/state" and status == 200:
            data = json.loads(response.read())
            self._store(path_with_query, data)
            return reply(self._merge_state(data))
        if cacheable:
            data = json.loads(response.read())
            self._store(path_with_query, data)
            if path == "/api/jobs":
                data = {**data, "jobs": self.engine.jobs.list() + data.get("jobs", [])}
            if path == "/api/recordings":
                status, local = self._local("GET", path)
                theirs = {r["file"] for r in data.get("recordings", [])}
                if status == 200 and local:
                    data = {**data, "recordings": data.get("recordings", [])
                            + [r for r in local.get("recordings", []) if r["file"] not in theirs]}
            if path in ("/api/shorts", "/api/ideas"):
                (self.cache / "peer-cache" / f"{path[5:]}-patches.json").unlink(missing_ok=True)
            return reply(data)
        return status, passed, response.chunks()

    def _cache_file(self, path_with_query: str) -> Path:
        key = unquote(path_with_query)   # the page and this file encode names differently
        return self.cache / "peer-cache" / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")

    def _store(self, path_with_query: str, data) -> None:
        write_cache(self._cache_file(path_with_query), {"at": now_iso(), "data": data}, indent=None)

    def _cached(self, path_with_query: str):
        saved = read_cache(self._cache_file(path_with_query))
        return (saved["data"], saved["at"]) if "data" in saved else (None, None)

    def _merge_state(self, data: dict) -> dict:
        """The PC's state with this machine's own name, settings and jobs."""
        local = self.engine.state()
        own = local.get("jobs", [])
        jobs = own + data.get("jobs", [])
        counts = {**data.get("counts", {})}
        counts["jobs"] = counts.get("jobs", 0) + local.get("counts", {}).get("jobs", 0)
        return {**data, "machine": {**local["machine"], "peer": self.status()}, "settings": local["settings"],
                "jobs": jobs, "counts": counts}

    def _offline(self, path_with_query: str, path: str, parts: list):
        """The last known answer, with what was changed here since laid over it."""
        data, at = self._cached(path_with_query)
        if path == "/api/state":
            local = self.engine.state()
            if data is None:
                return None
            jobs = local.get("jobs", []) + data.get("jobs", [])
            return reply({**data, "machine": {**local["machine"], "peer": self.status()},
                          "settings": local["settings"], "jobs": jobs, "stale": True, "stale_since": at})
        if path == "/api/jobs":
            old = (data or {}).get("jobs", [])
            return reply({"jobs": self.engine.jobs.list() + old, "stale": True, "stale_since": at})
        if parts[1] == "jobs":
            return reply({"error": "The PC is off, so its job log can't be read."}, 503)
        if data is None:
            return None
        if parts[1] == "projects":
            if len(parts) == 2:
                data = {**data, "projects": self._overlay_list(data.get("projects", []))}
            else:
                status, local = self._local("GET", path_with_query)
                if status == 200 and local:
                    data = self._overlay(data, local)
        elif parts[1] in ("shorts", "ideas"):
            data = self._patched(parts[1], data)
        return reply({**data, "stale": True, "stale_since": at})

    def _overlay(self, known: dict, local: dict) -> dict:
        out = dict(known)
        for key, value in local.items():
            if key in LOCAL_KEYS or key.startswith(LOCAL_PREFIXES):
                out[key] = value
        mine = {f["name"]: f for f in local.get("files", [])}
        if "files" in out:
            out["files"] = [mine.pop(f["name"], f) for f in out["files"]] + list(mine.values())
        return out

    def _overlay_list(self, known: list) -> list:
        status, local = self._local("GET", "/api/projects")
        if status != 200 or not local:
            return known
        mine = {p["id"]: p for p in local.get("projects", [])}
        out = []
        for project in known:
            here = mine.pop(project["id"], None)
            if here:
                project = {**project, **{k: here[k] for k in ("title", "title_reviewed", "thumb") if here.get(k)}}
            out.append(project)
        return out + list(mine.values())  # made here while the PC was off

    def _remember_patch(self, parts: list, raw: bytes) -> None:
        store = self.cache / "peer-cache" / f"{parts[1]}-patches.json"
        patches = read_cache(store)
        try:
            patches.setdefault("/".join(unquote(p) for p in parts[2:]), {}).update(json.loads(raw))
        except (ValueError, TypeError):
            return
        write_cache(store, patches)

    def _patched(self, what: str, data: dict) -> dict:
        patches = read_cache(self.cache / "peer-cache" / f"{what}-patches.json")
        key = "clips" if what == "shorts" else "ideas"
        rows = []
        for row in data.get(key, []):
            name = f"{row.get('project')}/{row.get('id')}" if what == "shorts" else str(row.get("id"))
            rows.append({**row, **patches.get(name, {})})
        return {**data, key: rows}

    # --- videos and pictures ---------------------------------------------------------------

    def _media(self, method: str, path_with_query: str, headers: dict, parts: list):
        rel = "/".join(unquote(p) for p in parts[1:])
        try:
            local = sync.resolve(self.engine.projects_dir, rel)
        except sync.Refused:
            return None  # this engine says no in its own words
        if local.is_file() or method not in ("GET", "HEAD"):
            return None
        thumb = parts[0] == "thumb"
        saved = self.cache / "peer-cache" / ("thumb-" + hashlib.sha256(path_with_query.encode()).hexdigest()[:24])
        if self.online and self.remote:
            try:
                status, passed, chunks = self._proxy(method, path_with_query, headers, None, 0)
                if thumb and status == 200:
                    picture = b"".join(chunks)
                    try:
                        saved.write_bytes(picture)
                        saved.with_suffix(".type").write_text(passed.get("Content-Type", "image/jpeg"))
                    except OSError:
                        pass
                    chunks = [picture]
                return status, passed, chunks
            except PeerGone:
                self.wake_link.set()
                self._set_online(False)
        if thumb:
            if not saved.is_file():
                return reply({"error": "The PC is off."}, 404)
            picture = saved.read_bytes()
            kind = saved.with_suffix(".type").read_text() if saved.with_suffix(".type").is_file() else "image/jpeg"
            return 200, {"Content-Type": kind, "Content-Length": str(len(picture))}, [picture]
        preview = self.previews.local_copy(rel)
        if not preview:
            return reply({"error": "The PC is off and there is no preview of this video yet."}, 503)
        return previews.file_reply(preview, headers.get("range"))


# --- the engine's entry points ---------------------------------------------------------------

_peer: Peer | None = None


def start(engine) -> Peer:
    global _peer
    stop()
    _peer = Peer(engine)
    _peer.start()
    return _peer


def stop() -> None:
    global _peer
    if _peer:
        _peer.stop()
        _peer = None


def status() -> dict | None:
    return _peer.status() if _peer else None


def local_changed() -> None:
    if _peer:
        _peer.local_changed()


def refresh() -> None:
    if _peer:
        _peer.refresh()


def gateway(method: str, path_with_query: str, headers, body_stream):
    return _peer.gateway(method, path_with_query, headers, body_stream) if _peer else None


def api(method: str, path_with_query: str, headers, body_stream):
    if not _peer:
        return reply({"error": "The link to the other computer is not running."}, 503)
    return _peer.api(method, path_with_query, headers, body_stream)
