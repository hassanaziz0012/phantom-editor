"""
Skool Post Scraper using Playwright & Chrome DevTools Protocol (CDP).

Scrapes post details (author, date posted, body, attached images, likes count,
comments count) from any Skool post URL by attaching to a persistent native Google
Chrome instance via CDP. Threaded comments/replies come from Skool's comments API,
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

from playwright.async_api import Error as PlaywrightError, async_playwright
from pydantic import BaseModel, Field

from browser.cdp import CDP_PORT, PROFILE_DIR, get_cdp_browser_context, get_clean_page

# ==============================================================================
# Configuration & Constants
# ==============================================================================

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
    """Reads the post's ids and untruncated content from the page's __NEXT_DATA__."""
    raw = await page.eval_on_selector("#__NEXT_DATA__", "e => e.textContent")
    post = json.loads(raw)["props"]["pageProps"]["postTree"]["post"]
    meta = post.get("metadata") or {}
    title, content = meta.get("title") or "", _clean_text(meta.get("content"))
    return {
        "id": post["id"],
        "groupId": post["groupId"],
        "body": f"{title}\n\n{content}".strip() if content else title,
        "likes_count": str(meta.get("upvotes", 0)),
        "comments_count": str(meta.get("comments", 0)),
    }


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
    nodes, url = [], base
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
        url = f"{base}&created-gt={data['last']}"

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
    Uses role and accessibility-based locators to expand content and parse data reliably.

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

    async with async_playwright() as p:
        context = await get_cdp_browser_context(
            playwright=p,
            profile_path=profile_path,
            port=port,
            headless=headless,
        )

        page = await get_clean_page(context, reuse_blank=True)
        try:
            if not quiet:
                print(f"[*] Navigating to: {url}")
            await page.goto(url, wait_until="domcontentloaded")

            # Wait for main post element to be visible
            try:
                await page.wait_for_selector("div[data-post-id], button:has-text('Like')", timeout=15000)
            except Exception:
                if not quiet:
                    print("[!] Warning: Timed out waiting for post selector, continuing with available DOM...")

            await asyncio.sleep(1.5)

            # ------------------------------------------------------------------
            # 1. Expand Post "See more" text if truncated
            # ------------------------------------------------------------------
            try:
                see_more_post = page.get_by_text("See more", exact=True)
                if await see_more_post.count() > 0:
                    await see_more_post.first.click(timeout=2000)
                    await asyncio.sleep(0.3)
            except PlaywrightError:
                pass

            # ------------------------------------------------------------------
            # 2. Extract Structured Post Data
            # ------------------------------------------------------------------
            if not quiet:
                print("[*] Extracting structured post details...")

            extracted = await page.evaluate("""() => {
                const data = {};
                
                // --- 1. POST DETAILS ---
                const postRoot = document.querySelector('div[data-post-id]');
                if (!postRoot) return { error: "Post container not found on page" };

                // Author
                const postAuthorLink = Array.from(postRoot.querySelectorAll('a[href*="/@"]')).find(a => {
                    return a.innerText && /[a-zA-Z]/.test(a.innerText.trim()) && !a.innerText.trim().startsWith('@');
                });
                data.author = postAuthorLink ? postAuthorLink.innerText.trim().replace(/\\u00a0/g, ' ') : "Unknown";

                // Date Posted
                let postDate = "Unknown";
                if (postAuthorLink) {
                    const header = postAuthorLink.closest('div[class*="sc-58b51d96"]') || postAuthorLink.parentElement.parentElement.parentElement;
                    if (header) {
                        const m = header.innerText.match(/(\\d+[smhdwy]|yesterday|just now|\\d+\\s+(?:hours?|days?|months?|years?|minutes?)\\s+ago)/i);
                        if (m) postDate = m[1];
                    }
                }
                data.date_posted = postDate;

                // Title & Body
                const titleEl = postRoot.querySelector('div[class*="ckeDPS"], span[class*="iliBBR"]');
                const title = titleEl ? titleEl.innerText.trim() : "";
                
                const bodyEl = postRoot.querySelector('div[class*="gMFF"], div[class*="ProseMirror"]');
                let bodyText = bodyEl ? bodyEl.innerText.trim() : "";

                if (title && bodyText) {
                    data.body = title + "\\n\\n" + bodyText;
                } else if (title) {
                    data.body = title;
                } else {
                    data.body = bodyText;
                }

                // Attached Images
                const attachedImages = [];
                const attachmentsContainer = postRoot.querySelector('.skool-attachments-root, [class*="attachments"]');
                if (attachmentsContainer) {
                    const els = Array.from(attachmentsContainer.querySelectorAll('.skool-attachment, [class*="attachment"], div[style*="background-image"], img'));
                    for (const el of els) {
                        if (el.tagName === 'IMG' && el.src) {
                            attachedImages.push(el.src);
                        } else if (el.style && el.style.backgroundImage) {
                            const m = el.style.backgroundImage.match(/url\\(["']?(.*?)["']?\\)/);
                            if (m && m[1]) attachedImages.push(m[1]);
                        }
                    }
                }
                data.attached_images = Array.from(new Set(attachedImages));

                // Likes Count
                let likesCount = "0";
                const likeBtns = Array.from(postRoot.querySelectorAll('button')).filter(b => b.innerText && b.innerText.includes('Like'));
                if (likeBtns.length > 0 && likeBtns[0].parentElement) {
                    const txt = likeBtns[0].parentElement.innerText;
                    const m = txt.match(/Like\\s*\\n?\\s*(\\d+[kKmM]?)/i) || txt.match(/(\\d+[kKmM]?)/);
                    if (m) likesCount = m[1];
                }
                data.likes_count = likesCount;

                // Comments Count
                let commentsCount = "0";
                const commentCountEl = Array.from(postRoot.querySelectorAll('*')).find(el => el.innerText && /^\\d+\\s+comments$/i.test(el.innerText.trim()) && el.children.length === 0);
                if (commentCountEl) {
                    const m = commentCountEl.innerText.match(/(\\d+)/);
                    if (m) commentsCount = m[1];
                }
                data.comments_count = commentsCount;

                return data;
            }""")

            if "error" in extracted:
                raise RuntimeError(extracted["error"])

            # ------------------------------------------------------------------
            # 3. Fetch Comments from Skool's comments API
            # ------------------------------------------------------------------
            if not quiet:
                print(f"[*] Fetching comments up to {max_comments}...")
            post_meta = await get_post_meta(page)
            comments_data = await fetch_comments(
                context, post_meta["id"], post_meta["groupId"], max_comments, sort
            )

            post_obj = ScrapedSkoolPost(
                url=url,
                author=extracted.get("author", "Unknown"),
                date_posted=extracted.get("date_posted", "Unknown"),
                # Page data has the full text; the DOM body can stay cut off at "See more"
                body=post_meta["body"] or extracted.get("body", ""),
                attached_images=extracted.get("attached_images", []),
                likes_count=post_meta["likes_count"],
                comments_count=post_meta["comments_count"],
                comments=comments_data,
            )

            if not quiet:
                total_comments_extracted = sum(1 + len(c.replies) for c in post_obj.comments)
                print(f"[✓] Successfully scraped post by {post_obj.author} with {total_comments_extracted} comments/replies.")

            return post_obj

        finally:
            if not quiet:
                print("[*] Closing scraper page tab...")
            await page.close()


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


if __name__ == "__main__":
    asyncio.run(main())
