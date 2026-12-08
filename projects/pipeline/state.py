"""What each step was last made from, kept in the project's .pipeline-state.json.

A step's record is written only after the step finished and its outputs were
checked, and is removed when the step starts. So a record is also the proof
that the step's files are complete: an interrupted run leaves none, and the
next run redoes that step instead of adopting a half-written file.

Each record holds the step's inputs (raw video size and mtime, cuts, BGM file
and volume, encoder options). When one differs on a later run, that step runs
again, and so does every step after it.
"""

import threading
from datetime import datetime
from pathlib import Path

from shared.jsonio import read_json, write_json_atomic

STATE_FILENAME = ".pipeline-state.json"
STATE_VERSION = 1

# Names used when telling the user which input changed.
INPUT_LABELS = {
    "raw": "raw video",
    "cuts": "cuts.txt",
    "bgm": "BGM track",
    "volume": "BGM volume",
    "encoder": "encoder",
    "relight": "--relight",
}


def file_fingerprint(path: Path | None) -> dict | None:
    """Name, size and modification time of a file (None for no file)."""
    if path is None:
        return None
    st = path.stat()
    return {"name": path.name, "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def describe_changes(old: dict, new: dict) -> str:
    """'raw video and BGM volume' for the inputs that differ, or '' when none do."""
    changed = [INPUT_LABELS.get(key, key) for key in new if old.get(key) != new[key]]
    changed += [INPUT_LABELS.get(key, key) for key in old if key not in new]
    if not changed:
        return ""
    return changed[0] if len(changed) == 1 else f"{', '.join(changed[:-1])} and {changed[-1]}"


class PipelineState:
    """The per-step records of one project. Saved atomically after every change."""

    def __init__(self, path: Path, steps: dict[str, dict], legacy: bool) -> None:
        self.path = path
        self.steps = steps
        # True when the project had no state file at the start of this run (it was
        # processed before the file existed): outputs that are provably complete
        # are then adopted once instead of being remade.
        self.legacy = legacy
        self._lock = threading.Lock()

    @classmethod
    def load(cls, video_dir: Path) -> "PipelineState":
        path = video_dir / STATE_FILENAME
        try:
            data = read_json(path, default=None)
        except ValueError:
            # Unreadable state only costs a re-run of the steps; never adopt anything from it.
            return cls(path, {}, legacy=False)
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            return cls(path, {}, legacy=data is None)
        steps = data.get("steps")
        return cls(path, steps if isinstance(steps, dict) else {}, legacy=False)

    def get(self, key: str) -> dict | None:
        record = self.steps.get(key)
        return record if isinstance(record, dict) else None

    def record(self, key: str, inputs: dict, extra: dict | None = None) -> None:
        with self._lock:
            self.steps[key] = {
                "inputs": inputs,
                "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                **(extra or {}),
            }
            self._save()

    def forget(self, key: str) -> None:
        with self._lock:
            if self.steps.pop(key, None) is not None:
                self._save()

    def _save(self) -> None:
        write_json_atomic(self.path, {"version": STATE_VERSION, "steps": self.steps})
