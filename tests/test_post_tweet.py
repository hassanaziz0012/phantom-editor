"""Posting a tweet: a small Chrome window doesn't break it, and a failure says whether the tweet is out."""

import asyncio
from contextlib import asynccontextmanager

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
    with pytest.raises(pt.NotPosted):
        run(monkeypatch, click=PlaywrightError("Timeout"), resolve=pt.NotPosted("not there"))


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
