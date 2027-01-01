"""
Reddit Search Results Scraper using Playwright & Chrome DevTools Protocol (CDP).

Scrapes post results from a Reddit search (https://www.reddit.com/search/?q=...&type=posts)
by attaching to a persistent native Google Chrome instance via CDP.

Search has no usable .json: www.reddit.com's search .json URLs (search.json, search/.json) get a 403 block page, and old.reddit.com/search.json runs Reddit's legacy search, whose results differ from the site's
(only 6 of the site's top 40 for one query were in its top 100). So the scraper gets the search
page's HTML with fetch() from a tab on robots.txt (as serve.py does) and parses it with DOMParser,
without rendering it. Results are located by their title links (data-testid="post-title-text"), since Reddit
wraps them in varying containers (only some carry "search-sdui-post"). The page only holds 7 results; it ends with a <faceplate-partial> whose src is the HTML fragment
of the next 7 (/svc/shreddit/search/?...&cursor=...), which the page would load on scroll, so the
scraper fetches those in turn until it has enough.

Extracts:
- post title & post url
- subreddit
- author
- date posted (relative and ISO timestamp)
- upvotes (vote count)
- comments_n (number of comments)
- thumbnail url (if the result shows one)

Usage:
    phantom research reddit search "automate video editing"
    phantom research reddit search "automate video editing" --limit 40
    phantom research reddit search "automate video editing" --sort top --time month
    phantom research reddit search "automate video editing" --json
"""

import argparse
import re
import asyncio
import json
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from pydantic import BaseModel, Field

from browser.cdp import CDP_PORT, PROFILE_DIR, scraper_page
from browser.cli import add_browser_options, run_cli
from reddit.reddit_json import relative_age
from reddit.fetcher import HOME_URL, RedditFetcher

# ==============================================================================
# Configuration & Constants
# ==============================================================================
SEARCH_URL = "https://www.reddit.com/search/"
SORT_OPTIONS = ["relevance", "hot", "top", "new", "comments"]
TIME_OPTIONS = ["all", "year", "month", "week", "day", "hour"]

# Parses the HTML of a search page or results fragment and returns [results, next fragment's src].
# Reddit wraps results in varying containers (data-testid "search-sdui-post", "sdui-post-unit", ...), so
# each result is found from its title link (data-testid "post-title-text") instead: the nearest ancestor that
# also holds the counter row is the result, and the tracking context (JSON with post/author/subreddit info)
# comes from the first element in or above it that has one. The relative date text is left empty:
# faceplate-timeago only fills it in once rendered.
EXTRACT_RESULTS_JS = """
(html) => {
    const document = new DOMParser().parseFromString(html, 'text/html');
    const parseCtx = (el) => {
        try {
            const ctx = JSON.parse(el.getAttribute('data-faceplate-tracking-context') || '{}');
            return ctx && ctx.post ? ctx : null;
        } catch (_) {
            return null;
        }
    };
    const results = [];
    const seen = new Set();
    for (const titleLink of document.querySelectorAll('a[data-testid="post-title-text"]')) {
        let el = titleLink;
        while (el.parentElement && !el.querySelector('[data-testid="search-counter-row"]')) {
            el = el.parentElement;
        }
        let ctx = null;
        for (const t of el.querySelectorAll('[data-faceplate-tracking-context*="post"]')) {
            if ((ctx = parseCtx(t))) break;
        }
        for (let up = el; !ctx && up; up = up.parentElement) {
            if (up.hasAttribute('data-faceplate-tracking-context')) ctx = parseCtx(up);
        }
        ctx = ctx || {};

        const idMatch = (titleLink.id || '').match(/t3_[a-z0-9]+/);
        const postId = (ctx.post && ctx.post.id) || (idMatch ? idMatch[0] : '') || el.getAttribute('data-thingid') || '';
        const permalink = titleLink.getAttribute('href') || '';
        const key = postId || permalink;
        if (seen.has(key)) continue;
        seen.add(key);

        const timeago = el.querySelector('faceplate-timeago');
        const timeEl = el.querySelector('faceplate-timeago time, time');
        const counters = el.querySelectorAll('[data-testid="search-counter-row"] faceplate-number');
        const thumb = el.querySelector('[data-testid="search_post_thumbnail"]');
        const titleText = titleLink.textContent.replace(/\\s+/g, ' ').trim();

        results.push({
            post_id: postId,
            title: (ctx.post && ctx.post.title) || titleText,
            nsfw: !!(ctx.post && ctx.post.nsfw),
            author: (ctx.profile && ctx.profile.name) || '',
            subreddit: (ctx.subreddit && ctx.subreddit.name) || '',
            permalink: permalink,
            date_posted: timeEl ? timeEl.textContent.trim() : '',
            created_timestamp: timeago ? timeago.getAttribute('ts') || '' : '',
            upvotes: counters[0] ? counters[0].getAttribute('number') || '0' : '0',
            comments_n: counters[1] ? counters[1].getAttribute('number') || '0' : '0',
            thumbnail_url: thumb ? thumb.getAttribute('src') || '' : '',
        });
    }
    const next = document.querySelector('faceplate-partial[src*="/svc/shreddit/search/"]');
    return [results, next ? next.getAttribute('src') : null];
}
"""


def build_search_url(query: str, sort: str = "relevance", time_filter: str = "all") -> str:
    """Constructs the Reddit post search URL for a query, sort order and time window."""
    params = {"q": query.strip(), "type": "posts"}
    if sort != "relevance":
        params["sort"] = sort
    if time_filter != "all":
        params["t"] = time_filter
    return f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"


# ==============================================================================
# Pydantic Schemas for Scraped Search Data
# ==============================================================================
class SearchPostItem(BaseModel):
    post_id: str = Field(description="Reddit thing id of the post, e.g. 't3_1x4cklm'")
    title: str = Field(description="Post title")
    subreddit: str = Field(description="Subreddit the post belongs to, e.g. 'r/VideoEditors'")
    author: str = Field(description="Username of the post author")
    date_posted: str = Field(description="Relative post age, e.g. '2d ago' or '3mo ago'")
    created_timestamp: Optional[str] = Field(default=None, description="ISO 8601 creation timestamp")
    upvotes: str = Field(description="Vote count of the post")
    comments_n: str = Field(description="Number of comments on the post")
    nsfw: bool = Field(default=False, description="Whether the post is marked NSFW")
    thumbnail_url: Optional[str] = Field(default=None, description="Thumbnail image URL, if shown")
    url: str = Field(description="Full URL / permalink to the post")


class ScrapedSearchData(BaseModel):
    query: str
    sort: str
    time_filter: str
    search_url: str
    total_scraped: int
    posts: List[SearchPostItem]


# ==============================================================================
# Scraper Implementation
# ==============================================================================
def to_search_post_item(raw: dict) -> SearchPostItem:
    """Converts a raw result dict from EXTRACT_RESULTS_JS into a SearchPostItem."""
    author = raw.get("author") or ""
    subreddit = raw.get("subreddit") or ""
    permalink = raw.get("permalink") or ""
    full_url = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink

    date_posted = raw.get("date_posted")
    if not date_posted and raw.get("created_timestamp"):
        # The age the rendered page shows, e.g. "4d ago"
        created = datetime.strptime(raw["created_timestamp"], "%Y-%m-%dT%H:%M:%S.%f%z")
        age = relative_age(created.timestamp())
        date_posted = age if age == "now" else f"{age} ago"

    return SearchPostItem(
        post_id=raw.get("post_id") or "",
        title=raw.get("title") or "Untitled Post",
        subreddit=f"r/{subreddit}" if subreddit else "Unknown subreddit",
        author=f"u/{author}" if author else "u/anonymous",
        date_posted=date_posted or "Unknown date",
        created_timestamp=raw.get("created_timestamp") or None,
        upvotes=str(raw.get("upvotes") or "0"),
        comments_n=str(raw.get("comments_n") or "0"),
        nsfw=bool(raw.get("nsfw")),
        thumbnail_url=raw.get("thumbnail_url") or None,
        url=full_url,
    )


NO_RESULTS_RE = re.compile(r"(?:couldn(?:'|\u2019|&#x27;|&#39;)t find any|\bno) results", re.I)


def says_no_results(html: str) -> bool:
    """True if the page's own text (scripts and styles aside) says the search found nothing."""
    return bool(NO_RESULTS_RE.search(re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]*>", " ", html)))


async def fetch_results(fetcher: RedditFetcher, url: str) -> Tuple[List[dict], Optional[str]]:
    """Gets a search page or results fragment and returns its raw results and the next fragment's URL."""
    status, html = await fetcher.get(url)
    if status != 200:
        raise RuntimeError(f"Reddit returned HTTP {status} for {url}")
    raw_results, next_src = await fetcher.page.evaluate(EXTRACT_RESULTS_JS, html)
    # An empty first page must say it's empty; otherwise Reddit changed its markup or sent something else
    if not raw_results and url.startswith(SEARCH_URL) and not says_no_results(html):
        raise RuntimeError(f"No results could be read from {url}, and the page doesn't say there are none: "
                           "Reddit may have changed its search page, or served a block or check page")
    return raw_results, urllib.parse.urljoin(url, next_src) if next_src else None


async def scrape_search(
    query: str,
    sort: str = "relevance",
    time_filter: str = "all",
    limit: int = 20,
    headless: bool = False,
    port: int = CDP_PORT,
    profile_dir: Optional[Path] = None,
    quiet: bool = False,
) -> ScrapedSearchData:
    """
    Scrapes post results for a Reddit search query using Playwright via Chrome CDP.

    Args:
        query: Search query, e.g. 'automate video editing'.
        sort: Result ordering ('relevance', 'hot', 'top', 'new', 'comments').
        time_filter: Time window ('all', 'year', 'month', 'week', 'day', 'hour').
        limit: Target maximum number of posts to scrape (default: 20).
        headless: Whether to start Chrome headless if launching a new instance.
        port: Chrome CDP port (default: 9222).
        profile_dir: Optional custom Chrome user profile directory.
        quiet: If True, suppresses informational progress output.

    Returns:
        ScrapedSearchData object containing list of SearchPostItem.
    """
    search_url = build_search_url(query, sort, time_filter)
    profile_path = profile_dir or PROFILE_DIR

    if not quiet:
        print(f"[*] Search Query: {query}")
        print(f"[*] Sort: {sort} | Time: {time_filter}")
        print(f"[*] Target URL: {search_url}")
        print(f"[*] Connecting to Chrome via CDP on port {port} (profile: {profile_path})...")

    async with scraper_page(headless=headless, port=port, profile_dir=profile_path) as page:
        await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=30000)
        fetcher = RedditFetcher(page)
        try:

            scraped_items: List[SearchPostItem] = []
            seen_ids = set()

            # Follow each page's next-fragment link until we hit the limit or results run out
            url: Optional[str] = search_url
            while url and len(scraped_items) < limit:
                if not quiet:
                    print(f"[*] Fetching: {url[:120]}")
                raw_results, url = await fetch_results(fetcher, url)
                if not raw_results:
                    break

                for raw in raw_results:
                    if len(scraped_items) >= limit:
                        break
                    key = raw.get("post_id") or raw.get("permalink")
                    if not key or key in seen_ids:
                        continue
                    seen_ids.add(key)
                    scraped_items.append(to_search_post_item(raw))

            if not quiet:
                print(f"[✓] Successfully scraped {len(scraped_items)} posts for search '{query}'.")

            return ScrapedSearchData(
                query=query,
                sort=sort,
                time_filter=time_filter,
                search_url=search_url,
                total_scraped=len(scraped_items),
                posts=scraped_items,
            )

        finally:
            await fetcher.close()


# ==============================================================================
# Output Formatting
# ==============================================================================
def print_scraped_search_data(data: ScrapedSearchData):
    """
    Prints a clean, formatted summary of the scraped search results.
    """
    print("\n" + "=" * 80)
    print(f"               REDDIT SEARCH: '{data.query}' ({data.sort.upper()}, {data.time_filter.upper()})")
    print(f" URL: {data.search_url}")
    print(f" Total Posts Scraped: {data.total_scraped}")
    print("=" * 80)

    for idx, post in enumerate(data.posts, start=1):
        nsfw_str = " [NSFW]" if post.nsfw else ""
        print(f"\n--- Post #{idx} -------------------------------------------------------------")
        print(f"Title:        {post.title}{nsfw_str}")
        print(f"Subreddit:    {post.subreddit}")
        print(f"Author:       {post.author}")
        print(f"Posted:       {post.date_posted}" + (f" ({post.created_timestamp})" if post.created_timestamp else ""))
        print(f"Engagement:   ▲ {post.upvotes} votes | 💬 {post.comments_n} comments")
        print(f"URL:          {post.url}")

    print("\n" + "=" * 80)


# ==============================================================================
# CLI Argument Parser
# ==============================================================================
def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Scrape Reddit post search results using Playwright connected to Chrome via CDP."
    )
    parser.add_argument(
        "query", nargs="+", help="Search query (e.g. 'automate video editing'). Multiple words are joined with spaces.",
    )
    parser.add_argument(
        "--sort", choices=SORT_OPTIONS, default="relevance", help="Result ordering (default: relevance).",
    )
    parser.add_argument(
        "--time", dest="time_filter", choices=TIME_OPTIONS, default="all",
        help="Time window for results (default: all).",
    )
    parser.add_argument(
        "--limit", type=int, default=20, help="Target number of posts to scrape from the results (default: 20).",
    )
    add_browser_options(parser)
    return parser.parse_args()


# ==============================================================================
# Main Entry Point
# ==============================================================================
async def main():
    args = parse_arguments()
    query = " ".join(args.query)

    async def work():
        scraped_data = await scrape_search(
            query=query,
            sort=args.sort,
            time_filter=args.time_filter,
            limit=args.limit,
            headless=args.headless,
            port=args.port,
            quiet=args.json,
        )
        if args.json:
            print(json.dumps(scraped_data.model_dump(), indent=2))
        else:
            print_scraped_search_data(scraped_data)

    await run_cli(work, json_mode=args.json, action="scrape search results", error_fields={"query": query, "posts": []})


if __name__ == "__main__":
    asyncio.run(main())
