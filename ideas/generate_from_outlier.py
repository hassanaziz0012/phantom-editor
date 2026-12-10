#!/usr/bin/env python3
"""
YouTube Outlier Video Idea Generator
====================================
Accepts a YouTube video URL, fetches video metadata and transcript,
summarizes the video via OpenRouter and Groq Cloud,
gathers the creator's recent channel video titles, constructs a contextual prompt,
queries Claude via BrowserLLM (headful mode), and exports the resulting content ideas
to the Google Sheets Content Calendar.

Usage:
    python -m ideas.generate_from_outlier <video_url_or_id> [options]
    phantom ideas from-outlier <video_url_or_id> [options]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple, Union

from agentic.ask_browserllm import ask_browserllm, load_prompt
from agentic.logging_setup import configure_logging
from ideas.common import (
    Colors,
    export_ideas,
    fence_untrusted,
    fetch_recent_channel_titles,
    fetch_video_metadata,
    parse_ideas_response,
    strip_control_chars,
)
from youtube_api.utils import extract_video_id

logger = logging.getLogger("phantom.ideas.outliers_generator")

PROMPT_NAME = "generate_ideas_from_outliers"


# ── Video Summarization ────────────────────────────────────────────────────────

def get_or_create_summary(
    video_id: str,
    model: Optional[str] = None,
    title: Optional[str] = None,
    fresh: bool = False,
) -> Tuple[str, List[str]]:
    """
    Executes ideas/summarize_video.py to download, transcribe, and summarize
    the video via OpenRouter and Groq Whisper. A video summarized before comes from
    ~/.cache/phantom/summaries unless ``fresh`` is set.

    Returns:
        (summary_text, takeaways_list)
    """
    from ideas.summarize_video import DEFAULT_MODEL, summarize_video

    summary_model = model or DEFAULT_MODEL
    logger.info("Summarizing video %s via OpenRouter (%s)...", video_id, summary_model)
    summary_obj, _ = summarize_video(video_id, model=summary_model, title=title, fresh=fresh)

    return summary_obj.summary, summary_obj.takeaways


# ── Prompt Formatting ─────────────────────────────────────────────────────────

def build_outlier_prompt(
    title: str,
    channel_name: str,
    description: str,
    summary: str,
    takeaways: Union[List[str], str],
    recent_videos: Optional[List[str]] = None,
) -> str:
    """
    Fills in the prompt placeholders from agentic/prompts/generate_ideas_from_outliers.md:
    {title}, {channel_name}, {description}, {summary}, {takeaways}, {last_20_videos}.
    """
    if isinstance(takeaways, list):
        formatted_takeaways = "\n".join(f"{i}. {t}" for i, t in enumerate(takeaways, 1))
    else:
        formatted_takeaways = str(takeaways).strip() or "No takeaways available."

    formatted_recent = (
        "\n".join(f"{i}. {t}" for i, t in enumerate(recent_videos, 1)) if recent_videos else "No recent video titles available."
    )

    # The description, summary and takeaways come from someone else's video: fenced as untrusted data
    return load_prompt(
        PROMPT_NAME,
        title=title or "Untitled Video",
        channel_name=channel_name or "Unknown Channel",
        description=fence_untrusted(description or "No description provided.", "description"),
        summary=fence_untrusted(summary or "No summary provided.", "summary"),
        takeaways=fence_untrusted(formatted_takeaways, "takeaways"),
        last_20_videos=formatted_recent,
    )


# ── Terminal Display ──────────────────────────────────────────────────────────

def print_terminal_results(
    video_id: str,
    title: str,
    channel_title: str,
    view_count: Optional[int],
    ideas: List[Dict[str, Any]],
    exported: bool = False,
    summary_preview: str = "",
):
    """
    Renders generated video ideas in a styled, readable terminal format.
    """
    c = Colors
    print()
    print(f"{c.BOLD}{c.BRIGHT_MAGENTA}╔══════════════════════════════════════════════════════════════════════════════╗{c.RESET}")
    print(f"{c.BOLD}{c.BRIGHT_MAGENTA}║ YouTube Outlier Idea Generator (Powered by Claude via BrowserLLM)             ║{c.RESET}")
    print(f"{c.BOLD}{c.BRIGHT_MAGENTA}╚══════════════════════════════════════════════════════════════════════════════╝{c.RESET}")
    print(f"  {c.BOLD}Video:{c.RESET}          {c.WHITE}{title}{c.RESET}")
    print(f"  {c.BOLD}Channel:{c.RESET}        {c.BRIGHT_CYAN}{channel_title}{c.RESET}")
    print(f"  {c.BOLD}Video URL:{c.RESET}      {c.BRIGHT_YELLOW}https://youtu.be/{video_id}{c.RESET}")

    status_badges = []
    if view_count:
        status_badges.append(f"{c.CYAN}Views: {view_count:,}{c.RESET}")

    if status_badges:
        print(f"  {c.BOLD}Metrics:{c.RESET}        {' | '.join(status_badges)}")

    if summary_preview:
        short_summary = (summary_preview[:200] + "...") if len(summary_preview) > 200 else summary_preview
        print(f"  {c.BOLD}Summary:{c.RESET}        {c.DIM}{short_summary}{c.RESET}")

    print(f"{c.GRAY}{'─' * 78}{c.RESET}\n")

    if not ideas:
        print(f"  {c.YELLOW}No content ideas could be extracted from the video.{c.RESET}\n")
        return

    for idx, item in enumerate(ideas, 1):
        idea = strip_control_chars(item.get("idea", "")).strip()
        source = strip_control_chars(item.get("source", "")).strip()
        confidence = str(item.get("confidence_score", "")).strip()
        raw_formats = item.get("best_formats", "")
        if isinstance(raw_formats, list):
            formats_str = ", ".join(raw_formats)
        else:
            formats_str = str(raw_formats).strip()
        formats_str = strip_control_chars(formats_str)

        score_tag = f" {c.GRAY}[Confidence: {c.BRIGHT_GREEN}{confidence}/10{c.GRAY}]{c.RESET}" if confidence else ""
        formats_tag = f" {c.GRAY}[Formats: {c.BRIGHT_BLUE}{formats_str}{c.GRAY}]{c.RESET}" if formats_str else ""
        print(f"  {c.BOLD}{c.BRIGHT_YELLOW}Idea #{idx:<2}{c.RESET}  {c.BOLD}{c.BRIGHT_CYAN}{idea}{c.RESET}{score_tag}{formats_tag}")
        if source:
            print(f"  {c.GRAY}Source Element:{c.RESET}")
            for line in source.split("\n"):
                print(f"    {c.DIM}{c.ITALIC}\"{line.strip()}\"{c.RESET}")
        print(f"  {c.GRAY}{'┄' * 74}{c.RESET}\n")

    print(f"  {c.BOLD}{c.BRIGHT_GREEN}✔ Extracted {len(ideas)} high-value content idea(s).{c.RESET}")
    if exported:
        print(f"  {c.BOLD}{c.BRIGHT_CYAN}✔ Exported {len(ideas)} idea(s) to Google Sheets ('Ideas' tab).{c.RESET}")
    print()


# ── Main Entry Point ───────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Generate content ideas from an outlier YouTube video using BrowserLLM and Claude."
    )
    parser.add_argument(
        "video",
        help="YouTube video URL or 11-character video ID.",
    )
    parser.add_argument(
        "--no-export", "--no-sheet",
        action="store_true",
        dest="no_export",
        help="Skip saving generated ideas to Google Sheets.",
    )
    parser.add_argument(
        "--model", "-m",
        type=str,
        default=None,
        help="OpenRouter model for summarization if summarization is performed.",
    )
    parser.add_argument(
        "--browserllm-profile", "--profile",
        type=str,
        default=None,
        dest="profile",
        help="Browser profile name for browserllm (e.g. cdp, p9222, p9223).",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Ignore the cached transcript and summary of this video and redo them.",
    )
    parser.add_argument(
        "--sheet-id",
        type=str,
        default=None,
        help="Google Sheets ID (defaults to CONTENT_CALENDAR_SHEET_ID in .env).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw JSON instead of formatted terminal output.",
    )
    parser.add_argument(
        "--output", "-O",
        type=str,
        default=None,
        help="Path to file where results should be saved (JSON format).",
    )

    args = parser.parse_args()
    configure_logging(logging.WARNING)

    def fail(message: str) -> None:
        """Report an error as JSON with --json, else as a red message, and exit 1."""
        if args.json:
            print(json.dumps({"error": message}, indent=2))
        else:
            print(f"{Colors.RED}Error:{Colors.RESET} {message}", file=sys.stderr)
        sys.exit(1)

    # 1. Extract Video ID
    try:
        video_id = extract_video_id(args.video)
    except ValueError as e:
        fail(str(e))

    video_url = f"https://www.youtube.com/watch?v={video_id}"

    # 2. Fetch Video Metadata
    if not args.json:
        print(f"{Colors.CYAN}Fetching metadata for video {Colors.BOLD}{video_id}{Colors.RESET}...{Colors.RESET}")

    try:
        meta = fetch_video_metadata(video_id)
    except Exception as e:
        fail(f"Could not fetch video details: {e}")
    title = meta.get("title", "")
    channel_name = meta.get("channel_title", "")
    description = meta.get("description", "")
    view_count = meta.get("view_count")

    if not args.json:
        print(f"  {Colors.GREEN}✓ Title: {title}{Colors.RESET}")
        print(f"  {Colors.GREEN}✓ Channel: {channel_name}{Colors.RESET}")

    # 3. Summarize the video, fetching your channel's last 20 videos meanwhile
    if not args.json:
        print(f"{Colors.CYAN}Summarizing video audio and generating takeaways via OpenRouter...{Colors.RESET}")

    with ThreadPoolExecutor(max_workers=1) as pool:
        titles_future = pool.submit(fetch_recent_channel_titles, limit=20)
        try:
            summary, takeaways = get_or_create_summary(
                video_id=video_id,
                model=args.model,
                title=title,
                fresh=args.fresh,
            )
        except Exception as e:
            fail(f"Summarization failed: {e}")
        recent_videos = titles_future.result()

    if not args.json and recent_videos:
        print(f"  {Colors.GREEN}✓ Loaded {len(recent_videos)} recent channel video titles.{Colors.RESET}")

    # 4. Build the prompt
    prompt_text = build_outlier_prompt(
        title=title,
        channel_name=channel_name,
        description=description,
        summary=summary,
        takeaways=takeaways,
        recent_videos=recent_videos,
    )

    # 5. Query Claude via BrowserLLM
    if not args.json:
        print(f"{Colors.CYAN}Querying Claude via BrowserLLM (headful mode)...{Colors.RESET}")

    try:
        claude_raw_response = ask_browserllm(
            prompt_text,
            profile=args.profile,
            output_json=True,
        )
    except Exception as e:
        fail(f"BrowserLLM query failed: {e}")

    # 6. Parse the generated ideas
    ideas = parse_ideas_response(claude_raw_response)

    # 7. Save the ideas to the Google Sheet
    exported_count = 0
    should_export = not args.no_export

    if should_export and ideas:
        if not args.json:
            print(f"{Colors.CYAN}Exporting {len(ideas)} ideas to Google Sheets...{Colors.RESET}")
        try:
            exported_count = export_ideas(ideas, video_url, "YT Outliers", spreadsheet_id=args.sheet_id)
        except Exception as e:
            logger.error("Failed to export ideas to Google Sheet: %s", e)
            if not args.json:
                print(f"{Colors.RED}Warning: Failed to export ideas to Google Sheet:{Colors.RESET} {e}", file=sys.stderr)

    # 8. Output results
    payload = {
        "video_id": video_id,
        "video_url": video_url,
        "title": title,
        "channel_name": channel_name,
        "summary": summary,
        "takeaways": takeaways,
        "ideas": ideas,
        "exported_to_sheet": bool(exported_count > 0),
        "exported_count": exported_count,
    }

    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            if not args.json:
                print(f"  {Colors.GREEN}Saved results to:{Colors.RESET} {args.output}")
        except Exception as e:
            logger.error("Failed to save output to %s: %s", args.output, e)

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print_terminal_results(
            video_id=video_id,
            title=title,
            channel_title=channel_name,
            view_count=view_count,
            ideas=ideas,
            exported=bool(exported_count > 0),
            summary_preview=summary,
        )


if __name__ == "__main__":
    main()
