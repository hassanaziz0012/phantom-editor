"""
Skool Post Scraper using Playwright & Chrome DevTools Protocol (CDP).

Scrapes post details (author, date posted, body, attached images, likes count,
comments count) from any Skool post URL by attaching to a persistent native Google
Chrome instance via CDP, reading the page's embedded JSON. Threaded comments/replies come from Skool's comments API,
called with the same logged-in browser session.

Usage:
    phantom research skool post "https://www.skool.com/maker-zero/0-to-15kmonth-in-8-months-thanks-nick"
    phantom research skool post "https://www.skool.com/..." --json
    phantom research skool post "https://www.skool.com/..." --max-comments 50
    phantom research skool post "https://www.skool.com/..." --max-comments 10 --sort top
"""

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import List, Optional

from playwright.async_api import Error as PlaywrightError
from pydantic import BaseModel, Field

from browser.cdp import CDP_PORT, PROFILE_DIR, scraper_page
from browser.cli import run_cli

# ==============================================================================
# Pydantic Schemas for Scraped Skool Post Data
# ==============================================================================
class CommentData(BaseModel):
    author: str = Field(description="Username/Name of the commenter")
    text: str = Field(description="Content text of the comment")
    date_posted: str = Field(description="Date/time when comment was posted")
    upvotes: int = Field(default=0, description="Number of likes on the comment")
    replies: List["CommentData"] = Field(default_factory=list, description="List of direct replies to this comment")


class ScrapedSkoolPost(BaseModel):
    url: str = Field(description="URL of the post")
    author: str = Field(description="Author of the post")
    date_posted: str = Field(description="Date or time ago the post was published")
    body: str = Field(description="Full text body of the post")
    attached_images: List[str] = Field(default_factory=list, description="List of image URLs attached to the post")
    likes_count: str = Field(description="Number of likes on the post")
    comments_count: str = Field(description="Total comments count according to post header")
    comments: List[CommentData] = Field(default_factory=list, description="List of scraped comments and replies")


# ==============================================================================
# Comments API
# ==============================================================================
COMMENTS_API = "https://api2.skool.com/posts/{post_id}/comments"
COMMENTS_PAGE_SIZE = 25  # the API rejects larger limits


async def get_post_meta(page) -> dict:
    """Reads the post's ids, author, date, images and untruncated content from the page's __NEXT_DATA__."""
    try:
        raw = await page.eval_on_selector("#__NEXT_DATA__", "e => e.textContent")
        post = json.loads(raw)["props"]["pageProps"]["postTree"]["post"]
    except (PlaywrightError, KeyError, TypeError, ValueError) as e:
        raise RuntimeError(
            "Couldn't read the post from the page (is the URL a Skool post, and is Chrome logged in to Skool?)"
        ) from e
    meta = post.get("metadata") or {}
    user = post.get("user") or {}
    author = f"{user.get('firstName', '')} {user.get('lastName', '')}".strip() or user.get("name") or "Unknown"
    title, content = meta.get("title") or "", _clean_text(meta.get("content"))
    return {
        "id": post["id"],
        "groupId": post["groupId"],
        "author": author,
        "date_posted": post.get("createdAt") or "Unknown",
        "attached_images": _image_urls(meta.get("attachmentsData")),
        "body": f"{title}\n\n{content}".strip() if content else title,
        "likes_count": str(meta.get("upvotes", 0)),
        "comments_count": str(meta.get("comments", 0)),
    }


def _image_urls(attachments_data: Optional[str]) -> List[str]:
    """Full-size URLs of the post's image attachments (attachmentsData is a JSON string)."""
    try:
        attachments = json.loads(attachments_data or "[]")
    except ValueError:
        return []
    urls = []
    for attachment in attachments:
        meta = attachment.get("metadata") or {}
        if str(meta.get("content_type", "")).startswith("image/"):
            url = meta.get("read_url") or meta.get("image_md_url")
            if url and url not in urls:
                urls.append(url)
    return urls


def _clean_text(text: Optional[str]) -> str:
    # Mentions are stored as [@Name](obj://user/...)
    return re.sub(r"\[(@[^\]]+)\]\(obj://[^)]*\)", r"\1", text or "").strip()


def _to_comment(node: dict) -> CommentData:
    post = node["post"]
    user = post.get("user") or {}
    author = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or user.get("name", "Unknown")
    text = _clean_text(post.get("metadata", {}).get("content"))
    return CommentData(
        author=author,
        text=text,
        date_posted=post.get("created_at", "Unknown"),
        upvotes=post.get("metadata", {}).get("upvotes") or 0,
        replies=[_to_comment(child) for child in node.get("children") or []],
    )


async def fetch_comments(context, post_id: str, group_id: str, max_comments: int, sort: str) -> List[CommentData]:
    """
    Pages through the comments API (oldest first) using the logged-in browser
    session. Fetches every comment when sort is "top", so ranking is over the whole thread.
    """
    base = f"{COMMENTS_API.format(post_id=post_id)}?group-id={group_id}&limit={COMMENTS_PAGE_SIZE}"
    nodes, url, cursor = [], base, None
    while True:
        resp = await context.request.get(url)
        if not resp.ok:
            raise RuntimeError(f"Comments API returned {resp.status}: {(await resp.text())[:200]}")
        data = await resp.json()
        batch = (data.get("post_tree") or {}).get("children") or []
        nodes.extend(batch)
        total = sum(1 + len(n.get("children") or []) for n in nodes)
        if len(batch) < COMMENTS_PAGE_SIZE or not data.get("last"):
            break
        if sort != "top" and total >= max_comments:
            break
        if data["last"] == cursor:
            # The API handed back the cursor it was just given: stop instead of looping forever
            break
        cursor = data["last"]
        url = f"{base}&created-gt={cursor}"

    comments = [_to_comment(n) for n in nodes]
    if sort == "top":
        comments.sort(key=lambda c: c.upvotes, reverse=True)
        for c in comments:
            c.replies.sort(key=lambda r: r.upvotes, reverse=True)

    # Trim to max_comments, counting replies
    kept, count = [], 0
    for c in comments:
        if count >= max_comments:
            break
        c.replies = c.replies[: max(0, max_comments - count - 1)]
        kept.append(c)
        count += 1 + len(c.replies)
    return kept


# ==============================================================================
# Scraper Logic
# ==============================================================================
async def scrape_skool_post(
    url: str,
    headless: bool = False,
    max_comments: int = 100,
    port: int = CDP_PORT,
    profile_dir: Optional[Path] = None,
    quiet: bool = False,
    sort: str = "oldest",
) -> ScrapedSkoolPost:
    """
    Scrapes post details and threaded comments from a Skool post URL using Playwright via Chrome CDP.
    The post and its comments both come from Skool's own JSON (the page's __NEXT_DATA__ and the comments API).

    Args:
        url: URL of the Skool post.
        headless: Whether to run Chrome headless (default False for headful).
        max_comments: Maximum number of comments (including replies) to extract (default: 100).
        port: Chrome remote debugging port (default: 9222).
        profile_dir: Path to Chrome profile directory.
        quiet: If True, suppresses all terminal logging (used with --json).
        sort: "oldest" keeps Skool's thread order; "top" orders comments and replies by upvotes.

    Returns:
        ScrapedSkoolPost instance with all extracted data.
    """
    profile_path = profile_dir or PROFILE_DIR
    if not quiet:
        print(f"[*] Connecting to Chrome via CDP on port {port} (profile: {profile_path})...")

    async with scraper_page(headless=headless, port=port, profile_dir=profile_path, reuse_blank=True) as page:
        if not quiet:
            print(f"[*] Navigating to: {url}")
        await page.goto(url, wait_until="domcontentloaded")
        try:
            await page.wait_for_selector("#__NEXT_DATA__", state="attached", timeout=15000)
        except PlaywrightError:
            raise RuntimeError(f"Skool page didn't load: {url}")

        post_meta = await get_post_meta(page)
        if not quiet:
            print(f"[*] Fetching comments up to {max_comments}...")
        comments_data = await fetch_comments(
            page.context, post_meta["id"], post_meta["groupId"], max_comments, sort
        )

        post_obj = ScrapedSkoolPost(
            url=url,
            author=post_meta["author"],
            date_posted=post_meta["date_posted"],
            body=post_meta["body"],
            attached_images=post_meta["attached_images"],
            likes_count=post_meta["likes_count"],
            comments_count=post_meta["comments_count"],
            comments=comments_data,
        )

        if not quiet:
            total_comments_extracted = sum(1 + len(c.replies) for c in post_obj.comments)
            print(f"[✓] Successfully scraped post by {post_obj.author} with {total_comments_extracted} comments/replies.")

        return post_obj


# ==============================================================================
# CLI Formatter & Main
# ==============================================================================
def print_formatted_post(data: ScrapedSkoolPost):
    """Prints a clean human-readable summary of the scraped post and comments."""
    total_comments_count = sum(1 + len(c.replies) for c in data.comments)
    print("\n" + "=" * 75)
    print("                           SCRAPED SKOOL POST")
    print("=" * 75)
    print(f"Author:          {data.author}")
    print(f"Date Posted:     {data.date_posted}")
    print(f"Likes:           {data.likes_count}")
    print(f"Total Comments:  {data.comments_count} (Scraped: {total_comments_count})")
    print(f"Attached Images: {len(data.attached_images)}")
    for idx, img in enumerate(data.attached_images, 1):
        print(f"  [{idx}] {img}")
    print(f"URL:             {data.url}")
    print("-" * 75)
    print("Post Body:")
    indented_body = "\n".join(f"  {line}" for line in data.body.splitlines())
    print(indented_body if indented_body.strip() else "  [Empty body]")
    print("-" * 75)

    if data.comments:
        print("\n[COMMENTS]")
        for c_idx, c in enumerate(data.comments, start=1):
            print(f"\n  ({c_idx}) {c.author} • {c.date_posted} • {c.upvotes} likes")
            indented_c_text = "\n".join(f"      {line}" for line in c.text.splitlines())
            print(indented_c_text)

            if c.replies:
                for r_idx, r in enumerate(c.replies, start=1):
                    print(f"      └── [{c_idx}.{r_idx}] {r.author} • {r.date_posted} • {r.upvotes} likes")
                    indented_r_text = "\n".join(f"            {line}" for line in r.text.splitlines())
                    print(indented_r_text)
    else:
        print("\nNo comments scraped.")

    print("\n" + "=" * 75)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Scrape Skool post and threaded comments using Playwright via Chrome DevTools Protocol (CDP)."
    )
    parser.add_argument("url", help="Skool post URL to scrape.")
    parser.add_argument(
        "--max-comments",
        type=int,
        default=100,
        help="Maximum total comments to scrape including replies (default: 100).",
    )
    parser.add_argument(
        "--sort",
        choices=["oldest", "top"],
        default="oldest",
        help="Comment order: thread order (oldest) or most-liked first (top). Default: oldest.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Suppress all logs and output raw scraped JSON to stdout.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="Run Chrome in headless mode (default: False / headful).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=CDP_PORT,
        help=f"Chrome remote debugging CDP port (default: {CDP_PORT}).",
    )
    return parser.parse_args()


async def main():
    args = parse_args()

    async def work():
        scraped = await scrape_skool_post(
            url=args.url,
            headless=args.headless,
            max_comments=args.max_comments,
            port=args.port,
            quiet=args.json,
            sort=args.sort,
        )
        if args.json:
            print(json.dumps(scraped.model_dump(), indent=2, ensure_ascii=False))
        else:
            print_formatted_post(scraped)

    await run_cli(work, json_mode=args.json, action="scrape Skool post", error_fields={"url": args.url})


if __name__ == "__main__":
    asyncio.run(main())
