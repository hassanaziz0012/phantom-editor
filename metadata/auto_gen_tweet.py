#!/usr/bin/env python3
"""
YouTube Promotional Tweet Template Generator
=============================================
Generates a promotional tweet template (<= 240 chars + {url}) from video captions
using Claude and BrowserLLM, applying anti-AI writing principles, and saves it
to metadata.json as tweetTemplate.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import metadata.utils as utils
from metadata.read_metadata import write_metadata_json

# X counts every URL as this many characters
X_LINK_LENGTH = 23


def format_tweet_template(raw_tweet: str) -> str:
    """Formats the tweet text as a template containing the {url} placeholder."""
    cleaned = raw_tweet.strip().strip('"\'')

    # Strip any {url} the LLM may have included; we re-append it cleanly below
    cleaned = cleaned.replace("{url}", "").strip()

    # X counts every link as 23 characters, whatever its length.
    # Template format: "<text>\n\n{url}", so overhead = 2 newlines + the link
    max_base_len = 280 - X_LINK_LENGTH - 2  # 2 for the "\n\n" separator

    if len(cleaned) > max_base_len:
        # Truncate at the last word boundary to avoid cutting mid-word/mid-sentence
        truncated = cleaned[:max_base_len].rsplit(" ", 1)[0].rstrip()
        cleaned = truncated + "…"

    return f"{cleaned}\n\n{{url}}"


def generate_tweet_for_project(
    target: str | Path | None = None,
    metadata_path: Path | None = None,
    profile: str | None = None,
    save: bool = True,
) -> str:
    """Generates a promotional tweet template and saves it to metadata.json for the project."""
    inputs = utils.load_project_inputs(target, metadata_path)

    print("🤖 Generating promotional tweet template with Claude via BrowserLLM...")
    parsed = utils.ask_claude_json("generate_video_tweet.md", profile, transcript=inputs.transcript)
    if isinstance(parsed, dict):
        tweet_text = str(parsed.get("tweet") or parsed.get("description") or parsed.get("text") or "").strip()
    elif isinstance(parsed, str):
        tweet_text = parsed.strip()
    else:
        raise ValueError(f"Unexpected response format from Claude: {type(parsed)}")

    if not tweet_text:
        raise ValueError(f"Could not extract tweet text from Claude response:\n{parsed}")

    tweet_template = format_tweet_template(tweet_text)

    # Load and update metadata.json
    metadata = utils.load_metadata_json(inputs.metadata_path)

    metadata["tweetTemplate"] = tweet_template
    if save:
        write_metadata_json(inputs.metadata_path, metadata)

    return tweet_template


def main():
    parser = argparse.ArgumentParser(
        description="Generate promotional tweet template from .srt captions using Claude and update metadata.json."
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=None,
        help="Path to .srt captions file, video file, or project folder (default: current directory).",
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
        tweet_template = generate_tweet_for_project(args.target, metadata_path=custom_meta, profile=args.profile)

        print("\n🐦 Generated Tweet Template:")
        print("-" * 50)
        print(tweet_template)
        print("-" * 50)
        print("\n💾 Saved tweet template to metadata.json")
    except Exception as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
