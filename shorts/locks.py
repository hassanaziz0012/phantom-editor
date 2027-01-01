"""File locks that make Shorts commands running at the same time take turns on this machine.

Two kinds, and a process never takes the same one twice:
  - sheet.sheet_lock: a whole read-decide-write of the Short Videos tab (post, sync, status). It can be held for
    minutes, and only it may be held while taking one of the others.
  - plan.files_lock and drive._lock: short-lived, taken last.
"""

from __future__ import annotations

import fcntl
import time
from contextlib import contextmanager
from pathlib import Path


class Busy(Exception):
    """Another Shorts command held the lock for too long."""


@contextmanager
def file_lock(path: Path, wait: float, busy: Exception, notice: str | None = None):
    """Holds ``path`` exclusively. Prints ``notice`` if it has to wait, raises ``busy`` after ``wait`` seconds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise busy from None
                if notice:
                    print(notice, flush=True)
                    notice = None
                time.sleep(0.2)
        yield
