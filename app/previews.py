"""
Small copies of finished videos and Shorts, so the laptop can play them while the PC is off.

The PC makes them in its cache folder (never inside a project), one at a time at idle priority,
with the iGPU when it has one, not while a heavy job runs, and only while a laptop has asked for
anything in the last few days. The laptop downloads them into its own cache.
"""

import hashlib
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from app.sync import reply
from shared import hwenc
from shared.jsonio import read_cache, write_cache

log = logging.getLogger("phantom.previews")

WANTED_DAYS = 3
SETTLE = 60
SIZE = 540   # the short side of a preview


def key_of(rel: str) -> str:
    return hashlib.sha256(rel.encode()).hexdigest()[:24]


def file_reply(path: Path, range_header: str | None, kind: str = "video/mp4"):
    """A file as (status, headers, chunks), honouring one byte range."""
    size = path.stat().st_size
    start, end, status = 0, size - 1, 200
    if range_header and range_header.startswith("bytes=") and "," not in range_header:
        first, _, last = range_header[6:].partition("-")
        try:
            if first:
                start, end = int(first), min(int(last), size - 1) if last else size - 1
            else:
                start = max(0, size - int(last))
            status = 206
        except ValueError:
            start, end = 0, size - 1
        if start > end:
            return 416, {"Content-Range": f"bytes */{size}", "Content-Length": "0"}, []
    headers = {"Content-Type": kind, "Content-Length": str(end - start + 1), "Accept-Ranges": "bytes"}
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    def chunks():
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0 and (data := f.read(min(256 * 1024, left))):
                left -= len(data)
                yield data

    return status, headers, chunks()


def encode_command(source: Path, out: Path) -> list[str]:
    scale = f"scale=w='if(gt(iw,ih),-2,min({SIZE},iw))':h='if(gt(iw,ih),min({SIZE},ih),-2)'"
    if hwenc.vaapi_ok():
        inputs, video = hwenc.vaapi_input_args(), ["-vf", f"{scale},{hwenc.VAAPI_UPLOAD}",
                                                   *hwenc.vaapi_video_args(qp=28, gop=60)]
    else:
        inputs, video = [], ["-vf", scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                             "-pix_fmt", "yuv420p"]
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y", *inputs, "-i", str(source), "-map", "0:v:0",
               "-map", "0:a:0?", *video, "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
               "-f", "mp4", str(out)]
    for prefix in (["ionice", "-c", "3"], ["nice", "-n", "19"], ["setpriv", "--pdeathsig", "TERM"]):
        if shutil.which(prefix[0]):
            command = prefix + command
    return command


class Previews:
    def __init__(self, engine):
        self.engine = engine
        self.dir = Path(engine.config.cache_dir) / "previews"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.data = Path(engine.config.data_dir)
        self.stopping = threading.Event()

    def stop(self) -> None:
        self.stopping.set()

    def wanted(self) -> bool:
        return time.time() - read_cache(self.data / "peer-laptop.json").get("at", 0) < WANTED_DAYS * 86400

    def heavy_running(self) -> bool:
        jobs = getattr(self.engine, "jobs", None)
        return bool(jobs and jobs.heavy_running())

    def sources(self):
        """(rel, path) of every finished video, newest first."""
        root = Path(self.engine.projects_dir)
        found = []
        if root.is_dir():
            for project in root.iterdir():
                if project.name.startswith(".") or project.is_symlink() or not project.is_dir():
                    continue
                for path in [project / "final.mp4", *project.glob("shorts/*/short.mp4")]:
                    if path.is_file() and not path.is_symlink():
                        found.append((path.relative_to(root).as_posix(), path))
        return sorted(found, key=lambda item: item[1].stat().st_mtime, reverse=True)

    def _meta(self, rel: str) -> dict:
        return read_cache(self.dir / f"{key_of(rel)}.json")

    def local_copy(self, rel: str) -> Path | None:
        path = self.dir / f"{key_of(rel)}.mp4"
        return path if path.is_file() else None

    def _prune(self, keep: set) -> None:
        for path in self.dir.iterdir():
            if path.name.split(".")[0] not in keep:
                path.unlink(missing_ok=True)

    # --- the PC ----------------------------------------------------------------------------

    def build_next(self) -> bool:
        """Make one missing preview. True if one was made."""
        if self.heavy_running():
            return False
        sources = self.sources()
        if not Path(self.engine.projects_dir).is_dir():
            return False
        if sources:   # an empty or unmounted folder is no reason to throw the previews away
            self._prune({key_of(rel) for rel, _ in sources})
        for rel, source in sources:
            st = source.stat()
            meta = self._meta(rel)
            if meta.get("source") == [st.st_size, st.st_mtime_ns] and (meta.get("failed") or self.local_copy(rel)):
                continue
            if time.time() - st.st_mtime < SETTLE:
                continue
            return self._build(rel, source, st)
        return False

    def _build(self, rel: str, source: Path, st: os.stat_result) -> bool:
        key = key_of(rel)
        out, part = self.dir / f"{key}.mp4", self.dir / f"{key}.part"
        stamp = [st.st_size, st.st_mtime_ns]
        try:
            process = subprocess.Popen(encode_command(source, part), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while process.poll() is None:
                if self.stopping.wait(1) or self.heavy_running():
                    process.terminate()
                    process.wait()
                    return False
            after = source.stat()
            if [after.st_size, after.st_mtime_ns] != stamp:
                return False
            if process.returncode != 0:
                log.warning("could not make a preview of %s", rel)
                write_cache(self.dir / f"{key}.json", {"rel": rel, "source": stamp, "failed": True})
                return False
            os.replace(part, out)
            write_cache(self.dir / f"{key}.json", {"rel": rel, "source": stamp, "size": out.stat().st_size})
            return True
        finally:
            part.unlink(missing_ok=True)

    def serve(self, path_with_query: str):
        url = urlsplit(path_with_query)
        if url.path == "/api/peer/previews":
            rows = []
            for meta_file in self.dir.glob("*.json"):
                meta = read_cache(meta_file)
                if not meta.get("failed") and self.local_copy(meta.get("rel", "")):
                    rows.append({"path": meta["rel"], "size": meta["size"], "source": meta["source"]})
            return reply({"previews": rows, "ready": Path(self.engine.projects_dir).is_dir()})
        rel = parse_qs(url.query).get("path", [""])[0]
        path = self.local_copy(rel)   # by hash of the name, so no path from the client is opened
        return file_reply(path, None) if path else reply({"error": "No preview."}, 404)

    # --- the laptop ------------------------------------------------------------------------

    def fetch(self, remote, stopping: threading.Event) -> None:
        """Download the PC's previews that are missing or out of date."""
        status, _, response = remote.call("GET", "/api/peer/previews", timeout=60)
        data = json.loads(response.read() or b"{}")
        if status != 200 or not data.get("ready"):
            return
        self._prune({key_of(row["path"]) for row in data["previews"]})
        for row in data["previews"]:
            rel = row["path"]
            if stopping.is_set():
                return
            if self.local_copy(rel) and self._meta(rel).get("source") == row["source"]:
                continue
            if shutil.disk_usage(self.dir).free < row["size"] + 2 * 1024 ** 3:
                log.warning("not enough disk space for more previews")
                return
            status, _, response = remote.call("GET", f"/api/peer/preview?path={quote(rel)}", timeout=60)
            if status != 200:
                response.close()
                continue
            key = key_of(rel)
            part = self.dir / f"{key}.part"
            try:
                with open(part, "wb") as f:
                    for chunk in response.chunks():
                        f.write(chunk)
                if part.stat().st_size == row["size"]:
                    os.replace(part, self.dir / f"{key}.mp4")
                    write_cache(self.dir / f"{key}.json", {"rel": rel, "source": row["source"], "size": row["size"]})
            finally:
                part.unlink(missing_ok=True)
