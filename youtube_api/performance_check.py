"""
Early Performance Check
=======================
Once an upload is 48 hours old, compares its click-through rate in its first days with
the channel's long-form CTR over the last 28 days (the Videos card on Studio's Content
tab, see channel_stats.py). A lower CTR means it needs repackaging (a new title and
thumbnail). Average view duration is stored alongside for reference only. Studio's
average isn't watch time divided by views, so the video's figure is Studio's own
since-publish average at check time rather than one computed for the window.

The video's side covers its first WINDOW_DAYS Pacific-time days since publish (the
publish day plus the day after). Both of those days have finished 48 hours after
publish, whatever time the video went out, so every video is judged on the same window.
The video's and the channel's numbers come live from YouTube Studio (over HTTP, in one
batch); the public API only supplies publish times.

Used by `phantom projects status`, which stores each result in the project's
metadata.json under "performanceCheck". Each check also refreshes the channel stats
saved by channel_stats.py.

check_repackaged() then watches videos that need repackaging: once the title or
thumbnail on YouTube no longer matches the project's metadata.json title and local
thumbnail files, the video has been repackaged. YouTube re-encodes thumbnails, so
they're compared by perceptual hash rather than by bytes.
"""

import io
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import UTC, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from PIL import Image


from youtube_api import channel_stats
from youtube_api.studio import video_analytics
from youtube_api.fetch_videos import fetch_video_details
from youtube_api.models import Video
from youtube_api.utils import get_youtube_client, is_short as _is_short, parse_iso8601_duration
from youtube_api.video_info import build_payload, compute_outlier, get_channel_samples, owner_analytics_result

# ── Configuration ─────────────────────────────────────────────────────────────

CHECK_AFTER          = timedelta(hours=48)
WINDOW_DAYS          = 2        # Publish day + the next day, both finished by CHECK_AFTER
THUMBNAIL_MATCH_BITS = 10       # Max differing dHash bits (of 64) for two thumbnails to be the same image

# Studio's daily rows are Pacific-time days
ANALYTICS_TZ = ZoneInfo("America/Los_Angeles")


# ── Window stats ──────────────────────────────────────────────────────────────

def window_stats(published_at: datetime, daily: list[dict]) -> Optional[dict]:
    """
    Impressions, views, and CTR over a video's first WINDOW_DAYS days, or None when
    Studio doesn't have that many finished days yet or holds back a day's impressions or
    CTR. CTR is a percentage, weighted by each day's impressions (None without any).
    """
    publish_day = published_at.astimezone(ANALYTICS_TZ).date().isoformat()
    rows = [d for d in daily if d["day"] >= publish_day][:WINDOW_DAYS]
    if len(rows) < WINDOW_DAYS:
        return None
    # A day without impressions has no CTR; any other missing number is held back, not zero
    if any(r.get("impressions") is None or (r["impressions"] and r.get("ctr") is None) for r in rows):
        return None

    impressions = sum(r["impressions"] for r in rows)
    clicks = sum(r["impressions"] * r["ctr"] / 100 for r in rows if r["impressions"])
    return {
        "impressions": impressions,
        "views": sum(r.get("views") or 0 for r in rows),
        "ctr": round(clicks / impressions * 100, 2) if impressions else None,
        "days": [r["day"] for r in rows],
    }


# ── Check ─────────────────────────────────────────────────────────────────────

def check_videos(video_ids: list[str]) -> dict[str, dict]:
    """
    Run the performance check for each video on your channel. Returns a result per video ID:
      {"status": "waiting", "ready_at": iso}   - under CHECK_AFTER since publish
      {"status": "error", "reason": str}       - couldn't be checked this time (retry later)
      {"status": "error", "reason": str, "permanent": True}
                                               - can never be checked (a Short, deleted/private, not
                                                 on your channel); callers should record it and stop retrying
      {"status": "ok", "result": dict}         - the snapshot to store in metadata.json
    """
    youtube = get_youtube_client()
    videos = {v.video_id: v for v in fetch_video_details(youtube, video_ids)}
    now = datetime.now(UTC)

    results: dict[str, dict] = {}
    ready: list[Video] = []
    for video_id in video_ids:
        video = videos.get(video_id)
        if video is None:
            results[video_id] = {"status": "error", "reason": "Video not found on YouTube (deleted or private).", "permanent": True}
        elif _is_short(parse_iso8601_duration(video.duration), video_id):
            results[video_id] = {"status": "error", "reason": "Shorts aren't checked; the channel stats cover long-form videos.", "permanent": True}
        elif now - video.published_at < CHECK_AFTER:
            results[video_id] = {"status": "waiting", "ready_at": (video.published_at + CHECK_AFTER).isoformat()}
        else:
            ready.append(video)
    if not ready:
        return results

    # Every project is on the same channel, so one Studio session covers them all.
    channel_id = ready[0].channel_id
    for video in ready:
        if video.channel_id != channel_id:
            results[video.video_id] = {"status": "error", "reason": "Video isn't on your channel.", "permanent": True}
    ready = [v for v in ready if v.channel_id == channel_id]

    studio = video_analytics.fetch_studio(channel_id, [v.video_id for v in ready], channel_totals=True)
    if studio is None:
        for video in ready:
            results[video.video_id] = {"status": "error", "reason": "Video isn't on the channel logged into Studio."}
        return results
    channel = channel_stats.record_channel_stats(channel_id, studio["channel"])

    # Only for the stored yt info payload's outlier score
    samples, baseline_cached = get_channel_samples(youtube, channel_id)

    for video in ready:
        analytics = studio["videos"][video.video_id]
        own_window = window_stats(video.published_at, analytics["daily"])
        if own_window is None:
            results[video.video_id] = {"status": "error", "reason": "Studio doesn't have the first days' analytics yet."}
            continue

        if own_window["ctr"] is None or channel.get("ctr") is None:
            # Studio withholds a number sometimes; there's nothing to compare, so try again later
            results[video.video_id] = {"status": "error", "reason": "Studio isn't reporting a CTR for the video or the channel right now."}
            continue

        info = build_payload(
            video,
            compute_outlier(video, samples),
            baseline_cached,
            owner_analytics_result(video, analytics),
        )
        results[video.video_id] = {"status": "ok", "result": {
            "checked_at": now.isoformat(),
            "window_days": WINDOW_DAYS,
            "video": {
                **own_window,
                # For reference: Studio's since-publish average, comparable with the channel's
                "avg_view_duration_since_publish_ms": analytics["totals"].get("avg_view_duration_ms"),
            },
            "channel_28d": channel,
            "needs_repackaging": own_window["ctr"] < channel["ctr"],
            "yt_info": info,
        }}
    return results


# ── Repackaging ───────────────────────────────────────────────────────────────

def thumbnail_hash(image: Image.Image) -> int:
    """64-bit difference hash: survives YouTube's re-encoding and resizing, changes with the image."""
    width, height = image.size
    if abs(width / height - 4 / 3) < 0.01:
        # Lower-quality YouTube thumbnails are 4:3 with black bars around the 16:9 frame
        frame_height = width * 9 // 16
        image = image.crop((0, (height - frame_height) // 2, width, (height + frame_height) // 2))
    pixels = image.convert("L").resize((9, 8), Image.LANCZOS).tobytes()
    bits = (pixels[row * 9 + col] > pixels[row * 9 + col + 1] for row in range(8) for col in range(8))
    return sum(1 << i for i, bit in enumerate(bits) if bit)


def _download_image(url: str) -> Image.Image:
    with urllib.request.urlopen(url, timeout=15) as response:
        return Image.open(io.BytesIO(response.read()))


def _hash_cache_path() -> Path:
    return Path.home() / ".cache" / "phantom" / "thumbnail_hashes.json"


def _local_thumbnail_hashes(paths, cache: dict) -> list[int]:
    """Hashes of the local thumbnails, reusing `cache` entries keyed by (path, mtime_ns, size)."""
    hashes = []
    for path in paths:
        try:
            stat = Path(path).stat()
            key = f"{path}|{stat.st_mtime_ns}|{stat.st_size}"
            if key not in cache:
                cache[key] = thumbnail_hash(Image.open(path))
            hashes.append(cache[key])
        except OSError:
            pass
    return hashes


def _live_thumbnail_hash(url: str):
    """The hash of the live thumbnail, or the OSError that stopped it (returned so a thread pool can carry it)."""
    try:
        return thumbnail_hash(_download_image(url))
    except OSError as e:
        return e


def check_repackaged(projects: dict[str, dict]) -> dict[str, dict]:
    """
    Compare each video's live title and thumbnail with its project's originals. Takes
    {video_id: {"title": metadata.json title, "thumbnails": [local thumbnail paths]}} and
    returns per video ID either {"status": "error", "reason": str} or
      {"status": "ok", "repackaged": bool, "title_changed": bool,
       "thumbnail_changed": bool or None (no local thumbnail to compare), "youtube_title": str}
    """
    videos = {v.video_id: v for v in fetch_video_details(get_youtube_client(), list(projects))}

    try:
        cache = json.loads(_hash_cache_path().read_text())
    except (OSError, ValueError):
        cache = {}
    cache_before = dict(cache)
    local = {
        video_id: _local_thumbnail_hashes(original["thumbnails"], cache)
        for video_id, original in projects.items() if video_id in videos
    }
    if cache != cache_before:
        try:
            _hash_cache_path().parent.mkdir(parents=True, exist_ok=True)
            _hash_cache_path().write_text(json.dumps(cache))
        except OSError:
            pass  # the cache is only a speed-up

    # The live thumbnails are independent downloads, so fetch them side by side
    to_fetch = [video_id for video_id, hashes in local.items() if hashes]
    with ThreadPoolExecutor(max_workers=4) as pool:
        live_hashes = dict(zip(to_fetch, pool.map(_live_thumbnail_hash, (videos[v].thumbnail_url for v in to_fetch))))

    results = {}
    for video_id, original in projects.items():
        video = videos.get(video_id)
        if video is None:
            results[video_id] = {"status": "error", "reason": "Video not found on YouTube."}
            continue

        title_changed = video.title.strip() != (original["title"] or "").strip()
        thumbnail_changed = None
        local_hashes = local[video_id]
        if local_hashes:
            live_hash = live_hashes[video_id]
            if isinstance(live_hash, OSError):
                results[video_id] = {"status": "error", "reason": f"Couldn't download the YouTube thumbnail: {live_hash}"}
                continue
            # Any of the project's thumbnails may be the one that was uploaded
            thumbnail_changed = all(bin(live_hash ^ h).count("1") > THUMBNAIL_MATCH_BITS for h in local_hashes)

        results[video_id] = {
            "status": "ok",
            "repackaged": title_changed or bool(thumbnail_changed),
            "title_changed": title_changed,
            "thumbnail_changed": thumbnail_changed,
            "youtube_title": video.title,
        }
    return results
