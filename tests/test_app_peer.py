"""
The laptop <-> PC link (app/peer.py, app/previews.py): two engines on this computer, each with
its own folders, talking over real sockets. The engines here are a small stand-in with the same
interface as app/server.py, so these tests only break when the link does.
"""

import io
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import textwrap
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

import pytest

from app import peer as peer_module
from app import sync
from app.config import Config


class Jobs:
    def __init__(self):
        self.items, self.waiting, self.done, self.heavy = [], [], [], False

    def list(self):
        return list(self.items)

    def get(self, job_id):
        return next((j for j in self.items if j["id"] == job_id), None)

    def waiting_for_pc(self):
        return list(self.waiting)

    def handed_over(self, job_id):
        self.done.append(job_id)
        self.waiting = [j for j in self.waiting if j["id"] != job_id]

    def heavy_running(self):
        return self.heavy


class Named(Config):
    """Both "machines" are this computer, so their names can't come from the hostname."""

    machine_name = property(lambda self: self.config_dir.parent.name)


class Engine:
    def __init__(self, tmp: Path, name: str, role: str):
        self.config = Named(root=tmp / name)
        self.config.update({"peer": {"role": role, "ssh_host": "arch" if role == "laptop" else ""}})
        self.projects_dir = tmp / name / "YT Projects"
        self.projects_dir.mkdir()
        self.name = name
        self.jobs = Jobs()
        self.events, self.shown, self.sent, self.posts = queue.Queue(), [], [], []
        self.published = []
        self.library = SimpleNamespace(invalidate=lambda project=None: None)
        self.notify = SimpleNamespace(show_remote=self.shown.append,
                                      send=lambda *a, **k: self.sent.append(a))
        self.drop = None          # "before" / "after": lose the connection on the next write
        self.half = False         # send half of the next media reply
        self.peer = None
        self.server = None
        self.serve()

    def serve(self, port: int = 0):
        engine = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_any(self):
                engine.handle(self)

            do_GET = do_POST = do_PUT = do_PATCH = do_HEAD = handle_any

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def handle_error(self, request, address):
                pass

        self.server = Server(("127.0.0.1", port), Handler)
        self.config.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def off(self):
        self.server.shutdown()
        self.server.server_close()
        self.server = None

    def publish(self, event, data):
        self.published.append((event, data))
        self.events.put((event, data))

    def state(self):
        return {"machine": {"role": self.config.role, "name": self.name, "demo": False,
                            "peer": self.peer.status() if self.peer else None},
                "today": [f"today on {self.name}"], "jobs": self.jobs.list(), "counts": {"jobs": len(self.jobs.items)},
                "settings": self.config.settings()}

    def project(self, name):
        root = self.projects_dir / name
        outline = root / "outline.md"
        return {"id": name, "name": name, "stage_num": 8 if (root / "final.mp4").exists() else 1,
                "title": (root / "title.txt").read_text() if (root / "title.txt").exists() else None,
                "outline": outline.read_text() if outline.exists() else "",
                "outline_mtime": outline.stat().st_mtime if outline.exists() else None}

    def handle(self, h):
        headers = dict(h.headers)
        assert h.headers["Host"] == f"127.0.0.1:{self.config.port}", h.headers["Host"]
        if h.command not in ("GET", "HEAD"):
            assert h.headers["X-Phantom"] == "1" and not h.headers["Origin"]
        length = int(h.headers["Content-Length"] or 0)

        class Body:
            left = length

            def read(self, n=-1):
                n = self.left if n < 0 else min(n, self.left)
                data = h.rfile.read(n)
                self.left -= len(data)
                return data

        body, path = Body(), urlsplit(h.path).path
        lose = None
        if self.drop and h.command != "GET" and not headers.get("X-Phantom-Local"):
            lose, self.drop = self.drop, None
            if lose == "before":
                return h.connection.shutdown(socket.SHUT_RDWR)
        if path == "/api/events":
            return self.stream(h)
        answer = None
        if self.peer and path.startswith("/api/peer/"):
            answer = self.peer.api(h.command, h.path, headers, body)
        elif self.peer:
            answer = self.peer.gateway(h.command, h.path, headers, body)
        answer = answer or self.route(h, path, body, headers, length)
        if lose == "after":   # done, but the answer is lost
            return h.connection.shutdown(socket.SHUT_RDWR)
        status, got, chunks = answer
        h.send_response(status)
        for key, value in got.items():
            h.send_header(key, value)
        h.end_headers()
        for chunk in chunks:
            if self.half and path.startswith("/media/"):
                self.half = False
                h.wfile.write(chunk[:len(chunk) // 2])
                h.connection.shutdown(socket.SHUT_RDWR)
                return
            h.wfile.write(chunk)

    def stream(self, h):
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.end_headers()
        while self.server:
            try:
                event, data = self.events.get(timeout=0.05)
            except queue.Empty:
                continue
            h.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
            h.wfile.flush()

    def route(self, h, path, body, headers, length):
        parts = [unquote(p) for p in path.strip("/").split("/")]
        method = h.command
        if parts[0] in ("media", "thumb"):
            file = self.projects_dir.joinpath(*parts[1:])
            if not file.is_file():
                return sync.reply({"error": "No such file."}, 404)
            from app.previews import file_reply
            return file_reply(file, h.headers["Range"], "video/mp4" if parts[0] == "media" else "image/png")
        if path == "/api/state":
            return sync.reply(self.state())
        if path == "/api/projects" and method == "GET":
            return sync.reply({"projects": [self.project(p.name) for p in sorted(self.projects_dir.iterdir())
                                            if p.is_dir()]})
        if parts[:2] == ["api", "projects"] and method == "GET":
            return sync.reply(self.project(parts[2]))
        if path == "/api/recordings":
            return sync.reply({"recordings": [{"file": p.name} for p in self.projects_dir.parent.glob("*.mp4")],
                               "candidates": [self.name]})
        if parts[-1] == "outline" and method == "PUT":
            data = json.loads(body.read())
            (self.projects_dir / parts[2]).mkdir(exist_ok=True)
            (self.projects_dir / parts[2] / "outline.md").write_text(data["text"])
            self.posts.append(("outline", data))
            return sync.reply({"ok": True})
        if path == "/api/shorts":
            return sync.reply({"clips": [{"project": "video", "id": "c1", "decision": "", "title": self.name}]})
        if path == "/api/jobs" and method == "GET":
            return sync.reply({"jobs": self.jobs.list()})
        if method in ("POST", "PATCH", "PUT"):
            data = json.loads(body.read() or b"{}")
            self.posts.append((method, path, data))
            if data.get("fail"):
                return sync.reply({"error": "Nope."}, 409)
            return sync.reply({"ran_on": self.name})
        return sync.reply({"error": "Not found."}, 404)

    def request(self, method, path, body=None, headers=None):
        """What the page on this machine does."""
        headers = dict(headers or {})
        if method != "GET":
            headers.setdefault("X-Phantom", "1")
        remote = peer_module.Remote(self.config.port, "page")
        conn_headers = {**headers}
        conn = __import__("http.client").client.HTTPConnection("127.0.0.1", remote.port, timeout=20)
        data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
        conn.request(method, path, body=data, headers=conn_headers)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        if response.headers["Content-Type"] == "application/json":
            return response.status, json.loads(raw)
        return response.status, raw


@pytest.fixture
def machines(tmp_path, monkeypatch):
    monkeypatch.delenv("PHANTOM_APP_PEER_URL", raising=False)
    monkeypatch.setattr(peer_module, "in_use", lambda: None)
    pc, laptop = Engine(tmp_path, "arch", "pc"), Engine(tmp_path, "hassan-laptop", "laptop")
    pc.peer, laptop.peer = peer_module.Peer(pc), peer_module.Peer(laptop)
    laptop.peer.url = lambda: f"http://127.0.0.1:{pc.config.port}"
    laptop.peer._connect()
    assert laptop.peer.check()
    yield pc, laptop
    for engine in (laptop, pc):
        engine.peer.stop()
        if engine.server:
            engine.off()


def put(root: Path, rel: str, data, age: float = 3600):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    os.utime(path, (time.time() - age,) * 2)
    return path


def wait(condition, seconds: float = 20):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def go_offline(pc, laptop):
    pc.off()
    assert not laptop.peer.check()


def come_back(pc, laptop):
    pc.serve(int(laptop.peer.remote.port))
    assert laptop.peer.check()


# --- online ------------------------------------------------------------------------------------

def test_online_shows_the_pc_and_acts_there(machines):
    pc, laptop = machines
    put(pc.projects_dir, "video/outline.md", "on the pc")
    put(pc.projects_dir, "video/final.mp4", b"0123456789")
    pc.jobs.items = [{"id": "pc-1"}]
    laptop.jobs.items = [{"id": "local-1"}]
    state = laptop.request("GET", "/api/state")[1]
    assert state["today"] == ["today on arch"]
    assert state["machine"]["name"] == "hassan-laptop" and state["machine"]["peer"]["online"]
    assert state["settings"]["peer"]["role"] == "laptop"
    assert [j["id"] for j in state["jobs"]] == ["local-1", "pc-1"] and state["counts"]["jobs"] == 2
    assert [j["id"] for j in laptop.request("GET", "/api/jobs")[1]["jobs"]] == ["local-1", "pc-1"]
    assert laptop.request("GET", "/api/projects/video")[1]["stage_num"] == 8
    assert laptop.request("POST", "/api/jobs", {"type": "command"})[1] == {"ran_on": "arch"}
    assert laptop.request("POST", "/api/jobs", {"where": "local"})[1] == {"ran_on": "hassan-laptop"}
    assert laptop.request("POST", "/api/jobs/local-1/cancel")[1] == {"ran_on": "hassan-laptop"}
    assert laptop.request("POST", "/api/jobs/pc-1/cancel")[1] == {"ran_on": "arch"}
    assert laptop.request("POST", "/api/projects/video/open", {"what": "folder"})[1] == {"ran_on": "hassan-laptop"}
    assert laptop.request("PATCH", "/api/settings", {})[1] == {"ran_on": "hassan-laptop"}
    assert pc.peer.status()["name"] == "hassan-laptop" and pc.peer.status()["online"]


def test_recordings_on_the_laptop_are_filed_on_the_laptop(machines):
    pc, laptop = machines
    put(pc.projects_dir.parent, "2026-01-01_10-00-00.mp4", b"pc")
    put(laptop.projects_dir.parent, "2026-01-02_10-00-00.mp4", b"laptop")
    data = laptop.request("GET", "/api/recordings")[1]
    assert [r["file"] for r in data["recordings"]] == ["2026-01-01_10-00-00.mp4", "2026-01-02_10-00-00.mp4"]
    assert data["candidates"] == ["arch"]
    for name, where in (("2026-01-02_10-00-00.mp4", "hassan-laptop"), ("2026-01-01_10-00-00.mp4", "arch")):
        assert laptop.request("POST", "/api/recordings/assign", {"file": name, "project": "v"})[1] == {"ran_on": where}


def test_media_keeps_ranges_and_prefers_the_local_file(machines):
    pc, laptop = machines
    put(pc.projects_dir, "video/final.mp4", b"0123456789")
    status, data = laptop.request("GET", "/media/video/final.mp4", headers={"Range": "bytes=2-5"})
    assert (status, data) == (206, b"2345")
    put(laptop.projects_dir, "video/raw.mp4", b"laptop")
    assert laptop.request("GET", "/media/video/raw.mp4")[1] == b"laptop"


def test_the_pc_checks_still_apply(machines):
    _, laptop = machines
    body = io.BytesIO(b"{}")
    status, _, chunks = laptop.peer.gateway("POST", "/api/jobs/x/retry", {"Content-Length": "2"}, body)
    # The engine refuses a write without X-Phantom before it ever gets here; the laptop adds only what the PC needs.
    assert status == 200 and json.loads(b"".join(chunks)) == {"ran_on": "arch"}
    assert laptop.peer.gateway("GET", "/api/events", {}, None) is None
    assert laptop.peer.gateway("GET", "/api/state", {"X-Phantom-Local": "1"}, None) is None
    assert machines[0].peer.gateway("GET", "/api/state", {}, None) is None


def test_events_and_popups_come_over(machines, monkeypatch):
    pc, laptop = machines
    thread = threading.Thread(target=laptop.peer._event_loop, daemon=True)
    thread.start()
    pc.publish("toast", {"title": "Done", "desktop": True, "key": "k"})
    wait(lambda: laptop.shown)
    assert ("toast", {"title": "Done", "desktop": True, "key": "k"}) in laptop.published
    monkeypatch.setattr(peer_module, "in_use", lambda: True)   # he is sitting at the PC
    pc.publish("toast", {"title": "Again", "desktop": True, "key": "k2"})
    pc.publish("change", {"what": ["projects"]})
    wait(lambda: laptop.peer.sync_at)
    assert len(laptop.shown) == 1


# --- offline -----------------------------------------------------------------------------------

def test_offline_shows_last_known_with_edits_made_since(machines):
    pc, laptop = machines
    put(pc.projects_dir, "video/outline.md", "first")
    put(pc.projects_dir, "video/final.mp4", b"0123456789")
    laptop.peer.sync_now()
    put(pc.projects_dir, "video/thumb.png", b"picture")   # on the PC only, so its thumbnail is kept
    for path in ("/api/state", "/api/projects", "/api/projects/video", "/api/shorts", "/api/jobs",
                 "/thumb/video/thumb.png?w=480"):
        assert laptop.request("GET", path)[0] == 200
    go_offline(pc, laptop)

    assert laptop.request("PUT", "/api/projects/video/outline", {"text": "written on the train"})[0] == 200
    project = laptop.request("GET", "/api/projects/video")[1]
    assert project["outline"] == "written on the train" and project["stage_num"] == 8 and project["stale"]
    assert laptop.request("PATCH", "/api/shorts/video/c1", {"decision": "Selected"})[0] == 200
    clip = laptop.request("GET", "/api/shorts")[1]["clips"][0]
    assert clip["decision"] == "Selected" and clip["title"] == "arch"
    put(laptop.projects_dir, "new one/outline.md", "x")
    listed = laptop.request("GET", "/api/projects")[1]
    assert [p["id"] for p in listed["projects"]] == ["video", "new one"] and listed["stale"]
    state = laptop.request("GET", "/api/state")[1]
    assert state["today"] == ["today on arch"] and not state["machine"]["peer"]["online"] and state["stale"]
    assert laptop.request("GET", "/thumb/video/thumb.png?w=480")[1] == b"picture"
    assert laptop.request("GET", "/media/video/final.mp4")[0] == 503
    assert laptop.request("POST", "/api/jobs", {"type": "claude"})[1] == {"ran_on": "hassan-laptop"}  # queued there

    come_back(pc, laptop)
    laptop.peer.sync_now()
    wait(lambda: True)
    assert laptop.request("GET", "/api/projects/video")[1].get("stale") is None


def test_offline_has_pages_that_were_never_opened(machines):
    pc, laptop = machines
    put(pc.projects_dir, "a b & c/outline.md", "x")
    put(pc.projects_dir, "a b & c/final.mp4", b"0")
    laptop.peer.keep_copies()
    go_offline(pc, laptop)
    assert laptop.request("GET", "/api/projects/a%20b%20%26%20c")[1]["stage_num"] == 8
    assert laptop.request("GET", "/api/shorts")[1]["clips"]
    assert laptop.request("GET", "/api/state")[1]["today"] == ["today on arch"]


def test_pc_goes_away_mid_request(machines):
    pc, laptop = machines
    pc.drop = "after"
    status, data = laptop.request("POST", "/api/projects/video/upload", {"keep_checks": True})
    assert status == 502 and "Check" in data["error"]
    assert len(pc.posts) == 1 and not laptop.posts and not laptop.peer.online


def test_pc_goes_away_mid_stream(machines):
    pc, laptop = machines
    put(pc.projects_dir, "video/final.mp4", b"0" * 500_000)
    pc.half = True
    with pytest.raises(Exception):
        laptop.request("GET", "/media/video/final.mp4")


def test_pc_found_gone_on_a_read(machines):
    pc, laptop = machines
    assert laptop.request("GET", "/api/shorts")[0] == 200
    pc.off()
    data = laptop.request("GET", "/api/shorts")[1]
    assert data["stale"] and not laptop.peer.online


# --- waiting jobs ------------------------------------------------------------------------------

def test_waiting_jobs_run_once(machines):
    pc, laptop = machines
    laptop.jobs.waiting = [
        {"id": "1", "spec": {"type": "command", "argv": ["projects", "process"], "where": "pc"}},
        {"id": "2", "spec": {"method": "PATCH", "path": "/api/shorts/video/c1", "body": {"status": "Approved"}}}]
    laptop.peer.hand_over()
    assert laptop.jobs.done == ["1", "2"]
    assert pc.posts == [("POST", "/api/jobs", {"type": "command", "argv": ["projects", "process"]}),
                        ("PATCH", "/api/shorts/video/c1", {"status": "Approved"})]
    assert not laptop.posts and not laptop.sent


def test_a_lost_answer_does_not_run_a_job_twice(machines):
    pc, laptop = machines
    laptop.jobs.waiting = [{"id": "1", "spec": {"type": "claude", "task": "organize"}}]
    pc.drop = "after"
    with pytest.raises(OSError):
        laptop.peer.hand_over()
    assert not laptop.jobs.done and len(pc.posts) == 1
    laptop.peer.hand_over()
    laptop.peer.hand_over()
    assert laptop.jobs.done == ["1"] and len(pc.posts) == 1


def test_a_job_cut_off_while_starting_is_not_run_again(machines):
    pc, laptop = machines
    store = Path(pc.config.data_dir) / "peer-runs.json"
    store.write_text(json.dumps({"hassan-laptop:1": {"at": time.time()}}))
    laptop.jobs.waiting = [{"id": "1", "spec": {"type": "claude"}}]
    laptop.peer.hand_over()
    assert not pc.posts and laptop.jobs.done == ["1"] and "Check on the PC" in laptop.sent[0][2]


def test_a_refused_job_is_reported(machines):
    pc, laptop = machines
    laptop.jobs.waiting = [{"id": "1", "spec": {"fail": True}}]
    laptop.peer.hand_over()
    assert laptop.jobs.done == ["1"] and laptop.sent[0][2] == "Nope."


def test_run_only_takes_job_routes(machines):
    pc, laptop = machines
    for method, path in (("POST", "/api/settings"), ("PATCH", "/api/peer/run"), ("GET", "/api/jobs")):
        body = json.dumps({"key": "k", "method": method, "path": path}).encode()
        assert laptop.peer.remote.call("POST", "/api/peer/run", body=body)[0] == 400
    assert not pc.posts


# --- the whole thing running -------------------------------------------------------------------

FAKE_SSH = """\
#!{python}
# Stands in for ssh -N -L: forwards the local port to the "PC" on this computer.
import socket, sys, threading
spec = sys.argv[sys.argv.index("-L") + 1].split(":")
assert "BatchMode=yes" in sys.argv and "ExitOnForwardFailure=yes" in sys.argv
server = socket.create_server((spec[0], int(spec[1])))
def pipe(a, b):
    try:
        while data := a.recv(65536):
            b.sendall(data)
    except OSError:
        pass
    for s in (a, b):
        try: s.shutdown(socket.SHUT_RDWR)
        except OSError: pass
while True:
    client, _ = server.accept()
    try:
        upstream = socket.create_connection(("127.0.0.1", int(spec[3])))
    except OSError:
        client.close(); continue
    for pair in ((client, upstream), (upstream, client)):
        threading.Thread(target=pipe, args=pair, daemon=True).start()
"""


def test_tunnel_sync_and_handover_on_their_own(machines, tmp_path, monkeypatch):
    pc, laptop = machines
    ssh = tmp_path / "bin" / "ssh"
    ssh.parent.mkdir()
    ssh.write_text(textwrap.dedent(FAKE_SSH.format(python=sys.executable)))
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{ssh.parent}:{os.environ['PATH']}")
    monkeypatch.setattr(peer_module, "PC_PORT", pc.config.port)
    for name, value in (("ONLINE_POLL", 0.2), ("BACKOFF_MIN", 0.2), ("SYNC_EVERY", 0.3)):
        monkeypatch.setattr(peer_module, name, value)
    monkeypatch.setattr(sync, "SETTLE", 0.3)
    link = peer_module.Peer(laptop)       # by ssh, not by URL
    laptop.peer = link
    put(pc.projects_dir, "video/outline.md", "from the pc")
    link.start()
    try:
        wait(lambda: (laptop.projects_dir / "video/outline.md").exists())
        assert link.online and link.status()["last_sync"]
        sheet_reads = []
        laptop.sheets = SimpleNamespace(refresh=lambda: sheet_reads.append(1))
        first = link.ssh.pid

        link.ssh.kill()
        wait(lambda: link.ssh and link.ssh.pid != first and link.online)

        port = pc.config.port
        pc.off()
        link.ssh.kill()
        wait(lambda: not link.online)
        wait(lambda: sheet_reads)   # the laptop reads the sheets itself while the PC is off
        put(laptop.projects_dir, "video/outline.md", "edited away", age=5)
        laptop.jobs.waiting = [{"id": "7", "spec": {"type": "claude"}}]
        pc.serve(port)
        link.refresh()
        wait(lambda: laptop.jobs.done == ["7"])
        assert (pc.projects_dir / "video/outline.md").read_text() == "edited away", "files go before jobs"
        assert len(pc.posts) == 1
    finally:
        process = link.ssh
        link.stop()
        assert process is None or process.wait(5) is not None


def test_env_url_skips_ssh(machines, monkeypatch):
    pc, laptop = machines
    monkeypatch.setenv("PHANTOM_APP_PEER_URL", f"http://127.0.0.1:{pc.config.port}")
    link = peer_module.Peer(laptop)
    link._connect()
    assert link.check() and link.ssh is None


def test_demo_mode_never_connects(tmp_path, monkeypatch):
    monkeypatch.delenv("PHANTOM_APP_PEER_URL", raising=False)
    engine = Engine(tmp_path, "demo", "laptop")
    engine.config.demo = True
    assert not peer_module.Peer(engine).laptop()
    engine.off()


def test_ssh_is_quiet_and_dies_with_the_engine(machines):
    command = machines[1].peer.ssh_command("arch", 1234)
    text = " ".join(command)
    for option in ("BatchMode=yes", "ConnectTimeout", "ServerAliveInterval", "ExitOnForwardFailure=yes",
                   "127.0.0.1:1234:127.0.0.1:8765"):
        assert option in text
    assert not shutil.which("setpriv") or command[:3] == ["setpriv", "--pdeathsig", "TERM"]
    assert command[-2:] == ["--", "arch"]


# --- previews ----------------------------------------------------------------------------------

def video(path: Path, size="1920x1080"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30",
                    "-f", "lavfi", "-i", "sine", "-t", "1", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True)
    os.utime(path, (time.time() - 3600,) * 2)


def dimensions(path: Path) -> str:
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_previews_are_made_fetched_and_played_offline(machines):
    pc, laptop = machines
    video(pc.projects_dir / "video/final.mp4")
    video(pc.projects_dir / "video/shorts/c1/short.mp4", "1080x1920")
    before = sorted(pc.projects_dir.rglob("*"))
    assert pc.peer.previews.wanted(), "the laptop has asked"
    pc.jobs.heavy = True
    assert not pc.peer.previews.build_next()
    pc.jobs.heavy = False
    assert pc.peer.previews.build_next() and pc.peer.previews.build_next()
    assert not pc.peer.previews.build_next()
    assert sorted(pc.projects_dir.rglob("*")) == before, "nothing is written into a project"

    laptop.peer.previews.fetch(laptop.peer.remote, threading.Event())
    wide = laptop.peer.previews.local_copy("video/final.mp4")
    assert dimensions(wide) == "960,540"
    assert dimensions(laptop.peer.previews.local_copy("video/shorts/c1/short.mp4")) == "540,960"
    assert wide.read_bytes().find(b"moov") < wide.read_bytes().find(b"mdat"), "faststart"

    go_offline(pc, laptop)
    status, data = laptop.request("GET", "/media/video/final.mp4", headers={"Range": "bytes=0-99"})
    assert status == 206 and data == wide.read_bytes()[:100]
    come_back(pc, laptop)
    shutil.rmtree(pc.projects_dir / "video/shorts")
    pc.peer.previews.build_next()
    laptop.peer.previews.fetch(laptop.peer.remote, threading.Event())
    assert laptop.peer.previews.local_copy("video/shorts/c1/short.mp4") is None


def test_previews_only_when_a_laptop_asked_lately(machines):
    pc = machines[0]
    (Path(pc.config.data_dir) / "peer-laptop.json").write_text(json.dumps({"at": time.time() - 4 * 86400}))
    assert not pc.peer.previews.wanted()
