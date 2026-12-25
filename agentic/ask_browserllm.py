"""
BrowserLLM Client for interacting with Claude, ChatGPT, Gemini, and other providers via BrowserLLM.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Type, TypeVar, Union

# Re-exported: callers parse output_json replies with it
from agentic.schema_utils import parse_json_response, parse_structured_response, schema_to_json  # noqa: F401

if TYPE_CHECKING:
    from pydantic import BaseModel

T = TypeVar("T", bound="BaseModel")

REPO_ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = REPO_ROOT / "agentic" / "prompts"
BROWSERLLM_BIN = shutil.which("browserllm") or str(Path.home() / ".local" / "bin" / "browserllm")
# browserllm's exit code when ChatGPT rate-limits the account
EXIT_RATE_LIMITED = 75
# A frozen browser window must not stall a command (or an agent driving it) forever
DEFAULT_TIMEOUT_SECONDS = 15 * 60


class BrowserLLMUsageLimitError(RuntimeError):
    """The provider account hit its usage or rate limit. Retrying soon won't help."""


def load_prompt(prompt_name: str, **kwargs: Any) -> str:
    """Loads prompt template from agentic/prompts/, auto-injecting deslopify_prompt."""
    prompt_path = PROMPTS_DIR / (prompt_name if prompt_name.endswith(".md") else f"{prompt_name}.md")
    content = prompt_path.read_text(encoding="utf-8")

    values = {k: str(v) for k, v in kwargs.items()}
    if "{deslopify_prompt}" in content:
        deslopify_path = PROMPTS_DIR / "deslopify_text.md"
        values["deslopify_prompt"] = deslopify_path.read_text(encoding="utf-8").strip() if deslopify_path.exists() else ""

    # One pass, so a value that itself contains "{title}" (a transcript, say) is never filled in again
    def fill(match: re.Match) -> str:
        key = match.group(1) or match.group(2)
        return values.get(key, match.group(0))

    content = re.sub(r"\{\{(\w+)\}\}|\{(\w+)\}", fill, content)

    return content


def _ask_browserllm_once(
    user_prompt: Union[str, Path, List[Dict[str, str]]],
    system_prompt: Optional[str] = None,
    provider: str = "claude",
    schema: Optional[Union[Type[T], Dict[str, Any]]] = None,
    image: Optional[Union[str, Path]] = None,
    timeout: Optional[float] = DEFAULT_TIMEOUT_SECONDS,
    profile: Optional[str] = None,
    headless: bool = False,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    output_json: bool = False,
    **kwargs: Any,
) -> Union[T, Dict[str, Any], List[Any], str]:
    """One BrowserLLM call on one profile. Use ask_browserllm(), which rotates profiles on a usage limit."""
    if isinstance(user_prompt, Path):
        prompt_text = user_prompt.read_text(encoding="utf-8")
    elif isinstance(user_prompt, list):
        prompt_text = "\n\n".join(f"[{m.get('role', 'user').capitalize()}]:\n{m.get('content', '')}" for m in user_prompt)
    elif isinstance(user_prompt, str) and len(user_prompt) < 1024 and "\n" not in user_prompt and Path(user_prompt).is_file():
        prompt_text = Path(user_prompt).read_text(encoding="utf-8")
    else:
        prompt_text = str(user_prompt)

    if system_prompt:
        prompt_text = f"System Instructions:\n{system_prompt.strip()}\n\n---\n\n{prompt_text.strip()}"

    if schema is not None and "json" not in prompt_text.lower():
        prompt_text += f"\n\nRespond ONLY with valid JSON conforming to this schema:\n```json\n{json.dumps(schema_to_json(schema), indent=2)}\n```"

    with tempfile.NamedTemporaryFile("w+", suffix=".txt", delete=False, encoding="utf-8") as pf, \
         tempfile.NamedTemporaryFile("r+", suffix=".txt", delete=False, encoding="utf-8") as of:
        prompt_path, output_path = pf.name, of.name
        pf.write(prompt_text)
        pf.flush()

    try:
        cmd = [BROWSERLLM_BIN, "-p", prompt_path, "-P", provider.lower(), "-o", output_path]
        if image:
            cmd.extend(["-i", str(image)])
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])
        if output_json or schema is not None:
            cmd.append("--output-json")
        if profile:
            cmd.extend(["--profile", str(profile)])
        if headless:
            cmd.append("--headless")

        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                f"BrowserLLM ({provider}) gave no answer within {int(timeout or 0)}s and was stopped. "
                "The browser window may be frozen: close it and retry."
            ) from None
        combined_logs = f"{res.stdout}\n{res.stderr}".strip()
        if "FATAL ERROR" in combined_logs or "hard rate limit reached" in combined_logs.lower():
            raise RuntimeError(f"FATAL ERROR: ChatGPT hard rate limit reached in BrowserLLM: {combined_logs}")

        output = Path(output_path).read_text(encoding="utf-8").strip() if Path(output_path).exists() else ""
        if "FATAL ERROR" in output or "hard rate limit reached" in output.lower():
            raise RuntimeError(f"FATAL ERROR: ChatGPT hard rate limit reached in BrowserLLM: {output}")

        if res.returncode != 0 and (
            res.returncode == EXIT_RATE_LIMITED
            or "usage limit reached" in res.stderr.lower()
            or "rate-limited" in res.stderr.lower()
        ):
            raise BrowserLLMUsageLimitError(
                f"BrowserLLM ({provider}) hit the provider's usage limit: {res.stderr.strip() or res.stdout.strip()}"
            )

        if not output:
            if res.returncode != 0:
                raise RuntimeError(f"BrowserLLM ({provider}) failed (code {res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
            if "[*]" in res.stdout or "Launching" in res.stdout:
                raise RuntimeError(f"BrowserLLM ({provider}) did not produce output file. CLI logs:\n{res.stdout.strip()}")
            output = res.stdout.strip()

        if not output:
            raise RuntimeError(f"BrowserLLM ({provider}) returned empty response. Stderr: {res.stderr.strip()}")

        if schema is not None:
            return parse_structured_response(output, schema)

        return output
    finally:
        for p in (prompt_path, output_path):
            if os.path.exists(p):
                os.remove(p)


# BrowserLLM profiles tried in order when one hits its usage limit. None is BrowserLLM's own
# default profile (p9222), so a caller that passes no profile behaves as before until it's limited.
FALLBACK_PROFILES: list[str | None] = [None, "p9223", "p9224", "p9225"]

_limited_profiles: set[str | None] = set()
_limited_lock = threading.Lock()


def _profile_order(profile: str | None) -> list[str | None]:
    """The profiles to try for a call: the requested one, then the later ones in the chain."""
    if profile == "p9222":
        profile = None
    if profile in FALLBACK_PROFILES:
        return FALLBACK_PROFILES[FALLBACK_PROFILES.index(profile):]
    return [profile, *FALLBACK_PROFILES[1:]]


def _profile_label(profile: str | None) -> str:
    return profile or "p9222 (default)"


def ask_browserllm(*args: Any, profile: Optional[str] = None, **kwargs: Any) -> Union[T, Dict[str, Any], List[Any], str]:
    """Queries a provider (claude, chatgpt, gemini) via BrowserLLM, moving to the next profile on a usage limit.

    Takes the same arguments as _ask_browserllm_once. Profile order is p9222, p9223, p9224, p9225. A
    profile that hit its limit is remembered for the rest of the run, so parallel callers skip it
    instead of each rediscovering it. When every profile is limited a BrowserLLMUsageLimitError is raised.
    """
    last_error: Optional[BrowserLLMUsageLimitError] = None
    order = _profile_order(profile)
    for candidate in order:
        with _limited_lock:
            if candidate in _limited_profiles:
                continue
        try:
            return _ask_browserllm_once(*args, profile=candidate, **kwargs)
        except BrowserLLMUsageLimitError as e:
            last_error = e
            with _limited_lock:
                _limited_profiles.add(candidate)
            remaining = order[order.index(candidate) + 1:]
            if remaining:
                print(f"⚠️  BrowserLLM profile {_profile_label(candidate)} hit its usage limit; "
                      f"switching to {_profile_label(remaining[0])}.")
    labels = ", ".join(_profile_label(c) for c in order)
    if last_error is None:
        # Every profile was already marked limited by an earlier call
        raise BrowserLLMUsageLimitError(f"All BrowserLLM profiles are at their usage limit: {labels}.")
    raise BrowserLLMUsageLimitError(f"All BrowserLLM profiles are at their usage limit ({labels}). Last error: {last_error}")
