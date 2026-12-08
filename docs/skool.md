# Skool Research

Scrapes Skool community posts and comments with Playwright over Chrome DevTools Protocol (CDP), the same way as [Reddit](reddit.md): it attaches to the shared logged-in Chrome profile (`~/Desktop/browser-profiles/p9222`, port `9222`). Both commands live under `phantom research skool`.

## Scripts

### [scrape_post.py](../skool/scrape_post.py)
Scrapes one post: author, date (ISO timestamp), body, attached images, likes and comment counts, and the threaded comments and replies. The post comes from the page's embedded `__NEXT_DATA__` JSON and the comments from Skool's comments API, both with the same logged-in session. With `--json`, errors print as `{"error": ...}` and exit 1.

* **CLI Command**: `phantom research skool post <url> [--max-comments <int>] [--sort <oldest|top>] [--headless] [--json] [--port <int>]`
* **Options**: `--max-comments` is the maximum number of comments including replies (default: `100`). `--sort` is `oldest` (thread order, default) or `top` (most liked first). `--headless` runs Chrome headless. `--json` prints only the raw JSON. `--port` is the Chrome CDP port (default: `9222`).

### [scrape_community.py](../skool/scrape_community.py)
Scrapes post titles and URLs from a community page, following pagination.

* **CLI Command**: `phantom research skool community <url_or_slug> [--limit <int>] [-o <file>] [--headless] [--json] [--port <int>]`
* **Options**: `url_or_slug` is a community URL or just its slug (`maker-zero`). `--limit` is the maximum number of posts (default: `25`). `--output`, `-o` saves the result to a file. `--headless`, `--json` and `--port` work as above.
