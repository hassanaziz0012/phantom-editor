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
