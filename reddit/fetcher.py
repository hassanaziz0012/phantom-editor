"""
The Reddit fetch engine every Reddit scraper shares (post, sub, search, profile, serve).

RedditFetcher gets Reddit URLs with fetch() inside one tab on reddit.com, so each request carries the browser's
login without Chrome running Reddit's web app. Retry policy: a 429 rate limit waits until Reddit's window resets
(RETRY_DELAY if its headers don't say when) and pauses every request on the fetcher; network failures and 5xx
responses retry after a short backoff (TRANSIENT_BACKOFF) and only delay that request; anything else, like a
mistyped subreddit's 404, fails at once. Once Reddit blocks .json URLs, the fetcher reads old.reddit.com pages instead.
"""

import asyncio
import sys
import time
from typing import Any, Optional, Tuple

from playwright.async_api import Error as PlaywrightError, Page

from reddit.reddit_json import (
    MAX_RETRIES,
    RETRY_DELAY,
    RETRY_STATUSES,
    TRANSIENT_BACKOFF,
    decode_response,
    html_url,
    is_blocked_page,
    rate_limit_used_up,
    seconds_until_reset,
)

# A plain-text page on reddit.com, so the tab's fetch() calls are same-origin and carry the login
# cookies without Chrome running any of Reddit's web app
HOME_URL = "https://www.reddit.com/robots.txt"

FETCH_TIMEOUT_MS = 30000

RATE_LIMIT_HEADERS = ["x-ratelimit-remaining", "x-ratelimit-reset", "retry-after"]

# No referrer: Reddit answers .json requests whose referrer is robots.txt with a 403 block page,
# while the same request with no referrer (as when the URL is typed into the address bar) gets the JSON.
# No cache: a retry must reach Reddit, not get back the cached 429 that it is retrying
FETCH_JS = """async ([url, timeout, headerNames]) => {
    const resp = await fetch(url, {
        credentials: "include", referrerPolicy: "no-referrer", cache: "no-store", signal: AbortSignal.timeout(timeout),
    });
    const headers = Object.fromEntries(headerNames.map(name => [name, resp.headers.get(name)]));
    return [resp.status, await resp.text(), headers];
}"""

# Page the fallback tab sits on, so its fetch() calls to old.reddit.com pages are same-origin
OLD_HOME_URL = "https://old.reddit.com/robots.txt"

# For when Reddit blocks .json (see reddit_json.is_blocked_page): fetches an old.reddit.com page from
# reddit_json.html_url() and parses it with DOMParser, which runs none of its scripts. A 200 page comes back as the
# JSON text its .json URL would have returned, holding just the fields reddit_json.py reads; anything else comes
# back as is. Two things the HTML doesn't have are missing: a feed post's text (only its post page shows it), and
# whether Reddit's own filters removed a post (/by_id/ still lists it as up). Mod removals show as a
# "[ Removed by moderator ]" title, and author deletions as a missing author
FETCH_HTML_JS = """async ([url, timeout, headerNames]) => {
    const resp = await fetch(url, {
        credentials: "include", referrerPolicy: "no-referrer", cache: "no-store", signal: AbortSignal.timeout(timeout),
    });
    const headers = Object.fromEntries(headerNames.map(name => [name, resp.headers.get(name)]));
    const text = await resp.text();
    const doc = new DOMParser().parseFromString(text, "text/html");
    const links = doc.querySelector("#siteTable");
    if (resp.status !== 200 || !links) return [resp.status, text, headers];

    const num = value => Number(value) || 0;
    const removedTitles = {"[ Removed by moderator ]": "moderator", "[ Removed by Reddit ]": "reddit"};
    const link = thing => {
        const permalink = thing.dataset.permalink;
        const title = (thing.querySelector(".entry a.title")?.textContent || "").trim();
        const flair = thing.querySelector(".entry .linkflairlabel");
        const body = thing.querySelector(".entry .expando .usertext-body .md");
        const domain = thing.dataset.domain || "";
        const url = thing.dataset.url || "";
        return {kind: "t3", data: {
            id: permalink.split("/comments/")[1].split("/")[0],
            title,
            // A deleted account's post has no data-author
            author: thing.dataset.author || "[deleted]",
            subreddit: thing.dataset.subreddit,
            permalink,
            url: url.startsWith("/") ? "https://www.reddit.com" + url : url,
            created_utc: num(thing.dataset.timestamp) / 1000,
            score: num(thing.dataset.score),
            num_comments: num(thing.dataset.commentsCount),
            is_self: thing.classList.contains("self"),
            is_gallery: thing.dataset.isGallery === "true",
            is_video: domain === "v.redd.it" || thing.dataset.kind === "video",
            post_hint: domain === "i.redd.it" || thing.dataset.kind === "image" ? "image" : null,
            stickied: thing.classList.contains("stickied"),
            link_flair_text: flair ? flair.getAttribute("title") || flair.textContent : null,
            selftext_html: body ? body.outerHTML : null,
            removed_by_category: removedTitles[title] || null,
        }};
    };
    const comment = thing => {
        const body = thing.querySelector(":scope > .entry .usertext-body");
        const replies = thing.querySelector(":scope > .child > .sitetable");
        return {kind: "t1", data: {
            author: thing.dataset.author || "[deleted]",
            score: num(thing.querySelector(":scope > .entry .score.unvoted")?.getAttribute("title")),
            body: (body?.textContent || "").trim(),
            body_html: body?.querySelector(".md")?.outerHTML || null,
            replies: replies ? {data: {children: comments(replies)}} : "",
        }};
    };
    const comments = table => [...table.querySelectorAll(":scope > .thing.comment")].map(comment);

    // Not just direct children: a video post page wraps its post in "pinnable" divs. Ads are listed as
    // promoted posts; Reddit's .json leaves them out
    const posts = [...links.querySelectorAll(".thing.link")]
        .filter(t => !t.parentElement.closest(".thing") && t.dataset.promoted !== "true")
        .map(link);
    let data;
    if (new URL(url).pathname.includes("/comments/")) {
        const post = posts[0];
        const ratio = doc.querySelector(".linkinfo .score")?.textContent.match(/\\((\\d+)% upvoted\\)/);
        if (post && ratio) post.data.upvote_ratio = num(ratio[1]) / 100;
        const table = doc.querySelector(".commentarea > .sitetable");
        data = [
            {kind: "Listing", data: {children: posts.slice(0, 1)}},
            {kind: "Listing", data: {children: table ? comments(table) : []}},
        ];
    } else {
        const next = doc.querySelector(".next-button a");
        data = {kind: "Listing", data: {children: posts, after: next ? new URL(next.href).searchParams.get("after") : null}};
    }
    return [200, JSON.stringify(data), headers];
}"""


def log(message: str) -> None:
    print(f"[serve] {message}", file=sys.stderr, flush=True)


class RedditFetcher:
    """
    Gets Reddit URLs with fetch() in one tab, retrying rate limits and network failures. Once Reddit
    blocks a .json URL, it reads old.reddit.com pages from a second tab instead, for the rest of its life.
    """

    def __init__(self, page: Page):
        self.page = page
        # While Reddit is rate limiting, no request goes out before this time.monotonic() value
        self.paused_until = 0.0
        self.json_blocked = False
        self._html_page: Optional[Page] = None
        self._html_page_lock = asyncio.Lock()

    def pause(self, seconds: float) -> None:
        self.paused_until = max(self.paused_until, time.monotonic() + seconds)

    async def html_page(self) -> Page:
        async with self._html_page_lock:
            if self._html_page is None:
                page = await self.page.context.new_page()
                await page.goto(OLD_HOME_URL, wait_until="domcontentloaded", timeout=30000)
                self._html_page = page
            return self._html_page

    async def close(self) -> None:
        if self._html_page is not None:
            await self._html_page.close()

    async def get(self, url: str, page: Optional[Page] = None, script: str = FETCH_JS) -> Tuple[int, str]:
        for attempt in range(1, MAX_RETRIES + 2):
            while (wait := self.paused_until - time.monotonic()) > 0:
                await asyncio.sleep(wait)
            backoff = TRANSIENT_BACKOFF[min(attempt, len(TRANSIENT_BACKOFF)) - 1]
            delay, delay_reason, pause_all = backoff, "short backoff", False
            try:
                status, text, headers = await (page or self.page).evaluate(script, [url, FETCH_TIMEOUT_MS, RATE_LIMIT_HEADERS])
            except PlaywrightError as e:
                # fetch() rejects on network failures and timeouts; anything else is a real error
                if "Failed to fetch" not in str(e) and "TimeoutError" not in str(e) and "NetworkError" not in str(e):
                    raise
                if attempt > MAX_RETRIES:
                    raise RuntimeError(f"Network failure fetching {url}: {e}") from e
                reason = f"network failure ({str(e).splitlines()[0][:80]})"
            else:
                reset = seconds_until_reset(headers)
                if status not in RETRY_STATUSES:
                    # That was the window's last request: hold the rest until it resets instead of collecting 429s
                    if rate_limit_used_up(headers) and reset is not None:
                        log(f"Reddit's rate limit is used up; pausing all requests {reset:.0f}s until it resets")
                        self.pause(reset)
                    return status, text
                if attempt > MAX_RETRIES:
                    return status, text
                reason = f"HTTP {status}"
                if status == 429:
                    # A rate limit applies to the whole account, so every request waits for the window to reset
                    delay, delay_reason, pause_all = (reset, "until Reddit's rate limit resets", True) if reset is not None \
                        else (RETRY_DELAY, "default delay", True)
            if pause_all:
                log(f"{reason} for {url}; pausing all requests {delay:.0f}s ({delay_reason}) before retry {attempt}/{MAX_RETRIES}")
                self.pause(delay)
            else:
                log(f"{reason} for {url}; retrying in {delay:.0f}s ({delay_reason}), retry {attempt}/{MAX_RETRIES}")
                await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    async def get_json(self, url: str) -> Any:
        if not self.json_blocked:
            status, text = await self.get(url)
            if not is_blocked_page(status, text):
                return decode_response(url, status, text)
            if not self.json_blocked:
                log("Reddit is blocking .json requests; reading old.reddit.com pages instead from now on")
                self.json_blocked = True
        page_url = html_url(url)
        status, text = await self.get(page_url, await self.html_page(), FETCH_HTML_JS)
        return decode_response(page_url, status, text)
