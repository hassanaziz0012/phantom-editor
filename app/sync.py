"""
Keeps the small files of the project folders the same on the PC and the laptop.

The laptop drives: it compares both file lists with the version both had after the last sync
(three-way, by content hash), then pulls or pushes over the PC's /api/peer/ routes. The rules
that keep data safe:

* Nothing is ever deleted. A file or project deleted on one side stays on the other and is listed.
* A file is only replaced if it still holds what the sync saw, and its old content is kept in the
  data folder (sync-backups) for 30 days.
* Changed on both sides: the newer one wins, the other is kept next to it as a conflict copy.
* "Newer" compares each file's age on its own machine, so a wrong clock doesn't matter.
* A projects folder that is missing, unmounted or swapped stops the sync (see MARKER).
"""

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from shared.jsonio import read_cache, write_cache, write_json_atomic
from shared.media import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS

log = logging.getLogger("phantom.sync")

MAX_FILE = 20 * 1024 * 1024
SETTLE = 10          # seconds a file must be unchanged before it is copied
RAW_SETTLE = 60      # and a raw recording before it is sent
RAW_NAME = "raw.mp4"
CHUNK = 1024 * 1024
RAW_CHUNK = 8 * 1024 * 1024
BACKUP_DAYS = 30
# A random id in the projects folder. If it is gone or different, the folder is not the one
# that was synced before (unmounted disk, new folder), so nothing is compared with it.
MARKER = ".phantom-sync"
SKIPPED_DIRS = {"node_modules", "broll", "__pycache__"}
SKIPPED_SUFFIXES = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | {".part", ".tmp"}
CONFLICT_RE = re.compile(r"\.conflict-[A-Za-z0-9-]+-\d{8}-\d{6}(-\d+)?$")


class Refused(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


# --- paths ---------------------------------------------------------------------------------

def safe_parts(rel: str) -> list[str]:
    """The parts of a "project/path" the client named, or Refused. No hidden names, no "..".  """
    parts = rel.split("/") if isinstance(rel, str) else []
    if len(parts) < 2 or any(not p or p.startswith(".") or "\0" in p or "\\" in p for p in parts):
        raise Refused(400, "That file name is not allowed.")
    try:
        rel.encode("utf-8")
    except UnicodeError:
        raise Refused(400, "That file name is not allowed.") from None
    return parts


def safe_name(name: str) -> str:
    """A project folder name, or Refused."""
    safe_parts(f"{name}/x")
    if "/" in name:
        raise Refused(400, "That file name is not allowed.")
    return name


def is_synced(rel: str) -> bool:
    try:
        parts = safe_parts(rel)
    except Refused:
        return False
    name = parts[-1]
    return (not SKIPPED_DIRS.intersection(parts[1:-1])
            and Path(name).suffix.lower() not in SKIPPED_SUFFIXES
            and not CONFLICT_RE.search(name))


def resolve(root: Path, rel: str) -> Path:
    """``root / rel``, refusing any symlink on the way (nothing outside the project is touched)."""
    path = Path(root)
    for part in safe_parts(rel):
        path = path / part
        if path.is_symlink():
            raise Refused(400, "That path goes through a link.")
    return path


def conflict_path(path: Path, machine: str) -> Path:
    """A free name next to ``path`` for the losing version."""
    machine = re.sub(r"[^A-Za-z0-9-]", "-", machine) or "other"
    tail = f".conflict-{machine}-{time.strftime('%Y%m%d-%H%M%S')}"
    name = path.name
    while len((name + tail).encode()) > 250:
        name = name[:-1]
    candidate, n = path.with_name(name + tail), 2
    while os.path.lexists(candidate):
        candidate = path.with_name(f"{name}{tail}-{n}")
        n += 1
    return candidate


# --- hashes and the file list --------------------------------------------------------------

def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


class HashCache:
    """sha256 by path, size and mtime."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.items = read_cache(path) if path else {}
        self.dirty = False
        self.lock = threading.Lock()

    def get(self, path: Path, st: os.stat_result) -> str:
        key, stamp = str(path), [st.st_size, st.st_mtime_ns, st.st_ino]
        with self.lock:
            hit = self.items.get(key)
        if hit and hit[:3] == stamp:
            return hit[3]
        digest = hash_file(path)
        # A file changed within the last 2 s can change again without a new mtime: don't keep it.
        if time.time() - st.st_mtime > 2:
            with self.lock:
                self.items[key] = [*stamp, digest]
                self.dirty = True
        return digest

    def save(self) -> None:
        with self.lock:
            if not (self.path and self.dirty):
                return
            self.items = {k: v for k, v in self.items.items() if os.path.exists(k)}
            self.dirty = False
            snapshot = dict(self.items)
        write_cache(self.path, snapshot, indent=None)


def root_id(root: Path, create: bool = True) -> str | None:
    """The folder's MARKER id. It is only written into a folder that already has something in it."""
    marker = root / MARKER
    try:
        return marker.read_text().strip() or None
    except FileNotFoundError:
        pass
    if not create or not any(p.is_dir() and not p.name.startswith(".") for p in root.iterdir()):
        return None
    new = secrets.token_hex(12)
    try:
        with open(marker, "x") as f:
            f.write(new)
    except FileExistsError:
        return marker.read_text().strip() or None
    return new


def manifest(root: Path, hashes: HashCache) -> dict:
    """Every synced file of every project: {"ready", "id", "projects": {name: {...}}}."""
    root = Path(root)
    out = {"ready": False, "id": None, "projects": {}, "conflicts": []}
    try:
        if not root.is_dir():
            return out
        out["id"] = root_id(root)
        entries = sorted(os.scandir(root), key=lambda e: e.name)
    except OSError:
        return out
    now = time.time()
    for entry in entries:
        if entry.name.startswith(".") or not entry.is_dir(follow_symlinks=False):
            continue
        try:
            entry.name.encode("utf-8")
        except UnicodeError:
            continue
        files, raw = {}, False
        for base, dirs, names in os.walk(entry.path):
            top = base == entry.path
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIPPED_DIRS
                       and not os.path.islink(os.path.join(base, d))]
            for name in names:
                path = Path(base) / name
                rel = path.relative_to(root).as_posix()
                if top and name == RAW_NAME:
                    raw = True
                if CONFLICT_RE.search(name):
                    out["conflicts"].append(rel)
                if not is_synced(rel):
                    continue
                try:
                    st = path.lstat()
                    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE:
                        continue
                    files[rel] = {"hash": hashes.get(path, st), "size": st.st_size, "age": now - st.st_mtime}
                except OSError:
                    continue  # gone or unreadable right now: the next round sees it
        out["projects"][entry.name] = {"files": files, "raw": raw}
    out["ready"] = True
    hashes.save()
    return out


# --- writing -------------------------------------------------------------------------------

_write_lock = threading.Lock()


def _ensure_dirs(root: Path, parts: list[str], new_project: bool) -> Path:
    if not root.is_dir():
        raise Refused(409, "The projects folder is not there.")
    path = root
    for i, part in enumerate(parts):
        path = path / part
        if path.is_symlink():
            raise Refused(400, "That path goes through a link.")
        if not path.is_dir():
            if i == 0 and not new_project:
                raise Refused(409, "That project was removed.")
            try:
                path.mkdir(exist_ok=True)
            except (FileExistsError, NotADirectoryError):
                raise Refused(409, "A file is in the way.") from None
    return path


def _current(path: Path) -> str | None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode):
        raise Refused(409, "Something else is in the way.")
    return hash_file(path)


def write_file(root: Path, rel: str, stream, length: int, digest: str, expected: str, backups: Path,
               age: float = 0, conflict: str = "", new_project: bool = False) -> dict:
    """
    Put ``length`` bytes of ``stream`` at ``rel``. ``expected`` is the hash the file must still
    have ("" = must not exist). ``conflict`` names a machine: the old version is kept next to it
    as a conflict copy.
    """
    root = Path(root)
    if not is_synced(rel):
        raise Refused(400, "That file is not synced.")
    if not 0 <= length <= MAX_FILE:
        raise Refused(413, "That file is too big to sync.")
    dest = resolve(root, rel)
    parent = _ensure_dirs(root, rel.split("/")[:-1], new_project)
    fd, tmp = tempfile.mkstemp(prefix=".sync-", suffix=".part", dir=parent)
    tmp = Path(tmp)
    try:
        h, left = hashlib.sha256(), length
        with os.fdopen(fd, "wb") as f:
            while left:
                chunk = stream.read(min(CHUNK, left))
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                left -= len(chunk)
            f.flush()
            os.fsync(f.fileno())
        if left or h.hexdigest() != digest:
            raise Refused(400, "The file arrived damaged.")
        stamp = time.time() - max(0.0, age)
        os.utime(tmp, (stamp, stamp))
        with _write_lock:
            current = _current(dest)
            if current == digest:
                return {"written": False}
            if (current or "") != expected:
                raise Refused(409, "The file changed in the meantime.")
            if current is None:
                os.chmod(tmp, 0o644)
                try:
                    os.link(tmp, dest)   # never replaces a file that appeared just now
                except FileExistsError:
                    raise Refused(409, "The file changed in the meantime.") from None
                return {"written": True}
            os.chmod(tmp, stat.S_IMODE(dest.stat().st_mode))
            backup = Path(backups) / time.strftime("%Y-%m-%d") / f"{time.strftime('%H%M%S')}-{secrets.token_hex(4)}" / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, backup)
            if hash_file(backup) != expected:
                raise Refused(409, "The file changed in the meantime.")
            kept = None
            if conflict:
                copy = conflict_path(dest, conflict)
                shutil.copy2(backup, copy)
                kept = copy.relative_to(root).as_posix()
            os.replace(tmp, dest)
            return {"written": True, "conflict": kept}
    finally:
        tmp.unlink(missing_ok=True)


# --- raw recordings (resumable) ------------------------------------------------------------

def _raw_paths(root: Path, rel: str, digest: str) -> tuple[Path, Path]:
    parts = safe_parts(rel)
    if len(parts) != 2 or parts[1] != RAW_NAME or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise Refused(400, "Only raw.mp4 can be sent this way.")
    dest = resolve(Path(root), rel)
    return dest, dest.with_name(f".raw-{digest[:16]}.part")


def raw_status(root: Path, rel: str, digest: str, hashes: HashCache) -> dict:
    dest, part = _raw_paths(root, rel, digest)
    if dest.is_file():
        same = hashes.get(dest, dest.stat()) == digest
        return {"offset": 0, "done": same, "conflict": not same}
    return {"offset": part.stat().st_size if part.is_file() and not part.is_symlink() else 0,
            "done": False, "conflict": False}


_raw_lock = threading.Lock()


def raw_append(root: Path, rel: str, stream, length: int, digest: str, size: int, offset: int,
               new_project: bool = False) -> dict:
    """Append one piece of a raw recording. The finished file is checked before it gets its name."""
    root = Path(root)
    dest, part = _raw_paths(root, rel, digest)
    with _raw_lock:
        _ensure_dirs(root, rel.split("/")[:-1], new_project)
        if os.path.lexists(dest):
            raise Refused(409, "There is already a raw.mp4.")
        if part.is_symlink():
            raise Refused(400, "That path goes through a link.")
        have = part.stat().st_size if part.exists() else 0
        if offset != have or offset + length > size:
            raise Refused(409, "Wrong offset.", offset=have)
        if shutil.disk_usage(part.parent).free < size - have + 1024 ** 3:
            raise Refused(507, "Not enough disk space on the PC.")
        with open(part, "ab") as f:
            left = length
            while left:
                chunk = stream.read(min(CHUNK, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
            f.flush()
            os.fsync(f.fileno())
        have = part.stat().st_size
        if have < size:
            return {"offset": have, "done": False}
        if hash_file(part) != digest:
            part.unlink()
            raise Refused(409, "The recording arrived damaged, sending it again.", offset=0)
        try:
            os.link(part, dest)
        except FileExistsError:
            raise Refused(409, "There is already a raw.mp4.") from None
        except OSError:  # a filesystem without hard links
            os.rename(part, dest)
        part.unlink(missing_ok=True)
        return {"offset": size, "done": True}


def prune_backups(backups: Path) -> None:
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - BACKUP_DAYS * 86400))
    for day in Path(backups).glob("????-??-??"):
        if day.name < cutoff:
            shutil.rmtree(day, ignore_errors=True)


# --- the PC's routes -----------------------------------------------------------------------

def reply(data, status: int = 200):
    body = json.dumps(data, ensure_ascii=False).encode()
    return status, {"Content-Type": "application/json", "Content-Length": str(len(body))}, [body]


def read_chunks(path: Path, start: int = 0, length: int | None = None):
    with open(path, "rb") as f:
        f.seek(start)
        while length is None or length > 0:
            chunk = f.read(CHUNK if length is None else min(CHUNK, length))
            if not chunk:
                return
            if length is not None:
                length -= len(chunk)
            yield chunk


def serve(method: str, path_with_query: str, headers, body, root: Path, hashes: HashCache, backups: Path,
          on_change=lambda project: None):
    """/api/peer/manifest, /api/peer/file and /api/peer/mkdir."""
    url = urlsplit(path_with_query)
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    headers = {k.lower(): v for k, v in headers.items()}
    try:
        if url.path == "/api/peer/manifest" and method == "GET":
            return reply(manifest(root, hashes))
        if url.path == "/api/peer/mkdir" and method == "PUT":
            name = safe_name(query.get("name", ""))
            resolve(root, f"{name}/x")
            _ensure_dirs(Path(root), [name], new_project=True)
            on_change(name)
            return reply({"ok": True})
        if url.path != "/api/peer/file":
            return reply({"error": "Not found."}, 404)
        rel = query.get("path", "")
        length = int(headers.get("content-length") or 0)
        new_project = query.get("new_project") == "1"
        if query.get("raw") == "1":
            if method == "GET":
                return reply(raw_status(root, rel, query.get("hash", ""), hashes))
            result = raw_append(root, rel, body, length, query.get("hash", ""), int(query["size"]),
                                int(query["offset"]), new_project)
            if result["done"]:
                on_change(rel.split("/")[0])
            return reply(result)
        if method == "GET":
            if not is_synced(rel):
                raise Refused(400, "That file is not synced.")
            source = resolve(root, rel)
            if not source.is_file():
                raise Refused(404, "No such file.")
            size = source.stat().st_size
            if size > MAX_FILE:
                raise Refused(413, "That file is too big to sync.")
            return 200, {"Content-Type": "application/octet-stream", "Content-Length": str(size)}, \
                read_chunks(source, 0, size)
        if method == "PUT":
            result = write_file(root, rel, body, length, query.get("hash", ""), query.get("expected", ""),
                                backups, float(query.get("age") or 0), query.get("conflict", ""), new_project)
            if result["written"]:
                on_change(rel.split("/")[0])
            return reply(result)
        return reply({"error": "Not allowed."}, 405)
    except Refused as e:
        return reply({"error": str(e), **e.extra}, e.status)
    except (ValueError, KeyError):
        return reply({"error": "Bad request."}, 400)
    except OSError as e:
        return reply({"error": f"Could not use the file: {e.strerror or e}"}, 500)


# --- the laptop's side ---------------------------------------------------------------------

class Syncer:
    """
    One round of sync, run by the laptop. ``remote`` has ``call(method, path, body=None,
    headers=None, timeout=60) -> (status, headers, response)`` where response has read().
    """

    def __init__(self, root: Path, data_dir: Path, cache_dir: Path, remote, me: str, pc: str, on_change=None):
        self.root = Path(root)
        self.state_path = Path(data_dir) / "sync-state.json"
        self.backups = Path(data_dir) / "sync-backups"
        self.hashes = HashCache(Path(cache_dir) / "sync-hashes.json")
        self.remote, self.me, self.pc = remote, me, pc
        self.on_change = on_change or (lambda project: None)
        self.lock = threading.Lock()
        self.problem = None
        self.busy = False      # something was left for the next round because it was just written
        self.state = self._load()

    def _load(self) -> dict:
        state = {}
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            # Without a base, differing files become conflict copies: nothing gets overwritten blindly.
            log.warning("sync state is damaged, starting over")
            try:
                os.replace(self.state_path, self.state_path.with_suffix(".damaged"))
            except OSError:
                pass
        for key, empty in (("ids", {}), ("files", {}), ("projects", {}), ("sent_raw", {}),
                           ("conflicts", []), ("deleted", []), ("problems", []), ("last_sync", None)):
            state.setdefault(key, empty)
        return state

    def _save(self) -> None:
        write_json_atomic(self.state_path, self.state, indent=None)

    def _json(self, method: str, path: str, body=None, headers=None, timeout: float = 120) -> dict:
        status, _, response = self.remote.call(method, path, body=body, headers=headers, timeout=timeout)
        data = json.loads(response.read() or b"{}")
        if status != 200:
            raise Refused(status, data.get("error") or f"HTTP {status}",
                          **{k: v for k, v in data.items() if k != "error"})
        return data

    def _check_folders(self, local: dict, remote: dict) -> str | None:
        for side, listing, where in (("local", local, "this laptop"), ("remote", remote, "the PC")):
            if not listing["ready"]:
                return f"The projects folder is missing on {where}."
            known = self.state["ids"].get(side)
            if known and listing["id"] != known:
                return f"The projects folder on {where} is not the one synced before. Is the disk mounted?"
        return None

    def sync(self) -> bool:
        """One round. True if it ran to the end. Errors reaching the PC are raised."""
        with self.lock:
            prune_backups(self.backups)
            if not self.root.exists() and not self.state["ids"].get("local"):
                self.root.mkdir(parents=True, exist_ok=True)
            local = manifest(self.root, self.hashes)
            remote = self._json("GET", "/api/peer/manifest", timeout=300)
            self.problem = self._check_folders(local, remote)
            if self.problem:
                return False
            deleted, problems = [], []
            self.busy = False
            try:
                for name in sorted(set(local["projects"]) | set(remote["projects"]) | set(self.state["projects"])):
                    self._project(name, local["projects"].get(name), remote["projects"].get(name),
                                  deleted, problems)
                for name in sorted(local["projects"]):
                    if name in remote["projects"]:
                        self._raw(name, local["projects"][name], remote["projects"][name], problems)
                    elif not self.state["projects"].get(name, {}).get("gone"):
                        self._raw(name, local["projects"][name], None, problems)
                self.state["ids"]["local"] = local["id"] or root_id(self.root)
                self.state["ids"]["remote"] = remote["id"] or self._json("GET", "/api/peer/manifest")["id"]
                self._count_conflicts(remote)
                self.state["deleted"], self.state["problems"] = deleted, problems
                self.state["last_sync"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            finally:
                self._save()
                self.hashes.save()
            return True

    def _count_conflicts(self, remote: dict) -> None:
        theirs = set(remote.get("conflicts", []))
        self.state["conflicts"] = [c for c in self.state["conflicts"]
                                   if (c["path"] in theirs if c["side"] == "pc"
                                       else os.path.exists(self.root / c["path"]))]

    def _project(self, name: str, local: dict | None, remote: dict | None, deleted: list, problems: list) -> None:
        known = self.state["projects"].get(name)
        if known is not None and known.get("both") and (local is None or remote is None):
            # Removed (cleanup or by hand): never bring it back, never remove it on the other side.
            if local is None and remote is None:
                del self.state["projects"][name]
                self._forget(name)
                return
            known["gone"] = "laptop" if local is None else "pc"
            deleted.append({"path": name, "on": known["gone"], "project": True})
            return
        if local is None and remote is None:
            self.state["projects"].pop(name, None)
            return
        if known is None:
            known = self.state["projects"][name] = {}
        if local is None:
            try:
                _ensure_dirs(self.root, [safe_name(name)], new_project=True)
                known["both"] = True
                self.on_change(name)
            except (Refused, OSError) as e:
                problems.append(f"{name}: {e}")
                return
        elif remote is not None:
            known["both"] = True
        if known.pop("gone", None):
            # It came back, maybe as a new project with an old name: trust no earlier version.
            known["untrusted"] = True

        mine, theirs = (local or {}).get("files", {}), (remote or {}).get("files", {})
        base = self.state["files"]
        untrusted = known.get("untrusted", False)
        failed = False
        rels = set(mine) | set(theirs) | {r for r in base if r.split("/", 1)[0] == name}
        for rel in sorted(rels):
            here, there, was = mine.get(rel), theirs.get(rel), base.get(rel)
            try:
                if here and there:
                    if here["hash"] == there["hash"]:
                        base[rel] = here["hash"]
                    elif here["age"] < SETTLE or there["age"] < SETTLE:
                        failed = self.busy = True
                    elif was == here["hash"] and not untrusted:
                        self._pull(rel, there, here["hash"])
                    elif was == there["hash"] and not untrusted:
                        self._push(rel, here, there["hash"], remote is None)
                    elif here["age"] < there["age"]:
                        self._push(rel, here, there["hash"], False, conflict=True)
                    else:
                        self._pull(rel, there, here["hash"], conflict=True)
                elif here or there:
                    one = here or there
                    if was is not None:
                        deleted.append({"path": rel, "on": "pc" if here else "laptop", "project": False})
                    elif one["age"] < SETTLE:
                        failed = self.busy = True
                    elif here:
                        self._push(rel, here, "", remote is None)
                    else:
                        self._pull(rel, there, "")
                else:
                    base.pop(rel, None)
            except Refused as e:
                failed = True
                problems.append(f"{rel}: {e}")
            except OSError as e:
                if getattr(e, "remote", False):
                    raise
                failed = True
                problems.append(f"{rel}: {e.strerror or e}")
        if untrusted and not failed:
            del known["untrusted"]
        # An empty new project on the laptop still has to appear on the PC.
        if remote is None and local is not None and not mine and not local.get("raw"):
            self._push_empty(name, problems)

    def _push_empty(self, name: str, problems: list) -> None:
        try:
            self._json("PUT", f"/api/peer/mkdir?name={quote(name, safe='')}", body=b"")
            self.state["projects"][name]["both"] = True
        except Refused as e:
            problems.append(f"{name}: {e}")

    def _forget(self, name: str) -> None:
        for key in ("files", "sent_raw"):
            for rel in [r for r in self.state[key] if r.split("/", 1)[0] == name]:
                del self.state[key][rel]

    def _conflict_entry(self, side: str, path: str | None) -> None:
        if path:
            self.state["conflicts"].append({"side": side, "path": path})

    def _pull(self, rel: str, there: dict, expected: str, conflict: bool = False) -> None:
        status, headers, response = self.remote.call("GET", f"/api/peer/file?path={quote(rel)}", timeout=120)
        if status != 200:
            response.read()
            raise Refused(status, "Could not get the file from the PC.")
        length = int(headers.get("content-length", -1))
        result = write_file(self.root, rel, response, length, there["hash"], expected, self.backups,
                            there["age"], self.me if conflict else "", new_project=True)
        response.read()
        self._conflict_entry("laptop", result.get("conflict"))
        self.state["files"][rel] = there["hash"]
        self._save()
        self.on_change(rel.split("/")[0])

    def _push(self, rel: str, here: dict, expected: str, new_project: bool, conflict: bool = False) -> None:
        source = resolve(self.root, rel)
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != here["hash"]:
            raise Refused(409, "The file is being changed.")
        query = f"path={quote(rel)}&hash={here['hash']}&expected={expected}&age={here['age']:.0f}"
        if conflict:
            query += f"&conflict={quote(self.pc)}"
        if new_project:
            query += "&new_project=1"
        result = self._json("PUT", f"/api/peer/file?{query}", body=data)
        self._conflict_entry("pc", result.get("conflict"))
        self.state["files"][rel] = here["hash"]
        self._on_pc(rel)
        self._save()

    def _on_pc(self, rel: str) -> None:
        self.state["projects"].setdefault(rel.split("/", 1)[0], {})["both"] = True

    def _raw(self, name: str, local: dict, remote: dict | None, problems: list) -> None:
        """Send a raw recording that only the laptop has, once it has stopped changing."""
        if not local.get("raw") or (remote and remote.get("raw")):
            return
        for notes in (f"{name}/mistakes.txt", f"{name}/cuts.txt"):
            entry = local["files"].get(notes)
            if entry and self.state["files"].get(notes) != entry["hash"]:
                return  # the PC would edit the recording without them
        rel = f"{name}/{RAW_NAME}"
        try:
            source = resolve(self.root, rel)
            st = source.stat()
            stamp = [st.st_size, st.st_mtime_ns]
            if not stat.S_ISREG(st.st_mode) or not st.st_size or time.time() - st.st_mtime < RAW_SETTLE:
                return
            if self.state["sent_raw"].get(rel) == stamp:
                return  # sent before and since removed on the PC: don't bring it back
            digest = self.hashes.get(source, st)
            query = f"path={quote(rel)}&raw=1&hash={digest}"
            status = self._json("GET", f"/api/peer/file?{query}", timeout=600)
            if status["conflict"]:
                problems.append(f"{rel}: the PC has a different raw.mp4, so this one was not sent.")
                return
            offset, done = status["offset"], status["done"]
            query += f"&size={st.st_size}"
            if remote is None:
                query += "&new_project=1"
            with open(source, "rb") as f:
                while not done:
                    now = os.fstat(f.fileno())
                    if [now.st_size, now.st_mtime_ns] != stamp:
                        return
                    f.seek(offset)
                    piece = f.read(RAW_CHUNK)
                    result = self._json("PUT", f"/api/peer/file?{query}&offset={offset}", body=piece, timeout=600)
                    offset, done = result["offset"], result["done"]
                    self._on_pc(rel)
            self.state["sent_raw"][rel] = stamp
            self._save()
        except Refused as e:
            problems.append(f"{rel}: {e}")
        except OSError as e:
            if getattr(e, "remote", False):
                raise
            problems.append(f"{rel}: {e.strerror or e}")
