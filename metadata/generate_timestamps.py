#!/usr/bin/env python3
"""
YouTube Video Topics & Timestamps Generator
============================================
Reads a phrase-level .srt captions file, formats the transcript with timestamps,
sends it to Claude via BrowserLLM to generate structured topics/timestamps,
and saves them to the project's metadata.json.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import metadata.utils as utils
from metadata.read_metadata import write_metadata_json
from shared.commands import python_module
from shared.media import probe_duration
from shared.srt import parse_srt
from shared.timecodes import format_timestamp, parse_timestamp


MIN_CHAPTERS = 3
MIN_CHAPTER_SECONDS = 10  # YouTube ignores chapters shorter than this
MAX_LLM_RETRIES = 3
_TIMESTAMP_RE = re.compile(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}$")


class InvalidChaptersError(ValueError):
    """The AI's chapters kept failing the checks, so none were saved."""


def format_timestamps(data: Any) -> list[dict[str, str]]:
    """Normalizes raw JSON data from Claude into timestamp entries (not yet validated)."""
    if isinstance(data, dict):
        data = data.get("timestamps", data.get("chapters", []))

    if not isinstance(data, list):
        raise ValueError(f"Expected list of timestamps, got: {type(data)}")

    results: list[dict[str, str]] = []
    for item in data:
        if isinstance(item, dict):
            ts = str(item.get("timestamp") or item.get("time") or "").strip().strip("[]()")
            topic = str(item.get("topic") or item.get("title") or "").strip()
            if ts and topic:
                results.append({"timestamp": ts, "topic": topic})

    if not results:
        raise ValueError("No valid timestamp entries could be parsed from response.")

    # YouTube needs a chapter at 0:00: add the intro Claude left out
    if results[0]["timestamp"] not in ("00:00", "0:00", "00:00:00"):
        results.insert(0, {"timestamp": "00:00", "topic": "Introduction"})
    return results


def validate_timestamps(entries: list[dict[str, str]], duration: float | None) -> tuple[list[dict[str, str]], list[str]]:
    """Checks chapters the way YouTube does. Returns (normalized entries, problems found).

    Rules: valid MM:SS / HH:MM:SS, first chapter at 00:00, strictly ascending, each chapter at
    least 10 s long, no chapter starting past the video's end, and at least 3 chapters.
    """
    problems: list[str] = []
    normalized: list[dict[str, str]] = []
    seconds: list[float] = []
    for entry in entries:
        raw = entry["timestamp"]
        if not _TIMESTAMP_RE.match(raw):
            problems.append(f"'{raw}' is not a valid MM:SS or HH:MM:SS timestamp")
            continue
        parts = [int(p) for p in raw.split(":")]
        if any(p >= 60 for p in parts[1:]):
            problems.append(f"'{raw}' has minutes or seconds of 60 or more")
            continue
        value = parse_timestamp(raw)
        seconds.append(value)
        normalized.append({"timestamp": format_timestamp(value), "topic": entry["topic"]})

    if len(normalized) < MIN_CHAPTERS:
        problems.append(f"only {len(normalized)} usable chapter(s); YouTube needs at least {MIN_CHAPTERS}")
    if seconds and seconds[0] != 0:
        problems.append(f"the first chapter starts at {normalized[0]['timestamp']}, not 00:00")
    for i in range(1, len(seconds)):
        gap = seconds[i] - seconds[i - 1]
        if gap <= 0:
            problems.append(f"{normalized[i]['timestamp']} ({normalized[i]['topic']}) is not after {normalized[i - 1]['timestamp']}")
        elif gap < MIN_CHAPTER_SECONDS:
            problems.append(f"chapter '{normalized[i - 1]['topic']}' at {normalized[i - 1]['timestamp']} is only {gap:.0f}s long (minimum {MIN_CHAPTER_SECONDS}s)")
    if duration:
        for value, entry in zip(seconds, normalized):
            if value >= duration:
                problems.append(f"{entry['timestamp']} ({entry['topic']}) is past the end of the video ({format_timestamp(duration)})")
            elif duration - value < MIN_CHAPTER_SECONDS and value == seconds[-1]:
                problems.append(f"the last chapter at {entry['timestamp']} would be under {MIN_CHAPTER_SECONDS}s long (video ends at {format_timestamp(duration)})")
    return normalized, problems


def video_duration(project_dir: Path, captions_path: Path) -> float | None:
    """The video's length: final.mp4 if it's there, else the end of the last caption."""
    final_mp4 = project_dir / "final.mp4"
    if final_mp4.is_file():
        try:
            return probe_duration(final_mp4)
        except RuntimeError:
            pass
    captions = parse_srt(captions_path)
    return max(end for _, end, _ in captions) if captions else None


def generate_timestamps_for_project(
    target: str | Path | None = None,
    metadata_path: Path | None = None,
    profile: str | None = None,
    save: bool = True,
    captions_path: Path | None = None,
) -> list[dict[str, str]]:
    """Generates timestamps and saves them to metadata.json for the targeted project.

    The chapters are checked (see validate_timestamps); on a failure Claude is asked again, up
    to MAX_LLM_RETRIES more times, and InvalidChaptersError is raised if they still fail.
    """
    target_path = Path(target).expanduser().resolve() if target else Path.cwd()
    project_dir = target_path if target_path.is_dir() else target_path.parent
    save_meta_path = metadata_path or (project_dir / "metadata.json")

    # Chapters must match final.mp4's timeline, so the captions are trimmed.srt (transcribed from
    # final.mp4 if missing). An explicit captions file (e.g. the one the orchestrator found) wins.
    if captions_path is not None and Path(captions_path).is_file():
        captions_path = Path(captions_path)
    elif target_path.is_file() and target_path.suffix.lower() == ".srt":
        captions_path = target_path
    else:
        captions_path = project_dir / "trimmed.srt"
        if not captions_path.is_file():
            final_mp4 = project_dir / "final.mp4"
            if not final_mp4.is_file():
                raise FileNotFoundError(f"Neither 'trimmed.srt' nor 'final.mp4' found in {project_dir}")

            print("⚡ Transcribing final.mp4 to generate trimmed.srt...")
            subprocess.run(
                python_module("video_editing.transcribe_cloud", str(final_mp4), "--output", str(captions_path)),
                check=True,
            )

    title = utils.load_metadata_json(save_meta_path).get("title") or project_dir.name.replace("-", " ").replace("_", " ").title()
    inputs = utils.load_project_inputs(captions_path, save_meta_path, captions_path=captions_path)
    duration = video_duration(project_dir, captions_path)

    print("🤖 Generating timestamps with Claude via BrowserLLM...")
    feedback = None
    problems: list[str] = []
    for attempt in range(MAX_LLM_RETRIES + 1):
        parsed_json = utils.ask_claude_json(
            "generate_timestamps.md", profile, feedback=feedback, title=title, transcript=inputs.transcript
        )
        try:
            timestamps, problems = validate_timestamps(format_timestamps(parsed_json), duration)
        except ValueError as e:
            timestamps, problems = [], [str(e)]
        if not problems:
            break
        if attempt < MAX_LLM_RETRIES:
            print(f"⚠️  Chapters failed checks ({'; '.join(problems)}). Asking again ({attempt + 1}/{MAX_LLM_RETRIES})...")
            feedback = (
                "Your previous chapter list was rejected for these problems:\n- "
                + "\n- ".join(problems)
                + "\nReturn a corrected chapter list in the same JSON format."
            )
    else:
        raise InvalidChaptersError(
            f"Claude's chapters still failed after {MAX_LLM_RETRIES} retries, so none were saved:\n  - "
            + "\n  - ".join(problems)
        )

    metadata = utils.load_metadata_json(save_meta_path)
    metadata["timestamps"] = timestamps
    if save:
        write_metadata_json(save_meta_path, metadata)

    return timestamps


def main():
    parser = argparse.ArgumentParser(
        description="Generate video topics and timestamps from phrase-level .srt captions and update metadata.json."
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=None,
        help="Path to the .srt captions file, final video file (.mp4), or project folder (default: current directory).",
    )
    parser.add_argument(
        "--metadata", "-m",
        default=None,
        help="Path to metadata.json (default: metadata.json in the project folder).",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="BrowserLLM browser profile to use (default: BrowserLLM's default).",
    )

    args = parser.parse_args()

    try:
        custom_meta = Path(args.metadata).resolve() if args.metadata else None
        timestamps = generate_timestamps_for_project(args.target, metadata_path=custom_meta, profile=args.profile)

        print("\n✅ Generated Timestamps:")
        for item in timestamps:
            print(f"  {item['timestamp']:<8} {item['topic']}")
        print(f"\n💾 Saved {len(timestamps)} timestamps to metadata.json")
    except Exception as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
