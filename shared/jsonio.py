"""Crash-safe JSON files: a write lands completely or not at all."""

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def write_text_atomic(path: str | Path, text: str, mode: int | None = None) -> None:
    """Write ``text`` to a temp file in the same folder, then rename it over ``path``.

    ``mode`` (e.g. 0o600) is applied to the temp file before the rename, so the final file
    never exists with looser permissions.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json_atomic(path: str | Path, data: Any, indent: int | None = 2, mode: int | None = None, **dump_kwargs) -> None:
    """``json.dump`` ``data`` to ``path`` atomically (see ``write_text_atomic``)."""
    dump_kwargs.setdefault("ensure_ascii", False)
    write_text_atomic(path, json.dumps(data, indent=indent, **dump_kwargs) + "\n", mode=mode)


def read_cache(path: str | Path) -> dict:
    """The JSON object in a cache file, or {} if it's missing, damaged or not an object."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_cache(path: str | Path, data: Any, indent: int | None = 2) -> None:
    """``write_json_atomic`` for caches: a failed write is ignored, the next fetch just writes it again."""
    try:
        write_json_atomic(path, data, indent=indent)
    except OSError:
        pass


def read_json(path: str | Path, default: Any = None) -> Any:
    """Parsed JSON from ``path``, or ``default`` if the file doesn't exist.

    A file that exists but isn't valid JSON raises ValueError: callers must not mistake a
    damaged file for an empty one and overwrite it.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON ({e}); fix or delete it") from e
