For any tasks related to content creation, video editing, or YT videos, etc. you're almost always expected to run some `phantom` CLI command, such as `phantom publish yt` to upload a video. For organizing or processing videos, follow the `organize-recordings` skill file.

If the user asks you to upload a video, send the X/Substack/Email posts by default. Only skip them if the user explicitly tells you not to.

All YT videos are stored in `~/Videos/YT Projects`.
## Never steal the user's focus (shared p9222 Chrome)
Open tabs only with `new_background_page()` / `get_clean_page()` / `scraper_page()` from `browser/cdp.py`. Never call `context.new_page()`, `page.bring_to_front()`, `Target.activateTarget` or `Page.bringToFront` on the shared Chrome, and don't launch it with `--ozone-platform=wayland`: each of these raises Chrome over whatever the user is working in. Launched Chrome starts with `--no-startup-window`. (Headless browsers Playwright launches itself, like broll_kit's, are fine.)
## Phantom app design

Before changing how the desktop app (`app/native`) or the Android app (`app/android`) looks, read `app/DESIGN.md`.
