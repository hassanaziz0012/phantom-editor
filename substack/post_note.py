#!/usr/bin/env python3
"""
Substack Notes Publisher
========================
Automates creating and posting Substack Notes with text, image(s), and video attachments
using Playwright over Chrome DevTools Protocol (CDP).

Adheres to:
- Persistent Chrome CDP Architecture (browser/cdp.py)
- Role & Accessibility-first element selectors (get_by_role, get_by_text)
- Text arguments are always text; use -f for a file

Usage:
    # Open default $EDITOR to compose note
    phantom publish substack

    # Note from a file
    phantom publish substack -f ./note.txt

    # Text-only note
    phantom publish substack "Just launched our new automation pipeline!"

    # Note with image(s)
    phantom publish substack "Check out our architecture diagram:" -i ./diagram.png

    # Note with multiple images
    phantom publish substack "Visual updates:" -i ./img1.png ./img2.png

    # Note with video
    phantom publish substack "Demo video below:" -v ./demo.mp4
"""

import argparse
import asyncio
import os
import re
import sys
import time
from pathlib import Path
from typing import List, Optional, Union

from playwright.async_api import Error as PlaywrightError, Page

from browser.cdp import scraper_page
from shared.posting import read_post_text, validate_media
from substack import api

# ==============================================================================
# Configuration & Constants
# ==============================================================================
SUBSTACK_URL = "https://substack.com/home"

# ==============================================================================
# Substack Note Publishing Workflow
# ==============================================================================
_OWN_NOTES_JS = """() => [...document.querySelectorAll('a[href*="/note/"]')].map(a => {
    let el = a, txt = '';
    for (let i = 0; i < 8 && el; i++, el = el.parentElement) {
        txt = el.innerText || '';
        if (txt.length > 40) break;
    }
    return {href: a.href.split('?')[0], text: txt};
})"""


async def _own_handle(page: Page) -> Optional[str]:
    """
    The logged-in user's handle: SUBSTACK_HANDLE if set, otherwise from the profile API
    (which needs the page to be on substack.com so the request carries the session cookies).
    """
    handle = os.environ.get("SUBSTACK_HANDLE", "").strip().lstrip("@")
    if not handle:
        handle = await page.evaluate(
            """async () => {
                const r = await fetch('/api/v1/user/profile/self', {credentials: 'include'});
                return r.ok ? ((await r.json()).handle || '') : '';
            }"""
        )
    return handle if handle and re.fullmatch(r"[\w.-]+", handle) else None


async def _own_notes(page: Page, handle: str, wait_for_note: bool = False) -> Optional[List[dict]]:
    """
    The notes (link and card text) shown on the user's own profile, or None if the profile didn't load.
    With ``wait_for_note`` an empty profile is waited on for up to 10 s, since notes render after the page.
    """
    await page.goto(f"https://substack.com/@{handle}", wait_until="domcontentloaded")
    if not page.url.lower().startswith(f"https://substack.com/@{handle}".lower()):
        return None
    if wait_for_note:
        try:
            await page.wait_for_selector('a[href*="/note/"]', timeout=10000)
        except PlaywrightError:
            return []
        # The rest of the notes render just after the first one
        await page.wait_for_timeout(1000)
    return await page.evaluate(_OWN_NOTES_JS)


async def _find_new_note_url(page: Page, handle: str, before: Optional[set], text: str) -> Optional[str]:
    """
    Link to the note that wasn't on the profile before posting (never someone else's, never an older one).
    When the "before" snapshot is missing, falls back to the newest note whose card holds the start of our text.
    """
    snippet = " ".join(text.split())[:30] if text else ""
    for _ in range(6):
        notes = await _own_notes(page, handle, wait_for_note=True)
        if notes is None:
            return None
        for note in notes:
            if "/note/" not in note["href"]:
                continue
            if before is not None:
                if note["href"] not in before:
                    return note["href"]
            elif snippet and snippet in " ".join(note["text"].split()):
                return note["href"]
        await page.wait_for_timeout(1500)
    return None


async def post_substack_note(
    text: str,
    image_paths: Optional[List[Union[str, Path]]] = None,
    video_path: Optional[Union[str, Path]] = None,
    headless: bool = False,
    page: Optional[Page] = None,
) -> Optional[str]:
    """
    Publishes a note to Substack and returns the direct link to the posted note.

    :param text: Body text content of the note.
    :param image_paths: Optional list of file paths to local images to attach.
    :param video_path: Optional file path to a local video to attach.
    :param headless: If starting a fresh Chrome instance, whether to run headless.
    :param page: Optional existing Playwright Page to use.
    :return: Direct URL of the published note, or None if it was posted but the link could not be verified.
    :raises RuntimeError: if the note could not be posted.
    """
    if not text and not image_paths and not video_path:
        raise ValueError("Cannot post an empty note. Provide text, images, or video.")

    resolved_images = validate_media(image_paths, "image")
    resolved_video = next(iter(validate_media([video_path], "video")), None) if video_path else None

    if page is not None:
        return await _publish_note(page, text, resolved_images, resolved_video)
    async with scraper_page(headless=headless, reuse_blank=True) as new_page:
        return await _publish_note(new_page, text, resolved_images, resolved_video)


_FETCH_JS = """async ([method, path, body]) => {
    const r = await fetch(path, {
        method, credentials: 'include',
        headers: body ? {'Content-Type': 'application/json'} : {},
        body: body ? JSON.stringify(body) : undefined,
    });
    return [r.status, await r.text()];
}"""


def _page_call(page: Page) -> api.Call:
    """An API caller that runs fetch() inside the logged-in substack.com page, so it carries the session cookies."""
    async def call(method: str, path: str, body: Optional[dict]):
        status, text = await page.evaluate(_FETCH_JS, [method, path, body])
        return status, text
    return call


async def _publish_note_api(page: Page, text: str, resolved_images: List[Path]) -> Optional[str]:
    """
    Posts the note through Substack's JSON API (see substack/api.py) instead of clicking through the page.
    Raises api.ApiRejected if Substack refused before anything was posted (the caller can use the page instead).
    """
    print(f"Navigating to {SUBSTACK_URL}...")
    await page.goto(SUBSTACK_URL, wait_until="domcontentloaded")
    print("Posting the note through Substack's API...")
    response = await api.create_note(_page_call(page), text, resolved_images)
    print("Substack confirmed the note was sent.")

    note_url = None
    try:
        handle = response.get("handle") or await _own_handle(page)
        comment_id = api.note_id(response)
        if handle and comment_id:
            note_url = api.note_url(handle, comment_id)
        elif handle:   # the response didn't say which note it created: find it on the profile
            note_url = await _find_new_note_url(page, handle, None, text)
    except Exception as e:
        print(f"Warning: could not work out the note link: {e}", file=sys.stderr)

    if note_url:
        print("\n=======================================================")
        print("Note published successfully!")
        print(f"Direct Note URL: {note_url}")
        print("=======================================================\n")
    else:
        print("\nNote published, but its link could not be verified automatically.", file=sys.stderr)
    return note_url


async def _publish_note(page: Page, text: str, resolved_images: List[Path], resolved_video: Optional[Path]) -> Optional[str]:
    # API first: it doesn't depend on Substack's page layout. Videos still go through the composer.
    if resolved_video is None and os.environ.get("SUBSTACK_DOM_ONLY") != "1":
        try:
            return await _publish_note_api(page, text, resolved_images)
        except api.ApiRejected as e:
            print(f"Warning: Substack's API refused the note ({e}); using the page instead.", file=sys.stderr)
        except api.ApiUncertain as e:
            raise RuntimeError(f"{e}. The note may have been posted: check your Substack profile before retrying.") from e
    return await _publish_note_dom(page, text, resolved_images, resolved_video)


async def _publish_note_dom(page: Page, text: str, resolved_images: List[Path], resolved_video: Optional[Path]) -> Optional[str]:
    print(f"Navigating to {SUBSTACK_URL}...")
    await page.goto(SUBSTACK_URL, wait_until="domcontentloaded")

    # The new note's ID comes from the response to the click on Post, so the profile needs no visit before or after.
    # If that response isn't seen, the note is found on the profile by its text instead.
    created: dict = {}

    def on_response(response):
        if response.request.method == "POST" and response.url.split("?")[0].endswith("/api/v1/comment/feed"):
            created["response"] = response

    page.on("response", on_response)
    try:
        return await _compose_and_post(page, text, resolved_images, resolved_video, created)
    finally:
        page.remove_listener("response", on_response)


async def _compose_and_post(page: Page, text: str, resolved_images: List[Path], resolved_video: Optional[Path],
                            created: dict) -> Optional[str]:
    # ----------------------------------------------------------------------
    # Step 1: Open Composer Modal
    # ----------------------------------------------------------------------
    print("Looking for 'What\'s on your mind?' compose prompt...")
    # Role and accessibility-first selectors for the inline composer prompt, whichever renders
    prompt_btn = (
        page.get_by_role("button", name="New post").filter(has_text="What's on your mind?")
        .or_(page.get_by_role("button", name="What's on your mind?"))
        .or_(page.get_by_text("What's on your mind?"))
    ).first
    try:
        await prompt_btn.wait_for(state="visible", timeout=20000)
    except PlaywrightError:
        raise RuntimeError("Could not find the 'What\'s on your mind?' box. Ensure you are logged into Substack.")
    await prompt_btn.click()

    # ----------------------------------------------------------------------
    # Step 2: Locate Modal Dialog
    # ----------------------------------------------------------------------
    # Substack's toasts ("Note sent", "Failed to send note") also have role="dialog",
    # so pin the locator to the composer: the only dialog with a text box.
    dialog = page.get_by_role("dialog").filter(has=page.get_by_role("textbox"))
    await dialog.wait_for(state="visible", timeout=10000)
    print("Composer modal opened.")

    # ----------------------------------------------------------------------
    # Step 3: Handle Media Attachments (Images & Video)
    # ----------------------------------------------------------------------
    if resolved_images:
        print(f"Attaching {len(resolved_images)} image(s)...")
        img_input = dialog.locator('input[type="file"][accept*="image"]').first
        if await img_input.count() == 0:
            img_input = page.locator('input[type="file"][accept*="image"]').first

        if await img_input.count() > 0:
            await img_input.set_input_files([str(img) for img in resolved_images])
            print("Image file(s) selected.")
        else:
            raise RuntimeError("Image upload input not found in the composer; not posting a note without its image(s).")

    if resolved_video:
        print(f"Attaching video: {resolved_video.name}...")
        vid_input = dialog.locator('input[type="file"][accept*="video"]').first
        if await vid_input.count() == 0:
            vid_input = page.locator('input[type="file"][accept*="video"]').first

        if await vid_input.count() > 0:
            await vid_input.set_input_files(str(resolved_video))
            print("Video file selected.")
        else:
            raise RuntimeError("Video upload input not found in the composer; not posting a note without its video.")

    # ----------------------------------------------------------------------
    # Step 4: Enter Note Text
    # ----------------------------------------------------------------------
    if text:
        print("Entering note text...")
        editor = dialog.get_by_role("textbox", name="What's on your mind?")
        if await editor.count() == 0:
            editor = dialog.get_by_role("textbox").first

        await editor.click()
        await editor.fill(text)

    # ----------------------------------------------------------------------
    # Step 5: Wait for Uploads & Post Button to Enable
    # ----------------------------------------------------------------------
    post_btn = dialog.get_by_role("button", name="Post")
    if await post_btn.count() == 0:
        post_btn = dialog.locator('button[data-testid="composer-post"]').first

    print("Waiting for media processing & Post button to enable...")
    max_wait_seconds = 120
    start_time = time.time()
    is_ready = False

    while time.time() - start_time < max_wait_seconds:
        if await post_btn.count() > 0 and not await post_btn.is_disabled():
            is_ready = True
            break
        await page.wait_for_timeout(1000)

    if not is_ready:
        raise TimeoutError("Post button remained disabled after timeout. Check file sizes or media processing.")

    print("Post button is active. Publishing note...")
    await post_btn.click()

    # Substack confirms with a "Note sent" toast and closes the composer, or shows a
    # "Failed to send note" toast and leaves it open.
    sent_toast = page.get_by_role("dialog").filter(has_text="Note sent")
    failed_toast = page.get_by_role("dialog").filter(has_text="Failed to send note")
    deadline = time.time() + 30
    while True:
        if await failed_toast.count() > 0:
            raise RuntimeError("Substack showed 'Failed to send note', so the note was not published.")
        if await sent_toast.count() > 0 or await dialog.count() == 0:
            break
        if time.time() > deadline:
            raise RuntimeError(
                "The Substack composer did not close after clicking Post, so the note was probably not "
                "published. It may have posted: check your Substack profile before retrying."
            )
        await page.wait_for_timeout(500)
    print("Substack confirmed the note was sent.")

    # ----------------------------------------------------------------------
    # Step 6: Link to our own new note (never someone else's)
    # ----------------------------------------------------------------------
    note_url = None
    try:
        handle = await _own_handle(page)
        comment_id = None
        if "response" in created:
            try:
                comment_id = api.note_id(await created["response"].json())
            except Exception:
                comment_id = None
        if handle and comment_id:
            note_url = api.note_url(handle, comment_id)
        elif handle:
            print("Looking up the note on your own profile...")
            note_url = await _find_new_note_url(page, handle, None, text)
    except Exception as e:
        print(f"Warning: could not look up the note link: {e}", file=sys.stderr)

    if note_url:
        print("\n=======================================================")
        print("Note published successfully!")
        print(f"Direct Note URL: {note_url}")
        print("=======================================================\n")
    else:
        print("\nNote published, but its link could not be verified automatically.", file=sys.stderr)
    return note_url


# ==============================================================================
# CLI Entry Point
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Publish Substack Notes with optional images and video.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  phantom publish substack
  phantom publish substack -f ./note.txt
  phantom publish substack "Hello Substack Notes!"
  phantom publish substack "Screenshot from our newest release" -i ./screenshot.png
  phantom publish substack "Gallery of images" -i ./img1.png ./img2.png
  phantom publish substack "Quick product demo" -v ./demo.mp4
        """,
    )
    parser.add_argument("text", nargs="?", default="", help="Text content of the Substack note (always text; use -f for a file).")
    parser.add_argument("-t", "--text", dest="text_flag", help="Alternative flag for note text.")
    parser.add_argument("-f", "--file", dest="file", help="Path to a text file containing note content.")
    parser.add_argument("-i", "--image", "--images", dest="images", nargs="+", help="Path(s) to image file(s) to attach.")
    parser.add_argument("-v", "--video", dest="video", help="Path to a video file (.mp4, .mov, etc.) to attach.")
    parser.add_argument("--headless", action="store_true", help="Launch Chrome in headless mode if not already running.")

    args = parser.parse_args()

    try:
        content = read_post_text(args.text_flag, args.text, file=args.file, editor_prefix="substack_note_")
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if not content and not args.images and not args.video:
        print("No text entered and no media attached. Aborting.", file=sys.stderr)
        sys.exit(0)

    try:
        asyncio.run(
            post_substack_note(
                text=content,
                image_paths=args.images,
                video_path=args.video,
                headless=args.headless,
            )
        )
    except KeyboardInterrupt:
        print("\nOperation cancelled by user.", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
