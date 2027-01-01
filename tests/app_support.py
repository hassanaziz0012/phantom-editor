"""What the app's tests share: real engines (the built phantom-app) on this computer, each with its own folders."""

import functools
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
BINARY = Path(os.environ.get("PHANTOM_APP_BINARY") or REPO / "app/native/bin/phantom-app")
needs_engine = pytest.mark.skipif(not BINARY.exists(), reason="phantom-app isn't built (phantom app install)")
OLD = 3600  # seconds: well past the time a file has to be still


@functools.cache
def stale_build() -> str | None:
    """Why the built app can't stand for this code, or None. One named by PHANTOM_APP_BINARY is taken as it is."""
    if os.environ.get("PHANTOM_APP_BINARY"):
        return None
    native = REPO / "app/native"
    sources = [native / name for name in ("Cargo.toml", "Cargo.lock", "build.rs")]
    sources += [f for folder in ("src", "ui", "player") for f in (native / folder).rglob("*") if f.is_file() and "__pycache__" not in f.parts]
    newest = max((f for f in sources if f.exists()), key=lambda f: f.stat().st_mtime)
    if newest.stat().st_mtime <= BINARY.stat().st_mtime:
        return None
    return f"{BINARY} is older than {newest.relative_to(REPO)}, so it isn't this code. Build it again: app/native/build.sh"

# Stands in for Python in the engine's repo: the sheet and the channel come from files in $FAKE
FAKE_PYTHON = """#!{python}
import fcntl, json, os, sys
root, module = os.environ["FAKE"], sys.argv[sys.argv.index("shared.launch") + 1]
if module == "app.sheets_worker":
    asked = json.load(sys.stdin)
    open(root + "/asked.jsonl", "a").write(json.dumps(asked) + "\\n")
    if os.path.exists(root + "/sheet-down"): sys.exit("no network")
    sheet = os.path.realpath(root + "/sheet.json")   # two machines can share one
    fcntl.flock(turn := open(sheet + ".lock", "w"), fcntl.LOCK_EX)
    tabs = json.load(open(sheet))
    done, kept = [], []
    for edit in asked["edits"]:
        if edit["field"] == "new row":
            if not any(all(row.get(k) == v for k, v in edit["key"].items()) for row in tabs["ideas"]):
                tabs["ideas"].append({{**edit["key"], "source type": edit["value"], "decision": "", "reason": ""}})
            done.append(edit["id"]); continue
        for row in tabs[edit["tab"]]:
            if all(row.get(k) == v for k, v in edit["key"].items()):
                there = row.get(edit["field"], "")
                if there not in (*edit["old"], edit["value"]): kept.append({{"id": edit["id"], "value": there}}); continue
                row[edit["field"]] = edit["value"]; done.append(edit["id"])
    with open(sheet + ".new", "w") as f: json.dump(tabs, f)
    os.replace(sheet + ".new", sheet)
    print(json.dumps({{"written": done, "kept": kept, "missing": [e["id"] for e in asked["edits"] if e["id"] not in done and e["id"] not in [k["id"] for k in kept]], **tabs}}))
else:
    print(open(root + "/channel.json").read())
"""
# Stands in for the phantom command: says what it was asked and does what $FAKE/<group>-<command>.sh says
FAKE_PHANTOM = """#!/bin/bash
echo "$PWD|$*" >> "$FAKE/ran.txt"
[ -f "$FAKE/$1-$2.sh" ] && . "$FAKE/$1-$2.sh"
exit 0
"""


def write(path: Path, data, age: float = OLD) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    os.utime(path, (time.time() - age,) * 2)
    return path


def wait(condition, seconds: float = 20):
    end = time.monotonic() + seconds
    while not (got := condition()):
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)
    return got


class Machine:
    """One computer: an engine with its own settings, projects and stand-ins for everything outside."""

    def __init__(self, tmp: Path, name: str = "arch", role: str = "pc", peer: str = "", env: dict | None = None, **settings):
        self.home, self.name = tmp / name, name
        self.projects = self.home / "Videos" / "YT Projects"
        self.projects.mkdir(parents=True)
        self.fake = self.home / "fake"
        self.fake.mkdir()
        (self.fake / "sheet.json").write_text(json.dumps({"shorts": [], "ideas": []}))
        (self.fake / "channel.json").write_text("{}")
        repo = self.home / "repo"
        (repo / "app").mkdir(parents=True)
        shutil.copy(REPO / "config.py", repo)
        table = re.search(r"^COMMANDS=\(.*?^\)", (REPO / "phantom").read_text(), re.M | re.S)[0]
        (repo / "phantom").write_text(FAKE_PHANTOM.replace("\n", f"\n{table}\n", 1))
        (repo / "python").write_text(FAKE_PYTHON.format(python=sys.executable))
        for file in ("phantom", "python"):
            (repo / file).chmod(0o755)
        for tool in ("xdg-open", "notify-send", "claude"):
            write(self.home / "bin" / tool, f'#!/bin/bash\necho "$PWD|{tool} $*" >> "$FAKE/ran.txt"\n').chmod(0o755)
        write(self.home / "config" / "app.json", json.dumps({
            "autopilot": {"refresh": False, "process": False, "plan_shorts": False, "fetch_ideas": False}, "storage": {"delete_finished": False},
            "notify": {"daily": False}, "peer": {"role": role, "ssh_host": "arch" if role == "laptop" else ""}, **settings}))
        self.env = {"PATH": f"{self.home / 'bin'}:{os.environ['PATH']}", "HOME": str(self.home), "LANG": "C.UTF-8", "FAKE": str(self.fake),
                    "PHANTOM_REPO": str(repo), "PHANTOM_PYTHON": str(repo / "python"), "PHANTOM_PROJECTS_DIR": str(self.projects),
                    "PHANTOM_APP_CONFIG_DIR": str(self.home / "config"), "PHANTOM_APP_DATA_DIR": str(self.home / "data"),
                    "PHANTOM_APP_CACHE_DIR": str(self.home / "cache"), "PHANTOM_APP_NAME": name, "PHANTOM_X264": "1", "PHANTOM_APP_TEST_MINUTE": "1", **(env or {})}
        if peer:
            self.env["PHANTOM_APP_PEER_URL"] = peer
        self.port, self.process = 0, None
        self.start()

    def start(self):
        if why := stale_build():
            pytest.fail(why, pytrace=False)
        with open(self.home / "engine.log", "a") as log:
            self.process = subprocess.Popen([BINARY, "serve", "--port", str(self.port)], env=self.env, stdout=log, stderr=log)
        note = self.home / "data" / "port"
        wait(lambda: note.exists() and note.stat().st_mtime_ns != getattr(self, "noted", None) and self.up(int(note.read_text())))
        self.noted, self.port = note.stat().st_mtime_ns, int(note.read_text())

    def up(self, port: int) -> bool:
        assert self.process.poll() is None, (self.home / "engine.log").read_text()[-2000:]
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            return True
        except OSError:
            return False

    def stop(self, how: str = "terminate"):
        if self.process.poll() is None:
            getattr(self.process, how)()
            self.process.wait(20)

    def ask(self, method: str, path: str, body=None, headers=None, raw: bool = False):
        """What the window on this machine does: (status, answer)."""
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data, {"X-Phantom": "1", **(headers or {})}, method=method)
        try:
            answer = urllib.request.urlopen(request, timeout=60)
        except urllib.error.HTTPError as e:
            answer = e
        with answer:
            got = answer.read()
        return answer.status, got if raw else json.loads(got)

    def get(self, path: str):
        status, answer = self.ask("GET", path)
        assert status == 200, answer
        return answer

    def ran(self) -> list[str]:
        """Every phantom command, and every file opened, as "folder|command"."""
        file = self.fake / "ran.txt"
        return [line for line in file.read_text().splitlines() if "|notify-send " not in line] if file.exists() else []




class Wire:
    """The line from the laptop to the PC. It notes every request, and ``on(method, path, body)`` can change the body,
    or cut the line: "before" it arrives, "after" the PC did it, or "half" way through the answer."""

    def __init__(self):
        self.to, self.on, self.calls, self.up, self.open = 0, None, [], True, set()
        self.server = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.server.getsockname()[1]}"
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            if self.up:
                threading.Thread(target=self.carry, args=(client,), daemon=True).start()
            else:
                client.close()

    def down(self):
        self.up = False
        for s in list(self.open):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def carry(self, client: socket.socket):
        self.open.add(client)
        try:
            with client, client.makefile("rb") as r:
                head = [r.readline()]
                while (line := r.readline()).strip():
                    head.append(line)
                size = next((int(h.split(b":")[1]) for h in head if h.lower().startswith(b"content-length")), 0)
                body = r.read(size)
                method, path = head[0].decode().split()[:2]
                self.calls.append((method, path))
                what = self.on(method, path, body) if self.on else None
                if what == "before":
                    return
                if isinstance(what, bytes):
                    body = what
                head = [f"Host: 127.0.0.1:{self.to}\r\n".encode() if h.lower().startswith(b"host:") else h for h in head]
                with socket.create_connection(("127.0.0.1", self.to)) as pc:
                    self.open.add(pc)
                    pc.sendall(b"".join(head) + b"\r\n" + body)
                    sent = 0
                    while data := pc.recv(65536):
                        if what == "after":
                            return
                        client.sendall(data[:len(data) // 2] if what == "half" else data)
                        if what == "half":
                            return
                        sent += len(data)
                    self.open.discard(pc)
        except OSError:
            pass
        finally:
            self.open.discard(client)
