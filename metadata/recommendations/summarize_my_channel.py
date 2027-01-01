#!/usr/bin/env python3
"""
Summarize & Categorize YouTube Channel Videos
=============================================
Fetches all videos from your YouTube channel, downloads audio via yt-dlp to a
temporary location, transcribes using Groq Cloud Whisper API, generates AI video
summaries and categorizes videos with ChatGPT via BrowserLLM, and persists results into my_videos.json.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

from agentic.ask_browserllm import BrowserLLMUsageLimitError, ask_browserllm, load_prompt, parse_json_response
from agentic.logging_setup import configure_logging
from shared.jsonio import read_json, write_json_atomic
from shared.paths import REPO_ROOT
from ideas.summarize_video import download_youtube_audio, load_summary_cache, save_summary_cache
from video_editing.transcribe_cloud import transcribe_video_cloud
from video_editing.utils import parse_srt_to_text
from youtube_api.fetch_videos import load_channel_videos
from youtube_api.models import Video


logger = logging.getLogger("phantom.metadata.summarize_channel")

DEFAULT_OUTPUT_PATH = REPO_ROOT / "metadata" / "recommendations" / "my_videos.json"


def generate_video_ai_summary(transcript_text: str) -> str:
    """Generates a concise 2-3 sentence AI summary using ChatGPT via BrowserLLM."""
    logger.info("Generating AI summary with ChatGPT via BrowserLLM...")
    prompt = load_prompt("generate_video_description.md", transcript=transcript_text)
    raw_response = ask_browserllm(prompt, provider="chatgpt", output_json=True)

    raw_str = str(raw_response).strip()
    print(f"\n[BrowserLLM Response]:\n{raw_str}\n", flush=True)

    if "FATAL ERROR" in raw_str or "hard rate limit reached" in raw_str.lower():
        raise RuntimeError(f"FATAL ERROR: ChatGPT hard rate limit reached: {raw_str}")

    try:
        parsed = parse_json_response(raw_str)
    except Exception as e:
        logger.error("ChatGPT response is not valid JSON. Response snippet: %r", raw_str[:200])
        raise ValueError(f"Failed to parse valid JSON from ChatGPT response: {e}") from e

    summary = ""
    if isinstance(parsed, dict):
        summary = str(parsed.get("description") or parsed.get("summary") or parsed.get("text") or "").strip()
    elif isinstance(parsed, str):
        summary = parsed.strip()

    if not summary:
        raise ValueError(f"Parsed JSON did not contain a valid summary/description string: {parsed}")

    return summary


def summarize_single_video(video: Video) -> str:
    """Downloads audio, transcribes with Groq, and generates AI summary for a video.

    The transcript is kept in ~/.cache/phantom/summaries (shared with `ideas summarize`), so a video
    that was transcribed before, or whose summary has to be redone, isn't downloaded again.
    """
    cache = load_summary_cache(video.video_id)
    transcript_text = cache.get("transcript") or ""
    if not transcript_text:
        with tempfile.TemporaryDirectory(prefix=f"phantom_summary_{video.video_id}_") as temp_dir:
            temp_path = Path(temp_dir)

            # 1. Download audio
            audio_file, _ = download_youtube_audio(video.url, temp_path)

            # 2. Transcribe via Groq Cloud Whisper
            srt_file = temp_path / f"{video.video_id}.srt"
            transcribe_video_cloud(input_path=str(audio_file), output_srt_path=str(srt_file))

            # 3. Parse transcript to plain text
            transcript_text = parse_srt_to_text(srt_file)
        if not transcript_text:
            raise ValueError("Transcript is empty.")
        save_summary_cache(video.video_id, {**cache, "transcript": transcript_text, "title": video.title})

    # 4. Generate AI summary with ChatGPT
    return generate_video_ai_summary(transcript_text)


def categorize_video(title: str, ai_summary: str, existing_categories: Union[Set[str], List[str]]) -> str:
    """Categorizes a video using ChatGPT via BrowserLLM based on its title and AI summary."""
    logger.info("Categorizing video '%s' with ChatGPT via BrowserLLM...", title)
    categories_list = sorted(list(set(existing_categories)))
    video_payload = {
        "title": title,
        "ai_summary": ai_summary,
    }

    categories_json = json.dumps(categories_list, indent=2, ensure_ascii=False)
    video_json = json.dumps(video_payload, indent=2, ensure_ascii=False)

    prompt = load_prompt(
        "categorize_video.md",
        EXISTING_CATEGORIES_JSON_ARRAY=categories_json,
        VIDEO_OBJECT_JSON=video_json,
    )
    raw_response = ask_browserllm(prompt, provider="chatgpt", output_json=True)

    raw_str = str(raw_response).strip()
    print(f"\n[BrowserLLM Categorization Response]:\n{raw_str}\n", flush=True)

    if "FATAL ERROR" in raw_str or "hard rate limit reached" in raw_str.lower():
        raise RuntimeError(f"FATAL ERROR: ChatGPT hard rate limit reached: {raw_str}")

    try:
        parsed = parse_json_response(raw_str)
    except Exception as e:
        logger.error("ChatGPT category response is not valid JSON. Response snippet: %r", raw_str[:200])
        raise ValueError(f"Failed to parse valid JSON from ChatGPT response: {e}") from e

    category = ""
    if isinstance(parsed, dict):
        category = str(parsed.get("category") or "").strip()
        is_new = parsed.get("is_new_category", False)
        reasoning = parsed.get("reasoning", "")
        logger.info("Assigned category '%s' (is_new=%s, reasoning=%s)", category, is_new, reasoning)
    elif isinstance(parsed, str):
        category = parsed.strip()

    if not category:
        raise ValueError(f"Parsed JSON did not contain a valid category string: {parsed}")

    # Normalize category casing if it matches an existing category case-insensitively
    existing_map = {c.lower(): c for c in existing_categories}
    if category.lower() in existing_map:
        category = existing_map[category.lower()]

    return category


def load_existing_videos(json_path: Path) -> List[Dict[str, Any]]:
    """Loads existing video records from my_videos.json ([] if it doesn't exist yet).

    Raises ValueError for a damaged file instead of returning []: an empty list would make the
    caller re-summarize every video with paid AI calls and overwrite the file.
    """
    data = read_json(json_path, default=[])
    if not isinstance(data, list):
        raise ValueError(f"{json_path} must contain a JSON list of videos; fix or restore it.")
    return data


def save_videos(json_path: Path, videos_data: List[Dict[str, Any]]) -> None:
    """Saves video records to the specified JSON file atomically."""
    write_json_atomic(json_path, videos_data)


def summarize_channel(
    channel: Optional[str] = None,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    limit: Optional[int] = None,
    fresh: bool = False,
    force: bool = False,
    reverse: bool = False,
) -> List[Dict[str, Any]]:
    """Fetches channel videos, downloads audio, transcribes, and summarizes with ChatGPT."""
    videos, channel_id, _ = load_channel_videos(channel, fresh=fresh, quiet=False)
    logger.info("Resolved channel ID: %s", channel_id)
    logger.info("Total videos retrieved from channel: %d", len(videos))

    if reverse:
        videos.reverse()

    # The list is always complete before --limit, so what it lacks was deleted or made private.
    # Another channel's list says nothing about the videos of yours that are saved.
    on_channel = {v.video_id for v in videos} if videos and channel is None else None

    if limit is not None and limit > 0:
        videos = videos[:limit]

    # Load existing records
    existing_records = load_existing_videos(output_path)
    records_by_id: Dict[str, Dict[str, Any]] = {
        r["video_id"]: r for r in existing_records if "video_id" in r
    }
    existing_categories: Set[str] = {
        r["category"] for r in existing_records if r.get("category")
    }

    results: List[Dict[str, Any]] = []

    def save_all() -> None:
        """Channel videos in channel order, then any other cached entries, without videos that left the channel."""
        ordered = [records_by_id[v.video_id] for v in videos if v.video_id in records_by_id]
        in_order = {r["video_id"] for r in ordered}
        ordered += [r for r in existing_records if r.get("video_id") in records_by_id and r["video_id"] not in in_order
                    and (on_channel is None or r["video_id"] in on_channel)]
        save_videos(output_path, ordered)
        logger.info("Saved %d video record(s) to %s", len(ordered), output_path)

    # Saved once, in `finally`, so finished work survives an error or Ctrl-C and stat refreshes aren't lost
    try:
        for idx, v in enumerate(videos, start=1):
            existing = records_by_id.get(v.video_id)
            if existing and existing.get("ai_summary") and existing.get("category") and not force:
                logger.info("[%d/%d] Skipping '%s' (%s) - already summarized and categorized.", idx, len(videos), v.title, v.video_id)
                existing["views"] = v.view_count
                existing["likes"] = v.like_count
                existing["title"] = v.title
                results.append(existing)
                continue

            if v.live_broadcast in ("live", "upcoming"):
                logger.info("[%d/%d] Skipping '%s' (%s) - live stream that hasn't finished.", idx, len(videos), v.title, v.video_id)
                continue

            logger.info("[%d/%d] Processing video: '%s' (%s)...", idx, len(videos), v.title, v.video_id)
            try:
                if existing and existing.get("ai_summary") and not force:
                    ai_summary = existing["ai_summary"]
                else:
                    ai_summary = summarize_single_video(v)

                category = categorize_video(
                    title=v.title,
                    ai_summary=ai_summary,
                    existing_categories=existing_categories,
                )
                existing_categories.add(category)

                pub_date = (
                    v.published_at.strftime("%Y-%m-%d")
                    if hasattr(v.published_at, "strftime")
                    else str(v.published_at)
                )
                record = {
                    "video_id": v.video_id,
                    "title": v.title,
                    "publish_date": pub_date,
                    "views": v.view_count,
                    "likes": v.like_count,
                    "url": v.url,
                    "category": category,
                    "ai_summary": ai_summary,
                }
                records_by_id[v.video_id] = record
                results.append(record)
                logger.info("Summarized and categorized '%s'.", v.title)

            except BrowserLLMUsageLimitError as e:
                # Every remaining video would hit the same wall, after a wasted download and transcription
                logger.critical("Stopping: ChatGPT usage limit reached (finished work is saved). %s", e)
                raise
            except Exception as e:
                logger.error("Failed to process '%s' (%s): %s", v.title, v.video_id, e)
                err_msg = str(e).lower()
                if "fatal error" in err_msg or "rate limit" in err_msg:
                    logger.critical("Halting channel summarization due to fatal rate limit / error: %s", e)
                    raise
                if existing:
                    results.append(existing)
    finally:
        if records_by_id:
            save_all()

    logger.info("Channel summarization completed. Total records saved: %d", len(results))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download, transcribe with Groq Whisper, and summarize/categorize YouTube channel videos using ChatGPT via BrowserLLM."
    )
    parser.add_argument(
        "channel", nargs="?",
        help="YouTube channel ID, handle (@channel), or custom URL (default: YOUTUBE_CHANNEL_ID in .env).",
    )
    parser.add_argument(
        "--output", "-o", default=str(DEFAULT_OUTPUT_PATH),
        help=f"Path to save output JSON (default: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument("--limit", "-l", type=int, help="Maximum number of videos to process.")
    parser.add_argument(
        "--force", "-f", action="store_true", help="Force re-summarization of videos that already have an ai_summary.",
    )
    parser.add_argument(
        "--fresh", action="store_true", help="Force fresh video list fetch from YouTube API, bypassing local cache.",
    )
    parser.add_argument("--reverse", action="store_true", help="Process oldest videos first (default is newest first).")

    args = parser.parse_args()
    configure_logging()

    try:
        summarize_channel(
            channel=args.channel,
            output_path=Path(args.output).resolve(),
            limit=args.limit,
            fresh=args.fresh,
            force=args.force,
            reverse=args.reverse,
        )
    except Exception as e:
        logger.error("Channel summarization pipeline failed: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    from shared.groq_keys import add_vault_keys

    add_vault_keys()
    main()
