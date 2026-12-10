# Substack Integration

This directory contains automation scripts to publish notes with text, images, and video attachments to Substack (`substack.com`) using Playwright over Chrome DevTools Protocol (CDP).

## Architecture

Follows the persistent Chrome CDP standard:
- Attaches to Google Chrome via CDP on port `9222`.
- Shares the central browser profile (`~/Desktop/browser-profiles/p9222`), keeping sessions and cookies intact.
- Uses role and accessibility-based selectors for reliability.
- Injects stealth scripts to mask automation flags. It needs no clipboard access.

## Scripts

### [post_note.py](../substack/post_note.py)

Automates publishing short-form Substack Notes with optional image or video attachments.

* **CLI Command**:
  ```bash
  # Compose note interactively in default $EDITOR:
  phantom publish substack

  # Note from a file:
  phantom publish substack -f ./note.txt

  # Text-only note directly:
  phantom publish substack "Just launched our new automation pipeline!"

  # Note with an image:
  phantom publish substack "Check out our architecture diagram:" -i ./diagram.png

  # Note with multiple images:
  phantom publish substack "Visual updates:" -i ./img1.png ./img2.png

  # Note with video:
  phantom publish substack "Demo video below:" -v ./demo.mp4

  # Headless mode:
  phantom publish substack "Automated announcement" --headless
  ```

* **Direct Python Usage**:
  ```bash
  phantom publish substack [<text>] [-f <file>] [-i <images>...] [-v <video>] [--headless]
  ```

* **Options**:
  - `text` *(positional)*: Text content of the note. Always treated as text, never as a file path; use `-f` for a file.
  - `-f, --file`: Path to a text file containing the note content.
  - `-t, --text`: Alternative flag for note text content.
  - `-i, --image, --images`: One or more paths to image files (`.png`, `.jpg`, `.jpeg`, `.webp`).
  - `-v, --video`: Path to a video file (`.mp4`, `.mov`, etc.).
  - `--headless`: Launch Chrome in headless mode if not already running.
  - *(Interactive $EDITOR)*: If no note file or text is specified, opens your default `$EDITOR` (`$VISUAL` or nano/vim) with a temporary file to write your note.

* **Features & Workflow**:
  - Automatically verifies Chrome CDP availability on port `9222` and starts the instance if needed.
  - Navigates to `https://substack.com/home` and activates the *"What's on your mind?"* composer modal.
  - Attaches images or video via hidden file input elements.
  - Types the note text into the rich-text composer.
  - Monitors the *"Post"* button until uploads finish processing and clicks to publish.
  - Waits for Substack's "Note sent" toast (or the composer closing). Fails on a "Failed to send note" toast, or if neither happens within 30 seconds.
  - Finds the new note on your own profile (the one that wasn't there before posting) (`substack.com/@<handle>`, from the `SUBSTACK_HANDLE` env var or the logged-in user's `/api/v1/user/profile/self`) and prints its URL. If it can't find your note, it prints a warning instead of a guessed link.

## How notes are posted (API first, page as fallback)

Substack has changed its page HTML more than once, which broke click-driven posting. So `post_note.py` first posts through the same JSON API the Substack web app uses, with a `fetch(..., {credentials: "include"})` run inside the logged-in `substack.com` tab (the code is in [`substack/api.py`](../substack/api.py)):

| Step | Request |
| --- | --- |
| Upload an image | `POST /api/v1/image` with `{"image": "data:image/png;base64,..."}`, which returns `{"url": ...}` |
| Attach an image or the first link | `POST /api/v1/comment/attachment` with `{"url": ..., "type": "image" or "link"}`, which returns `{"id": ...}` |
| Create the note | `POST /api/v1/comment/feed` with `{"bodyJson", "attachmentIds", "tabId": "for-you", "surface": "feed", "replyMinimumRole": "everyone"}` |

`bodyJson` is a ProseMirror document: one paragraph per line, URLs as text with a `link` mark. This reproduces exactly what Substack stores for the existing notes.

- If Substack answers the API calls with a 4xx error, nothing was posted and the old click-through flow runs instead (it also runs for notes with a video, which still go through the composer). Set `SUBSTACK_DOM_ONLY=1` to force the click-through flow.
- If the note request fails in flight or gets a 5xx, the note might exist, so the command stops and asks you to check your profile instead of posting twice.
- The note's URL is built from the id in the create response (`https://substack.com/@<handle>/note/c-<id>`). The click-through flow reads the same id from the response to its click on Post, and only falls back to searching your profile by text if it doesn't see that response.
