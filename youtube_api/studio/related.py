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

from youtube_api.studio.session import STUDIO_ORIGIN, StudioError

TIMEOUT_MS = 45000


async def _set(video_id: str, related_id: str, related_title: str | None) -> None:
    from playwright.async_api import async_playwright
    from browser.cdp import CDP_PORT, PROFILE_DIR, ensure_chrome_cdp, is_cdp_ready

    started = not is_cdp_ready(CDP_PORT)
    endpoint = ensure_chrome_cdp(PROFILE_DIR, CDP_PORT, headless=started)
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        page = await browser.contexts[0].new_page()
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
            try:
                await page.close()
            finally:
                # Even if closing the tab failed, don't leave the headless Chrome we started running
                if started:
                    cdp = await browser.new_browser_cdp_session()
                    await cdp.send("Browser.close")


def set_related_video(video_id: str, related_id: str, related_title: str | None = None) -> None:
    """Link the Short ``video_id`` to ``related_id`` through Studio's edit page. Raises StudioError.

    ``related_title`` is typed into the picker's search when the video isn't in its first page.
    """
    asyncio.run(_set(video_id, related_id, related_title))
