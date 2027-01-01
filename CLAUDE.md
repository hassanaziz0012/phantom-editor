For any tasks related to content creation, video editing, or YT videos, etc. you're almost always expected to run some `phantom` CLI command, such as `phantom publish yt` to upload a video. For organizing or processing videos, follow the `organize-recordings` skill file.

If the user asks you to upload a video, send the X/Substack/Email posts by default. Only skip them if the user explicitly tells you not to.

All YT videos are stored in `~/Videos/YT Projects`.
Never raise the shared p9222 Chrome over the user's work: open tabs only through the helpers in `browser/cdp.py` (checked by `tests/test_focus_rule.py`).

## Phantom app design

Before changing how the desktop app (`app/native`) or the Android app (`app/android`) looks, read `app/DESIGN.md`.
