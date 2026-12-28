"""
Reads the channel's numbers from YouTube Studio for app/channel.py and prints one line of JSON:
the parts it got, plus "errors" for the ones it didn't. A number Studio doesn't give stays null.
"""

import json
import sys
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

DAYS = 28
VIDEOS = 30
COMMENTS = 20
LONG_FORM = {"CREATOR_CONTENT_TYPE": ["VIDEO_ON_DEMAND"]}   # like Studio's Videos card and `phantom yt channel-stats`
METRICS = ["VIDEO_THUMBNAIL_IMPRESSIONS", "VIDEO_THUMBNAIL_IMPRESSIONS_VTR", "EXTERNAL_VIEWS", "AVERAGE_WATCH_TIME",
           "EXTERNAL_WATCH_TIME", "SUBSCRIBERS_NET_CHANGE"]


def local_iso(text: Optional[str]) -> Optional[str]:
    """Studio's times come without an offset, in local time."""
    return datetime.fromisoformat(text).astimezone().isoformat(timespec="minutes") if text else None


def _get(row: dict, *names: str):
    return next((row[n] for n in names if row.get(n) is not None), None)


def totals(rows: list[dict]) -> Optional[dict]:
    if not rows:
        return None
    r = rows[0]
    average, watched = _get(r, "average_watch_time_sec"), _get(r, "external_watch_time_sec")
    return {
        "impressions": _get(r, "video_thumbnail_impressions"), "ctr": _get(r, "video_thumbnail_impressions_vtr"),
        "views": _get(r, "external_views"), "avg_view_duration_ms": None if average is None else round(average * 1000),
        "watch_time_hours": None if watched is None else round(watched / 3600, 1), "subscribers": _get(r, "subscribers_net_change"),
    }


def daily(rows: list[dict]) -> list[dict]:
    return [{"date": r["day"], "views": _get(r, "external_views"), "impressions": _get(r, "video_thumbnail_impressions"),
             "ctr": _get(r, "video_thumbnail_impressions_vtr"), "subscribers": _get(r, "subscribers_net_change")} for r in rows]


def videos(listed: list[dict], rows: list[dict]) -> list[dict]:
    stats = {r["video"]: r for r in rows}
    out = []
    for v in listed:
        r = stats.get(v["video_id"], {})
        out.append({
            "video_id": v["video_id"], "title": v["title"], "thumbnail": v.get("thumbnail"),
            "published": local_iso(v["published"]), "scheduled": local_iso(v["scheduled"]), "privacy": v["privacy"],
            "views": v["views"], "ctr": _get(r, "video_thumbnail_impressions_vtr"),
            "impressions": _get(r, "video_thumbnail_impressions"), "avg_view_pct": _get(r, "average_watch_percentage"),
            "likes": v["likes"], "comments": v["comments"],
        })
    return out


def comments(found: list[dict], titles: dict[str, str]) -> list[dict]:
    return [{
        "id": c["comment_id"], "author": c["author"], "text": c["text"], "video_id": c["video_id"],
        "video_title": titles.get(c["video_id"]), "published": c["published"],
        "url": f"https://www.youtube.com/watch?v={c['video_id']}&lc={c['comment_id']}" if c["video_id"] else None,
    } for c in found if not c.get("by_owner")]


def save_thumbs(folder: Path, found: list[dict]) -> None:
    """The page makes no outside requests, so the videos' thumbnails are kept locally."""
    folder.mkdir(parents=True, exist_ok=True)
    for video in found:
        target = folder / f"{video['video_id']}.jpg"
        url = video.pop("thumbnail", None)
        if not url or (target.exists() and datetime.now().timestamp() - target.stat().st_mtime < 86400):
            continue
        try:
            with urllib.request.urlopen(url, timeout=15) as reply:
                data = reply.read(3_000_000)
            part = target.with_suffix(".part")
            part.write_bytes(data)
            part.replace(target)
        except (OSError, ValueError):
            continue


def collect(thumbs: Path) -> dict:
    from youtube_api.studio import analytics, content, next_upload
    from youtube_api.studio.session import Studio

    out: dict = {"errors": {}}

    def part(name: str, read: Callable) -> None:
        try:
            out[name] = read()
        except Exception as e:
            out["errors"][name] = f"{type(e).__name__}: {e}"

    try:
        studio = Studio()
    except Exception as e:
        return {"errors": {"all": f"login: {e}"}}
    today = date.today()
    before = f"{today - timedelta(days=2 * DAYS)}:{today - timedelta(days=DAYS + 1)}"
    part("totals", lambda: totals(analytics.query(studio, [], METRICS, filters=LONG_FORM, period=f"{DAYS}d")))
    part("previous", lambda: totals(analytics.query(studio, [], METRICS, filters=LONG_FORM, period=before)))
    part("daily", lambda: daily(analytics.query(studio, ["DAY"], METRICS, filters=LONG_FORM, period=f"{DAYS}d", limit=None)))

    def read_videos() -> list[dict]:
        listed = content.list_videos(studio, "videos", VIDEOS)
        ids = [v["video_id"] for v in listed]
        rows = analytics.query(studio, ["VIDEO"], METRICS[:2] + ["AVERAGE_WATCH_PERCENTAGE"], videos=ids, period="lifetime", limit=None) if ids else []
        found = videos(listed, rows)
        save_thumbs(thumbs, found)
        return found

    part("videos", read_videos)
    titles = {v["video_id"]: v["title"] for v in out.get("videos") or []}
    part("next_upload", lambda: next_upload.next_upload(studio))
    part("comments", lambda: comments(content.list_comments(studio, unanswered=True, limit=COMMENTS), titles))
    return out


if __name__ == "__main__":
    print(json.dumps(collect(Path(sys.argv[1])), ensure_ascii=False))
