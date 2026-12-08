"""
Reddit scrape server: one long-running process that answers post and feed scrape requests.

`phantom research reddit post` and `phantom research reddit sub` start a new uv -> Python -> Playwright chain
and a new Chrome tab for every call, and that startup now costs more CPU than the scrape itself.
This server starts once, keeps one tab open on reddit.com, and gets each post's or feed's .json
with fetch() inside that tab, so requests share the browser's login and run side by side.

Protocol: one JSON object per line on stdin, one reply per line on stdout, matched by "id".
Requests can run concurrently (up to MAX_CONCURRENT_REQUESTS at once), so replies may come back in a different order.
    {"id": 1, "cmd": "post", "url": "https://www.reddit.com/r/.../comments/...", "max_comments": 10}
    {"id": 2, "cmd": "feed", "subreddit": "forhire", "feed": "new", "limit": 25}
    {"id": 3, "cmd": "info", "ids": ["1x6dqiz", "t3_1x5j7dl", ...]}
    -> {"id": 1, "result": {...same JSON as `phantom research reddit post --json`...}}
    -> {"id": 2, "error": "Reddit returned HTTP 404 for ...: Not Found"}
    -> {"id": 3, "result": {"posts": [{"id", "url", "title", "author", "body", "removed_by_category"}, ...]}}
Post URLs must be full /comments/ permalinks; share links aren't followed.
"info" looks up any number of posts by ID, 100 per request, to check whether they are still up;
posts Reddit no longer knows are left out of its result.
If Reddit blocks .json, every request reads old.reddit.com pages instead (see FETCH_HTML_JS). "info" then
adds "undetectable_removals": ["reddit"], as those pages don't show posts removed by Reddit's own filters.
Logs go to stderr. The server exits once stdin closes and the requests in flight are answered.

Usage:
    phantom research reddit serve [--port 9222] [--headless]
"""

import argparse
import asyncio
import json
import sys
from typing import Any, Dict, Set

from playwright.async_api import async_playwright

from reddit.fetcher import HOME_URL, RedditFetcher, log
from reddit.reddit_json import (
    MAX_INFO_IDS,
    check_post_data,
    collect_feed_items,
    info_item_fields,
    info_url,
    json_url,
    listing_data,
    post_fields,
)
from browser.cdp import CDP_PORT, PROFILE_DIR, get_cdp_browser_context
from reddit.scrape_reddit_post import ScrapedPostData
from reddit.scrape_subreddit import ScrapedSubredditData, SubredditPostItem, parse_subreddit_input

async def scrape_post(fetcher: RedditFetcher, request: Dict[str, Any]) -> Dict[str, Any]:
    url = request["url"]
    if "/comments/" not in url:
        raise RuntimeError(f"Not a Reddit post permalink: {url}")
    data = check_post_data(url, await fetcher.get_json(json_url(url)))
    return ScrapedPostData(**post_fields(url, data, int(request.get("max_comments", 10)))).model_dump()


async def scrape_feed(fetcher: RedditFetcher, request: Dict[str, Any]) -> Dict[str, Any]:
    feed_type = request.get("feed", "best")
    sub_name, feed_url = parse_subreddit_input(request["subreddit"], feed_type)

    async def fetch_listing(url: str) -> Dict[str, Any]:
        return listing_data(url, await fetcher.get_json(url))

    items = await collect_feed_items(fetch_listing, feed_url, int(request.get("limit", 20)))
    return ScrapedSubredditData(
        subreddit=sub_name,
        feed_type=feed_type,
        feed_url=feed_url,
        total_scraped=len(items),
        posts=[SubredditPostItem(**item) for item in items],
    ).model_dump()


async def scrape_info(fetcher: RedditFetcher, request: Dict[str, Any]) -> Dict[str, Any]:
    ids = list(request.get("ids") or [])
    posts = []
    for start in range(0, len(ids), MAX_INFO_IDS):
        url = info_url(ids[start:start + MAX_INFO_IDS])
        listing = listing_data(url, await fetcher.get_json(url))
        posts += [info_item_fields(child["data"]) for child in listing["children"] if child.get("kind") == "t3"]
    if fetcher.json_blocked:
        # old.reddit's /by_id/ still lists posts Reddit's own filters removed, so it can't tell those from posts that are up
        return {"posts": posts, "undetectable_removals": ["reddit"]}
    return {"posts": posts}


HANDLERS = {"post": scrape_post, "feed": scrape_feed, "info": scrape_info}


def reply(message: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


# Requests running at once; the rest wait their turn instead of all hitting Reddit together
MAX_CONCURRENT_REQUESTS = 8


async def handle(fetcher: RedditFetcher, line: str, slots: asyncio.Semaphore) -> None:
    request_id = None
    try:
        request = json.loads(line)
        request_id = request.get("id")
        handler = HANDLERS.get(request.get("cmd"))
        if handler is None:
            raise RuntimeError(f"Unknown cmd {request.get('cmd')!r}; expected one of {sorted(HANDLERS)}")
        async with slots:
            reply({"id": request_id, "result": await handler(fetcher, request)})
    except Exception as e:
        reply({"id": request_id, "error": str(e) or type(e).__name__})


async def serve(port: int, headless: bool) -> None:
    loop = asyncio.get_running_loop()
    stdin = asyncio.StreamReader(limit=16 * 1024 * 1024)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stdin), sys.stdin)

    async with async_playwright() as p:
        context = await get_cdp_browser_context(playwright=p, profile_path=PROFILE_DIR, port=port, headless=headless)
        page = await context.new_page()
        fetcher = RedditFetcher(page)
        try:
            await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=30000)
            log(f"ready (Chrome on port {port})")

            tasks: Set[asyncio.Task] = set()
            slots = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
            while line := await stdin.readline():
                if line.strip():
                    task = asyncio.create_task(handle(fetcher, line.decode(), slots))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
            if tasks:
                await asyncio.gather(*tasks)
        finally:
            await fetcher.close()
            await page.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Answer Reddit post and feed scrape requests sent as JSON lines on stdin.")
    parser.add_argument("--port", type=int, default=CDP_PORT, help=f"Chrome DevTools Protocol port (default: {CDP_PORT})")
    parser.add_argument("--headless", action="store_true", help="Start Chrome headless if it isn't running yet")
    args = parser.parse_args()
    asyncio.run(serve(args.port, args.headless))


if __name__ == "__main__":
    main()
