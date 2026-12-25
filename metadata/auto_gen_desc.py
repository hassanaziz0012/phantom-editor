#!/usr/bin/env python3
"""
YouTube Video Description Generator
====================================
Generates a concise 2-3 sentence video description from a phrase-level .srt captions
file using Claude and BrowserLLM, applying anti-AI writing principles, and saves it
to metadata.json.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import metadata.utils as utils
from metadata.read_metadata import write_metadata_json


def generate_description_for_project(
    target: str | Path | None = None,
    metadata_path: Path | None = None,
    profile: str | None = None,
    save: bool = True,
) -> str:
    """Generates a video description and saves it to metadata.json for the project."""
    inputs = utils.load_project_inputs(target, metadata_path)

    print("🤖 Generating video description with Claude via BrowserLLM...")
    parsed = utils.ask_claude_json("generate_video_description.md", profile, transcript=inputs.transcript)
    description = utils.text_reply(parsed, "description", "text", what="description")

    # Load and update metadata.json
    metadata = utils.load_metadata_json(inputs.metadata_path)

    metadata["description"] = description
    if save:
        write_metadata_json(inputs.metadata_path, metadata)

    return description


def run(args: argparse.Namespace) -> None:
    description = generate_description_for_project(args.target, metadata_path=args.metadata, profile=args.profile)

    print("\n📄 Generated Description:")
    print("-" * 50)
    print(description)
    print("-" * 50)
    print("\n💾 Saved description to metadata.json")


def main():
    utils.generator_cli(
        "Generate video description from .srt captions using Claude and update metadata.json.",
        "Path to .srt captions file, video file, or project folder (default: current directory).",
        run,
    )


if __name__ == "__main__":
    main()
