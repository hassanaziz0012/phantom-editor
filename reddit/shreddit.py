"""
Reads www.reddit.com's HTML pages (Reddit's "shreddit" web app) into the same JSON its .json URLs return.

Since December 2026 Reddit answers every .json URL with a "blocked by network security" 403, and old.reddit.com
redirects its feeds, post pages and /by_id/ to www.reddit.com. A fetch() from an old.reddit.com tab can't follow
that redirect to another origin, so every request failed with a bare "TypeError: Failed to fetch". The www pages
still load, with their own rate limit (600 units per 10 minutes, apart from .json's 100; a page costs 4), and hold the same data as
attributes of their custom elements:

- <shreddit-post id="t3_..." post-title=... author=... created-timestamp=... score=... comment-count=...
  post-type=... content-href=... permalink=...> for each post, in a feed and on its own page
- <shreddit-post-flair post-id=...> with the flair, and <div id="t3_<id>-post-rtjson-content"> with the body
- <shreddit-comment thingId=... author=... score=... depth=...> with <div id="t1_<id>-comment-rtjson-content">
- <faceplate-partial slot="load-after" src="/svc/shreddit/community-more-posts/<sort>/?after=<base64 of t3_id>&name=<sub>">,
  the feed's next page
- <div slot="post-removed-banner"> on a deleted or removed post's page ("Sorry, this post was deleted by the person
  who originally posted it", "... has been removed by the moderators of r/...")
- <div id="shreddit-redirect"> with location.replace("...") in a page that only sends the browser elsewhere: a post
  URL without its slug, a moderator-removed post's URL, which goes to ".../removed_by_moderator/", and a feed
  asked for with the subreddit's name in the wrong case (/r/developerjobs/new/ -> /r/DeveloperJobs/new/)

www_url() maps a .json URL from reddit_json.json_url() to the www page holding its data, and page_json() turns that
page into the .json response's shape, so reddit_json.py's field functions work on both. A page that has none of
these elements raises PageLayoutError instead of passing as an empty feed, so a change to Reddit's HTML fails
loudly on the first request instead of quietly scraping nothing.
"""

import base64
import html
import re
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

WWW = "https://www.reddit.com"

FEED_SORTS = {"best", "hot", "new", "top", "rising", "controversial"}

# Elements with no end tag, which must not count toward a capture's depth
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

# A removed post's slug, and the removed_by_category Reddit's .json gives it
REMOVED_SLUGS = {"removed_by_moderator": "moderator", "removed_by_reddit": "reddit", "deleted_by_author": "deleted"}

# The removed-post banner's wording, and the removed_by_category Reddit's .json gives that post
BANNER_REASONS = [
    ("deleted by the person who originally posted", "deleted"),
    ("removed by the moderators", "moderator"),
    ("removed by reddit", "reddit"),
    ("removed by the reddit", "reddit"),
    ("removed for violating", "reddit"),
]


class PageLayoutError(RuntimeError):
    """A www.reddit.com page didn't have the elements this module reads; Reddit's HTML has probably changed."""


class _Capture:
    """The inner HTML (or text) of one element, collected while the parser is inside it."""

    def __init__(self, key: str, text_only: bool = False) -> None:
        self.key = key
        self.text_only = text_only
        self.depth = 0
        self.parts: List[str] = []


class _ShredditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.posts: List[Dict[str, Optional[str]]] = []
        self.comments: List[Dict[str, Optional[str]]] = []
        self.bodies: Dict[str, str] = {}
        self.flairs: Dict[str, str] = {}
        self.banner: Optional[str] = None
        self.redirect: Optional[str] = None
        self.load_after: Optional[str] = None
        self.has_feed = False
        self._captures: List[_Capture] = []
        self._in_redirect = 0

    def handle_starttag(self, tag: str, attr_list: Any) -> None:
        for capture in self._captures:
            if tag not in VOID_TAGS:
                capture.depth += 1
            if not capture.text_only:
                capture.parts.append(self.get_starttag_text() or "")
            elif tag == "br" or tag in ("p", "div", "li"):
                capture.parts.append(" ")
        attrs = {k: v for k, v in attr_list}
        element_id = attrs.get("id") or ""
        if tag == "shreddit-post":
            self.posts.append(attrs)
        elif tag == "shreddit-comment":
            self.comments.append(attrs)
        elif tag == "shreddit-post-flair" and attrs.get("post-id"):
            self._open(f"flair:{attrs['post-id']}", text_only=True, tag=tag)
        elif tag == "div" and element_id.endswith("-rtjson-content") and element_id.startswith(("t3_", "t1_")):
            self._open(f"body:{element_id.split('-', 1)[0]}", text_only=False, tag=tag)
        elif tag == "div" and attrs.get("slot") == "post-removed-banner" and self.banner is None:
            self._open("banner", text_only=True, tag=tag)
        elif tag == "div" and element_id == "shreddit-redirect":
            self._in_redirect = 1
        elif tag == "ac-call" and self._in_redirect and self.redirect is None:
            match = re.search(r"location\.replace\(\s*[\"']([^\"']+)[\"']\s*\)", attrs.get("method") or "")
            if match:
                self.redirect = match.group(1)
        elif tag == "faceplate-partial" and attrs.get("slot") == "load-after" and attrs.get("src"):
            self.load_after = attrs["src"]
        elif tag in ("shreddit-feed", "shreddit-feed-page-loading"):
            self.has_feed = True

    def handle_startendtag(self, tag: str, attr_list: Any) -> None:
        self.handle_starttag(tag, attr_list)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def _open(self, key: str, text_only: bool, tag: str) -> None:
        # The element's own start tag was already counted by the captures open around it, not by this one
        self._captures.append(_Capture(key, text_only))

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self._in_redirect:
            self._in_redirect = 0
        if tag in VOID_TAGS:
            return
        for capture in list(self._captures):
            if capture.depth == 0:
                self._captures.remove(capture)
                self._close(capture)
            else:
                capture.depth -= 1
                if not capture.text_only:
                    capture.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        for capture in self._captures:
            capture.parts.append(data if capture.text_only else html.escape(data, quote=False))

    def _close(self, capture: _Capture) -> None:
        content = "".join(capture.parts)
        kind, _, key = capture.key.partition(":")
        if kind == "body":
            self.bodies[key] = content.strip()
        elif kind == "flair":
            self.flairs[key] = re.sub(r"\s+", " ", content).strip()
        elif kind == "banner":
            self.banner = re.sub(r"\s+", " ", content).strip()


def _parse(text: str) -> _ShredditParser:
    parser = _ShredditParser()
    parser.feed(text)
    parser.close()
    return parser


def _number(value: Optional[str], cast: Any = int) -> Any:
    try:
        return cast(float(value or 0)) if cast is int else cast(value or 0)
    except (TypeError, ValueError):
        return 0


def _created_utc(value: Optional[str]) -> float:
    """created-timestamp ("2026-12-13T14:16:44.685000+0000") as Unix seconds."""
    if not value:
        raise PageLayoutError("A post had no created-timestamp")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z").timestamp()
    except ValueError:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def removal_from_banner(banner: Optional[str]) -> Optional[str]:
    """The removed_by_category for a post page's removed banner, or None without one."""
    if not banner:
        return None
    lowered = banner.lower()
    for phrase, reason in BANNER_REASONS:
        if phrase in lowered:
            return reason
    # A banner this module doesn't know still means the post is gone
    return "removed"


def post_json(attrs: Dict[str, Optional[str]], parser: _ShredditParser, banner: Optional[str] = None) -> Dict[str, Any]:
    """One <shreddit-post>'s attributes as the post object of Reddit's .json (the fields reddit_json.py reads)."""
    fullname = attrs.get("id") or ""
    if not fullname.startswith("t3_") or not attrs.get("permalink"):
        raise PageLayoutError(f"A <shreddit-post> had no t3_ id or permalink: {fullname!r}")
    post_id = fullname[3:]
    kind = attrs.get("post-type") or "text"
    href = attrs.get("content-href") or ""
    author = attrs.get("author") or ""
    if "is-author-deleted" in attrs or not author:
        author = "[deleted]"
    post: Dict[str, Any] = {
        "id": post_id,
        "name": fullname,
        "title": attrs.get("post-title") or "",
        "author": author,
        "subreddit": attrs.get("subreddit-name") or (attrs.get("subreddit-prefixed-name") or "").removeprefix("r/"),
        "permalink": attrs["permalink"],
        "url": href,
        "created_utc": _created_utc(attrs.get("created-timestamp")),
        "score": _number(attrs.get("score")),
        "num_comments": _number(attrs.get("comment-count")),
        "upvote_ratio": round(_number(attrs.get("upvote-ratio"), float), 2) if attrs.get("upvote-ratio") else None,
        "is_self": kind in ("text", "multi_media"),
        "is_gallery": kind == "gallery",
        "is_video": kind == "video",
        "post_hint": {"image": "image", "multi_media": "self"}.get(kind),
        "stickied": "stickied" in attrs or "pinned" in attrs,
        "link_flair_text": parser.flairs.get(fullname) or None,
        "selftext_html": parser.bodies.get(fullname) or None,
        "removed_by_category": removal_from_banner(banner),
    }
    if kind == "crosspost":
        post["crosspost_parent_list"] = [{"permalink": href}]
    elif not post["is_self"]:
        post["url_overridden_by_dest"] = href
    return post


def comment_json(attrs: Dict[str, Optional[str]], parser: _ShredditParser) -> Optional[Dict[str, Any]]:
    """One <shreddit-comment> as a t1 child of Reddit's .json, or None for one without a body (collapsed or gone)."""
    thing = attrs.get("thingid") or ""
    body_html = parser.bodies.get(thing)
    if not body_html:
        return None
    body_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(body_html))).strip()
    return {"kind": "t1", "data": {
        "author": attrs.get("author") or "[deleted]",
        "score": _number(attrs.get("score")),
        "body": body_text,
        "body_html": body_html,
        "replies": "",
    }}


def _feed_path(path: str) -> Optional[tuple]:
    """(subreddit, sort) for a subreddit feed path such as /r/forhire/new, or None."""
    match = re.fullmatch(r"/r/(\w+)(?:/(\w+))?", path)
    if not match:
        return None
    sort = (match.group(2) or "hot").lower()
    return (match.group(1), sort) if sort in FEED_SORTS else None


def www_url(json_url: str) -> Optional[str]:
    """
    The www.reddit.com page holding the same data as a subreddit feed or post .json URL from reddit_json.json_url(),
    or None for any other .json URL (profiles, /api/info), which have no such page. A feed page past the first is
    the /svc/shreddit/community-more-posts/ fragment its page loads when scrolled, which takes "after" as the
    base64 of the last post's fullname.
    """
    parts = urlsplit(json_url)
    path = parts.path.removesuffix(".json").rstrip("/")
    query = {k: v[-1] for k, v in parse_qs(parts.query).items() if k not in ("raw_json", "limit")}
    if re.fullmatch(r"/r/\w+/comments/\w+(?:/[^/]+)?", path):
        return f"{WWW}{path}/"
    feed = _feed_path(path)
    if not feed:
        return None
    sub, sort = feed
    after = query.pop("after", None)
    extra = {k: v for k, v in query.items() if k == "t"}
    if after:
        cursor = base64.b64encode(after.encode()).decode()
        return f"{WWW}/svc/shreddit/community-more-posts/{sort}/?" + urlencode({"after": cursor, "name": sub, **extra})
    return f"{WWW}/r/{sub}/{sort}/" + (f"?{urlencode(extra)}" if extra else "")


def _after_cursor(load_after: Optional[str]) -> Optional[str]:
    """The fullname ("t3_...") a feed's next page starts after, from its load-after fragment's URL."""
    if not load_after:
        return None
    cursor = (parse_qs(urlsplit(html.unescape(load_after)).query).get("after") or [""])[-1]
    if not cursor:
        return None
    try:
        decoded = base64.b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    return decoded if decoded.startswith("t3_") else None


class Redirect(Exception):
    """A page that only sends the browser to another URL (with removed_by_category if that URL says why)."""

    def __init__(self, url: str, removed_by_category: Optional[str] = None):
        super().__init__(url)
        self.url = url
        self.removed_by_category = removed_by_category


def page_json(page_url: str, text: str) -> Any:
    """
    The .json response for a www.reddit.com feed or post page from www_url(): a Listing for a feed, or
    [post Listing, comment Listing] for a post. Raises Redirect for a page that only redirects, and
    PageLayoutError if the page has none of the elements it should.
    """
    parser = _parse(text)
    path = urlsplit(page_url).path
    if "/comments/" in path:
        post_id = path.split("/comments/")[1].split("/")[0]
        attrs = next((p for p in parser.posts if p.get("id") == f"t3_{post_id}"), None)
        if attrs is None:
            if parser.redirect:
                slug = parser.redirect.rstrip("/").rsplit("/", 1)[-1]
                target = parser.redirect if parser.redirect.startswith("http") else WWW + parser.redirect
                raise Redirect(target, REMOVED_SLUGS.get(slug))
            raise PageLayoutError(f"Reddit's page for {page_url} has no <shreddit-post>; its HTML may have changed")
        comments = [c for c in (comment_json(a, parser) for a in parser.comments) if c]
        return [
            {"kind": "Listing", "data": {"children": [{"kind": "t3", "data": post_json(attrs, parser, parser.banner)}], "after": None}},
            {"kind": "Listing", "data": {"children": comments, "after": None}},
        ]
    if not parser.posts and not parser.has_feed:
        if parser.redirect:
            # A subreddit's feed asked for with its name in the wrong case goes to the right one
            raise Redirect(parser.redirect if parser.redirect.startswith("http") else WWW + parser.redirect)
        raise PageLayoutError(f"Reddit's page for {page_url} has no feed or posts; its HTML may have changed")
    children = [{"kind": "t3", "data": post_json(attrs, parser)} for attrs in parser.posts]
    return {"kind": "Listing", "data": {"children": children, "after": _after_cursor(parser.load_after) if children else None}}
