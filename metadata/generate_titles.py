#!/usr/bin/env python3
"""
YouTube Video Title Generator
=============================
Reads a project's phrase-level `trimmed.srt` captions, asks Claude (via BrowserLLM) to
extract the video's key facts and generate scored title candidates, then saves:
- the full JSON response to `titles.json` in the project folder
- the ranked top titles (with scores) to the `titles` list in `metadata.json`
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import metadata.utils as utils
from metadata.read_metadata import write_metadata_json
from shared.jsonio import write_json_atomic

TRAFFIC_GOALS = ("search", "browse", "both")
CHANNEL_SIZES = ("small", "mid", "large")
MAX_TITLE_CHARS = 100  # YouTube rejects longer titles


def format_titles(data: Any) -> list[dict[str, Any]]:
    """Normalizes the ranked `top` list from Claude's response into metadata.json entries."""
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object with a 'top' list, got: {type(data)}")

    top = data.get("top")
    if not isinstance(top, list):
        raise ValueError("Response has no 'top' list of titles.")

    results: list[dict[str, Any]] = []
    too_long = 0
    for item in top:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        if len(title) > MAX_TITLE_CHARS:
            too_long += 1
            continue
        results.append(
            {
                "rank": item.get("rank"),
                "title": title,
                "archetype": item.get("archetype"),
                "traffic": item.get("traffic"),
                "char_count": len(title),
                "scores": item.get("scores") or {},
                "total": item.get("total"),
                "payoff_timestamp": item.get("payoff_timestamp"),
                "why": item.get("why"),
                "thumbnail_text": item.get("thumbnail_text"),
            }
        )

    if too_long:
        print(f"⚠️  Dropped {too_long} generated title(s) longer than {MAX_TITLE_CHARS} characters.")
    if not results:
        raise ValueError("No valid titles could be parsed from response.")

    # Claude's own rank/total can disagree or be missing: re-rank by total, keeping order for ties
    results.sort(key=lambda t: t["total"] if isinstance(t["total"], (int, float)) else -1, reverse=True)
    for rank, entry in enumerate(results, start=1):
        entry["rank"] = rank

    return results


def generate_titles_for_project(
    target: str | Path | None = None,
    metadata_path: Path | None = None,
    traffic_goal: str = "both",
    channel_size: str = "small",
    thumbnail_concept: str = "none yet",
    profile: str | None = None,
    save: bool = True,
) -> list[dict[str, Any]]:
    """Generates title candidates, writes titles.json, and saves the ranked list to metadata.json."""
    inputs = utils.load_project_inputs(target, metadata_path)

    print("🤖 Generating video titles with Claude via BrowserLLM...")
    parsed_json = utils.ask_claude_json(
        "generate_video_titles.md",
        profile,
        traffic_goal=traffic_goal,
        channel_size=channel_size,
        thumbnail_concept=thumbnail_concept,
        title=inputs.title,
        transcript=inputs.transcript,
    )
    titles = format_titles(parsed_json)

    # The full response (extracted facts, all 25 titles, flags) is long, so it lives in titles.json
    # (written only when saving, like metadata.json)
    metadata = utils.load_metadata_json(inputs.metadata_path)
    metadata["titles"] = titles
    if save:
        write_json_atomic(inputs.project_dir / "titles.json", parsed_json, indent=4)
        write_metadata_json(inputs.metadata_path, metadata)

    return titles


def main():
    parser = argparse.ArgumentParser(
        description="Generate scored video title ideas from trimmed.srt captions using Claude and update metadata.json."
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=None,
        help="Path to the project folder, .srt captions file, or video file (default: current directory).",
    )
    parser.add_argument(
        "--metadata", "-m",
        default=None,
        help="Path to metadata.json (default: metadata.json in the project folder).",
    )
    parser.add_argument(
        "--traffic",
        choices=TRAFFIC_GOALS,
        default="both",
        help="Traffic goal: search keywords, browse/home-feed emotion, or both (default: both).",
    )
    parser.add_argument(
        "--channel-size",
        choices=CHANNEL_SIZES,
        default="small",
        help="Channel size; smaller channels get more concrete titles (default: small).",
    )
    parser.add_argument(
        "--thumbnail",
        default="none yet",
        help="Thumbnail concept/text so titles don't repeat it (default: 'none yet').",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="BrowserLLM browser profile to use (default: BrowserLLM's default).",
    )

    args = parser.parse_args()

    try:
        custom_meta = Path(args.metadata).resolve() if args.metadata else None
        titles = generate_titles_for_project(
            args.target,
            metadata_path=custom_meta,
            traffic_goal=args.traffic,
            channel_size=args.channel_size,
            thumbnail_concept=args.thumbnail,
            profile=args.profile,
        )

        print("\n✅ Generated Titles:")
        for item in titles:
            print(f"  {item['rank']}. [{item['total']}/16] {item['title']}  ({item['archetype']})")
            if item.get("thumbnail_text"):
                print(f"       thumbnail: {item['thumbnail_text']}")
        print(f"\n💾 Saved {len(titles)} titles to metadata.json (full response in titles.json)")
    except Exception as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
