"""Shared pieces for the app's engine tests: an engine in temp folders whose jobs, sheet and Studio are fakes.

Nothing here can reach a real command, account or home folder: the engine's stand-in decides what every job runs.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from app.config import Config
from app.server import Engine

LONG_AGO = time.time() - 86400


def wait_for(check, seconds: float = 10, message: str = "nothing happened in time"):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.02)
    raise AssertionError(message)


class Stage:
    """Stands in for the outside world. ``script(job)`` returns Python code to run as the job; every job is noted in ``ran``."""

    def __init__(self) -> None:
        self.ran: list[dict] = []
        self.script = lambda job: "print('ok')"
        self.shorts: list[dict] = []
        self.ideas: list[dict] = []
        self.sheet_calls: list[dict] = []
        self.sheet_error: Exception | None = None
        self.studio: dict = {}
        self.shown: list[tuple] = []
        self.opened: list[Path] = []

    def replacements(self) -> dict:
        return {"notify": {"show": lambda *a: self.shown.append(a)}, "sheets": {"worker": self.sheet},
                "channel": {"worker": lambda thumbs: self.studio}, "open_file": self.opened.append}

    def sheet(self, request: dict) -> dict:
        self.sheet_calls.append(request)
        if self.sheet_error:
            raise self.sheet_error
        written, missing = [], []
        for edit in request["edits"]:
            row = next((r for r in getattr(self, edit["tab"]) if all(r.get(k) == v for k, v in edit["key"].items())), None)
            if row is None:
                missing.append(edit["id"])
            else:
                row[edit["field"]] = edit["value"]
                written.append(edit["id"])
        return {"written": written, "missing": missing, "shorts": [dict(r) for r in self.shorts], "ideas": [dict(r) for r in self.ideas]}

    def peer_status(self):
        return None

    def command_for(self, job: dict):
        self.ran.append(job)
        return [sys.executable, "-u", "-c", self.script(job)], Path("/tmp"), dict(os.environ), None

    def ran_argv(self) -> list[list[str]]:
        return [j["_spec"].get("argv") for j in self.ran]


def make_engine(root: Path, stage: Stage, start: bool = True) -> Engine:
    """Like a real start, minus the scheduler: tests call the scheduled work themselves."""
    projects = root / "Videos" / "YT Projects"
    projects.mkdir(parents=True, exist_ok=True)
    engine = Engine(Config(port=0, root=root), projects, demo=stage)
    engine.scheduler.start = lambda: None
    engine.sheets.flush_soon = lambda delay=0: None
    engine.events = []
    engine.hub.publish = engine.publish = engine.jobs.on_event = engine.notify.publish = lambda event, data: engine.events.append((event, data))
    if start:
        engine.start()
    return engine


@pytest.fixture
def stage() -> Stage:
    return Stage()


@pytest.fixture
def engine(tmp_path, stage):
    engine = make_engine(tmp_path, stage)
    yield engine
    for job in engine.jobs.active():
        engine.jobs.cancel(job["id"])
    wait_for(lambda: not engine.jobs.active())
    engine.stop()


OUTLINE = "# Hook\nA hook.\n# Outline\n- A point\n[LIKE / SUBSCRIBE]\n"
METADATA = {
    "title": "A good title", "titles": [{"rank": 1, "title": "A good title", "total": 14}], "titleReviewed": True, "description": "What it's about.",
    "tweetTemplate": "New: {title} {url}", "timestamps": [{"timestamp": "00:00", "topic": "Intro"}],
    "recommendations": [{"rank": 1, "url": "https://youtu.be/aaaaaaaaaaa"}], "resources": [],
}


def add_project(engine: Engine, name: str = "My video", *, raw: bool = False, final: bool = False, thumbnail: bool = False,
                metadata: dict | None = None, **files: str) -> Path:
    folder = engine.projects_dir / name
    folder.mkdir(parents=True)
    (folder / "outline.md").write_text(OUTLINE)
    for wanted, filename in ((raw, "raw.mp4"), (final, "final.mp4"), (thumbnail, "thumbnail.png")):
        if wanted:
            (folder / filename).write_bytes(b"0" * 100)
            os.utime(folder / filename, (LONG_AGO, LONG_AGO))
    if metadata is not None:
        (folder / "metadata.json").write_text(json.dumps(metadata))
    for stem, text in files.items():
        (folder / f"{stem}.txt").write_text(text)
    return folder


def ready_project(engine: Engine, name: str = "My video", **extra) -> Path:
    return add_project(engine, name, raw=True, final=True, thumbnail=True, metadata={**METADATA, **extra})


def ended(engine: Engine, job_id: str) -> dict:
    """The job once it has ended and the app has dealt with it."""
    wait_for(lambda: (j := engine.jobs.jobs.get(job_id)) is None or j.get("_reported"))
    return engine.jobs.get(job_id)
