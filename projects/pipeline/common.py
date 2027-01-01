"""Small helpers shared by the pipeline steps."""

import fcntl
import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from shared.media import VIDEO_EXTENSIONS


class PipelineError(Exception):
    """A pipeline failure that should stop the run with ``exit_code``."""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@contextmanager
def only_edit(video_dir: Path) -> Iterator[None]:
    """Hold the project for one run: two would write the same .part files. The lock is on the folder itself, so it leaves
    no file behind, and the system drops it however this process ends."""
    fd = os.open(video_dir, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PipelineError(f"'{video_dir.name}' is already being edited. Wait until that's done.") from None
        except OSError:   # a disk that has no locks
            pass
        yield
    finally:
        os.close(fd)


def to_float(value: object, default: float = 0.0) -> float:
    """Coerce a JSON field to float, falling back to ``default`` for junk values."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def probe_json(path: Path, *ffprobe_args: str) -> dict:
    """Run ffprobe with JSON output and return the parsed result.

    Raises ``subprocess.CalledProcessError`` or ``ValueError`` on failure.
    """
    result = subprocess.run(
        ["ffprobe", "-v", "error", *ffprobe_args, "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


# (path, size, mtime_ns) -> whether ffprobe found a duration. Planning and running ask
# about the same files several times; this probes each version of a file once.
_PROBED: dict[tuple[str, int, int], bool] = {}


def is_valid_file(path: Path) -> bool:
    """True when ``path`` exists and is non-empty; videos must also have a duration."""
    try:
        st = path.stat()
    except OSError:
        return False
    if not path.is_file() or st.st_size == 0:
        return False
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        return True
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _PROBED:
        try:
            data = probe_json(path, "-show_entries", "format=duration")
            _PROBED[key] = to_float(data.get("format", {}).get("duration")) > 0
        except (subprocess.CalledProcessError, ValueError):
            _PROBED[key] = False
    return _PROBED[key]


def part_path(path: Path) -> Path:
    """Where a step writes ``path`` until it is complete: ``name.part.ext`` (the extension
    stays last so ffmpeg and the scripts still pick the format from it)."""
    return path.with_name(f"{path.stem}.part{path.suffix}")


def promote(part: Path, path: Path) -> None:
    """Rename a finished ``part_path`` file into place, after checking it is usable."""
    require_output(part)
    os.replace(part, path)


def run_command(cmd: list[str], label: str | None = None) -> None:
    """Run an external command, raising PipelineError on a non-zero exit."""
    print(f"Executing: {' '.join(cmd)}")
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        name = label or Path(cmd[0]).name
        raise PipelineError(f"{name} exited with code {e.returncode}", e.returncode) from e


def require_output(path: Path) -> None:
    """Raise PipelineError when a step did not leave a usable file at ``path``."""
    if not is_valid_file(path):
        raise PipelineError(f"output invalid or missing at '{path}'")


def remove_quietly(path: Path | str) -> None:
    """Delete a temporary file, ignoring the case where it is already gone."""
    try:
        os.unlink(path)
    except OSError:
        pass
