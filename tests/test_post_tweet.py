"""Posting a tweet: a small Chrome window doesn't break it, and a failure says whether the tweet is out."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from browser.cdp import PAGE_SIZE, ensure_page_size
from twitter import post_tweet as pt


class Button:
    def __init__(self, error=None):
        self.error = error

    async def click(self):
        if self.error:
            raise self.error


def run(monkeypatch, fill=None, click=None, confirm=None, resolve=None):
    @asynccontextmanager
    async def page(**_):
        yield None

    def step(error, result=None):
        async def go(*_):
            if error:
                raise error
            return result
        return go

    monkeypatch.setattr(pt, "scraper_page", page)
    monkeypatch.setattr(pt, "_fill_composer", step(fill, (None, Button(click))))
    monkeypatch.setattr(pt, "_confirm_posted", step(confirm))
    monkeypatch.setattr(pt, "_resolve_unclear", step(resolve))
    asyncio.run(pt._run_post_tweet("hello"))


def test_failing_before_the_click_is_surely_not_posted(monkeypatch):
    with pytest.raises(pt.NotPosted) as e:
        run(monkeypatch, fill=PlaywrightError("Timeout 30000ms exceeded.\nCall log:\n  - waiting"))
    assert str(e.value) == f"{pt.NOT_POSTED}: Timeout 30000ms exceeded."


def test_failing_after_the_click_is_unclear(monkeypatch):
    with pytest.raises(pt.UnclearOutcome):
        run(monkeypatch, confirm=PlaywrightError("Target closed"))


def test_a_failed_click_is_settled_by_the_profile(monkeypatch):
    run(monkeypatch, click=PlaywrightError("Timeout"))  # found there: posted
    with pytest.raises(pt.UnclearOutcome):
        run(monkeypatch, click=PlaywrightError("Timeout"), resolve=pt.UnclearOutcome("not there"))


TWEET = "🎬 It’s out, 3 tips inside! 🚀 https://youtu.be/abcdefghijk"
# As X shows it: emoji are images, and the link is shortened with its start hidden
SHOWN = '<img alt="🎬"> It’s out, 3 tips inside! <img alt="🚀"> <a><span>https://</span>youtu.be/abcde…</a>'


def find(monkeypatch, content, shown=SHOWN, minutes_ago=1):
    """Looks for `content` on a fake profile page with one tweet on it."""
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    page_html = (f'<article><div data-testid="tweetText">{shown}</div>'
                 f'<a href="/me/status/1"><time datetime="{at}">1m</time></a></article>')
    monkeypatch.setattr(pt, "my_handle", lambda: "me")

    async def go():
        async with async_playwright() as p:
            try:
                browser = await p.chromium.launch(channel="chrome")
            except PlaywrightError:
                pytest.skip("no Chrome here")
            page = await browser.new_page()
            await page.route("**/*", lambda route: route.fulfill(body=page_html, content_type="text/html; charset=utf-8"))
            try:
                await pt._resolve_unclear(page, content)
            finally:
                await browser.close()
    asyncio.run(go())


def test_a_tweet_with_emoji_and_a_link_is_found(monkeypatch, capsys):
    find(monkeypatch, TWEET)
    assert "https://x.com/me/status/1" in capsys.readouterr().out


@pytest.mark.parametrize("content, minutes_ago", [("Something else", 1), ("🎬 It’s out", 1), (TWEET, 60), ("🎬", 1)])
def test_a_tweet_that_is_not_found_is_unclear(monkeypatch, content, minutes_ago):
    with pytest.raises(pt.UnclearOutcome) as e:
        find(monkeypatch, content, minutes_ago=minutes_ago)
    assert pt.NOT_POSTED not in str(e.value) and "Check https://x.com/me first" in str(e.value)


@pytest.mark.parametrize("window, expected", [((1344, 171), (1344, PAGE_SIZE[1])), ((1400, 1000), (1400, 1000))])
def test_only_a_small_window_gets_a_workable_size(window, expected):
    async def size():
        async with async_playwright() as p:
            try:
                browser = await p.chromium.launch(channel="chrome")
            except PlaywrightError:
                pytest.skip("no Chrome here")
            page = await browser.new_page(viewport={"width": window[0], "height": window[1]})
            await ensure_page_size(page)
            got = await page.evaluate("[innerWidth, innerHeight]")
            await browser.close()
            return tuple(got)
    assert asyncio.run(size()) == expected
