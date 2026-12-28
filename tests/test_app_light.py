"""The engine stays light: a fresh one, started and used, has none of the heavy libraries loaded."""

from __future__ import annotations

import json
import os
import subprocess
import sys

from shared.paths import REPO_ROOT

CODE = """
import json, sys, threading, time, urllib.request
from app.config import Config
from app import server
class Off:   # the same engine; only the outside is cut off
    def replacements(self): return {"sheets": {"worker": lambda r: {"written": [], "missing": [], "shorts": [], "ideas": []}},
                                    "channel": {"worker": lambda t: {}}, "notify": {"show": lambda *a: None}}
    def command_for(self, job): return ["true"], "/", {}, None
    def peer_status(self): return None
engine = server.Engine(Config(port=0), demo=Off())
web = server.make_server(engine, 0)
threading.Thread(target=web.serve_forever, daemon=True).start()
engine.start()
for path in ("state", "projects", "projects/One", "shorts", "ideas", "channel", "jobs", "commands", "settings", "recordings"):
    urllib.request.urlopen(f"http://127.0.0.1:{web.server_port}/api/{path}").read()
for task in list(engine.scheduler.tasks.values()): task[2]()
server.peer_module()
time.sleep(0.5)
heavy = {"google", "googleapiclient", "google_auth_oauthlib", "playwright", "torch", "cv2", "numpy", "scipy", "requests", "librosa", "groq"}
rss = int(next(l for l in open("/proc/self/status") if l.startswith("VmRSS")).split()[1])
print(json.dumps({"heavy": sorted(heavy & {m.split(".")[0] for m in sys.modules}), "rss_mb": rss // 1024}))
"""


def test_engine_loads_nothing_heavy(tmp_path):
    project = tmp_path / "Videos" / "YT Projects" / "One"
    project.mkdir(parents=True)
    (project / "metadata.json").write_text('{"title": "x", "publishDate": "2030-01-01", "url": "https://youtu.be/abcdefghijk"}')
    env = {**os.environ, "PHANTOM_PROJECTS_DIR": str(project.parent), "HOME": str(tmp_path),
           **{f"PHANTOM_APP_{n}_DIR": str(tmp_path / n) for n in ("CONFIG", "DATA", "CACHE")}}
    done = subprocess.run([sys.executable, "-P", "-c", CODE], env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["heavy"] == [] and result["rss_mb"] < 60, result
