#!/usr/bin/env python3
"""
Substack Notes Publisher
========================
Automates creating and posting Substack Notes with text, image(s), and video attachments
using Playwright over Chrome DevTools Protocol (CDP).

Adheres to:
- Persistent Chrome CDP Architecture (browser/cdp.py)
- Role & Accessibility-first element selectors (get_by_role, get_by_text)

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
from playwright.async_api import Error as PlaywrightError, Page, async_playwright


from browser.cdp import get_cdp_browser_context, get_clean_page
from shared.terminal import edit_text

# ==============================================================================
# Configuration & Constants
# ==============================================================================
SUBSTACK_URL = "https://substack.com/home"

# ==============================================================================
# Substack Note Publishing Workflow
# ==============================================================================
async def _find_own_note_url(page: Page, text: str) -> Optional[str]:
    """
    Link to the newest note on the logged-in user's own profile, or None.

    The handle comes from SUBSTACK_HANDLE if set, otherwise from the logged-in user's
    profile API. A note is only accepted if it is on that profile and, when we have text,
    its card contains the start of our text.
    """
    handle = os.environ.get("SUBSTACK_HANDLE", "").strip().lstrip("@")
    if not handle:
        # Must run on a substack.com page so the request carries the session cookies
        handle = await page.evaluate(
            """async () => {
                const r = await fetch('/api/v1/user/profile/self', {credentials: 'include'});
                return r.ok ? ((await r.json()).handle || '') : '';
            }"""
        )
        if not handle or not re.fullmatch(r"[\w.-]+", handle):
            return None
    await page.goto(f"https://substack.com/@{handle}", wait_until="domcontentloaded")
    own_prefix = f"https://substack.com/@{handle}".lower()
    snippet = " ".join(text.split())[:30] if text else ""

    for _ in range(10):
        await page.wait_for_timeout(1500)
        if not page.url.lower().startswith(own_prefix):
            return None
        cards = await page.evaluate(
            """() => [...document.querySelectorAll('a[href*="/note/"]')].map(a => {
                let el = a, txt = '';
                for (let i = 0; i < 8 && el; i++, el = el.parentElement) {
                    txt = el.innerText || '';
                    if (txt.length > 40) break;
                }
                return {href: a.href, text: txt};
            })"""
        )
        for card in cards:
            if snippet and snippet not in " ".join(card["text"].split()):
                continue
            href = card["href"].split("?")[0]
            if "/note/" in href:
                return href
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

    # Validate image files if provided
    resolved_images: List[Path] = []
    if image_paths:
        for img in image_paths:
            p = Path(img).resolve()
            if not p.exists() or not p.is_file():
                raise FileNotFoundError(f"Image file not found: {p}")
            resolved_images.append(p)

    # Validate video file if provided
    resolved_video: Optional[Path] = None
    if video_path:
        p = Path(video_path).resolve()
        if not p.exists() or not p.is_file():
            raise FileNotFoundError(f"Video file not found: {p}")
        resolved_video = p

    close_page_when_done = False

    async with async_playwright() as playwright:
        if page is None:
            context = await get_cdp_browser_context(playwright, headless=headless)
            page = await get_clean_page(context, reuse_blank=True)
            close_page_when_done = True
        else:
            context = page.context

        try:
            # Grant clipboard permissions on substack.com origin
            try:
                await context.grant_permissions(["clipboard-read", "clipboard-write"], origin="https://substack.com")
            except PlaywrightError as e:
                print(f"Note: could not grant clipboard permissions ({e}); pasting media may not work.")

            print(f"Navigating to {SUBSTACK_URL}...")
            await page.goto(SUBSTACK_URL, wait_until="domcontentloaded")
            await page.wait_for_timeout(2500)

            # ----------------------------------------------------------------------
            # Step 1: Open Composer Modal
            # ----------------------------------------------------------------------
            print("Looking for 'What\\'s on your mind?' compose prompt...")
            # Role and accessibility-first selector for the inline composer prompt
            prompt_btn = page.get_by_role("button", name="New post").filter(has_text="What's on your mind?")
            if await prompt_btn.count() == 0:
                prompt_btn = page.get_by_role("button", name="What's on your mind?")
            if await prompt_btn.count() == 0:
                prompt_btn = page.get_by_text("What's on your mind?").first

            if await prompt_btn.count() == 0:
                raise RuntimeError("Could not find the 'What\\'s on your mind?' box. Ensure you are logged into Substack.")

            await prompt_btn.scroll_into_view_if_needed()
            await prompt_btn.click()
            await page.wait_for_timeout(1000)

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
                await page.wait_for_timeout(500)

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
                        "published. Check your Substack profile before retrying."
                    )
                await page.wait_for_timeout(500)
            print("Substack confirmed the note was sent.")
            await page.wait_for_timeout(3000)

            # ----------------------------------------------------------------------
            # Step 6: Find the link to our own new note (never someone else's)
            # ----------------------------------------------------------------------
            print("Looking up the note on your own profile...")
            note_url = None
            try:
                note_url = await _find_own_note_url(page, text)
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
        finally:
            if close_page_when_done:
                try:
                    await page.close()
                except PlaywrightError:
                    pass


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
    parser.add_argument("text", nargs="?", default="", help="Text content of the Substack note, or path to a text file.")
    parser.add_argument("-t", "--text", dest="text_flag", help="Alternative flag for note text.")
    parser.add_argument("-f", "--file", dest="file", help="Path to a text file containing note content.")
    parser.add_argument("-i", "--image", "--images", dest="images", nargs="+", help="Path(s) to image file(s) to attach.")
    parser.add_argument("-v", "--video", dest="video", help="Path to a video file (.mp4, .mov, etc.) to attach.")
    parser.add_argument("--headless", action="store_true", help="Launch Chrome in headless mode if not already running.")

    args = parser.parse_args()

    content = ""
    if args.file:
        file_path = Path(args.file)
        if not file_path.is_file():
            print(f"Error: File not found: {args.file}", file=sys.stderr)
            sys.exit(1)
        content = file_path.read_text(encoding="utf-8").strip()
    elif args.text_flag:
        content = args.text_flag.strip()
    elif args.text:
        # Long note text exceeds the filename limit and makes stat() raise ENAMETOOLONG
        try:
            is_file = Path(args.text).is_file()
        except OSError:
            is_file = False
        if is_file:
            content = Path(args.text).read_text(encoding="utf-8").strip()
        else:
            content = args.text.strip()
    elif not sys.stdin.isatty():
        content = sys.stdin.read().strip()
    else:
        content = edit_text(prefix="substack_note_").strip()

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
