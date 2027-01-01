# Twitter (X) Integration

This directory contains automation scripts to post tweets and read the X feed using Playwright. They use the shared Chrome profile (see [browser/cdp.py](../browser/cdp.py)), so you stay logged in to X there; there is no separate login script.

## Scripts

### [post_tweet.py](../twitter/post_tweet.py)
Automates tweeting by attaching Playwright to the shared Chrome profile (see [browser/cdp.py](../browser/cdp.py)). Supports attaching an image from the clipboard (`--image`, read with `wl-paste`/`xclip`) or from a file (`--image-file <path>`) and cross-posting to Substack Notes (with the tweet's image). The text goes in with a single paste-style insert, and error toasts are matched by wording, so an unrelated pop-up isn't treated as a rejection. If X never confirms the post, the script looks at the top of your profile: found means success (with the link), not found, or a profile that couldn't be read, exits 2 saying it's unclear, so check your profile before retrying. Emoji and links are left out of that comparison, since X shows them differently. If the tweet posts but the Substack note fails, the error says so, so don't re-run the whole command; post the note alone with `phantom publish substack`.

* **Usage**: `phantom publish x [--image | --image-file <path>] [--substack] "tweet content"`

### [feed.py](../twitter/feed.py)
Reads your X home feed for `phantom ideas from-x`. It attaches to the logged-in Chrome on port 9222 (the same shared Chrome profile), scrolls `x.com/home`, and reads the `HomeTimeline` GraphQL responses for exact like, repost, quote, reply, bookmark and view counts. Ads are skipped and reposts count as the original post. Posts are ranked by `log10(1 + engagement per hour) + 0.5 × log10(1 + 100 × engagement per follower)`, which favours posts taking off fast and posts doing far better than their author usually does.

## Video ideas from the feed

`phantom ideas from-x [--no-export] [--profile p9223]` ([ideas/from_x.py](../ideas/from_x.py)) reads about 250 feed posts, sends the 90 fastest-rising from the last 72 hours to Claude via BrowserLLM with your best home-feed videos and latest uploads from Studio, and gets back 3–5 ideas. The prompt is [generate_ideas_from_x_feed.md](../agentic/prompts/generate_ideas_from_x_feed.md). Each idea is the story, when to film, one take, one title and the key post. They're printed, saved to `data/x/<timestamp>.md` and added to the Ideas sheet with Source Type "X Feed".

## Growth spy

[growth_spy.py](../twitter/growth_spy.py) studies how fast-growing accounts in your niche posted while they were small and checks your own posts against the rules that came out of it. It reads X through the logged-in Chrome (port 9222) and the GraphQL responses the pages fetch. If X rate limits it (429), it waits for the reset and retries.

* `phantom research x spy profile <handle>...`: followers, following, post count, join date and bio.
* `phantom research x spy posts <handle> [--since <date>] [--until <date>] [--max <int>] [--replies]`: an account's posts from a date window (the Latest search walks backwards from `--until`, so keep windows short for prolific accounts).
* `phantom research x spy search "<query>" [--latest]`: search results with each author's followers and join date, used to find accounts in a niche.
* `phantom research x spy mine [--days 7]`: your own recent posts. Your handle comes from `X_HANDLE` in `.env` (default `nothassanaziz`).
* `phantom research x spy check`: scores your last 7 days against the measured rules in `data/x/growth-spy/rules.md`, saves `weekly/<date>.json/.md` and logs followers to `followers.csv` (a re-run on the same day replaces that day's row, and the change is measured against the latest earlier day; a follower count X hides is never saved). A Monday 9am scheduled task (`x-growth-spy-monday`) runs it, judges the remaining rules and files a Todoist task in "business".

The research (accounts studied, findings) is in `data/x/growth-spy/report.md`, and their early posts are in `data/x/growth-spy/early-posts/`.
