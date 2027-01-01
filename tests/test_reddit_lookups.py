"""Reddit lookups: a blocked profile lookup falls back, pasted links without https:// work, and an unreadable
search page isn't reported as "no results"."""

from __future__ import annotations

import asyncio

import pytest

from reddit import scrape_profile, scrape_search
from reddit.reddit_json import json_url


class Fetcher:
    def __init__(self, data=None, error=None, blocked=False, html=""):
        self.data, self.error, self.json_blocked, self.html, self.page = data, error, blocked, html, self

    async def get_json(self, url):
        if self.error:
            raise RuntimeError(self.error)
        return self.data

    async def get(self, url):
        return 200, self.html

    async def evaluate(self, script, html):
        return [[], None]


def about(fetcher):
    return asyncio.run(scrape_profile.fetch_about(fetcher, "u", "someone", True))


def test_profile_lookup():
    assert about(Fetcher({"data": {"name": "someone"}})) == {"name": "someone"}
    assert about(Fetcher({"kind": "Listing", "data": {"children": []}}, blocked=True)) == {}
    assert about(Fetcher(error="did not return JSON", blocked=True)) == {}
    with pytest.raises(RuntimeError, match="not found"):
        about(Fetcher(error="Reddit returned HTTP 404 for u"))
    with pytest.raises(RuntimeError, match="HTTP 500"):
        about(Fetcher(error="Reddit returned HTTP 500 for u"))


def test_a_profile_page_that_does_not_load_still_has_the_totals():
    class Page:
        async def get(self, url):
            return 500, ""

    sidebar = asyncio.run(scrape_profile.fetch_sidebar(Page(), "someone", True))
    assert sidebar["total_posts"] is None and sidebar["total_comments"] is None


@pytest.mark.parametrize("link", ["reddit.com/r/a/comments/b", "www.reddit.com/r/a/comments/b/", "/r/a/comments/b"])
def test_links_without_a_scheme(link):
    assert json_url(link) == "https://www.reddit.com/r/a/comments/b/.json?raw_json=1"


def test_an_unreadable_search_page_is_not_zero_results():
    url = scrape_search.build_search_url("x")
    with pytest.raises(RuntimeError, match="doesn't say there are none"):
        asyncio.run(scrape_search.fetch_results(Fetcher(html="<script>no results</script><p>Checking</p>"), url))
    empty = "<div>Hm... we couldn\u2019t find any results for <b>x</b></div>"
    assert asyncio.run(scrape_search.fetch_results(Fetcher(html=empty), url)) == ([], None)
