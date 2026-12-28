"""
When to upload the next video: has YouTube stopped pushing the last one, and if not, when will it?

The rule: a video is flat once its last 24 hours brought at most FLAT_SHARE of the views of its best
24 hours, and it is at least MIN_AGE_HOURS old. The minimum age matters: a video can go quiet on day
2 and get most of its views on days 3 and 4, so an early quiet spell doesn't mean it's over.

The forecast: the same rule replayed on earlier videos says how long each one's push lasted. The
median of those that outlasted this video's current age is the expected end.

Everything works on hourly public views, which Studio updates live (daily numbers lag by a day or
more). See docs/studio.md for how the numbers below were chosen.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from statistics import median, quantiles
from typing import Optional

from youtube_api.studio import analytics, content, insights
from youtube_api.studio.session import Studio, StudioError

WINDOW_HOURS = 24
FLAT_SHARE = 0.10       # of the video's best 24 hours
FLAT_VIEWS = 3          # this few views in 24 hours is flat whatever the best day was
MIN_AGE_HOURS = 72
HISTORY_VIDEOS = 12     # earlier videos the forecast learns from
MIN_HISTORY = 4         # fewer than this and there's no forecast
RECENT_DAYS = 14        # older videos aren't listed as still running
MIN_COVERAGE = 0.5      # hourly views below this share of the public counter: Studio is behind

Hours = Counter   # views by whole hours since publish


# ── The rule ──────────────────────────────────────────────────────────────────

def window_views(hours: Hours, age: int) -> int:
    """Views in the 24 hours before `age` (hours since publish)."""
    return sum(hours[h] for h in range(age - WINDOW_HOURS, age))


def is_flat(hours: Hours, age: int, best: int) -> bool:
    return age >= MIN_AGE_HOURS and window_views(hours, age) <= max(FLAT_VIEWS, FLAT_SHARE * best)


def best_window(hours: Hours, age: int) -> int:
    return max((window_views(hours, h) for h in range(1, age + 1)), default=0)


def flat_after(hours: Hours, age: int) -> Optional[int]:
    """The first hour since publish at which the video was flat, or None if it hasn't been by `age`."""
    best = 0
    for h in range(1, age + 1):
        best = max(best, window_views(hours, h))
        if is_flat(hours, h, best):
            return h
    return None


def forecast(push_lengths: list[int], age: int) -> Optional[dict]:
    """
    Expected push length in hours for a video still going at `age`, from earlier videos' push
    lengths. Only those that lasted longer than `age` still say anything about it. None without
    enough history, or when this video has already outlasted all of it.
    """
    longer = [n for n in push_lengths if n > age]
    if len(push_lengths) < MIN_HISTORY or not longer:
        return None
    if len(longer) == 1:
        low = high = longer[0]
    else:
        deciles = quantiles(longer, n=10, method="inclusive")
        low, high = deciles[1], deciles[7]
    return {"expected": round(median(longer)), "low": round(low), "high": round(high), "based_on": len(longer)}


def best_slot(ready: datetime, online) -> Optional[datetime]:
    """The hour in the 24 hours from `ready` when most viewers are on YouTube (insights.audience's list)."""
    if not isinstance(online, list) or not online:
        return None
    viewers = {(r["day"], r["hour"]): r["viewers"] for r in online}
    first = ready.replace(minute=0, second=0, microsecond=0)
    if first < ready:
        first += timedelta(hours=1)
    slots = [first + timedelta(hours=i) for i in range(24)]
    return max(slots, key=lambda t: viewers.get((insights.DAYS[t.weekday()], t.hour), 0))


# ── Putting it together ───────────────────────────────────────────────────────

def _age(video: dict, now: datetime) -> int:
    return int((now - datetime.fromisoformat(video["published"])).total_seconds() // 3600)


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.isoformat(timespec="minutes") if t else None


def hourly_views(rows: list[dict], videos: list[dict]) -> dict[str, Hours]:
    """HOUR x VIDEO rows as views by hours since each video's publish time."""
    published = {v["video_id"]: datetime.fromisoformat(v["published"]) for v in videos}
    out = {vid: Counter() for vid in published}
    for r in rows:
        if r["video"] in out:
            since = datetime.fromisoformat(r["hour"]) - published[r["video"]]
            # The hour a video is published in starts before it does; count it as the first hour
            out[r["video"]][max(0, int(since.total_seconds() // 3600))] += r["external_views"] or 0
    return out


def video_state(video: dict, hours: Hours, now: datetime) -> dict:
    age = _age(video, now)
    best, last = best_window(hours, age), window_views(hours, age)
    return {
        "video_id": video["video_id"],
        "title": video["title"],
        "published": video["published"],
        "age_hours": age,
        "views": sum(hours.values()),
        "views_last_24h": last,
        "views_best_24h": best,
        "flat": is_flat(hours, age, best),
    }


def recommend(videos: list[dict], hours: dict[str, Hours], online, now: datetime) -> dict:
    """The recommendation, from public long-form videos (newest first) and their hourly views."""
    latest, earlier = videos[0], videos[1:]
    state = video_state(latest, hours[latest["video_id"]], now)
    age = state["age_hours"]

    history = []
    for v in earlier:
        end = flat_after(hours[v["video_id"]], _age(v, now))
        if end is not None:
            history.append({"video_id": v["video_id"], "title": v["title"], "push_hours": end})
    history = history[:HISTORY_VIDEOS]

    notes, expected = [], None
    counter = latest.get("views") or 0
    if state["views"] < MIN_COVERAGE * counter:
        verdict, ready = "unknown", None
        notes.append(f"Studio's hourly data has {state['views']} of this video's {counter} views, so it's behind. Try again later.")
    elif state["flat"]:
        verdict, ready = "upload_now", now
    else:
        verdict = "wait"
        expected = forecast([h["push_hours"] for h in history], age)
        ready = now + timedelta(hours=expected["expected"] - age) if expected else None
        if not expected:
            notes.append("It has already outlasted your recent videos, so there's no date to predict. Check again daily."
                         if len(history) >= MIN_HISTORY else "Not enough earlier videos to predict a date.")
        if age < MIN_AGE_HOURS:
            notes.append(f"Videos under {MIN_AGE_HOURS} hours old are never called flat: a quiet day 2 can still be followed by a big day 3 or 4.")

    others = [video_state(v, hours[v["video_id"]], now) for v in earlier if _age(v, now) <= RECENT_DAYS * 24]
    published = datetime.fromisoformat(latest["published"])
    return {
        "verdict": verdict,
        "ready_at": _iso(ready),
        "ready_between": [_iso(published + timedelta(hours=expected[k])) for k in ("low", "high")] if expected else None,
        "suggested_slot": _iso(best_slot(ready, online)) if ready else None,
        "last_video": state,
        "still_running": [s for s in others if not s["flat"]],
        "typical_push_hours": round(median(h["push_hours"] for h in history)) if history else None,
        "history": history,
        "notes": notes,
    }


def next_upload(studio: Studio) -> dict:
    """Read Studio and say whether to upload the next long-form video now, or when to."""
    now = datetime.now()
    with ThreadPoolExecutor(max_workers=2) as pool:
        audience = pool.submit(insights.audience, studio)
        # A few extra, for drafts, private and scheduled uploads and videos that are still running
        listed = content.list_videos(studio, "videos", 2 * HISTORY_VIDEOS + 6)
        videos = [v for v in listed if v["privacy"] == "public" and v["published"]
                  and datetime.fromisoformat(v["published"]) <= now]
        videos = sorted(videos, key=lambda v: v["published"], reverse=True)[: HISTORY_VIDEOS + 6]
        if not videos:
            raise StudioError("no public long-form videos on the channel")
        start = videos[-1]["published"][:10]
        rows = analytics.query(studio, ["HOUR", "VIDEO"], ["EXTERNAL_VIEWS"], limit=None,
                               videos=[v["video_id"] for v in videos], period=f"{start}:{date.today()}")
        try:
            online = audience.result()["when_viewers_are_on_youtube"]
        except StudioError:
            online = None   # only refines the hour; the recommendation stands without it
    result = recommend(videos, hourly_views(rows, videos), online, now)
    result["already_scheduled"] = [{"video_id": v["video_id"], "title": v["title"], "scheduled": v["scheduled"]}
                                   for v in listed if v.get("scheduled")]
    return result


def describe(r: dict) -> str:
    """The recommendation as a few lines of text."""
    when = lambda iso: datetime.fromisoformat(iso).strftime("%a %d %b, %H:%M")
    days = lambda hours: f"{hours / 24:.1f} days"
    last = r["last_video"]
    head = {"upload_now": "UPLOAD NOW: your last video has flatlined.",
            "wait": "WAIT: your last video is still getting pushed." if last["views_last_24h"] > FLAT_VIEWS
                    else "WAIT: your last video is quiet, but it's too early to call.",
            "unknown": "CAN'T TELL: the data is incomplete."}[r["verdict"]]
    lines = [head, "",
             f"Last video:  {last['title']}",
             f"             {days(last['age_hours'])} old, {last['views']:,} views. Last 24h: {last['views_last_24h']:,}. Best 24h: {last['views_best_24h']:,}."]
    if r["ready_between"]:
        low, high = r["ready_between"]
        lines.append(f"Flat around: {when(r['ready_at'])} (likely between {when(low)} and {when(high)})")
    if r["suggested_slot"]:
        lines.append(f"Best slot:   {when(r['suggested_slot'])} (when most of your viewers are online)")
    if r["typical_push_hours"]:
        lines.append(f"Usual push:  {days(r['typical_push_hours'])} (your last {len(r['history'])} videos)")
    for s in r["still_running"]:
        lines.append(f"Also running: {s['title']} ({s['views_last_24h']:,} views in the last 24h)")
    for s in r.get("already_scheduled", []):
        lines.append(f"Already scheduled: {s['title']} ({s['scheduled']})")
    lines += [f"Note: {n}" for n in r["notes"]]
    return "\n".join(lines)
