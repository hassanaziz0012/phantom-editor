# DEV Community Integration

This directory contains a script that publishes posts to DEV Community (`dev.to`) from Markdown files through dev.to's official API ([Forem API](https://developers.forem.com/api)).

## Configuration

Requires `DEVTO_API_KEY` in `.env`. Create a free key at <https://dev.to/settings/extensions> ("DEV Community API Keys" > Generate API Key). Without it the command stops with an error explaining this.

## Scripts

### [post.py](../devto/post.py)

Creates a new dev.to post from a Markdown file, with title, up to 4 tags, and an optional cover image URL, canonical URL, series and scheduled publish time. Publishes immediately unless `--draft` is given, and prints the post's URL.

* **CLI Command**:
  ```bash
  # Publish with a title and tags:
  phantom publish devto post.md --title "My Post" --tags python webdev

  # Title taken from the file's first "# Heading" (removed from the body):
  phantom publish devto post.md --tags "python, ai"

  # With a cover image:
  phantom publish devto post.md --tags python --cover https://example.com/cover.png

  # Cross-post with a canonical URL:
  phantom publish devto post.md --canonical-url https://blog.example.com/my-post

  # Add to a series (created if it doesn't exist yet):
  phantom publish devto post.md --series "Automation Diaries"

  # Schedule for later (local time):
  phantom publish devto post.md --schedule "2026-11-01 09:00"

  # Save as a draft instead of publishing:
  phantom publish devto post.md --draft
  ```

* **Direct Python Usage**:
  ```bash
  phantom publish devto <markdown_file> [-t <title>] [--tags <tags>...] [-c <cover>] [--canonical-url <url>] [--series <name>] [--schedule "YYYY-MM-DD HH:MM"] [--draft]
  ```

* **Options**:
  - `markdown_file` *(positional)*: Path to the Markdown file with the post body.
  - `-t, --title`: Post title. Defaults to the front matter `title`, else the file's first `# Heading`, which is then removed from the body so it isn't shown twice.
  - `--tags`: Up to 4 tags, space or comma separated. A leading `#` is stripped and tags are lowercased; dev.to only allows letters and numbers.
  - `-c, --cover`: Cover image URL (1000:420 works best). The API can't upload files, so a local path is refused with a clear error.
  - `--canonical-url`: Canonical URL if the post was first published elsewhere.
  - `--series`: Series name. Picks the existing series with that name, or creates it. dev.to only shows a series on posts once it has 2+ posts.
  - `--schedule`: Publish later, at `YYYY-MM-DD HH:MM` in local time. Must be in the future. Sent as `published_at`, which the API docs don't list; check the result on dev.to.
  - `--draft`: Save as an unpublished draft. The printed URL is the secret preview link.
  - `--headless`: Accepted and ignored (no browser is used any more).

* **Front Matter**:
  The Markdown file may start with a flat front matter block. Its keys are used as defaults and CLI flags override them:
  ```markdown
  ---
  title: My Post
  tags: python, automation   # or [python, automation], or a YAML list
  cover_image: https://example.com/cover.png
  canonical_url: https://blog.example.com/my-post
  series: Automation Diaries
  published: false
  ---
  ```
  `cover_image` must be a URL; `published: false` saves a draft.

* **Features & Workflow**:
  - Sends `POST https://dev.to/api/articles` with the `api-key` header. Series are created by name if they don't exist.
  - Prints the post's URL. A 401 means the key is wrong; a 422 shows dev.to's message.
  - **Unclear outcome**: if the request times out or dev.to answers 5xx, it checks `GET /api/articles/me/all` for an article with the same title created in the last 15 minutes. Found means success with its link, not found means failure (safe to retry). If it can't check, it exits 2 saying the post may have posted, so check your dashboard before retrying.
  - Local images referenced inside the Markdown are not uploaded; use hosted image URLs in the body.
