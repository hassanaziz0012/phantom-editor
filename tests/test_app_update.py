"""
Releases and updates (app/shell/release-app.sh, app/shell/update-app.sh, app/native/src/engine/update.rs). GitHub is a bare repo and a small
web server on this computer, gh and systemctl are stand-ins, and the "app" is a script that answers like the engine does. What matters most: a
computer never ends up without a working app, or with code and program of different versions.
"""

import gzip
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from functools import partial
from pathlib import Path

import pytest

from tests.app_support import REPO, Machine, needs_engine, wait

# Says its version, and as an engine answers /api/update with it. {broken} makes one that starts and dies.
APP = """#!/bin/bash
case "$1" in
    --version) echo "Phantom {version}" ;;
    serve) {broken}
        for ((i = 0; i < $#; i++)); do [ "${{!i}}" != --port ] || {{ j=$((i + 1)); PORT="${{!j}}"; }}; done
        exec {python} -c '
import http.server, json, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(json.dumps({{"version": sys.argv[1], "next": {{"version": "9.9.9"}}}}, separators=(",", ":")).encode())
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[2])), H).serve_forever()' {version} "${{PORT:-$(cat "$PHANTOM_APP_DATA_DIR/port")}}" ;;
    *) echo "$*" >> "$PHANTOM_APP_DATA_DIR/window.txt"; [ ! -e /proc/$$/fd/9 ] || echo "holds the lock" >> "$PHANTOM_APP_DATA_DIR/window.txt" ;;
esac
"""
# Runs and stops the engine like the service would, from the program that install-app.sh put in place
SYSTEMCTL = """#!/bin/bash
pid="$PHANTOM_APP_DATA_DIR/engine.pid"
stop() { [ ! -f "$pid" ] || kill "$(cat "$pid")" 2>/dev/null; rm -f "$pid"; sleep 0.2; }
case "$*" in
    *restart*) stop; "$CODE/app/native/bin/phantom-app" serve >/dev/null 2>&1 9>&- & echo $! > "$pid" ;;
    *stop*) stop ;;
    *MainPID*) if [ -f "$pid" ] && kill -0 "$(cat "$pid")" 2>/dev/null; then cat "$pid"; else echo 0; fi ;;
esac
"""
GH = """#!/bin/bash
echo "$*" >> "$HUB/gh.txt"
case "$1 $2" in
    "auth status") exit "${NO_LOGIN:-0}" ;;
    "repo view") echo someone/phantom ;;
    "pr list") cat "$HUB/prs.txt" 2>/dev/null || true ;;
    "release create")
        shift 2; tag="$1"; mkdir -p "$HUB/latest"; rm -f "$HUB/latest/"*
        while [ $# -gt 0 ]; do case "$1" in --target) commit="$2" ;; *.gz | */phantom-app.json) cp "$1" "$HUB/latest/" ;; esac; shift; done
        git -C "$HUB/origin.git" tag "$tag" "$commit"
        echo "https://github.com/someone/phantom/releases/tag/$tag" ;;
esac
"""
BUILD = """#!/bin/bash
here="$(dirname "$(readlink -f "$0")")"; mkdir -p "$here/bin"
sed "s/@VERSION@/$PHANTOM_VERSION/" "$here/app.sh" > "$here/bin/phantom-app"; chmod +x "$here/bin/phantom-app"
echo "$CARGO_TARGET_DIR" >> "$HUB/build.txt"
"""


def app(version: str, broken: str = "") -> str:
    return APP.format(version=version, broken=broken, python=sys.executable)


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


class Hub:
    """GitHub, a computer with the app ("pc"), and someone who merges things."""

    def __init__(self, tmp: Path):
        self.tmp, self.home, self.code, self.hub = tmp, tmp / "home", tmp / "home/phantom editor", tmp / "hub"
        self.data = self.home / "data"
        for folder in (self.hub, self.data, self.home / "run", self.home / "bin"):
            folder.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "master", self.hub / "origin.git"], check=True)
        self.dev = tmp / "dev"
        subprocess.run(["git", "clone", "-q", self.hub / "origin.git", self.dev], check=True, capture_output=True)
        git(self.dev, "checkout", "-q", "-b", "master")
        shutil.copytree(REPO / "app/shell", self.dev / "app/shell")
        for path, text in {"phantom": "#!/bin/bash\n", "code.py": "1\n", "uv.lock": "1\n", ".gitignore": "bin/\n.venv\n", "app/native/build.sh": BUILD, "app/native/app.sh": app("@VERSION@")}.items():
            (self.dev / path).parent.mkdir(parents=True, exist_ok=True)
            (self.dev / path).write_text(text)
        (self.dev / "app/native/build.sh").chmod(0o755)
        self.merge("First")
        git(tmp, "clone", "-q", str(self.hub / "origin.git"), str(self.code))
        for name, text in {"systemctl": SYSTEMCTL, "gh": GH, "setsid": '#!/bin/bash\nshift\nexec "$@"\n', "pacman": "#!/bin/bash\n", "ldd": "#!/bin/bash\n",
                           "uv": '#!/bin/bash\necho "$PWD|$*" >> "$HUB/uv.txt"\nexit "${UV:-0}"\n'}.items():
            (self.home / "bin" / name).write_text(text)
            (self.home / "bin" / name).chmod(0o755)
        self.web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(self.hub)))
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        port = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        (self.data / "port").write_text(str(port.server_port))
        port.server_close()
        self.env = {"PATH": f"{self.home / 'bin'}:{os.environ['PATH']}", "HOME": str(self.home), "LANG": "C.UTF-8", "HUB": str(self.hub), "CODE": str(self.code), "DISPLAY": ":none",
                    "XDG_RUNTIME_DIR": str(self.home / "run"), "PHANTOM_APP_DATA_DIR": str(self.data), "PHANTOM_APP_CONFIG_DIR": str(self.home / "config"),
                    "PHANTOM_RELEASES_URL": f"http://127.0.0.1:{self.web.server_port}/latest", "PHANTOM_UPDATE_STATUS": str(self.data / "status.json"), "PHANTOM_UPDATE_SETTLE": "1",
                    "PHANTOM_BUILD_DIR": str(self.home / "build"), "GIT_CONFIG_GLOBAL": "/dev/null"}

    def merge(self, title: str, number: int = 0, **files: str) -> str:
        for path, text in files.items():
            (self.dev / path.replace("__", ".")).write_text(text)
        git(self.dev, "add", "-A")
        git(self.dev, "commit", "-q", "--allow-empty", "-m", f"Merge pull request #{number} from someone/x\n\n{title}" if number else title)
        git(self.dev, "push", "-q", "origin", "master")
        return git(self.dev, "rev-parse", "HEAD")

    def publish(self, version: str, commit: str, program: str | None = None, **wrong) -> None:
        latest = self.hub / "latest"
        latest.mkdir(exist_ok=True)
        data = gzip.compress((program or app(version)).encode())
        (latest / "app.gz").write_bytes(data)
        (latest / "phantom-app.json").write_text(json.dumps({"version": version, "commit": commit, "arch": os.uname().machine, "file": "app.gz", "size": len(data),
                                                             "sha256": hashlib.sha256(data).hexdigest(), "notes": "- Something new", "published": "2026-12-30T12:00:00+05:00", **wrong}))

    def install(self, version: str) -> None:
        (self.tmp / "first").write_text(app(version))
        (self.tmp / "first").chmod(0o755)
        self.run("install-app.sh", "--role", "pc", "--binary", str(self.tmp / "first"))
        wait(lambda: self.engine() == version)

    def run(self, script: str, *args: str, code: int = 0, **env: str) -> str:
        done = subprocess.run([self.code / "app/shell" / script, *args], env={**self.env, **env}, capture_output=True, text=True, timeout=120)
        assert done.returncode == code, done.stdout + done.stderr
        return done.stdout + done.stderr

    def engine(self) -> str | None:
        import urllib.request
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{(self.data / 'port').read_text()}/api/update", timeout=2) as answer:
                return json.load(answer)["version"]
        except OSError:
            return None

    def status(self) -> dict:
        return json.loads((self.data / "status.json").read_text())

    def is_at(self, version: str, commit: str) -> None:
        """The program, the engine and the code are all this version."""
        program = subprocess.run([self.code / "app/native/bin/phantom-app", "--version"], capture_output=True, text=True).stdout
        assert (program, self.engine(), git(self.code, "rev-parse", "HEAD")) == (f"Phantom {version}\n", version, commit)

    def stop(self) -> None:
        self.web.shutdown()
        subprocess.run([self.home / "bin/systemctl", "stop"], env=self.env)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def hub(tmp_path):
    hub = Hub(tmp_path)
    yield hub
    hub.stop()


# ── Updating ─────────────────────────────────────────────────────────────────

def test_an_update_brings_program_and_code_to_the_same_version(hub):
    hub.install("1.0.0")
    new = hub.merge("New things", code__py="2\n")
    hub.publish("1.1.0", new)
    hub.merge("Merged after the release")
    window = hub.home / f"run/phantom-window-{(hub.data / 'port').read_text()}.open"
    window.touch()
    assert "Version 1.1.0 is out. You have 1.0.0." in hub.run("update-app.sh", "--check")
    assert "Updated to version 1.1.0." in hub.run("update-app.sh")
    hub.is_at("1.1.0", new)
    assert {k: hub.status()[k] for k in ("state", "version")} == {"state": "done", "version": "1.1.0"}
    assert (hub.data / "window.txt").read_text().splitlines()[-2:] == ["--tray", ""], "the tray, and the window because it was open"
    assert "You have the newest version (1.1.0)." in hub.run("update-app.sh")
    assert not (hub.hub / "uv.txt").exists()


def test_from_an_app_that_has_no_version_yet(hub):
    """The first time, a git pull is enough: no building on the laptop."""
    hub.install("0.0.0")
    old = hub.code / "app/native/bin/phantom-app"
    old.write_text(app("1").replace("--version)", "--nothing)"))
    new = hub.merge("New")
    hub.publish("1.0.0", new)
    assert "You have 0.0.0" in hub.run("update-app.sh", "--check")
    hub.run("update-app.sh")
    hub.is_at("1.0.0", new)


def test_the_python_packages_follow(hub):
    hub.install("1.0.0")
    (hub.code / ".venv").mkdir()
    old = git(hub.code, "rev-parse", "HEAD")
    new = hub.merge("Packages", uv__lock="2\n")
    hub.publish("1.1.0", new)
    assert "Python packages couldn't be updated" in hub.run("update-app.sh", code=1, UV="1")
    hub.is_at("1.0.0", old)
    hub.run("update-app.sh")
    hub.is_at("1.1.0", new)
    assert set((hub.hub / "uv.txt").read_text().splitlines()) == {f"{hub.code}|sync -q"}


def test_the_python_packages_follow_after_an_update_that_was_cut_off(hub):
    hub.install("1.0.0")
    (hub.code / ".venv").mkdir()
    new = hub.merge("Packages", uv__lock="2\n")
    hub.publish("1.1.0", new)
    git(hub.code, "pull", "-q", "origin", "master")   # the code moved, and then the power went
    hub.run("update-app.sh")
    hub.is_at("1.1.0", new)
    assert (hub.hub / "uv.txt").read_text().splitlines() == [f"{hub.code}|sync -q"]


def test_going_back_takes_the_python_packages_along(hub):
    hub.install("1.0.0")
    (hub.code / ".venv").mkdir()
    old = git(hub.code, "rev-parse", "HEAD")
    (hub.home / "bin/uv").write_text('#!/bin/bash\ncat uv.lock >> "$HUB/uv.txt"\n')
    hub.publish("1.1.0", hub.merge("Packages", uv__lock="2\n"))
    (hub.home / "bin/pacman").write_text("#!/bin/bash\necho newlib\nexit 127\n")   # so it can't be installed
    hub.run("update-app.sh", code=1)
    hub.is_at("1.0.0", old)
    assert (hub.hub / "uv.txt").read_text() == "2\n1\n"


def test_the_build_leaves_an_ffmpeg_folder_of_his_own_alone(tmp_path):
    mine = tmp_path / "ffmpeg"
    mine.mkdir()
    (mine / "notes.txt").write_text("mine")
    done = subprocess.run([REPO / "app/native/build.sh"], env={**os.environ, "FFMPEG_DIR": str(mine), "PHANTOM_BUILD_DIR": str(tmp_path / "build")}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and str(mine) in done.stderr and (mine / "notes.txt").read_text() == "mine"


@pytest.mark.parametrize("wrong, why", [
    ({"sha256": "0" * 64}, "damaged"), ({"size": 5}, "damaged"), ({"arch": "arm"}, "another kind of computer"), ({"file": "gone.gz"}, "couldn't be downloaded"),
    ({"file": "../secret"}, "isn't described"), ({"version": "2.0"}, "isn't described"), ({"commit": "f" * 40}, "wasn't made from master"),
    ({"program": app("1.0.9")}, "doesn't run on this computer"), ({"program": "not a program"}, "doesn't run on this computer")])
def test_a_wrong_download_changes_nothing(hub, wrong, why):
    hub.install("1.0.0")
    old = git(hub.code, "rev-parse", "HEAD")
    hub.publish("1.1.0", **{"commit": hub.merge("New"), **wrong}) if "version" not in wrong else hub.publish(wrong["version"], hub.merge("New"))
    engine = (hub.data / "engine.pid").read_text()
    assert why in hub.run("update-app.sh", code=1) and hub.status()["state"] == "failed" and why in hub.status()["text"]
    hub.is_at("1.0.0", old)
    assert (hub.data / "engine.pid").read_text() == engine, "it was never restarted"


@pytest.mark.parametrize("broken", ["exit 1;", "sleep 1; exit 1;"])
def test_a_version_that_does_not_start_is_taken_back(hub, broken):
    hub.install("1.0.0")
    old = git(hub.code, "rev-parse", "HEAD")
    (hub.code / "code.py").touch()
    hub.publish("1.1.0", hub.merge("Broken", code__py="2\n"), app("1.1.0", broken))
    # So the test doesn't take 30 s
    script = hub.code / "app/shell/update-app.sh"
    fast = hub.tmp / "fast.sh"
    fast.write_text(script.read_text().replace("seq 60", "seq 8").replace('"$(readlink -f "${BASH_SOURCE[0]}")"', f'"{script}"'))
    done = subprocess.run(["bash", fast], env=hub.env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "didn't start, so the one you had is back" in done.stderr, done
    wait(lambda: hub.engine() == "1.0.0")
    hub.is_at("1.0.0", old)
    assert git(hub.code, "status", "--porcelain") == ""
    assert "holds the lock" not in (hub.data / "window.txt").read_text(), "or no update would start until the tray is closed"


def test_his_own_work_is_never_touched(hub):
    hub.install("1.0.0")
    old = git(hub.code, "rev-parse", "HEAD")
    new = hub.merge("New", code__py="2\n")
    hub.publish("1.1.0", new)
    (hub.code / "code.py").write_text("mine\n")
    assert "in the way: code.py." in hub.run("update-app.sh", code=1)
    assert (hub.code / "code.py").read_text() == "mine\n"
    hub.is_at("1.0.0", old)
    git(hub.code, "checkout", "-q", "-b", "wip")
    assert "is on wip, not master" in hub.run("update-app.sh", code=1)
    git(hub.code, "checkout", "-q", "master")
    git(hub.code, "commit", "-q", "-am", "Mine")
    assert "commits that aren't on GitHub" in hub.run("update-app.sh", code=1)
    git(hub.code, "reset", "-q", "--hard", "HEAD~1")
    (hub.code / "phantom").write_text("changed, but not by the release\n")
    hub.run("update-app.sh")
    hub.is_at("1.1.0", new)
    assert (hub.code / "phantom").read_text() == "changed, but not by the release\n"


def test_missing_packages_are_named(hub):
    hub.install("1.0.0")
    old = git(hub.code, "rev-parse", "HEAD")
    hub.publish("1.1.0", hub.merge("New"))
    (hub.home / "bin/pacman").write_text("#!/bin/bash\necho newlib\nexit 127\n")
    assert "Run sudo pacman -S --needed newlib, then update again." in hub.run("update-app.sh", code=1)
    hub.is_at("1.0.0", old)


# ── Releasing ────────────────────────────────────────────────────────────────

def test_a_release_from_start_to_the_other_computer(hub, tmp_path):
    hub.install("0.0.0")
    first = hub.merge("Show a progress bar", number=7, code__py="2\n")
    (hub.hub / "prs.txt").write_text("  #9 Not finished\n")
    (hub.code / "code.py").write_text("half done here\n")
    said = hub.run("release-app.sh")
    assert "Next version: 1.0.0" in said and "  #7 Show a progress bar\n" in said and "NOT in it" in said and "#9 Not finished" in said and "isn't on GitHub" in said
    notes = tmp_path / "notes.md"
    notes.write_text("- A bar shows how far it is\n")
    assert "Nothing was published" in hub.run("release-app.sh", "--notes", str(notes), "--dry-run")
    assert "release create" not in (hub.hub / "gh.txt").read_text() and not git(hub.code, "tag")
    said = hub.run("release-app.sh", "--notes", str(notes))
    assert "Published: https://github.com/someone/phantom/releases/tag/v1.0.0" in said
    [create] = [line for line in (hub.hub / "gh.txt").read_text().splitlines() if line.startswith("release create")]
    assert f"--target {first}" in create and "--latest" in create
    manifest = json.loads((hub.hub / "latest/phantom-app.json").read_text())
    assert (manifest["version"], manifest["commit"], manifest["notes"]) == ("1.0.0", first, "- A bar shows how far it is")
    assert (hub.code / "code.py").read_text() == "half done here\n" and git(hub.code, "symbolic-ref", "--short", "HEAD") == "master"
    assert "Nothing is new on master since v1.0.0." in hub.run("release-app.sh", "--notes", str(notes))
    git(hub.code, "checkout", "-q", "--", "code.py")
    hub.run("update-app.sh")
    hub.is_at("1.0.0", first)
    second = hub.merge("Skip B-roll", number=8)
    assert re.search(r"Next version: 1\.0\.1 .*\n\nMerged since v1\.0\.0:\n  #8 Skip B-roll\n\n", hub.run("release-app.sh"))
    assert "Next version: 1.1.0" in hub.run("release-app.sh", "--minor") and "Next version: 2.0.0" in hub.run("release-app.sh", "--major")
    assert "isn't newer" in hub.run("release-app.sh", "--version", "0.9.0", code=1)
    hub.run("release-app.sh", "--minor", "--notes", str(notes))
    hub.run("update-app.sh")
    hub.is_at("1.1.0", second)
    assert set((hub.hub / "build.txt").read_text().splitlines()) == {f"{hub.home}/build/target-release"}, "never the folder that other branches are built in"


def test_nothing_broken_is_published(hub, tmp_path):
    notes = tmp_path / "notes.md"
    notes.write_text("- x\n")
    assert "gh auth login" in hub.run("release-app.sh", code=1, NO_LOGIN="1")
    hub.merge("Broken", **{"app/native/app.sh": app("@VERSION@", "echo boom; exit 1;")})
    assert "engine didn't start" in hub.run("release-app.sh", "--notes", str(notes), code=1)
    hub.merge("Says the wrong version", **{"app/native/app.sh": app("5")})
    assert "doesn't say it's version 1.0.0" in hub.run("release-app.sh", "--notes", str(notes), code=1)
    notes.write_text("")
    assert "nothing in the change log" in hub.run("release-app.sh", "--notes", str(notes), code=1)
    assert "release create" not in (hub.hub / "gh.txt").read_text()


# ── The engine: the daily look, and one click ────────────────────────────────

@pytest.fixture
def machine(tmp_path, hub):
    machine = Machine(tmp_path / "engine", env={"PHANTOM_RELEASES_URL": hub.env["PHANTOM_RELEASES_URL"]})
    yield machine
    machine.stop()


@needs_engine
def test_the_app_finds_a_release_and_installs_it_with_one_click(machine, hub):
    script = machine.home / "repo/app/shell/update-app.sh"
    script.parent.mkdir(parents=True)
    script.write_text('#!/bin/bash\nset -e\necho run >> "$FAKE/updates.txt"\nsleep 1\nprintf \'{"state": "failed", "version": "99.0.0", "text": "No room", "at": %s}\' "$(date +%s)" > "$PHANTOM_UPDATE_STATUS"\n')
    script.chmod(0o755)
    look = lambda: machine.ask("POST", "/api/update", {"do": "check"})
    nothing = look()   # no release yet
    assert nothing[0] == 200 and nothing[1]["next"] is None and nothing[1]["checked"] and not nothing[1]["problem"]
    assert machine.ask("POST", "/api/update", {"do": "install"})[0] == 409
    hub.publish("99", "a" * 40)
    assert look()[0] == 502 and "described" in machine.get("/api/update")["problem"]
    hub.publish("99.0.0", "a" * 40)
    found = look()[1]["next"]
    assert found == {"version": "99.0.0", "notes": "- Something new", "published": "2026-12-30T12:00:00+05:00", "state": "ready", "text": ""}
    assert machine.get("/api/state")["machine"]["app"]["next"] == found
    # While something runs, it waits for that
    (machine.fake / "qc-check.sh").write_text('while [ ! -f "$FAKE/go" ]; do sleep 0.1; done\n')
    machine.ask("POST", "/api/jobs", {"type": "command", "argv": ["qc", "check"]})
    wait(lambda: machine.ran())
    assert machine.ask("POST", "/api/update", {"do": "install"})[1]["next"]["state"] == "waiting"
    assert machine.ask("POST", "/api/update", {"do": "wait no more"})[1]["next"]["state"] == "ready"
    assert machine.ask("POST", "/api/update", {"do": "install"})[1]["next"]["state"] == "waiting"
    time.sleep(1.5)
    assert not (machine.fake / "updates.txt").exists()
    (machine.fake / "go").touch()
    wait(lambda: machine.get("/api/update")["next"]["state"] == "running")
    wait(lambda: machine.get("/api/update")["next"]["state"] == "failed")
    assert machine.get("/api/update")["next"]["text"] == "No room" and (machine.fake / "updates.txt").read_text() == "run\n"
    # What it knows survives a restart, and it looks again by itself after a day
    machine.stop()
    file = machine.home / "data/update.json"
    known = json.loads(file.read_text())
    file.write_text(json.dumps({**known, "checked": known["checked"] - 90000, "tried": known["tried"] - 90000}))
    hub.publish("99.0.1", "a" * 40)
    machine.start()
    assert machine.get("/api/update")["next"]["version"] == "99.0.0"
    wait(lambda: machine.get("/api/update")["next"]["version"] == "99.0.1", 30)


@needs_engine
def test_the_change_log_of_the_version_he_has(machine, hub):
    """Whoever installed it and whatever the last look found: it comes from this version's own release, and stays."""
    file = machine.home / "data/update.json"
    look = lambda: machine.ask("POST", "/api/update", {"do": "check"})
    news = lambda: machine.get("/api/update")["whats_new"]
    mine = machine.get("/api/update")["version"].split("-")[0]
    if mine == "0.0.0":
        pytest.skip("built without the tags, so it doesn't know its version")

    def own(**release):
        (hub.hub / f"latest/v{mine}").mkdir(parents=True, exist_ok=True)
        (hub.hub / f"latest/v{mine}/phantom-app.json").write_text(json.dumps({"version": mine, "published": "", **release}))

    def restart(**known):
        machine.stop()
        file.write_text(json.dumps(known))
        machine.start()

    # Installed by hand a minute after it came out: the last daily look still knows the one before
    now, before = time.time(), {"version": "0.0.1", "notes": "- Old", "published": ""}
    own(notes="- Mine\n- And this")
    restart(checked=now, tried=now, found=before)
    wait(lambda: news() and news()["notes"], 30)
    assert news() == {"version": mine, "notes": "- Mine\n- And this", "problem": None}
    assert machine.get("/api/state")["machine"]["app"]["whats_new"] == news()
    # A newer one is out: his own stays, next to what's new in that one
    hub.publish("99.0.0", "a" * 40)
    assert look()[1]["next"]["notes"] == "- Something new" and news()["notes"] == "- Mine\n- And this"
    # Kept for good: it isn't asked for again
    shutil.rmtree(hub.hub / "latest")
    look()
    kept = json.loads(file.read_text())
    restart(**kept)
    assert news()["notes"] == "- Mine\n- And this"
    # Installed with the button: the change log it showed before is this version's now, at once
    restart(checked=now, tried=now, found={"version": mine, "notes": "- Shown before the update", "published": ""})
    assert news()["notes"] == "- Shown before the update"
    # A release without one, then one that's there after all: Check for updates asks again
    restart(checked=now, tried=now, found=before, own={"version": "0.0.1", "notes": "- Old"})
    assert look()[0] == 200 and news() == {"version": mine, "notes": None, "problem": None}
    own(notes="- Late")
    assert look()[1]["whats_new"]["notes"] == "- Late"
    # GitHub's answer makes no sense: it says so, and what he had isn't lost
    restart(checked=now, tried=now, found=before)
    own(version="rubbish")
    look()
    assert news()["notes"] is None and "described" in news()["problem"]
