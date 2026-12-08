"""
DEV Community (dev.to) Post Publisher using the official Forem API.

Creates a new dev.to post from a Markdown file with POST https://dev.to/api/articles
(https://developers.forem.com/api): title, up to 4 tags, body, and optionally a cover image URL,
canonical URL, series and scheduled publish time. Publishes immediately unless --draft is given,
and prints the post's URL. Needs DEVTO_API_KEY in .env (dev.to > Settings > Extensions > "Generate API key").

The Markdown file may start with a front matter block; its title / tags / cover_image /
canonical_url / series / published keys are used as defaults and CLI flags override them.
tags may be "a, b", "[a, b]" or a YAML list. Without any title, the file's first "# Heading"
becomes the title and is removed from the body.

Usage:
    phantom publish devto post.md --title "My Post" --tags python webdev
    phantom publish devto post.md --tags "python, ai" --cover https://example.com/cover.png
    phantom publish devto post.md --canonical-url https://blog.example.com/my-post
    phantom publish devto post.md --series "Automation Diaries"
    phantom publish devto post.md --schedule "2026-11-01 09:00"
    phantom publish devto post.md --draft
"""

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

API_URL = "https://dev.to/api"
REQUEST_TIMEOUT = 30  # seconds
MAX_TAGS = 4
TAG_PATTERN = re.compile(r"^[a-z0-9]+$")
# A post that just went through shows up in your articles with a creation time inside this window
RECENT_POST_SECONDS = 15 * 60


class UnclearOutcome(RuntimeError):
    """The create request got no clear answer and the article list can't settle whether it went through."""


# ==============================================================================
# Markdown & Argument Parsing
# ==============================================================================
def split_front_matter(markdown: str) -> Tuple[Dict[str, Any], str]:
    """
    Splits a leading '---' front matter block off the body. Values are strings, except a YAML
    list ("key:" followed by "- item" lines, or "[a, b]") which becomes a list of strings.
    """
    match = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", markdown, re.DOTALL)
    if not match:
        return {}, markdown

    meta: Dict[str, Any] = {}
    key = None
    for line in match.group(1).splitlines():
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and key is not None:
            if not isinstance(meta.get(key), list):
                meta[key] = []
            meta[key].append(item.group(1).strip().strip("\"'"))
            continue
        if ":" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split(":", 1)
        key, value = key.strip().lower(), value.strip().strip("\"'")
        if value.startswith("[") and value.endswith("]"):
            meta[key] = [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()]
        else:
            meta[key] = value
    return meta, markdown[match.end():]


def extract_h1_title(body: str) -> Tuple[Optional[str], str]:
    """Returns the first '# Heading' line outside code fences and the body without it."""
    in_fence = False
    lines = body.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        elif not in_fence and re.match(r"^# +\S", line):
            title = line[2:].strip()
            return title, "".join(lines[:i] + lines[i + 1:]).lstrip("\n")
    return None, body


def normalize_tags(raw_tags: List[str]) -> List[str]:
    """Flattens comma/space separated tags, strips '#', lowercases and validates them."""
    tags: List[str] = []
    for raw in raw_tags:
        for tag in re.split(r"[,\s]+", raw):
            tag = tag.strip().lstrip("#").lower()
            if tag and tag not in tags:
                tags.append(tag)

    invalid = [t for t in tags if not TAG_PATTERN.match(t)]
    if invalid:
        raise ValueError(f"dev.to tags may only contain letters and numbers: {', '.join(invalid)}")
    if len(tags) > MAX_TAGS:
        raise ValueError(f"dev.to allows at most {MAX_TAGS} tags, got {len(tags)}: {', '.join(tags)}")
    return tags


def parse_schedule(value: str) -> datetime:
    """Parses 'YYYY-MM-DD HH:MM' (local time of the browser) into a datetime."""
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError(f"Invalid schedule '{value}', expected 'YYYY-MM-DD HH:MM'")


# ==============================================================================
# dev.to API
# ==============================================================================
def api_headers() -> Dict[str, str]:
    key = os.environ.get("DEVTO_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "DEVTO_API_KEY is not set. Create a free key at https://dev.to/settings/extensions "
            "(\"DEV Community API Keys\" > Generate API Key) and add DEVTO_API_KEY=<key> to .env."
        )
    return {"api-key": key, "Accept": "application/vnd.forem.api-v1+json", "Content-Type": "application/json"}


def find_recent_article(headers: Dict[str, str], title: str) -> Optional[str]:
    """The URL of an article with this title created in the last few minutes (drafts included), else None."""
    response = requests.get(f"{API_URL}/articles/me/all", params={"per_page": 15}, headers=headers, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=RECENT_POST_SECONDS)
    for article in response.json():
        created = article.get("created_at") or article.get("published_timestamp") or ""
        try:
            when = datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            continue
        if article.get("title", "").strip() == title.strip() and when >= cutoff:
            return article.get("url")
    return None


def resolve_unclear(headers: Dict[str, str], title: str, why: str) -> str:
    """Looks for the article after an unclear outcome: returns its URL if found, raises if not, or if it can't tell."""
    print(f"Unclear whether the post went through: {why}. Checking your articles...", file=sys.stderr)
    try:
        url = find_recent_article(headers, title)
    except (requests.RequestException, ValueError) as e:
        raise UnclearOutcome(f"The post may have posted ({e}). Check https://dev.to/dashboard before retrying.") from e
    if url:
        print("Post found in your articles, so it did go through.")
        return url
    raise RuntimeError("The post was not created: dev.to didn't confirm it and it isn't in your articles. Safe to retry.")


# ==============================================================================
# Publishing Workflow
# ==============================================================================
def post_devto_article(
    title: str,
    body_markdown: str,
    tags: Optional[List[str]] = None,
    cover_image: Optional[str] = None,
    canonical_url: Optional[str] = None,
    series: Optional[str] = None,
    schedule: Optional[datetime] = None,
    draft: bool = False,
) -> str:
    """
    Creates a dev.to post through the API and returns its URL.

    :param title: Post title.
    :param body_markdown: Post body in Markdown.
    :param tags: Up to 4 alphanumeric tags.
    :param cover_image: Optional absolute URL of the cover image.
    :param canonical_url: Optional canonical URL if the post was first published elsewhere.
    :param series: Optional series name; created if it does not exist yet.
    :param schedule: Optional future publish time, in local time.
    :param draft: Save as a draft instead of publishing.
    """
    if not title.strip():
        raise ValueError("A post title is required.")
    if not body_markdown.strip():
        raise ValueError("The post body is empty.")
    tags = normalize_tags(tags or [])
    if cover_image and not cover_image.startswith(("http://", "https://")):
        raise ValueError(
            f"The dev.to API takes a cover image URL, not a local file ({cover_image}). "
            "Host the image somewhere public and pass its URL."
        )
    if schedule and schedule <= datetime.now():
        raise ValueError(f"Scheduled time {schedule:%Y-%m-%d %H:%M} is not in the future.")
    if schedule and draft:
        raise ValueError("A post cannot be both scheduled and saved as a draft.")
    headers = api_headers()

    article: Dict[str, Any] = {
        "title": title.strip(),
        "body_markdown": body_markdown.strip() + "\n",
        "published": not draft,
    }
    if tags:
        article["tags"] = ",".join(tags)
    if cover_image:
        article["main_image"] = cover_image
    if canonical_url:
        article["canonical_url"] = canonical_url
    if series:
        article["series"] = series
    if schedule:
        article["published_at"] = schedule.astimezone().astimezone(timezone.utc).isoformat()

    action = "Saving draft" if draft else ("Scheduling post" if schedule else "Publishing post")
    print(f"{action}...")
    try:
        response = requests.post(f"{API_URL}/articles", json={"article": article}, headers=headers, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as e:
        url = resolve_unclear(headers, title, f"no answer from dev.to ({e})")
    else:
        if response.status_code >= 500:
            url = resolve_unclear(headers, title, f"dev.to answered HTTP {response.status_code}")
        elif response.status_code == 401:
            raise RuntimeError("dev.to rejected DEVTO_API_KEY (401). Generate a new key at https://dev.to/settings/extensions.")
        elif response.status_code != 201:
            raise RuntimeError(f"dev.to did not accept the post (HTTP {response.status_code}): {response.text[:500]}")
        else:
            url = response.json().get("url") or ""

    print("\n=======================================================")
    print(f"Post {'saved as draft' if draft else 'scheduled' if schedule else 'published'}!")
    print(f"URL: {url}")
    print("=======================================================\n")
    return url


# ==============================================================================
# CLI Entry Point
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Create a dev.to post from a Markdown file (needs DEVTO_API_KEY in .env).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  phantom publish devto post.md --title "My Post" --tags python webdev
  phantom publish devto post.md --tags "python, ai" --cover https://example.com/cover.png
  phantom publish devto post.md --canonical-url https://blog.example.com/my-post
  phantom publish devto post.md --series "Automation Diaries" --schedule "2026-11-01 09:00"
  phantom publish devto post.md --draft
        """,
    )
    parser.add_argument("markdown_file", help="Path to the Markdown file with the post body.")
    parser.add_argument("-t", "--title", help="Post title (default: front matter title, else the first '# Heading').")
    parser.add_argument("--tags", nargs="+", help="Up to 4 tags, space or comma separated.")
    parser.add_argument("-c", "--cover", help="Cover image URL (the API can't upload local files).")
    parser.add_argument("--canonical-url", help="Canonical URL if the post was first published elsewhere.")
    parser.add_argument("--series", help="Series to add the post to (created if it doesn't exist).")
    parser.add_argument("--schedule", help="Publish later, at 'YYYY-MM-DD HH:MM' local time.")
    parser.add_argument("--draft", action="store_true", help="Save as a draft instead of publishing.")
    parser.add_argument("--headless", action="store_true", help=argparse.SUPPRESS)  # no browser any more; kept so old callers work
    args = parser.parse_args()

    markdown_path = Path(args.markdown_file).expanduser()
    if not markdown_path.is_file():
        print(f"Error: Markdown file not found: {markdown_path}", file=sys.stderr)
        sys.exit(1)

    meta, body = split_front_matter(markdown_path.read_text(encoding="utf-8"))
    title = args.title or meta.get("title")
    if not title:
        title, body = extract_h1_title(body)
    if not title:
        print("Error: No title given and the Markdown has no '# Heading' to use.", file=sys.stderr)
        sys.exit(1)

    meta_tags = meta.get("tags") or []
    draft = args.draft or str(meta.get("published", "")).lower() == "false"

    try:
        post_devto_article(
            title=title,
            body_markdown=body,
            tags=args.tags or ([meta_tags] if isinstance(meta_tags, str) else meta_tags),
            cover_image=args.cover or meta.get("cover_image"),
            canonical_url=args.canonical_url or meta.get("canonical_url"),
            series=args.series or meta.get("series"),
            schedule=parse_schedule(args.schedule) if args.schedule else None,
            draft=draft,
        )
    except KeyboardInterrupt:
        print("\nOperation cancelled by user.", file=sys.stderr)
        sys.exit(130)
    except UnclearOutcome as e:
        print(f"\nWarning: {e}", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
