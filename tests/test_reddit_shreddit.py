"""Reading www.reddit.com pages while Reddit blocks .json (reddit/shreddit.py), and the fetcher's fallbacks.

The fixtures are cut-down copies of real pages from December 2026, keeping only the elements shreddit.py reads,
with made-up names: the repo is public.
"""

import asyncio
from typing import Any, Dict, List, Tuple

import pytest

from reddit import shreddit
from reddit.fetcher import JsonBlockedError, RedditFetcher, RedditRedirectError
from reddit.reddit_json import check_post_data, collect_feed_items, feed_item_fields, info_item_fields, listing_data, post_fields
from reddit.serve import scrape_info

BLOCK_PAGE = "<body class=theme-beta><div>Your request has been blocked by network security.</div></body>"


def post_el(post_id: str, title: str = "[Hiring] Python dev", author: str = "someone", post_type: str = "text",
            href: str = "", flair: str = "Hiring", body: str = "<p>We pay <b>$40/hr</b> &amp; more.</p><p>Remote.</p>",
            extra: str = "") -> str:
    permalink = f"/r/forhire/comments/{post_id}/slug_{post_id}/"
    href = href or f"https://www.reddit.com{permalink}"
    return f'''
<shreddit-post class="block relative" permalink="{permalink}" content-href="{href}" comment-count="3" view-context="SubredditFeed"
  created-timestamp="2026-12-13T14:16:44.685000+0000" domain="self.forhire" id="t3_{post_id}" post-title="{title}"
  post-type="{post_type}" score="7" upvote-ratio="0.875" subreddit-prefixed-name="r/forhire" author="{author}" subreddit-name="forhire" {extra}>
  <shreddit-post-flair slot="post-flair" post-id="t3_{post_id}"><a href="/r/forhire/?f=x"><ac-track></ac-track>
    <span class="x"><div aria-label="Flair: {flair}" class="flair-content"> {flair} </div></span></a></shreddit-post-flair>
  <shreddit-post-text-body slot="text-body" post-id="t3_{post_id}"><div class="text-neutral-content" slot="text-body">
    <div class="mb-xs"><div id="t3_{post_id}-post-rtjson-content" class="md">{body}<img src="x.png"><br></div></div></div>
  </shreddit-post-text-body>
</shreddit-post>'''


def feed_page(*posts: str, after: str = "dDNfYmJi") -> str:
    load_after = (f'<faceplate-partial slot="load-after" id="partial-more-posts-{after}" loading="programmatic" '
                  f'src="/svc/shreddit/community-more-posts/new/?after={after}%3D%3D&amp;name=forhire&amp;feedLength=4" method="GET">'
                  '</faceplate-partial>') if after else ""
    return f'<!DOCTYPE html><html><head><style>.a{{}}</style></head><body><shreddit-feed navigation-session-id="x">{"".join(posts)}</shreddit-feed>{load_after}</body></html>'


def post_page(post_id: str, banner: str = "", comments: str = "", **kwargs: Any) -> str:
    banner_html = f'<div slot="post-removed-banner"><span class="x"><svg><path d="M1"></path></svg><span class="y"> {banner} </span></span></div>' if banner else ""
    return f"<html><body>{post_el(post_id, **kwargs).replace('</shreddit-post>', banner_html + '</shreddit-post>')}<shreddit-comment-tree>{comments}</shreddit-comment-tree></body></html>"


def comment_el(comment_id: str, author: str, text: str, score: int = 2, depth: int = 0) -> str:
    return f'''<shreddit-comment author="{author}" thingId="t1_{comment_id}" depth="{depth}" score="{score}" postId="t3_aaa">
  <details><summary><div slot="commentAvatar"><img src="a.png"></div></summary>
  <div class="md text-14" id="t1_{comment_id}-comment-rtjson-content" slot="comment"><p>{text}</p></div></details>
</shreddit-comment>'''


def redirect_shell(target: str) -> str:
    return f'''<html><body><div id="canonical-url-updater" value="https://www.reddit.com{target}"></div>
<div id="shreddit-redirect"><ac-call delay="0" method="location.replace(&quot;{target}&quot;)" target="window" trigger="init"></ac-call></div>
<faceplate-partial name="Hotkeys" src="/svc/shreddit/partial/x"></faceplate-partial></body></html>'''


FEED_URL = "https://www.reddit.com/r/forhire/new/"
POST_URL = "https://www.reddit.com/r/forhire/comments/aaa/slug_aaa/"


# ---- URL mapping -----------------------------------------------------------------------------------------------

def test_www_url_maps_feeds_and_posts():
    assert shreddit.www_url("https://www.reddit.com/r/forhire/new/.json?limit=25&raw_json=1") == FEED_URL
    # Later pages are the fragment the page loads on scroll, keyed by the base64 of the last post's fullname
    assert shreddit.www_url("https://www.reddit.com/r/forhire/new/.json?limit=25&after=t3_1yjva5r&raw_json=1") == \
        "https://www.reddit.com/svc/shreddit/community-more-posts/new/?after=dDNfMXlqdmE1cg%3D%3D&name=forhire"
    assert shreddit.www_url("https://www.reddit.com/r/forhire/top/.json?t=week&raw_json=1") == "https://www.reddit.com/r/forhire/top/?t=week"
    assert shreddit.www_url("https://www.reddit.com/r/forhire/comments/aaa/slug/.json?raw_json=1") == "https://www.reddit.com/r/forhire/comments/aaa/slug/"
    assert shreddit.www_url("https://www.reddit.com/api/info/.json?id=t3_aaa&raw_json=1") is None
    assert shreddit.www_url("https://www.reddit.com/user/someone/submitted/.json") is None


# ---- Feeds -------------------------------------------------------------------------------------------------------

def test_feed_page_reads_every_post_and_the_next_cursor():
    page = feed_page(post_el("aaa"), post_el("bbb", title="[For Hire] Me &amp; you", flair="For Hire",
                                             post_type="image", href="https://i.redd.it/x.png", body=""))
    listing = listing_data(FEED_URL, shreddit.page_json(FEED_URL, page))
    assert listing["after"] == "t3_bbb"
    first, second = (feed_item_fields(c["data"]) for c in listing["children"])
    assert first["title"] == "[Hiring] Python dev"
    assert first["author"] == "u/someone"
    assert first["flair"] == "Hiring"
    assert first["created_timestamp"].startswith("2026-12-13T14:16:44")
    assert first["body_snippet"] == "We pay $40/hr & more.\nRemote."
    assert (first["upvotes"], first["comments_n"], first["post_type"]) == ("7", "3", "text")
    assert first["url"] == "https://www.reddit.com/r/forhire/comments/aaa/slug_aaa/"
    assert second["title"] == "[For Hire] Me & you"
    assert (second["post_type"], second["body_snippet"]) == ("image", "[Image: https://i.redd.it/x.png]")


def test_last_feed_page_has_no_cursor():
    listing = listing_data(FEED_URL, shreddit.page_json(FEED_URL, feed_page(post_el("aaa"), after="")))
    assert listing["after"] is None


def test_page_without_feed_or_posts_is_a_layout_error():
    with pytest.raises(shreddit.PageLayoutError):
        shreddit.page_json(FEED_URL, "<html><body><div>Something new</div></body></html>")


def test_collect_feed_items_pages_through_www_pages():
    pages = {
        FEED_URL: feed_page(post_el("aaa"), post_el("bbb")),
        "https://www.reddit.com/svc/shreddit/community-more-posts/new/?after=dDNfYmJi&name=forhire":
            feed_page(post_el("ccc"), post_el("ddd"), after="dDNfZGRk"),
    }

    async def fetch_listing(json_url: str) -> Dict[str, Any]:
        url = shreddit.www_url(json_url)
        return listing_data(url, shreddit.page_json(url, pages[url]))

    items = asyncio.run(collect_feed_items(fetch_listing, FEED_URL, 3))
    assert [i["url"].split("/")[-3] for i in items] == ["aaa", "bbb", "ccc"]


# ---- Post pages --------------------------------------------------------------------------------------------------

def test_post_page_reads_post_and_comments():
    comments = comment_el("c1", "AutoModerator", "Include a budget") + comment_el("c2", "dev", "Interested, <a href='#'>DM</a> sent", depth=1)
    data = check_post_data(POST_URL, shreddit.page_json(POST_URL, post_page("aaa", comments=comments)))
    fields = post_fields(POST_URL, data, 10)
    assert fields["title"] == "[Hiring] Python dev"
    assert fields["body"] == "We pay $40/hr & more.\n\nRemote."
    assert (fields["subreddit"], fields["author"], fields["upvote_ratio"]) == ("forhire", "someone", "0.88")
    assert fields["top_comments"] == [
        {"author": "AutoModerator", "score": "2", "text": "Include a budget"},
        {"author": "dev", "score": "2", "text": "Interested, DM sent"},
    ]


@pytest.mark.parametrize("banner, reason", [
    ("Sorry, this post was deleted by the person who originally posted it.", "deleted"),
    ("Sorry, this post has been removed by the moderators of r/forhire.", "moderator"),
    ("Sorry, this post was removed by Reddit’s filters.", "reddit"),
    ("Sorry, this post is gone for a reason nobody has seen before.", "removed"),
])
def test_removed_banner_sets_removed_by_category(banner, reason):
    data = shreddit.page_json(POST_URL, post_page("aaa", banner=banner))
    assert info_item_fields(data[0]["data"]["children"][0]["data"])["removed_by_category"] == reason


def test_author_deleted_post():
    data = shreddit.page_json(POST_URL, post_page("aaa", author="[deleted]", extra="is-author-deleted"))
    assert info_item_fields(data[0]["data"]["children"][0]["data"])["author"] == "[deleted]"


def test_redirect_shells():
    with pytest.raises(shreddit.Redirect) as removed:
        shreddit.page_json(POST_URL, redirect_shell("/r/forhire/comments/aaa/removed_by_moderator/"))
    assert removed.value.removed_by_category == "moderator"
    assert removed.value.url == "https://www.reddit.com/r/forhire/comments/aaa/removed_by_moderator/"
    with pytest.raises(shreddit.Redirect) as slug:
        shreddit.page_json("https://www.reddit.com/r/forhire/comments/aaa/", redirect_shell("/r/forhire/comments/aaa/slug_aaa/"))
    assert slug.value.removed_by_category is None


def test_feed_with_the_wrong_case_redirects():
    with pytest.raises(shreddit.Redirect) as redirect:
        shreddit.page_json("https://www.reddit.com/r/developerjobs/new/", redirect_shell("/r/DeveloperJobs/new/"))
    assert redirect.value.url == "https://www.reddit.com/r/DeveloperJobs/new/"


def test_fetcher_follows_a_feed_redirect():
    json_url = "https://www.reddit.com/r/developerjobs/new/.json?limit=25&raw_json=1"
    page = FakePage({
        json_url: (403, BLOCK_PAGE),
        "https://www.reddit.com/r/developerjobs/new/": (200, redirect_shell("/r/DeveloperJobs/new/")),
        "https://www.reddit.com/r/DeveloperJobs/new/": (200, feed_page(post_el("aaa"), after="")),
    })
    data = asyncio.run(RedditFetcher(page).get_json(json_url))
    assert [c["data"]["id"] for c in data["data"]["children"]] == ["aaa"]


def test_json_rate_limit_reads_the_page_instead_of_waiting():
    json_url = "https://www.reddit.com/r/forhire/new/.json?limit=25&raw_json=1"
    page = FakePage({json_url: (429, ""), FEED_URL: (200, feed_page(post_el("aaa"), after=""))})
    fetcher = RedditFetcher(page)
    data = asyncio.run(fetcher.get_json(json_url))
    assert [c["data"]["id"] for c in data["data"]["children"]] == ["aaa"]
    assert page.calls == [json_url, FEED_URL]
    # The page request wasn't held up by the .json limit's pause
    assert fetcher.paused_until.get("pages", 0) == 0


def test_post_page_without_post_or_redirect_is_a_layout_error():
    with pytest.raises(shreddit.PageLayoutError):
        shreddit.page_json(POST_URL, "<html><body><main>Reddit redesigned again</main></body></html>")


# ---- The fetcher, with a fake tab ------------------------------------------------------------------------------

class FakePage:
    """Answers the fetcher's evaluate() calls from a URL -> (status, text) map, recording what was asked."""

    def __init__(self, responses: Dict[str, Tuple[int, str]]):
        self.responses = responses
        self.calls: List[str] = []

    async def evaluate(self, script: str, args: List[Any]) -> Any:
        url = args[0]
        self.calls.append(url)
        status, text = self.responses[url]
        return [status, text, {"x-ratelimit-remaining": "500", "x-ratelimit-reset": "300", "retry-after": None}]


def test_cross_origin_redirect_fails_at_once_without_retrying():
    page = FakePage({FEED_URL: (0, "")})
    with pytest.raises(RedditRedirectError):
        asyncio.run(RedditFetcher(page).get(FEED_URL))
    assert page.calls == [FEED_URL]


def test_blocked_json_falls_back_to_www_pages():
    json_url = "https://www.reddit.com/r/forhire/comments/aaa/slug_aaa/.json?raw_json=1"
    page = FakePage({
        json_url: (403, BLOCK_PAGE),
        POST_URL: (200, post_page("aaa")),
    })
    fetcher = RedditFetcher(page)
    data = asyncio.run(fetcher.get_json(json_url))
    assert fetcher.json_blocked
    assert data[0]["data"]["children"][0]["data"]["id"] == "aaa"
    # Once blocked, it goes straight to the page
    page.calls.clear()
    asyncio.run(fetcher.get_json(json_url))
    assert page.calls == [POST_URL]


def test_info_reads_post_pages_while_json_is_blocked():
    info_json = "https://www.reddit.com/api/info/.json?id=t3_aaa,t3_bbb,t3_ccc,t3_ddd&raw_json=1"
    page = FakePage({
        info_json: (403, BLOCK_PAGE),
        POST_URL: (200, post_page("aaa")),
        "https://www.reddit.com/r/forhire/comments/bbb/slug_bbb/": (200, redirect_shell("/r/forhire/comments/bbb/removed_by_moderator/")),
        # No permalink given: the bare URL redirects to the slugged one
        "https://www.reddit.com/comments/ccc/": (200, redirect_shell("/r/forhire/comments/ccc/slug_ccc/")),
        "https://www.reddit.com/r/forhire/comments/ccc/slug_ccc/": (200, post_page("ccc", banner="Sorry, this post was removed by Reddit’s filters.")),
        "https://www.reddit.com/r/forhire/comments/ddd/slug_ddd/": (503, "busy"),
    })
    request = {"ids": ["aaa", "t3_bbb", "ccc", "ddd"], "urls": {
        "aaa": POST_URL,
        "bbb": "https://www.reddit.com/r/forhire/comments/bbb/slug_bbb/",
        "ddd": "https://www.reddit.com/r/forhire/comments/ddd/slug_ddd/",
    }}
    fetcher = RedditFetcher(page)
    import reddit.fetcher as fetcher_module
    original = fetcher_module.TRANSIENT_BACKOFF
    fetcher_module.TRANSIENT_BACKOFF = (0, 0, 0)
    try:
        result = asyncio.run(scrape_info(fetcher, request))
    finally:
        fetcher_module.TRANSIENT_BACKOFF = original
    reasons = {p["id"]: p["removed_by_category"] for p in result["posts"]}
    assert reasons == {"aaa": None, "bbb": "moderator", "ccc": "reddit"}
    # A page that couldn't be read is reported, not left out (which would read as deleted)
    assert [u["id"] for u in result["unchecked"]] == ["ddd"]


def test_info_with_unknown_layout_fails_the_whole_lookup():
    info_json = "https://www.reddit.com/api/info/.json?id=t3_aaa&raw_json=1"
    page = FakePage({info_json: (403, BLOCK_PAGE), POST_URL: (200, "<html><body>new layout</body></html>")})
    with pytest.raises(shreddit.PageLayoutError):
        asyncio.run(scrape_info(RedditFetcher(page), {"ids": ["aaa"], "urls": {"aaa": POST_URL}}))


def test_api_info_has_no_page_fallback():
    info_json = "https://www.reddit.com/api/info/.json?id=t3_aaa&raw_json=1"
    fetcher = RedditFetcher(FakePage({info_json: (403, BLOCK_PAGE)}))
    with pytest.raises(JsonBlockedError):
        asyncio.run(fetcher.get_json(info_json))
