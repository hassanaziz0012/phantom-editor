"""
Uses every Groq key there is, and moves to another one when a key hits its rate limit.

Keys come from the environment: GROQ_API_KEY and any GROQ_API_KEY_*. ``add_vault_keys`` puts
the ones stored in the `secrets` vault there, without this repo ever writing them anywhere.
"""

import os
import re
import shutil
import subprocess
import sys
import threading
import time

from shared.lazy import lazy

groq = lazy("groq")   # ~0.8 s to import, and add_vault_keys restarts the command after this module is loaded

_LOADED = "PHANTOM_GROQ_VAULT_LOADED"
_NAME = re.compile(r"GROQ_API_KEY(_\w+)?")


def add_vault_keys() -> None:
    """Restarts this command under ``secrets run`` with every Groq key in the vault.

    Call it first thing in a ``__main__`` block. Does nothing when there is no vault or it is
    locked: asking for the password would hang a job that runs in the background.
    """
    if os.environ.get(_LOADED) or not shutil.which("secrets"):
        return

    def ask(command):
        return subprocess.run(["secrets", command], capture_output=True, text=True, timeout=15,
                              stdin=subprocess.DEVNULL, check=True).stdout

    try:
        if not re.search(r"^vault:\s+unlocked", ask("status"), re.M):
            print("The secrets vault is locked, so only the Groq key in .env is used.", file=sys.stderr)
            return
        names = [n for n in ask("list").split() if _NAME.fullmatch(n)]
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Could not read the secrets vault ({type(exc).__name__}); using the Groq key in .env.", file=sys.stderr)
        return
    if not names:
        return
    os.environ[_LOADED] = "1"
    sys.stdout.flush()
    command = ["secrets", "run"]
    for name in names:
        command += ["-e", name]
    os.execvp("secrets", [*command, "--", sys.executable, *sys.orig_argv[1:]])


def groq_clients(timeout: float) -> list:
    """One client per different key in the environment. Empty when there is none."""
    names = sorted(n for n in os.environ if _NAME.fullmatch(n))
    keys = dict.fromkeys(os.environ[n] for n in names if os.environ[n])
    return [groq.Groq(api_key=k, timeout=timeout, max_retries=0) for k in keys]


def retry_after(exc) -> float | None:
    """Seconds Groq asked us to wait (Retry-After header), or None."""
    response = getattr(exc, "response", None)
    try:
        return max(0.0, float(response.headers.get("retry-after")))
    except (AttributeError, TypeError, ValueError):
        return None


def is_dead_key(exc) -> bool:
    """True when the key itself is refused, so another key may still work."""
    return (isinstance(exc, (groq.AuthenticationError, groq.PermissionDeniedError))
            or "organization_restricted" in str(exc))


class KeyPool:
    """Shares the Groq keys between threads, so all of them respect a key's rate limit."""

    def __init__(self, clients):
        self.clients = list(clients)
        self._free_at = [0.0] * len(self.clients)
        self._lock = threading.Lock()

    def pick(self, preferred=0):
        """(key index, seconds until it is usable): the preferred key if free, else the soonest.

        The wait is infinite when every key was refused.
        """
        with self._lock:
            now = time.monotonic()
            order = [(preferred + n) % len(self.clients) for n in range(len(self.clients))]
            best = min(order, key=lambda i: max(self._free_at[i] - now, 0.0))
            return best, max(self._free_at[best] - now, 0.0)

    def block(self, index, seconds):
        """Rest a key. Use float("inf") for one that does not work at all."""
        with self._lock:
            self._free_at[index] = max(self._free_at[index], time.monotonic() + seconds)
