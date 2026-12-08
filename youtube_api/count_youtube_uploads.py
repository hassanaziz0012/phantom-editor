#!/usr/bin/env python3
"""
YouTube Uploads Counter
========================
Calculates the number of videos uploaded on a YouTube channel over today,
last 7 days, last 14 days, and last 30 days. Displays results in a beautiful
ASCII table format.
"""

import argparse
import os
import sys
from datetime import datetime, timedelta


from shared import colors
from youtube_api.fetch_videos import load_channel_videos
from youtube_api.utils import is_short, parse_iso8601_duration


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Count YouTube channel video uploads for today, last 7 days, last 14 days, and last 30 days."
    )
    parser.add_argument(
        "channel",
        nargs="?",
        default=None,
        help="YouTube channel ID, URL, or handle (@channel). Falls back to YOUTUBE_CHANNEL_ID in .env."
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Force a fresh fetch from the YouTube API, bypassing and updating the local JSON cache."
    )
    return parser.parse_args()


def main() -> None:
    # 1. Initialize environment & determine color support
    args = parse_args()
    
    # shared.colors is already empty when output isn't a terminal
    c_header = colors.MAGENTA
    c_blue = colors.BLUE
    c_green = colors.GREEN
    c_cyan = colors.CYAN
    c_yellow = colors.YELLOW
    c_bold = colors.BOLD
    c_reset = colors.RESET

    # 2. Resolve the channel and fetch its videos using the cached fetcher
    print(f"{c_blue}Fetching upload statistics for channel: {c_bold}{args.channel or os.getenv('YOUTUBE_CHANNEL_ID')}{c_reset}...")
    try:
        videos, _, _ = load_channel_videos(args.channel, fresh=args.fresh)
    except RuntimeError as e:
        print(f"{c_bold}{colors.MAGENTA}Error:{c_reset} {e}", file=sys.stderr)
        sys.exit(1)

    channel_title = videos[0].channel_title if videos else (args.channel or "your channel")

    # 4. Count uploads per period, in the user's local timezone
    local_now = datetime.now().astimezone()
    local_tz = local_now.tzinfo
    today_date = local_now.date()

    # (label, days covered); "Today" covers 1 day
    periods = [("Today", 1), ("Last 7 Days", 7), ("Last 14 Days", 14), ("Last 30 Days", 30)]
    counts = {days: {"videos": 0, "shorts": 0} for _, days in periods}

    max_days = max(days for _, days in periods)
    for v in videos:
        diff_days = (today_date - v.published_at.astimezone(local_tz).date()).days
        if diff_days < 0:
            # Skip videos published in the future
            continue
        if diff_days >= max_days:
            # Outside every period: no need to ask YouTube whether an old video is a Short
            continue
        kind = "shorts" if is_short(parse_iso8601_duration(v.duration), v.video_id) else "videos"
        for _, days in periods:
            if diff_days < days:
                counts[days][kind] += 1

    today_str = today_date.strftime("%Y-%m-%d")

    def date_range(days: int) -> str:
        if days == 1:
            return today_str
        return f"{(today_date - timedelta(days=days - 1)).strftime('%Y-%m-%d')} to {today_str}"

    # 5. Display statistics in a premium ASCII table format
    # Column sizes (excluding spaces around content):
    # Col 1: Period (16 chars)
    # Col 2: Videos (10 chars)
    # Col 3: Shorts (10 chars)
    # Col 4: Total (10 chars)
    # Col 5: Date Range (24 chars)
    
    border_top    = f"{c_bold}{c_header}┌" + "─" * 84 + f"┐{c_reset}"
    border_middle = f"{c_bold}{c_header}├" + "─" * 18 + "┬" + "─" * 12 + "┬" + "─" * 12 + "┬" + "─" * 12 + "┬" + "─" * 26 + f"┤{c_reset}"
    border_data   = f"{c_bold}{c_header}├" + "─" * 18 + "┼" + "─" * 12 + "┼" + "─" * 12 + "┼" + "─" * 12 + "┼" + "─" * 26 + f"┤{c_reset}"
    border_bottom = f"{c_bold}{c_header}└" + "─" * 18 + "┴" + "─" * 12 + "┴" + "─" * 12 + "┴" + "─" * 12 + "┴" + "─" * 26 + f"┘{c_reset}"

    print()
    print(border_top)
    title_str = f"YOUTUBE UPLOAD STATISTICS - {channel_title}"
    # Truncate if it's too long to fit centered in 82 characters
    if len(title_str) > 80:
        title_str = title_str[:77] + "..."
    centered_title = title_str.center(82)
    print(f"{c_bold}{c_header}│{c_reset} {c_bold}{c_yellow}{centered_title}{c_reset} {c_bold}{c_header}│{c_reset}")
    print(border_middle)
    
    # Header Row
    h_col1 = f"{'Period':<16}"
    h_col2 = f"{'Videos':>10}"
    h_col3 = f"{'Shorts':>10}"
    h_col4 = f"{'Total':>10}"
    h_col5 = f"{'Date Range (Local)':<24}"
    print(f"{c_bold}{c_header}│{c_reset} {c_bold}{c_blue}{h_col1}{c_reset} {c_bold}{c_header}│{c_reset} {c_bold}{c_blue}{h_col2}{c_reset} {c_bold}{c_header}│{c_reset} {c_bold}{c_blue}{h_col3}{c_reset} {c_bold}{c_header}│{c_reset} {c_bold}{c_blue}{h_col4}{c_reset} {c_bold}{c_header}│{c_reset} {c_bold}{c_blue}{h_col5}{c_reset} {c_bold}{c_header}│{c_reset}")
    print(border_data)

    # Data Rows function to prevent color formatting string length distortion
    def format_row(period: str, videos: int, shorts: int, total: int, date_range: str) -> str:
        p_part = f"{c_bold}{c_cyan}{period:<16}{c_reset}"
        v_part = f"{c_bold}{c_green}{videos:>10,}{c_reset}"
        s_part = f"{c_bold}{c_green}{shorts:>10,}{c_reset}"
        t_part = f"{c_bold}{c_green}{total:>10,}{c_reset}"
        d_part = f"{date_range:<24}"
        return f"{c_bold}{c_header}│{c_reset} {p_part} {c_bold}{c_header}│{c_reset} {v_part} {c_bold}{c_header}│{c_reset} {s_part} {c_bold}{c_header}│{c_reset} {t_part} {c_bold}{c_header}│{c_reset} {d_part} {c_bold}{c_header}│{c_reset}"

    for label, days in periods:
        n = counts[days]
        print(format_row(label, n["videos"], n["shorts"], n["videos"] + n["shorts"], date_range(days)))
    
    print(border_bottom)
    print()


if __name__ == "__main__":
    main()
