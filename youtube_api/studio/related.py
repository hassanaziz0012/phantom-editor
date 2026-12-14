"""
Set a Short's "Related video" (the long video it links to) in YouTube Studio.

Neither the Data API nor plain HTTP to Studio can do this. The Data API has no field for it,
and Studio's video_manager/metadata_update only applies `videoLinkageShortsAttribution`
when the request carries a BotGuard attestation that Studio's page JS creates. Without
one, Studio answers 200 and drops the field. So this drives Studio's edit page in the
logged-in p9222 Chrome profile, the same one `phantom studio login` reads cookies from. It
starts that Chrome headless if it isn't running, and only closes it if it started it.

Read the link back with content.get_related_video() (plain HTTP).

Studio's picker only offers the channel's public and unlisted videos, so the long video
must not be private (or scheduled) when its Shorts are linked.
"""

from __future__ import annotations

import asyncio
from typing import Optional

from youtube_api.studio.session import STUDIO_ORIGIN, StudioError

TIMEOUT_MS = 45000


CONCURRENT_TABS = 2   # Studio edit pages open side by side in the one Chrome (headless tabs are not cheap)


async def _link_in_tab(browser, video_id: str, related_id: str, related_title: Optional[str]) -> None:
    """Set the related video on one Short in its own tab. Raises StudioError."""
    from browser.cdp import new_background_page

    page = await new_background_page(browser.contexts[0])
    try:
        await page.set_viewport_size({"width": 1400, "height": 1000})
        await page.goto(f"{STUDIO_ORIGIN}/video/{video_id}/edit", wait_until="domcontentloaded")
        trigger = page.locator("#linked-video-editor-link")
        # Headless Chrome first gets an "unsupported browser" page
        skip = page.get_by_text("SKIP TO YOUTUBE STUDIO")
        await trigger.or_(skip).first.wait_for(timeout=TIMEOUT_MS)
        if await skip.is_visible():
            await skip.click()
        await trigger.wait_for(timeout=TIMEOUT_MS)
        await trigger.click()

        dialog = page.locator("ytcp-video-pick-dialog")
        card = dialog.locator(f"ytcp-entity-card:has([style*='/vi/{related_id}/'])")
        await dialog.locator("ytcp-entity-card").first.wait_for(timeout=TIMEOUT_MS)
        if not await card.count() and related_title:
            await dialog.locator("input").first.fill(related_title)
            await page.wait_for_timeout(3000)
        if not await card.count():
            raise StudioError(f"{related_id} isn't in Studio's related-video picker "
                              "(it only lists public and unlisted videos of this channel)")
        await card.first.click()

        save = page.get_by_role("button", name="Save")
        await page.wait_for_function(
            "() => [...document.querySelectorAll('button[aria-label=Save]')].some(b => b.getAttribute('aria-disabled') !== 'true')",
            timeout=TIMEOUT_MS,
        )
        async with page.expect_response(lambda r: "video_manager/metadata_update" in r.url, timeout=TIMEOUT_MS) as info:
            await save.first.click()
        body = await (await info.value).json()
        code = (body.get("overallResult") or {}).get("resultCode")
        if code != "UPDATE_SUCCESS":
            raise StudioError(f"Studio didn't save the related video: {code or body}")
    except StudioError:
        raise
    except Exception as e:
        raise StudioError(f"setting the related video in Studio failed: {e}") from e
    finally:
        await page.close()


class RelatedLinker:
    """One Chrome and one event loop for any number of related-video links.

    Use as a context manager. Chrome is only started (or attached to) at the first set_many(), and is
    closed at the end only if this started it. set_many() can be called again, so a caller can retry
    the failures without launching Chrome again.
    """

    def __init__(self) -> None:
        self._runner: Optional[asyncio.Runner] = None
        self._playwright = None
        self._browser = None
        self._started = False
        self.launches = 0   # Chrome starts/attaches, for tests and logs

    def __enter__(self) -> "RelatedLinker":
        self._runner = asyncio.Runner()
        return self

    def __exit__(self, *exc) -> None:
        try:
            self._runner.run(self._stop())
        finally:
            self._runner.close()

    async def _start(self) -> None:
        if self._browser is not None:
            return
        from playwright.async_api import async_playwright
        from browser.cdp import CDP_PORT, PROFILE_DIR, ensure_chrome_cdp, is_cdp_ready

        self._started = not is_cdp_ready(CDP_PORT)
        endpoint = ensure_chrome_cdp(PROFILE_DIR, CDP_PORT, headless=self._started)
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.connect_over_cdp(endpoint)
        self.launches += 1

    async def _stop(self) -> None:
        if self._browser is None:
            return
        try:
            if self._started:
                # Only close a Chrome we started; the user's own stays open
                cdp = await self._browser.new_browser_cdp_session()
                await cdp.send("Browser.close")
        finally:
            await self._playwright.stop()
            self._browser = self._playwright = None

    async def _link_one(self, video_id: str, related_id: str, related_title: Optional[str]) -> None:
        await _link_in_tab(self._browser, video_id, related_id, related_title)

    async def _set_many(self, pairs) -> dict[str, Optional[Exception]]:
        await self._start()
        gate = asyncio.Semaphore(CONCURRENT_TABS)
        results: dict[str, Optional[Exception]] = {}

        async def one(video_id, related_id, related_title):
            async with gate:
                try:
                    await self._link_one(video_id, related_id, related_title)
                    results[video_id] = None
                except Exception as e:
                    results[video_id] = e if isinstance(e, StudioError) else StudioError(
                        f"setting the related video in Studio failed: {e}")

        await asyncio.gather(*(one(*pair) for pair in pairs))
        return results

    def set_many(self, pairs) -> dict[str, Optional[Exception]]:
        """Link each (video_id, related_id, related_title). Returns {video_id: None, or the StudioError}."""
        pairs = list(pairs)
        if not pairs:
            return {}
        return self._runner.run(self._set_many(pairs))


async def set_related_many(pairs) -> dict[str, Optional[Exception]]:
    """Link every (video_id, related_id, related_title) in one Chrome, one tab per Short.

    Returns {video_id: None on success, else the StudioError}; one failure doesn't stop the rest.
    """
    linker = RelatedLinker()
    try:
        return await linker._set_many(list(pairs))
    finally:
        await linker._stop()


def set_related_video(video_id: str, related_id: str, related_title: Optional[str] = None) -> None:
    """Link the Short ``video_id`` to ``related_id`` through Studio's edit page. Raises StudioError.

    ``related_title`` is typed into the picker's search when the video isn't in its first page.
    """
    error = asyncio.run(set_related_many([(video_id, related_id, related_title)]))[video_id]
    if error:
        raise error
