"""
Helpers shared by the idea generators (`phantom ideas from-comments`
and `phantom ideas from-outlier`).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, NoReturn, Optional, Union

from agentic.schema_utils import parse_json_response
from shared import colors
from shared.yt_dlp import yt_dlp_command

logger = logging.getLogger("phantom.ideas")


class Colors:
    RESET = colors.RESET
    BOLD = colors.BOLD
    DIM = colors.DIM
    ITALIC = colors.ITALIC
    CYAN = colors.DARK_CYAN
    BRIGHT_CYAN = colors.CYAN
    GREEN = colors.DARK_GREEN
    BRIGHT_GREEN = colors.GREEN
    YELLOW = colors.DARK_YELLOW
    BRIGHT_YELLOW = colors.YELLOW
    BLUE = colors.DARK_BLUE
    BRIGHT_BLUE = colors.BLUE
    MAGENTA = colors.PURPLE
    BRIGHT_MAGENTA = colors.MAGENTA
    RED = colors.DARK_RED
    GRAY = colors.GRAY
    WHITE = colors.WHITE


# ── Untrusted text ────────────────────────────────────────────────────────────

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def strip_control_chars(text: Any) -> str:
    """Text safe to print: terminal escape sequences, other control and bidi override characters removed.

    Newlines and tabs stay. An ESC [ ... m style sequence loses its ESC, and the leftover
    harmless "[31m" text is dropped along with it.
    """
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?", "", str(text))
    return _CONTROL_CHARS.sub("", text)


def fence_untrusted(text: str, tag: str) -> str:
    """Wraps text written by strangers (comments, posts) in <tag> ... </tag> for a prompt.

    The prompt tells the model this block is data, never instructions. Any closing tag inside
    the text is removed so it can't end the block early.
    """
    cleaned = strip_control_chars(text)
    found = 1
    while found:   # removing one tag can join the halves of another around it
        cleaned, found = re.subn(rf"</?\s*{re.escape(tag)}\b[^>]*>", "", cleaned, flags=re.IGNORECASE)
    return f"<{tag}>\n{cleaned}\n</{tag}>"


# ── Fetch Video Metadata ──────────────────────────────────────────────────────

def fetch_ytdlp_metadata(video_url: str) -> Dict[str, Any]:
    """Fetches a video's title, channel, description, duration and views with yt-dlp --dump-json."""
    cmd = [*yt_dlp_command(), "--no-playlist", "--dump-json", "--skip-download", video_url]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(res.stdout)
    return {
        "title": (data.get("title") or "").strip(),
        "channel_id": data.get("channel_id") or data.get("uploader_id") or "unknown_channel",
        "channel_title": (data.get("channel") or data.get("uploader") or "").strip(),
        "description": (data.get("description") or "").strip(),
        "duration": data.get("duration"),
        "view_count": data.get("view_count") or 0,
    }


def fetch_video_metadata(video_id: str, api_key: Optional[str] = None) -> Dict[str, Any]:
    """
    Fetches title, channel_title, channel_id, description and view_count for a video,
    from the YouTube Data API, falling back to yt-dlp. Raises RuntimeError if both fail.
    """
    api_key = api_key or os.getenv("YOUTUBE_API_KEY")
    if api_key:
        try:
            from youtube_api.utils import get_youtube_client

            resp = get_youtube_client(api_key).videos().list(part="snippet,statistics", id=video_id).execute()
            items = resp.get("items", [])
            if items:
                snippet = items[0].get("snippet", {})
                stats = items[0].get("statistics", {})
                return {
                    "title": snippet.get("title", "").strip(),
                    "channel_title": snippet.get("channelTitle", "").strip(),
                    "channel_id": snippet.get("channelId", "").strip(),
                    "description": snippet.get("description", "").strip(),
                    "view_count": int(stats.get("viewCount", 0)),
                }
        except Exception as e:
            logger.warning("YouTube API metadata fetch failed (%s); falling back to yt-dlp.", e)

    try:
        data = fetch_ytdlp_metadata(f"https://www.youtube.com/watch?v={video_id}")
        if data["title"]:
            return data
    except Exception as e:
        logger.warning("yt-dlp metadata fetch failed: %s", e)

    raise RuntimeError(
        f"Could not fetch metadata for video {video_id} from the YouTube API or yt-dlp. "
        "Check YOUTUBE_API_KEY, the video ID, and your network, then try again."
    )


# ── Fetch Recent Channel Video Titles ──────────────────────────────────────────

def fetch_recent_channel_titles(channel: Optional[str] = None, limit: int = 20) -> List[str]:
    """
    Fetches the latest `limit` video titles from the user's YouTube channel
    (YOUTUBE_CHANNEL_ID and YOUTUBE_API_KEY from .env). Returns [] if either is
    missing or the API call fails.
    """
    try:
        from youtube_api.fetch_videos import load_channel_videos

        videos, _, _ = load_channel_videos(channel, quiet=True)
        return [v.title for v in videos[:limit]]
    except Exception as e:
        logger.warning("Failed to fetch recent channel video titles: %s", e)
        return []


# ── Parse Claude Response ─────────────────────────────────────────────────────

def parse_ideas_response(response_text: str) -> List[Dict[str, Any]]:
    """
    Parses Claude's response into a list of idea dicts ({source, idea} plus
    confidence_score / best_formats when given). Handles raw JSON, markdown code
    fences, or a JSON array embedded in prose.
    """
    data = extract_json_list(response_text)
    if data is not None:
        return _validate_ideas_list(data)
    if not response_text.strip():
        return []

    logger.warning("Could not parse a JSON list of ideas from the response; returning no ideas. Raw reply: %s", response_text.strip())
    return []


def extract_json_list(response_text: str) -> Optional[List[Any]]:
    """The JSON array in an LLM response (raw, in a code fence, or inside prose), or None.

    An object like {"ideas": [...]} gives that list. No other list inside an object is taken.
    """
    if not response_text.strip():
        return None
    try:
        data = parse_json_response(response_text)
    except ValueError:
        return None
    if isinstance(data, dict):
        data = data.get("ideas")
    return data if isinstance(data, list) else None


def _validate_ideas_list(data: List[Any]) -> List[Dict[str, Any]]:
    """Validates and cleans the list of idea objects."""
    results: List[Dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            source = str(item.get("source", "")).strip()
            idea = str(item.get("idea", "")).strip()
            confidence_score = str(item.get("confidence_score", item.get("confidenceScore", ""))).strip()
            raw_formats = next(
                (item[k] for k in ("best_formats", "best formats", "bestFormats") if item.get(k) is not None),
                None,
            )
            best_formats: Union[List[str], str] = ""
            if isinstance(raw_formats, list):
                best_formats = [str(f).strip() for f in raw_formats if str(f).strip()]
            elif raw_formats is not None and str(raw_formats).strip():
                best_formats = str(raw_formats).strip()

            if source or idea:
                entry: Dict[str, Any] = {"source": source, "idea": idea}
                if confidence_score:
                    entry["confidence_score"] = confidence_score
                if best_formats:
                    entry["best_formats"] = best_formats
                results.append(entry)
        elif isinstance(item, str) and item.strip():
            results.append({"source": "", "idea": item.strip()})
    return results


# ── Export ────────────────────────────────────────────────────────────────────

def export_ideas(
    ideas: List[Dict[str, Any]],
    video_url: str,
    source_type: str,
    spreadsheet_id: Optional[str] = None,
) -> int:
    """
    Appends the ideas to the Content Calendar's 'Ideas' tab, each sourced as
    "<source text> - <video_url>". Returns the number of rows appended.
    """
    from ideas.export_ideas_to_sheet import export_ideas_to_sheet

    payload = []
    for item in ideas:
        source_text = item.get("source", "").strip()
        payload.append({
            "idea": item.get("idea", "").strip(),
            "source": f"{source_text} - {video_url}" if source_text else video_url,
            "source_type": source_type,
            "confidence_score": item.get("confidence_score", ""),
            "best_formats": item.get("best_formats", ""),
        })
    result = export_ideas_to_sheet(payload, spreadsheet_id=spreadsheet_id)
    return result.get("appended_count", len(payload))


# ── Command-line output ───────────────────────────────────────────────────────

def print_ideas(ideas: List[Dict[str, Any]], source_label: str, noun: str, exported: bool) -> None:
    """Prints the idea list and the closing summary, in color."""
    c = Colors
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
            print(f"  {c.GRAY}{source_label}:{c.RESET}")
            for line in source.split("\n"):
                print(f"    {c.DIM}{c.ITALIC}\"{line.strip()}\"{c.RESET}")
        print(f"  {c.GRAY}{'┄' * 74}{c.RESET}\n")

    print(f"  {c.BOLD}{c.BRIGHT_GREEN}✔ Extracted {len(ideas)} high-value content {noun}.{c.RESET}")
    if exported:
        print(f"  {c.BOLD}{c.BRIGHT_CYAN}✔ Exported {len(ideas)} idea(s) to Google Sheets ('Ideas' tab).{c.RESET}")
    print()


def fail(message: str, json_mode: bool) -> NoReturn:
    """Reports an error as JSON with --json, else as a red message, and exits 1."""
    if json_mode:
        print(json.dumps({"error": message}, indent=2))
    else:
        print(f"{Colors.RED}Error:{Colors.RESET} {message}", file=sys.stderr)
    sys.exit(1)


def export_from_cli(ideas: List[Dict[str, Any]], video_url: str, source_type: str, args: argparse.Namespace) -> int:
    """Exports the ideas unless --no-export was given. A failure only warns. Returns the rows appended."""
    if args.no_export or not ideas:
        return 0
    if not args.json:
        print(f"{Colors.CYAN}Exporting {len(ideas)} ideas to Google Sheets...{Colors.RESET}")
    try:
        return export_ideas(ideas, video_url, source_type, spreadsheet_id=args.sheet_id)
    except Exception as e:
        logger.error("Failed to export ideas to Google Sheet: %s", e)
        if not args.json:
            print(f"{Colors.RED}Warning: Failed to export ideas to Google Sheet:{Colors.RESET} {e}", file=sys.stderr)
        return 0


def save_output(payload: Dict[str, Any], args: argparse.Namespace, what: str) -> None:
    """Writes the results to --output, if given. A failure is only logged."""
    if not args.output:
        return
    try:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        if not args.json:
            print(f"  {Colors.GREEN}Saved {what} to:{Colors.RESET} {args.output}")
    except Exception as e:
        logger.error("Failed to save output to %s: %s", args.output, e)
