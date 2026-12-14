"""
The Reddit fetch engine every Reddit scraper shares (post, sub, search, profile, serve).

RedditFetcher gets Reddit URLs with fetch() inside one tab on reddit.com, so each request carries the browser's
login without Chrome running Reddit's web app. Retry policy: a 429 rate limit waits until Reddit's window resets
(RETRY_DELAY if its headers don't say when) and pauses every request that counts toward the same limit (.json
and old.reddit.com, or www.reddit.com pages; see rate_limit_bucket); network failures and 5xx
responses retry after a short backoff (TRANSIENT_BACKOFF) and only delay that request; anything else, like a
mistyped subreddit's 404, fails at once. Once Reddit blocks .json URLs, the fetcher reads www.reddit.com pages
instead (shreddit.py), or old.reddit.com pages for the URLs those don't cover.

A redirect to another origin is reported as one and never retried: fetch() can't follow it and fails exactly
like a network error, so in December 2026, when old.reddit.com started redirecting to www.reddit.com, every
request was retried as a "network failure" until the rate limit ran out, and nothing said what had changed.
"""

import asyncio
import sys
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError, Page

from browser.cdp import new_background_page
from reddit.reddit_json import (
    MAX_RETRIES,
    RETRY_DELAY,
    RETRY_STATUSES,
    TRANSIENT_BACKOFF,
    decode_response,
    error_detail,
    html_url,
    is_blocked_page,
    rate_limit_used_up,
    seconds_until_reset,
)
from reddit.shreddit import Redirect, page_json, www_url

# A plain-text page on reddit.com, so the tab's fetch() calls are same-origin and carry the login
# cookies without Chrome running any of Reddit's web app
HOME_URL = "https://www.reddit.com/robots.txt"

FETCH_TIMEOUT_MS = 30000

RATE_LIMIT_HEADERS = ["x-ratelimit-remaining", "x-ratelimit-reset", "retry-after"]

# No referrer: Reddit answers .json requests whose referrer is robots.txt with a 403 block page,
# while the same request with no referrer (as when the URL is typed into the address bar) gets the JSON.
# No cache: a retry must reach Reddit, not get back the cached 429 that it is retrying
# Sets `resp` for `url`. A redirect to another origin makes fetch() fail just like a network error, so after a
# failure it asks again without following redirects: an "opaqueredirect" answer returns status 0 (REDIRECTED_STATUS)
FETCH_RESPONSE_JS = """
    const options = {credentials: "include", referrerPolicy: "no-referrer", cache: "no-store"};
    let resp;
    try {
        resp = await fetch(url, {...options, signal: AbortSignal.timeout(timeout)});
    } catch (error) {
        let probe;
        try {
            probe = await fetch(url, {...options, redirect: "manual", signal: AbortSignal.timeout(timeout)});
        } catch (_) {
            throw error;
        }
        if (probe.type === "opaqueredirect") return [0, "", {}];
        throw error;
    }
"""

FETCH_JS = """async ([url, timeout, headerNames]) => {""" + FETCH_RESPONSE_JS + """    const headers = Object.fromEntries(headerNames.map(name => [name, resp.headers.get(name)]));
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
FETCH_HTML_JS = """async ([url, timeout, headerNames]) => {""" + FETCH_RESPONSE_JS + """    const headers = Object.fromEntries(headerNames.map(name => [name, resp.headers.get(name)]));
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


# The status FETCH_JS gives a URL that redirects to another origin
REDIRECTED_STATUS = 0

# Redirects a www.reddit.com page may take (a post URL without its slug goes to the one with it)
MAX_PAGE_REDIRECTS = 2


def rate_limit_bucket(url: str) -> str:
    """Which of Reddit's rate limits a request counts toward: "pages" for www.reddit.com pages, else "json"."""
    parts = urlsplit(url)
    is_json = parts.path.rstrip("/").endswith(".json") or "/api/" in parts.path
    return "pages" if parts.hostname == "www.reddit.com" and not is_json else "json"


class RedditRedirectError(RuntimeError):
    """Reddit redirected a URL to another origin, which the tab's fetch() can't follow. Not worth retrying."""


class JsonBlockedError(RuntimeError):
    """Reddit blocks .json, and the URL asked for has no www.reddit.com page with the same data."""


def log(message: str) -> None:
    print(f"[serve] {message}", file=sys.stderr, flush=True)


class RedditFetcher:
    """
    Gets Reddit URLs with fetch() in one tab, retrying rate limits and network failures. Once Reddit
    blocks a .json URL, it reads old.reddit.com pages from a second tab instead, for the rest of its life.
    """

    def __init__(self, page: Page):
        self.page = page
        # While Reddit is rate limiting, no request goes out before this time.monotonic() value. Reddit counts
        # .json and old.reddit.com requests (100 per 10 minutes) apart from www.reddit.com pages (600 units, 4 a page), so each
        # kind waits only for its own limit (see rate_limit_bucket)
        self.paused_until: Dict[str, float] = {}
        self.json_blocked = False
        self._logged_json_limit = False
        self._html_page: Optional[Page] = None
        self._html_page_lock = asyncio.Lock()

    def pause(self, seconds: float, bucket: str = "json") -> None:
        self.paused_until[bucket] = max(self.paused_until.get(bucket, 0.0), time.monotonic() + seconds)

    async def html_page(self) -> Page:
        async with self._html_page_lock:
            if self._html_page is None:
                page = await new_background_page(self.page.context)
                await page.goto(OLD_HOME_URL, wait_until="domcontentloaded", timeout=30000)
                self._html_page = page
            return self._html_page

    async def close(self) -> None:
        if self._html_page is not None:
            await self._html_page.close()

    async def get(self, url: str, page: Optional[Page] = None, script: str = FETCH_JS, wait_on_rate_limit: bool = True) -> Tuple[int, str]:
        """
        Fetch a URL, retrying network failures and 5xx, and rate limits by waiting for the window to reset. With
        wait_on_rate_limit=False, a 429 (or a rate limit already being waited out) comes back as status 429 at once.
        """
        bucket = rate_limit_bucket(url)
        for attempt in range(1, MAX_RETRIES + 2):
            if not wait_on_rate_limit and self.paused_until.get(bucket, 0.0) > time.monotonic():
                return 429, ""
            while (wait := self.paused_until.get(bucket, 0.0) - time.monotonic()) > 0:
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
                if status == REDIRECTED_STATUS:
                    raise RedditRedirectError(
                        f"Reddit redirected {url} to another site, which can't be followed from this tab; "
                        "Reddit has changed how it serves this URL"
                    )
                reset = seconds_until_reset(headers)
                if status not in RETRY_STATUSES:
                    # That was the window's last request: hold the rest until it resets instead of collecting 429s
                    if rate_limit_used_up(headers) and reset is not None:
                        log(f"Reddit's rate limit for {bucket} requests is used up; pausing them {reset:.0f}s until it resets")
                        self.pause(reset, bucket)
                    return status, text
                if status == 429 and not wait_on_rate_limit:
                    if reset is not None:
                        self.pause(reset, bucket)
                    return status, text
                if attempt > MAX_RETRIES:
                    return status, text
                reason = f"HTTP {status}"
                if status == 429:
                    # A rate limit applies to the whole account, so every request waits for the window to reset
                    delay, delay_reason, pause_all = (reset, "until Reddit's rate limit resets", True) if reset is not None \
                        else (RETRY_DELAY, "default delay", True)
            if pause_all:
                log(f"{reason} for {url}; pausing all {bucket} requests {delay:.0f}s ({delay_reason}) before retry {attempt}/{MAX_RETRIES}")
                self.pause(delay, bucket)
            else:
                log(f"{reason} for {url}; retrying in {delay:.0f}s ({delay_reason}), retry {attempt}/{MAX_RETRIES}")
                await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    async def get_json(self, url: str) -> Any:
        """
        The decoded .json response for a Reddit .json URL. Once Reddit blocks .json, the same data read from
        the www.reddit.com page (feeds and posts) or the old.reddit.com page (anything else). /api/info has no
        such page, so it raises JsonBlockedError instead (see serve.py's scrape_info).
        """
        page_url = www_url(url)
        if not self.json_blocked:
            # Where a page has the same data, a .json rate limit isn't worth waiting out: the pages have their own
            status, text = await self.get(url, wait_on_rate_limit=page_url is None)
            if status == 429 and page_url:
                if not self._logged_json_limit:
                    self._logged_json_limit = True
                    log("Reddit's .json rate limit is used up; reading www.reddit.com pages instead until it resets")
                return await self.get_page_json(page_url)
            if not is_blocked_page(status, text):
                return decode_response(url, status, text)
            if not self.json_blocked:
                log("Reddit is blocking .json requests; reading www.reddit.com pages instead from now on")
                self.json_blocked = True
        if page_url:
            return await self.get_page_json(page_url)
        if urlsplit(url).path.rstrip("/").removesuffix(".json").rstrip("/") == "/api/info":
            raise JsonBlockedError(f"Reddit is blocking .json, and {url} has no page to read instead")
        page_url = html_url(url)
        status, text = await self.get(page_url, await self.html_page(), FETCH_HTML_JS)
        return decode_response(page_url, status, text)

    async def get_page_json(self, page_url: str) -> Any:
        """
        A www.reddit.com feed or post page (from shreddit.www_url()) as its .json response, following the
        redirects a page makes in script (shreddit.Redirect).
        """
        for _ in range(MAX_PAGE_REDIRECTS + 1):
            status, text = await self.get(page_url)
            if status != 200:
                raise RuntimeError(f"Reddit returned HTTP {status} for {page_url}: {error_detail(text)}")
            try:
                return page_json(page_url, text)
            except Redirect as redirect:
                page_url = redirect.url
        raise RuntimeError(f"Reddit's page for {page_url} kept redirecting")
