#!/usr/bin/env python3
"""
Shared utilities for metadata generation and BrowserLLM/Claude interactions.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

# Import BrowserLLM query and prompt utilities from the centralized agentic package.
# ask_browserllm is re-exported so older callers keep working; it handles profile rotation itself.
from agentic.ask_browserllm import (  # noqa: F401
    PROMPTS_DIR,
    REPO_ROOT,
    ask_browserllm,
    load_prompt,
    parse_json_response,
)
from metadata.read_metadata import project_dir_for
from shared.srt import parse_srt_to_timestamped_transcript
from shared.terminal import highlight_json

__all__ = [
    "REPO_ROOT",
    "PROMPTS_DIR",
    "ask_browserllm",
    "ask_claude_json",
    "parse_json_response",
    "load_prompt",
    "parse_srt_to_timestamped_transcript",
    "resolve_project_paths",
    "find_captions_file",
    "highlight_json",
    "load_project_inputs",
    "generator_cli",
    "text_reply",
]


def load_metadata_json(path: Path) -> dict[str, Any]:
    """metadata.json as a dict, or {} when the file doesn't exist.

    Raises ValueError when the file exists but can't be read as a JSON object, so a generator
    that updates it and writes it back never replaces a damaged file with only its own keys.
    """
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"Could not read {path}: {e}. Fix or remove it, then retry.") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object. Fix or remove it, then retry.")
    return data


def resolve_project_paths(target: str | Path | None = None) -> tuple[Path, Path, Path | None, str]:
    """
    Resolves (project_dir, metadata_path, captions_path, title) from a target argument.
    Target can be a project directory, a video file, a captions file (.srt), a metadata.json,
    or None (current working directory).
    """
    project_dir = project_dir_for(target)
    metadata_path = project_dir / "metadata.json"

    explicit = Path(target).expanduser().resolve() if target is not None else None
    if explicit is not None and explicit.is_file() and explicit.suffix.lower() == ".srt":
        captions_path: Path | None = explicit
    else:
        captions_path = find_captions_file(project_dir) if project_dir.exists() else None

    title = load_metadata_json(metadata_path).get("title") or project_dir.name
    return project_dir, metadata_path, captions_path, title


@lru_cache(maxsize=8)
def _read_transcript(path: str, mtime_ns: int) -> str:
    return parse_srt_to_timestamped_transcript(Path(path))


def read_transcript(captions_path: Path) -> str:
    """The timestamped transcript of an .srt, parsed once per file version.

    The five `meta create` steps each need it, so they share one parse instead of five.
    """
    captions_path = Path(captions_path)
    return _read_transcript(str(captions_path.resolve()), captions_path.stat().st_mtime_ns)


@dataclass
class ProjectInputs:
    """What every metadata generator needs: where the project is, its captions, title and transcript."""

    project_dir: Path
    metadata_path: Path
    captions_path: Path
    title: str
    transcript: str


def load_project_inputs(
    target: str | Path | None = None,
    metadata_path: Path | None = None,
    captions_path: Path | None = None,
    missing_message: str | None = None,
) -> ProjectInputs:
    """Resolves the project, reads its captions and returns them ready for a prompt.

    ``metadata_path`` overrides where metadata.json is saved; ``captions_path`` overrides the
    captions file found in the project. Raises FileNotFoundError when there are no captions.
    """
    project_dir, default_meta_path, found_captions, title = resolve_project_paths(target)
    captions_path = Path(captions_path) if captions_path else found_captions
    if not captions_path or not captions_path.is_file():
        raise FileNotFoundError(missing_message or f"Captions file (.srt) not found for target '{target or project_dir}'")

    print(f"📖 Reading captions from {captions_path.name}...")
    return ProjectInputs(
        project_dir=project_dir,
        metadata_path=metadata_path or default_meta_path,
        captions_path=captions_path,
        title=title,
        transcript=read_transcript(captions_path),
    )


def ask_claude_json(prompt_name: str, profile: str | None = None, feedback: str | None = None, **fields: Any) -> Any:
    """Fills an agentic/prompts template, asks Claude via BrowserLLM and returns the parsed JSON reply.

    ``feedback`` is appended to the prompt, e.g. what was wrong with an earlier answer.
    """
    prompt = load_prompt(prompt_name, **fields)
    if feedback:
        prompt += f"\n\n---\n\n{feedback}"
    raw_response = ask_browserllm(prompt, model="sonnet", effort="high", output_json=True, profile=profile)
    return parse_json_response(raw_response)


def text_reply(parsed: Any, *keys: str, what: str) -> str:
    """The text in Claude's parsed reply: a plain string, or the first non-empty of ``keys`` in an object."""
    if isinstance(parsed, dict):
        text = str(next((parsed[k] for k in keys if parsed.get(k)), "")).strip()
    elif isinstance(parsed, str):
        text = parsed.strip()
    else:
        raise ValueError(f"Unexpected response format from Claude: {type(parsed)}")
    if not text:
        raise ValueError(f"Could not extract {what} from Claude response:\n{parsed}")
    return text


def generator_cli(
    description: str,
    target_help: str,
    run: Callable[[argparse.Namespace], None],
    add_options: Callable[[argparse.ArgumentParser], None] | None = None,
) -> None:
    """The command line every `phantom meta` generator shares: target, --metadata, --profile and error handling.

    ``run`` gets the parsed arguments, with ``args.metadata`` as a resolved Path or None.
    """
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("target", nargs="?", help=target_help)
    parser.add_argument("--metadata", "-m", help="Path to metadata.json (default: metadata.json in the project folder).")
    if add_options:
        add_options(parser)
    parser.add_argument("--profile", help="BrowserLLM browser profile to use (default: BrowserLLM's default).")
    args = parser.parse_args()
    args.metadata = Path(args.metadata).resolve() if args.metadata else None
    try:
        run(args)
    except Exception as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        sys.exit(1)


def find_captions_file(project_dir: Path) -> Path | None:
    """Finds best phrase-level .srt captions file in the project directory."""
    if not project_dir.is_dir():
        return None

    # 1. Exact check for trimmed.srt if it already exists
    trimmed_path = project_dir / "trimmed.srt"
    if trimmed_path.is_file() and trimmed_path.stat().st_size > 0:
        return trimmed_path

    srt_files = list(project_dir.glob("*.srt"))
    if not srt_files:
        return None

    # Filter out 1-word-per-timestamp SRT files
    phrase_candidates = [
        f for f in srt_files
        if not (f.stem.endswith("-1word") or f.stem.endswith("_1word") or "1word" in f.name.lower())
    ]
    if not phrase_candidates:
        return srt_files[0]

    # 2. Check for any trimmed variations (e.g. after-trim.srt, trimmed_video.srt)
    for cand in phrase_candidates:
        if "trimmed" in cand.name.lower() or "trim" in cand.name.lower():
            return cand

    # 3. Check for standard priority names in order
    for name in ("captions.srt", "subtitles.srt", "transcript.srt", "final.srt"):
        for cand in phrase_candidates:
            if cand.name.lower() == name:
                return cand

    # 4. Fallback to first non-1word phrase candidate
    return phrase_candidates[0]
