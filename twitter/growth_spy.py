"""
Growth spy: study X accounts in your niche from when they were small, and check yourself against the rules.

Reads X through the logged-in Chrome on port 9222 (see browser/cdp.py) and the GraphQL responses the
pages fetch, the same way twitter/feed.py reads the home feed. Output is JSON on stdout or in a file.

Usage:
    phantom research x spy profile <handle> [<handle> ...]                  # followers, join date, bio
    phantom research x spy posts <handle> [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--max 120] [--out f.json]
    phantom research x spy search "<query>" [--max 60] [--latest]             # posts + authors for a query
    phantom research x spy mine [--days 7] [--out f.json]                     # your own recent posts
    phantom research x spy check [--days 7]                                   # score your week against the rules

`posts` searches `from:<handle> since:.. until:..` on the Latest tab, so replies are left out unless
--replies is given. The data lives in data/x/growth-spy/ and the rules in data/x/growth-spy/rules.md.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from browser.cdp import scraper_page
from shared.paths import REPO_ROOT
from twitter.feed import X_TIME_FORMAT, _unwrap, my_handle, parse_tweet, wait_for_x_page

SPY_DIR = REPO_ROOT / "data" / "x" / "growth-spy"


# ── Parsing ───────────────────────────────────────────────────────────────────

def _walk(node, found: list[dict]) -> None:
    """Every organic Tweet result anywhere in a timeline response (ads skipped, reposts kept as reposts)."""
    if isinstance(node, dict):
        if node.get("promotedMetadata"):
            return
        result = (node.get("tweet_results") or {}).get("result") if "tweet_results" in node else None
        if result:
            tweet = _unwrap(result)
            if tweet:
                found.append(tweet)
            return
        for value in node.values():
            _walk(value, found)
    elif isinstance(node, list):
        for value in node:
            _walk(value, found)


def parse_user(user: dict) -> dict:
    core, legacy = user.get("core") or {}, user.get("legacy") or {}
    created = core.get("created_at") or legacy.get("created_at")
    return {
        "handle": core.get("screen_name") or legacy.get("screen_name"),
        "name": core.get("name") or legacy.get("name"),
        "followers": (user.get("relationship_counts") or {}).get("followers", legacy.get("followers_count")),
        "following": (user.get("relationship_counts") or {}).get("following", legacy.get("friends_count")),
        "posts": (user.get("tweet_counts") or {}).get("tweets", legacy.get("statuses_count")),
        "joined": datetime.strptime(created, X_TIME_FORMAT).date().isoformat() if created else None,
        "bio": (((user.get("profile_bio") or {}).get("description")) or legacy.get("description") or ""),
        "verified": bool(user.get("is_blue_verified")),
    }


def to_post(tweet: dict, now: datetime) -> dict:
    post = parse_tweet(tweet, now)
    legacy = tweet["legacy"]
    post["is_reply"] = bool(legacy.get("in_reply_to_status_id_str"))
    post["is_repost"] = bool(legacy.get("retweeted_status_result"))
    post["chars"] = len(post["text"])
    author = ((tweet.get("core") or {}).get("user_results") or {}).get("result") or {}
    joined = (author.get("core") or {}).get("created_at") or (author.get("legacy") or {}).get("created_at")
    post["author_joined"] = datetime.strptime(joined, X_TIME_FORMAT).date().isoformat() if joined else None
    return post


class RateLimited(Exception):
    """X answered 429. args[0] is the reset time (epoch seconds) when X sent one."""

    def wait_seconds(self) -> float:
        try:
            return max(float(self.args[0]) - datetime.now(timezone.utc).timestamp(), 0) + 20
        except (TypeError, ValueError):
            return 15 * 60


async def with_backoff(make, tries: int = 3):
    """Runs make() again after X's rate limit resets, up to `tries` times."""
    for attempt in range(tries):
        try:
            return await make()
        except RateLimited as e:
            if attempt == tries - 1:
                raise
            wait = e.wait_seconds()
            print(f"rate limited by X, waiting {wait / 60:.0f} min", file=sys.stderr)
            await asyncio.sleep(wait)


# ── Scraping ──────────────────────────────────────────────────────────────────

async def _collect(page, url: str, ops: tuple[str, ...], max_posts: int, max_scrolls: int = 60) -> tuple[dict, list]:
    """Opens url, scrolls, and returns (posts by id, raw user results) from the matching GraphQL responses."""
    now = datetime.now(timezone.utc)
    posts: dict[str, dict] = {}
    users: list[dict] = []
    pending: list[asyncio.Task] = []
    limited: list = []

    async def read(response):
        if response.status == 429:
            limited.append(response.headers.get("x-rate-limit-reset"))
            return
        try:
            data = await response.json()
            if "/UserByScreenName" in response.url:
                users.append(((data.get("data") or {}).get("user") or {}).get("result") or {})
                return
            found: list[dict] = []
            _walk(data, found)
            for tweet in found:
                post = to_post(tweet, now)
                posts[post["id"]] = post
        except Exception as e:
            print(f"warning: skipped a response ({e})", file=sys.stderr)

    def on_response(response):
        if "/graphql/" in response.url and any(op in response.url for op in ops):
            pending.append(asyncio.ensure_future(read(response)))

    page.on("response", on_response)
    try:
        await page.goto(url, wait_until="domcontentloaded")
        await wait_for_x_page(page)
        if max_posts:
            await page.wait_for_timeout(3500)
        else:
            # Profile-only: the page is done once UserByScreenName has come back, so wait for that
            # response instead of a fixed pause (5 s cap, about what the old pause plus a bit allowed)
            for _ in range(50):
                await asyncio.gather(*pending)
                if users or limited:
                    break
                await page.wait_for_timeout(100)
        stalled = 0
        for _ in range(max_scrolls if max_posts else 0):
            if len(posts) >= max_posts:
                break
            before = len(posts)
            await page.mouse.wheel(0, 6000)
            await page.wait_for_timeout(2000)
            await asyncio.gather(*pending)
            stalled = stalled + 1 if len(posts) == before else 0
            if stalled >= 4:
                break
        await asyncio.gather(*pending)
    finally:
        page.remove_listener("response", on_response)
    if limited and not posts and not users:
        raise RateLimited(limited[-1])
    if limited:
        print(f"warning: X rate limited this page; returning {len(posts)} posts, possibly fewer than asked for", file=sys.stderr)
    return posts, users


async def _profiles_on(page, handles: list[str]) -> list[dict]:
    out = []
    for handle in handles:
        handle = handle.lstrip("@")
        try:
            _, users = await _collect(page, f"https://x.com/{handle}", ("/UserByScreenName",), 0)
            out.append(parse_user(users[0]) if users and users[0] else {"handle": handle, "error": "not found"})
        except Exception as e:
            out.append({"handle": handle, "error": str(e)})
        await page.wait_for_timeout(random.randint(300, 800))
    return out


async def profiles(handles: list[str]) -> list[dict]:
    async with scraper_page() as page:
        return await _profiles_on(page, handles)


async def search(query: str, max_posts: int, top: bool = True) -> list[dict]:
    """Posts from an X search, with each author's follower count. Used to find accounts in a niche."""
    params = {"q": query, "src": "typed_query"}
    if not top:
        params["f"] = "live"
    url = "https://x.com/search?" + urllib.parse.urlencode(params)
    async with scraper_page() as page:
        posts, _ = await with_backoff(lambda: _collect(page, url, ("/SearchTimeline",), max_posts, max_scrolls=15))
    return list(posts.values())


async def _search_posts_on(page, handle: str, since: Optional[str], until: Optional[str], max_posts: int,
                           replies: bool = False) -> list[dict]:
    query = f"from:{handle.lstrip('@')}"
    if since:
        query += f" since:{since}"
    if until:
        query += f" until:{until}"
    if not replies:
        query += " -filter:replies"
    url = "https://x.com/search?" + urllib.parse.urlencode({"q": query, "src": "typed_query", "f": "live"})
    posts, _ = await with_backoff(lambda: _collect(page, url, ("/SearchTimeline",), max_posts))
    wanted = handle.lstrip("@").lower()
    kept = [p for p in posts.values() if p["author"].lower() == wanted]
    return sorted(kept, key=lambda p: p["created_at"])


async def search_posts(handle: str, since: Optional[str], until: Optional[str], max_posts: int,
                       replies: bool = False) -> list[dict]:
    async with scraper_page() as page:
        return await _search_posts_on(page, handle, since, until, max_posts, replies)


async def my_profile_and_posts(since: str, max_posts: int, replies: bool) -> tuple[dict, list[dict]]:
    """Your profile and your posts since a date, in one browser connection."""
    handle = my_handle()
    async with scraper_page() as page:
        profile = (await _profiles_on(page, [handle]))[0]
        posts = await _search_posts_on(page, handle, since, None, max_posts, replies)
    return profile, posts


# ── Weekly rule check ─────────────────────────────────────────────────────────
# Measurable versions of the rules in data/x/growth-spy/rules.md. (rule, metric key, target, ">=" or "<=")
RULES = [
    ("R1 Media on most posts", "media_share", 0.6, ">="),
    ("R2 Native video clips per week", "videos", 2, ">="),
    ("R3 X Articles per week", "articles", 1, ">="),
    ("R4 Original posts per week", "originals", 15, ">="),
    ("R6 Reposted winners per week", "reposted_winners", 1, ">="),
    ("R8 External links in post body", "link_share", 0.1, "<="),
    ("R9 Replies per week", "replies", 50, ">="),
    ("R9 Replies that got a like", "reply_hit_rate", 0.3, ">="),
    ("R10 Posts with a concrete number/result", "number_share", 0.3, ">="),
]
NUMBER_RE = re.compile(r"(\$\d|\d+\s?(%|x\b|k\b|K\b|M\b|hours?|days?|min|mins|minutes|followers|users|lines|tokens|views))")


def post_kind(post: dict) -> str:
    if re.fullmatch(r"https://t\.co/\w+", post["text"].strip()):
        return "article"
    if "video" in post["media"]:
        return "video"
    if post["media"]:
        return "image"
    return "text"


def week_metrics(posts: list[dict], history: list[dict]) -> dict:
    """The numbers the rules are checked against. history is earlier posts, to spot reposted winners."""
    originals = [p for p in posts if not p["is_reply"] and not p["is_repost"]]
    replies = [p for p in posts if p["is_reply"]]
    kinds = [post_kind(p) for p in originals]
    n = max(len(originals), 1)
    old_likes = sorted(p["likes"] for p in history if not p["is_reply"]) or [0]
    winner_bar = max(5 * old_likes[len(old_likes) // 2], 5)
    winners = {p["text"].strip()[:80] for p in history if not p["is_reply"] and p["likes"] >= winner_bar}
    top = sorted(originals, key=lambda p: -(p["views"] or 0))[:3]
    return {
        "originals": len(originals),
        "media_share": round(sum(k != "text" for k in kinds) / n, 2),
        "videos": kinds.count("video"),
        "articles": kinds.count("article"),
        "link_share": round(sum(bool(p["links"]) and post_kind(p) != "article" for p in originals) / n, 2),
        "number_share": round(sum(bool(NUMBER_RE.search(p["text"])) for p in originals) / n, 2),
        "replies": len(replies),
        "reply_hit_rate": round(sum(p["likes"] > 0 for p in replies) / max(len(replies), 1), 2),
        "winners_available": len(winners),
        "reposted_winners": sum(p["text"].strip()[:80] in winners for p in originals),
        "median_views": sorted((p["views"] or 0) for p in originals)[len(originals) // 2] if originals else 0,
        "median_likes": sorted(p["likes"] for p in originals)[len(originals) // 2] if originals else 0,
        "top_posts": [{"views": p["views"], "likes": p["likes"], "kind": post_kind(p), "text": p["text"][:140], "url": p["url"]} for p in top],
    }


def scorecard(metrics: dict, profile: dict, prev_followers: Optional[int]) -> str:
    passed = 0
    lines = ["| Rule | This week | Target | |", "|---|---|---|---|"]
    for name, key, target, op in RULES:
        value = metrics[key]
        if key == "reposted_winners" and not metrics["winners_available"]:
            lines.append(f"| {name} | – | {op} {target} | n/a (no winner yet: 5× median likes) |")
            continue
        ok = value >= target if op == ">=" else value <= target
        passed += ok
        lines.append(f"| {name} | {value} | {op} {target} | {'✅' if ok else '❌'} |")
    followers = profile["followers"]
    gained = "" if prev_followers is None or followers is None else f" ({followers - prev_followers:+d} this week)"
    head = [
        f"**Followers:** {followers if followers is not None else 'unknown'}{gained}",
        f"**Measurable rules passed:** {passed}/{len(lines) - 2 - sum('n/a' in l for l in lines)}",
        f"**Originals:** {metrics['originals']}, median {metrics['median_views']} views / {metrics['median_likes']} likes",
        "",
    ]
    tops = ["", "**Top posts:**"] + [f"- {p['views']} views, {p['likes']} likes ({p['kind']}): {p['text']!r} {p['url']}" for p in metrics["top_posts"]]
    return "\n".join(head + lines + tops)


def log_followers(log: Path, today: str, followers: Optional[int]) -> Optional[int]:
    """
    Records today's follower count in the CSV (replacing an earlier run's row for today) and returns the
    count from the latest earlier day to compare against. A missing count (X hid it) is never written.
    """
    rows = log.read_text().splitlines() if log.exists() else []
    header, data = ["date,followers"], [r for r in rows if r and r != "date,followers"]
    prev = None
    for row in data:
        day, _, count = row.partition(",")
        if day < today and count.strip().isdigit():
            prev = int(count)
    if followers is not None:
        data = [r for r in data if not r.startswith(today + ",")] + [f"{today},{followers}"]
    log.write_text("\n".join(header + data) + "\n")
    return prev


def weekly_check(days: int) -> str:
    """Pulls your last `days` days, saves them to weekly/, logs followers, and returns the markdown scorecard."""
    weekly = SPY_DIR / "weekly"
    weekly.mkdir(parents=True, exist_ok=True)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    handle = my_handle()
    profile, posts = asyncio.run(my_profile_and_posts(since, 400, True))
    if "error" in profile:
        raise RuntimeError(f"couldn't read @{handle}: {profile['error']}")

    history: list[dict] = []
    for f in sorted(weekly.glob("*.json")) + [SPY_DIR / "mine-baseline.json"]:
        if f.exists():
            history += [p for p in json.loads(f.read_text()).get("posts", []) if p["created_at"][:10] < since]

    today = datetime.now().date().isoformat()
    (weekly / f"{today}.json").write_text(json.dumps({"profile": profile, "since": since, "posts": posts}, indent=1, ensure_ascii=False))
    prev = log_followers(SPY_DIR / "followers.csv", today, profile["followers"])

    card = scorecard(week_metrics(posts, history), profile, prev)
    (weekly / f"{today}.md").write_text(card + "\n")
    return card


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("profile")
    a.add_argument("handles", nargs="+")
    b = sub.add_parser("posts")
    b.add_argument("handle")
    b.add_argument("--since")
    b.add_argument("--until")
    b.add_argument("--max", type=int, default=120)
    b.add_argument("--replies", action="store_true")
    b.add_argument("--out")
    d = sub.add_parser("search")
    d.add_argument("query")
    d.add_argument("--max", type=int, default=60)
    d.add_argument("--latest", action="store_true")
    d.add_argument("--out")
    e = sub.add_parser("check")
    e.add_argument("--days", type=int, default=7)
    c = sub.add_parser("mine")
    c.add_argument("--days", type=int, default=7)
    c.add_argument("--replies", action="store_true")
    c.add_argument("--out")
    args = parser.parse_args()

    if args.cmd == "check":
        print(weekly_check(args.days))
        return
    if args.cmd == "profile":
        result = asyncio.run(profiles(args.handles))
    elif args.cmd == "posts":
        result = asyncio.run(search_posts(args.handle, args.since, args.until, args.max, args.replies))
    elif args.cmd == "search":
        result = asyncio.run(search(args.query, args.max, top=not args.latest))
    else:
        since = (datetime.now(timezone.utc) - timedelta(days=args.days)).date().isoformat()
        profile, posts = asyncio.run(my_profile_and_posts(since, 200, args.replies))
        result = {"profile": profile, "since": since, "posts": posts}

    text = json.dumps(result, indent=2, ensure_ascii=False)
    out = getattr(args, "out", None)
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text)
        count = len(result["posts"]) if isinstance(result, dict) else len(result)
        print(f"saved {count} items to {out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
