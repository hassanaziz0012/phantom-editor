"""
Where the app keeps things, and its settings.

Settings live in app.json; anything the file doesn't say falls back to DEFAULTS, so a new
setting needs no migration. Each folder can be moved with an environment variable, which is
how the tests and demo mode stay away from the real ones.
"""

import copy
import json
import os
import re
import socket
import threading
from pathlib import Path
from typing import Any

from shared.jsonio import write_json_atomic

DEFAULT_PORT = 8765
DEFAULTS: dict[str, Any] = {
    "autopilot": {"refresh": True, "process": True, "plan_shorts": False, "fetch_ideas": False},
    "notify": {"jobs": True, "upload_window": True, "underperforming": True, "daily": True, "daily_at": "10:30"},
    "schedule_goal_per_week": 3,
    "claude": {"model": "", "permission_mode": "auto"},
    "peer": {"role": "pc", "ssh_host": ""},
}
PERMISSION_MODES = ("auto", "acceptEdits", "manual", "dontAsk", "plan", "bypassPermissions")


class SettingsError(ValueError):
    """A setting that can't be used, worded for the user."""


def _folder(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable) or default).expanduser()


def _merge(base: dict, extra: dict) -> dict:
    """``base`` with the known keys of ``extra`` laid over it."""
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if key in out:
            out[key] = _merge(out[key], value) if isinstance(out[key], dict) and isinstance(value, dict) else value
    return out


def check_settings(partial: Any) -> None:
    """Raises SettingsError for an unknown key or a value of the wrong kind."""
    if not isinstance(partial, dict):
        raise SettingsError("Settings must be an object.")
    _check(partial, DEFAULTS, "")
    daily_at = partial.get("notify", {}).get("daily_at")
    if daily_at is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", daily_at):
        raise SettingsError("The daily time must look like 10:30.")
    goal = partial.get("schedule_goal_per_week")
    if goal is not None and not 0 <= goal <= 50:
        raise SettingsError("The weekly goal must be between 0 and 50.")
    if partial.get("peer", {}).get("role") not in (None, "pc", "laptop"):
        raise SettingsError("The role must be pc or laptop.")
    host = partial.get("peer", {}).get("ssh_host")
    if host and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*", host):   # it ends up in an ssh command line
        raise SettingsError("That computer name can't be used.")
    if partial.get("claude", {}).get("permission_mode") not in (None, *PERMISSION_MODES):
        raise SettingsError("Unknown permission mode.")
    if not re.fullmatch(r"[A-Za-z0-9._\[\]-]*", partial.get("claude", {}).get("model") or "") or \
            (partial.get("claude", {}).get("model") or "").startswith("-"):
        raise SettingsError("That model name can't be used.")


def _check(partial: dict, known: dict, where: str) -> None:
    for key, value in partial.items():
        if key not in known:
            raise SettingsError(f"Unknown setting: {where}{key}")
        if isinstance(known[key], dict):
            if not isinstance(value, dict):
                raise SettingsError(f"{where}{key} must be an object.")
            _check(value, known[key], f"{where}{key}.")
        elif type(value) is not type(known[key]):
            raise SettingsError(f"{where}{key} has the wrong kind of value.")


class Config:
    def __init__(self, demo: bool = False, port: int | None = None, root: Path | None = None):
        """``root`` puts every folder under one place (demo mode)."""
        self.demo = demo
        self.port = port if port is not None else int(os.environ.get("PHANTOM_APP_PORT") or DEFAULT_PORT)
        if root:
            self.config_dir, self.data_dir, self.cache_dir = root / "config", root / "data", root / "cache"
        else:
            self.config_dir = _folder("PHANTOM_APP_CONFIG_DIR", "~/.config/phantom")
            self.data_dir = _folder("PHANTOM_APP_DATA_DIR", "~/.local/share/phantom-app")
            self.cache_dir = _folder("PHANTOM_APP_CACHE_DIR", "~/.cache/phantom-app")
        for folder in (self.config_dir, self.data_dir, self.cache_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.file = self.config_dir / "app.json"
        self._lock = threading.Lock()
        self._settings = self._load()

    def _load(self) -> dict:
        try:
            saved = json.loads(self.file.read_text(encoding="utf-8"))
            settings = _merge(DEFAULTS, saved)
            check_settings(settings)
            return settings
        except (OSError, ValueError, AttributeError, TypeError):
            return copy.deepcopy(DEFAULTS)

    def settings(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._settings)

    def update(self, partial: dict) -> dict:
        check_settings(partial)
        with self._lock:
            self._settings = _merge(self._settings, partial)
            write_json_atomic(self.file, self._settings)
            return copy.deepcopy(self._settings)

    @property
    def role(self) -> str:
        return self.settings()["peer"]["role"]

    @property
    def machine_name(self) -> str:
        return "arch" if self.demo else socket.gethostname().split(".")[0]
