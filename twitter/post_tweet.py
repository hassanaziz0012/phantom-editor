import argparse
import asyncio
import os
import re
import sys
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Optional

from playwright.async_api import Error as PlaywrightError

from browser.cdp import scraper_page
from shared.posting import validate_media
from substack.post_note import post_substack_note
from twitter.feed import my_handle
from twitter.length import X_LIMIT, x_length

CLIPBOARD = "clipboard"


def _clipboard_image_to_file() -> str:
    """Save the clipboard image to a temp PNG (wl-paste, xclip, or PowerShell on WSL) and return its path."""
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)

    def ok() -> bool:
        return os.path.getsize(path) > 0

    try:
        if shutil.which("wl-paste") and os.environ.get("WAYLAND_DISPLAY"):
            with open(path, "wb") as f:
                subprocess.run(["wl-paste", "--type", "image/png"], stdout=f, stderr=subprocess.DEVNULL)
            if ok():
                return path
        if shutil.which("xclip"):
            with open(path, "wb") as f:
                subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"],
                               stdout=f, stderr=subprocess.DEVNULL)
            if ok():
                return path
        if shutil.which("wslpath") and shutil.which("powershell.exe"):  # WSL fallback
            win_path = subprocess.check_output(["wslpath", "-w", path]).decode().strip().replace("'", "''")
            ps = ("Add-Type -AssemblyName System.Windows.Forms\n"
                  "if ([System.Windows.Forms.Clipboard]::ContainsImage()) {"
                  f" [System.Windows.Forms.Clipboard]::GetImage().Save('{win_path}', [System.Drawing.Imaging.ImageFormat]::Png); exit 0 }} else {{ exit 1 }}")
            subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True)
            if ok():
                return path
    except Exception:
        os.remove(path)
        raise
    os.remove(path)
    raise RuntimeError("No image found in the clipboard (tried wl-paste, xclip). Copy an image first.")


# Toast texts that mean X refused the post. Any other toast (e.g. "Your post was sent", or an
# unrelated notification) isn't treated as a rejection.
ERROR_TOAST = re.compile(
    r"something went wrong|failed|couldn.?t|could not|unable|try again|already said that|over the (daily )?limit|rate limit",
    re.IGNORECASE,
)
# A posted tweet shows up on your profile with a timestamp inside this window
RECENT_TWEET_SECONDS = 15 * 60

_LOGIN_OR_COMPOSER_JS = """() => /\\/(login|i\\/flow)/.test(location.pathname)
    || !!document.querySelector('div[data-testid="tweetTextarea_0"]')"""


# Starts the error whenever the tweet is certainly not out. The Phantom app looks for this exact text
# (NOT_POSTED in app/native/src/engine/autopilot.rs) to offer sending again without a check first.
NOT_POSTED = "Not posted, safe to retry"


class NotPosted(RuntimeError):
    """The tweet is certainly not out."""

    def __init__(self, reason: object):
        # One line: Playwright adds a long call log below its first line
        super().__init__(f"{NOT_POSTED}: {(str(reason).strip() or type(reason).__name__).splitlines()[0]}")


class UnclearOutcome(RuntimeError):
    """The Post button was clicked but X never confirmed or rejected the tweet."""


_LINK = re.compile(r"(?:https?://\s*)?(?:[\w-]+\.)+[a-z]{2,}(?:[/?#]\S*)?", re.IGNORECASE)
_KEYCAP = re.compile("[0-9#*]\ufe0f?\u20e3|\u2139")


def _words(text: str) -> str:
    """
    The start of a tweet, as its letters and digits only. X draws emoji as images and shortens
    links, so neither is in the page's text the way it was written.
    """
    return re.sub(r"[\W_]+", "", _KEYCAP.sub("", _LINK.sub(" ", text)))[:60]


async def _find_posted_tweet(page, content: str) -> Optional[str]:
    """
    Looks for the just-posted tweet at the top of your own profile. Returns its link, "" if it is
    there but its link couldn't be read, or None if it isn't there.
    """
    await page.goto(f"https://x.com/{my_handle()}", wait_until="domcontentloaded")
    await page.locator('article [data-testid="tweetText"]').first.wait_for(state="attached", timeout=20000)
    wanted = _words(content)
    if not wanted:
        return None  # only emoji and links: nothing to recognize it by
    for article in await page.locator("article").all():
        text_node = article.locator('[data-testid="tweetText"]').first
        if await text_node.count() == 0 or _words(await text_node.inner_text()) != wanted:
            continue
        stamp = article.locator("time").first
        if await stamp.count() == 0:
            continue
        posted = datetime.fromisoformat((await stamp.get_attribute("datetime") or "").replace("Z", "+00:00"))
        if (datetime.now(timezone.utc) - posted).total_seconds() > RECENT_TWEET_SECONDS:
            continue
        href = await stamp.locator("xpath=ancestor::a").first.get_attribute("href")
        return f"https://x.com{href}" if href else ""
    return None


async def _resolve_unclear(page, content: str) -> None:
    """After an unclear outcome, checks the profile: found means posted, not found stays unclear."""
    try:
        link = await _find_posted_tweet(page, content)
    except Exception as e:
        raise UnclearOutcome(
            f"The tweet may have posted, but I couldn't check ({e}). Check https://x.com/{my_handle()} before retrying."
        ) from e
    if link is None:
        raise UnclearOutcome(
            f"Unclear: X didn't confirm the tweet and I couldn't find it on your profile. Check https://x.com/{my_handle()} first."
        )
    print(f"Tweet posted (found on your profile{': ' + link if link else ''}): {content}")


async def _fill_composer(page, content: str, image_path: Optional[str] = None):
    """Opens the composer and fills it in, up to an enabled Post button. Returns the text box and the button."""
    await page.goto("https://x.com/intent/post")

    # Wait for the composer, or for X to send a logged-out browser to its login flow
    tweet_box = page.locator('div[data-testid="tweetTextarea_0"]').first
    await page.wait_for_function(_LOGIN_OR_COMPOSER_JS, timeout=30000)
    if "login" in page.url or "i/flow/login" in page.url:
        print("\n" + "="*80)
        print("MANUAL ACTION REQUIRED: Please log in in the opened browser window.")
        print("Solve any CAPTCHAs, verification puzzles, or 2FA prompts.")
        print("Once logged in, you should be redirected to the tweet composer automatically.")
        print("="*80 + "\n")

        # Wait up to 5 minutes for user login and redirect
        await tweet_box.wait_for(state="visible", timeout=300000)
    else:
        await tweet_box.wait_for(state="visible", timeout=30000)

    # 1. Insert the content in one go (typing it letter by letter is slow)
    await tweet_box.click()
    await page.keyboard.insert_text(content)

    # 2. Attach the image through the composer's file input
    if image_path:
        file_input = page.locator('input[data-testid="fileInput"], input[type="file"]').first
        await file_input.set_input_files(image_path)
        # Wait for the preview to show up and the upload to finish
        await page.locator('[data-testid="attachments"] img, [data-testid="attachments"] video').first.wait_for(
            state="visible", timeout=30000)
        print("Attached image.")

    # 3. Click Post once it is enabled (disabled while an upload is in progress, or when the text is
    # rejected, e.g. over X's own length limit)
    post_button = page.locator('button[data-testid="tweetButton"]').first
    for _ in range(120):
        if await post_button.is_enabled():
            break
        await page.wait_for_timeout(500)
    else:
        raise RuntimeError("The Post button stayed disabled (image upload not finished or text rejected).")
    return tweet_box, post_button


async def _run_post_tweet(content: str, image_path: Optional[str] = None):
    clicking = False
    try:
        # Attaches to (or launches) a headful Chrome on the shared profile via CDP; only our tab is closed.
        async with scraper_page(headless=False) as page:
            tweet_box, post_button = await _fill_composer(page, content, image_path)
            clicking = True  # from here on the tweet may be out
            try:
                await post_button.click()
            except PlaywrightError:
                await _resolve_unclear(page, content)
                return
            await _confirm_posted(page, tweet_box, content)
    except Exception as e:
        if isinstance(e, (NotPosted, UnclearOutcome)):
            raise
        if not clicking:
            raise NotPosted(e) from e
        raise UnclearOutcome(
            f"The tweet may have posted, but the browser failed ({e}). Check https://x.com/{my_handle()} before retrying."
        ) from e


async def _confirm_posted(page, tweet_box, content: str) -> None:
    """Waits for X to confirm: the composer closes or a "sent" toast appears; an error toast is a failure."""
    for _ in range(40):
        await page.wait_for_timeout(500)
        try:
            toasts = await page.locator('[data-testid="toast"]').all_inner_texts()
        except PlaywrightError:
            toasts = []  # page navigated away mid-query
        for t in toasts:
            if "sent" in t.lower():
                print(f"Tweet posted: {content}")
                return
            if ERROR_TOAST.search(t):
                raise NotPosted(f"X rejected it: {t.strip()}")
        try:
            composer_open = await tweet_box.is_visible()
        except PlaywrightError:
            composer_open = False
        if not composer_open:
            print(f"Tweet posted: {content}")
            return
    await _resolve_unclear(page, content)


async def post_tweet(content: str, image: Optional[str] = None, substack: bool = False):
    temp_image_path = None
    try:
        image_path = None
        if image == CLIPBOARD:
            image_path = temp_image_path = _clipboard_image_to_file()
        elif image:
            image_path = str(validate_media([image])[0])

        await _run_post_tweet(content, image_path)

        if substack:
            try:
                note_url = await post_substack_note(text=content, image_paths=[image_path] if image_path else None)
            except Exception as e:
                raise RuntimeError(
                    f"The tweet WAS posted, but the Substack note failed: {e}\n"
                    "Do not re-run this command (it would tweet again). Post the note alone with: "
                    "phantom publish substack \"<text>\""
                ) from e
            if not note_url:
                print("Warning: Substack note was posted but its link could not be verified.", file=sys.stderr)
    finally:
        if temp_image_path and os.path.exists(temp_image_path):
            try:
                os.remove(temp_image_path)
            except OSError:
                pass

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Post a tweet via Playwright.")
    parser.add_argument('--image', action='store_true', help="Attach the image from the clipboard")
    parser.add_argument('--image-file', metavar='PATH', help="Attach an image from this file instead of the clipboard")
    parser.add_argument('--substack', action='store_true', help="Also post to Substack")
    # Threads posting was removed; the flag is still accepted so old callers keep working.
    parser.add_argument('--threads', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('text', nargs='+', help="The tweet text content")
    
    args = parser.parse_args()
    tweet_content = " ".join(args.text)
    
    if x_length(tweet_content) > X_LIMIT:
        print(f"Error: Tweet is longer than {X_LIMIT} characters.", file=sys.stderr)
        sys.exit(1)
        
    if args.threads:
        print("Warning: --threads is no longer supported; skipping Threads.", file=sys.stderr)

    try:
        asyncio.run(post_tweet(tweet_content, image=args.image_file or (CLIPBOARD if args.image else None), substack=args.substack))
    except KeyboardInterrupt:
        sys.exit(130)
    except UnclearOutcome as e:
        print(f"Warning: {e}", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)