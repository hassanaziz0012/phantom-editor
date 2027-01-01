# YouTube API Integration

This directory contains scripts and helper utilities for interacting with the YouTube Data API v3. They enable video uploading, metadata generation, and upload counting.

## Configuration
Requires `YOUTUBE_API_KEY` and OAuth client/token JSON files in `youtube_api/tokens/` (for video uploading).

## Scripts

### [count_youtube_uploads.py](../youtube_api/count_youtube_uploads.py)
Calculates and displays a channel's upload counts for today, the last 7 days, 14 days, and 30 days in a formatted ASCII table.

* **Usage**: `phantom yt count-uploads [<channel_id_or_handle>] [--fresh]`

### [fetch_videos.py](../youtube_api/fetch_videos.py)
Core retrieval module that handles fetching all videos for a channel and caching them in local JSON files.

* **Use**: `load_channel_videos(channel=None, fresh=False)` resolves a channel (default `YOUTUBE_CHANNEL_ID`) and returns `(videos, channel_id, youtube)`; `phantom yt titles` and `count-uploads` use it. There is no CLI of its own.
* **Cache**: videos are cached per channel in `youtube_api/cache/<channel_id>.json` (written atomically). Once the cache is over 24 hours old, every cached video's stats are refreshed, and videos YouTube no longer returns (deleted or made private) are dropped.

### [models.py](../youtube_api/models.py)
Defines the shared `Video` dataclass for storing a video's metadata and stats (`Video.url` is derived from the video ID).

### [upload_video.py](../youtube_api/upload_video.py)
Uploads a video, attaches metadata from a local `metadata.json`, uploads a custom thumbnail, shares the link on Twitter (X) and Substack Notes, and sends an email broadcast to subscribers via Resend.

* **Thumbnail**: a thumbnail over YouTube's 2 MB limit is shrunk to a temporary copy that is deleted after the upload; nothing is left in the project folder. Any `thumbnail*.png`, `.jpg`, `.jpeg` or `.webp` in the video's folder (`.webp` is sent as PNG). With several, `thumbnail.png`/`.jpg` wins, otherwise it asks which one.
* **Scheduling**: with a future `publishDate` in `metadata.json` (`2026-11-12`, or `2026-11-12T17:00` for a specific time; a plain date goes public at 22:30 local time), the video is uploaded private and set to go public then. The tweet, Substack note and email are skipped, and the commands to send them on the day are printed. The same goes for a video whose `privacyStatus` isn't `public`. A `publishDate` that has passed stops the upload.
* **After the upload**: the tweet, Substack note and email each only warn on failure, so one failing doesn't skip the others. A failure can be a timeout after the post already went out, so the printed command comes with a reminder to check before retrying. The upload ends with a list of what failed, and exits 1 if a post or the email did. The video is up by then, so don't upload it again.
* **Already uploaded**: when `metadata.json` already has a YouTube `url`, it refuses and prints the commands for the steps after an upload, so you can run only the missing one. `--reupload` uploads anyway.
* **Upload retries**: only dropped connections, timeouts and 5xx answers are retried; a missing or unreadable video file fails at once.
* **Category**: `categoryId` defaults to `28` (Science & Technology).

The description is built from `DESCRIPTION_TEMPLATE` in [`config.py`](../config.py). Its RESOURCES section lists `metadata.json`'s `resources` (from `phantom meta resources`) as `key: url` lines, and is left out when there are none. The upload stops before starting if any resource still has a blank `url`.

* **Usage**: `phantom publish yt <video_path> [--playlist <playlist_id_or_name>] [--title <rank_or_title> | --keep-title] [--skip-socials] [--skip-email] [--skip-qc] [--reupload] [--set-thumbnail-for <video_id>]`
* **Skipping the announcements**: `--skip-socials` skips the tweet and Substack note, and `--skip-email` skips the email broadcast.
* **Render QC gate**: before authenticating, the file runs the render QC ([qc.md](qc.md): packets parse, A/V length, keyframes, voice level and timing, true peak, dropouts the audio processing made). A failure stops the upload; `--skip-qc` uploads anyway. Results are cached, so it's instant after the pipeline's Verify step.
* **Thumbnail retry**: `--set-thumbnail-for <video_id>` only sets the project's thumbnail on an already-uploaded video (for retrying after a failed thumbnail), then exits.
* **Title check**: if `metadata.json` has `"titleReviewed": false` (the pipeline's auto-picked title), the upload lists the generated titles and asks which to use (Enter keeps the current one). Without a terminal it stops before uploading; pass `--title <rank or text>` or `--keep-title`.
* **Playlist**: `--playlist` adds the uploaded video to a playlist (see [addtoplaylist.py](#addtoplaylistpy)). The playlist is looked up before the upload starts, so an unknown ID or an ambiguous title stops the upload. If adding fails after the upload, it only warns and prints the `phantom yt add-to-playlist` command to retry.
* **Auth**: If the browser sign-in isn't approved within 5 minutes it stops with a message to run `phantom publish yt` interactively. The token is written atomically (mode 600). The OAuth token needs both the `youtube.upload` and `youtube` scopes. A saved `tokens/token.json` missing either one triggers the browser sign-in again.

### [addtoplaylist.py](../youtube_api/addtoplaylist.py)
Adds a video to one of your channel's playlists.

* **Usage**: `phantom yt add-to-playlist <video> <playlist_id_or_name> [--privacy <public|unlisted|private>]`. `<video>` is a video ID or any YouTube URL.
* **Playlist lookup**: A playlist ID or a URL with `list=` is looked up directly and must be one of your playlists. Anything else is treated as a title and matched against your playlists (case-insensitive). If no playlist has that title, a new one is created with `--privacy` (default `public`). If several playlists share the title, it stops and lists their IDs.
* **Duplicates**: Skips the add if the video is already in the playlist.
* **Reuse**: `from youtube_api.addtoplaylist import add_to_playlist, find_playlist, create_playlist, add_video_to_playlist`.

### [video_info.py](../youtube_api/video_info.py)
Shows quick details about any YouTube video: a direct thumbnail URL, views/likes/comments, and an outlier score — the video's views divided by the median views of the channel's recent uploads of the same format (Shorts vs long-form). Baseline videos younger than 14 days are excluded, and a note is shown if the video itself is that new.

A video counts as a Short only if YouTube serves it at `youtube.com/shorts/<id>` (a regular upload redirects to `/watch`); only videos of 3 minutes or less are checked, and answers are cached in `youtube_api/cache/shorts.json`.

* **Usage**: `phantom yt info <video_url_or_id> [--fresh] [--json]`
* **Caching**: The channel's last 50 uploads are cached in `youtube_api/cache/baselines.json` for 24 hours (channels not looked up for 7 days are dropped from the file). The Short/long-form checks for the baseline run in parallel. A cold lookup costs 3 quota units; a cached one costs 1. `--fresh` forces a refetch.

### [add_endscreen.py](../youtube_api/add_endscreen.py)
Adds an end screen to your videos by applying a YouTube Studio template, since the Data API has no end screen support. The default template, "Import from latest video", copies the end screen of your most recent video that has one (two videos and a subscribe element). It drives the video's Studio editor in the logged-in Chrome on port 9222. Videos that already have an end screen are skipped, and the video must have finished processing.

* **Usage**: `phantom yt endscreen <video>... [--template <name>] [--dry-run]`. Accepts video IDs, watch URLs, or Studio URLs. `--dry-run` applies the template and lists the elements without saving.

### [channel_stats.py](../youtube_api/channel_stats.py)
Your channel's long-form performance over the last 28 days, read live from YouTube Studio: impressions, CTR, views, average view duration, watch time, and subscribers. These match the Videos card on Studio's Content tab.

* **Usage**: `phantom yt channel-stats [--fresh] [--json] [--history]`
* **Reuse**: `from youtube_api.channel_stats import get_channel_stats, get_channel_history`. `get_channel_stats()` returns the latest snapshot, refetching from Studio when it's over 12 hours old.
* **Storage**: Every fetch is saved to `youtube_api/cache/channel_stats.json` as the latest snapshot plus one snapshot per day (`--history`), so the averages can be tracked over time. The 48h performance check in `phantom projects status` also refreshes it.

### [utils.py](../youtube_api/utils.py)
Utility functions containing API authentication, channel ID resolution, Jaccard text similarity helpers, and logarithmic scoring algorithms.

### [print_titles.py](../youtube_api/print_titles.py)
Prints every video title of a channel (yours by default, from `YOUTUBE_CHANNEL_ID`), newest first.

* **Usage**: `phantom yt titles [<channel_id_or_handle>] [--fresh] [--limit <int>] [--numbered] [--reverse] [--with-id] [--json] [-v]`
* **Options**: `--fresh` refetches from the API instead of the local cache. `--limit` caps the number of titles. `--reverse` prints oldest first. `--numbered` prefixes line numbers. `--with-id` adds each video ID (`<title> (<video_id>)`). `--json` prints a JSON array. `-v` prints progress to stderr.

### [summarize_video.py](../ideas/summarize_video.py)
Summarizes any YouTube video: downloads its audio with yt-dlp, transcribes it with Groq Cloud, and summarizes the transcript with an OpenRouter model.

* **Usage**: `phantom yt summarize <video_url_or_id> [--model <model>] [--json]`
* **Options**: `--model`, `-m` picks the OpenRouter model (default: the free `nvidia/nemotron-3-super-120b-a12b:free`). `--json` prints raw JSON instead of formatted text.

### [scrape_comments.py](../ideas/comments/scrape_comments.py)
Scrapes a video's top comments with the YouTube Data API.

* **Usage**: `phantom yt comments <video_url_or_id> [--limit <int>] [--order <relevance|time>] [--include-replies] [--json] [--api-key <key>]`
* **Options**: `--limit`, `-l` is the number of comments (default: `100`). `--order`, `-o` is `relevance` (default) or `time`. `--include-replies` adds each comment's inline top replies. `--api-key` overrides `YOUTUBE_API_KEY`. For comments on your own channel, including unanswered ones, see `phantom studio comments`.

### [resend_broadcast.py](../emails/resend_broadcast.py)
Sends a "new video" promotion email to a Resend segment, rendered from the HTML template `emails/templates/youtube_promotion.html`. `phantom publish yt` calls it after an upload (unless `--skip-email`); run it by hand to send or retry one.

* **Usage**: `phantom publish email --title <title> --description <text> --url <url> [--name <name>] [--template <file>] [--segment-id <id>] [--test] [--dry-run]`
* **Options**: `--title`, `-t`, `--description`, `-d` and `--url`, `-u` are required. `--name`, `-n` is the internal broadcast name (default: the title cut to 70 characters). `--template` points at another HTML template. `--segment-id`, `-s` (alias `--audience-id`, `-a`) picks the Resend segment, defaulting to `RESEND_GENERAL_AUDIENCE_ID`; sending is refused if neither is set. `--test` sends to the tester segment (`RESEND_TESTER_SEGMENT_ID`) instead. `--dry-run` prints the rendered email without sending.
* **Checks and rendering**: `--url` must be a YouTube video link, otherwise it refuses to send. Line breaks in the description become `<br>`. Placeholders (`${videoTitle}`, `${videoDescription}`, `${videoUrl}`, `${videoId}`, `${thumbnailUrl}`) are filled in a single pass, so a description that contains one isn't substituted again.
* **Retry safety**: a broadcast is created once. If the send errors or times out, Resend is asked for that broadcast's status: sent counts as success, a draft is sent again (the same broadcast, never a second one), and if the status can't be read it stops and prints the broadcast ID and where to check it (Resend dashboard, Broadcasts).
* **Config**: needs `RESEND_API_KEY` and `RESEND_FROM_EMAIL` in `.env`.
