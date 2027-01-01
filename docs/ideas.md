# Video Ideas

The `phantom ideas` commands turn comments, outlier videos and your X feed into video ideas with Claude (via BrowserLLM), and keep them in the **Ideas** tab of the Content Calendar Google Sheet (`CONTENT_CALENDAR_SHEET_ID`). You fill in the Decision (Yes / No / Maybe) and Reason columns by hand; `phantom ideas archive` then moves reviewed rows to the **Ideas Archive** tab.

Your own ideas go in with **Add idea** in the [Phantom app](app.md#your-own-ideas), with "My idea" as their source type.

All generators export to the sheet by default, skipping any idea whose text (ignoring case and punctuation) is already in the Ideas or Ideas Archive tab, from any source; pass `--no-export` to only print the ideas. `--profile` (alias `--browserllm-profile`) picks the BrowserLLM browser profile.

## Commands

### [generate_ideas.py](../ideas/comments/generate_ideas.py)
Scrapes a video's comments (see `phantom yt comments`), drops the ones shorter than 5 characters, and asks Claude for actionable content ideas.

* **CLI Command**: `phantom ideas from-comments <video_url_or_id> [--limit <int>] [--order <relevance|time>] [--min-length <int>] [--no-export] [--sheet-id <id>] [--headless] [--profile <name>] [--api-key <key>] [--json] [--output <file>]`
* **Options**: `--limit`, `-l` is the number of comments (default: `100`). `--order`, `-o` is `relevance` (default) or `time`. `--min-length` is the shortest comment sent to Claude (default: `5`). `--sheet-id` exports to a different spreadsheet. `--headless` runs the BrowserLLM browser headless. `--json` prints raw JSON, and `--output`, `-O` saves the result to a file.

### [generate_from_outlier.py](../ideas/generate_from_outlier.py)
Takes an outlier video (one that did far better than its channel's usual), fetches its metadata and transcript, summarizes it, adds the creator's recent video titles for context, and asks Claude for ideas.

* **CLI Command**: `phantom ideas from-outlier <video_url_or_id> [--model <model>] [--no-export] [--sheet-id <id>] [--profile <name>] [--json] [--output <file>]`
* **Options**: `--model`, `-m` is the OpenRouter model used for the summary. `--sheet-id` overrides `CONTENT_CALENDAR_SHEET_ID`. `--json` and `--output`, `-O` work as above.

### [from_x.py](../ideas/from_x.py)
Reads the fastest-rising posts in your X home feed (through the logged-in Chrome), sends them with your best and latest videos from Studio to Claude, and gets 3-5 ideas: the story, when to film, a take and a title. The ideas are printed, saved to `data/x/<timestamp>.md` and added to the Ideas sheet.

* **CLI Command**: `phantom ideas from-x [--no-export] [--profile <name>]` (alias `from-feed`)
* **Tip**: pass `--profile p9223` when BrowserLLM's `p9222` profile hits a usage limit.

### [export_ideas_to_sheet.py](../ideas/export_ideas_to_sheet.py)
Adds ideas to the Ideas tab by hand. Columns: Idea, Source, Source Type, Confidence Score, Best Formats, and the Decision and Reason columns you fill in yourself.

* **CLI Command**: `phantom ideas export [--file <ideas.json> | --idea <text>] [--source <text>] [--source-type <type>] [--confidence-score <n>] [--best-formats <list>] [--sheet-id <id>]`
* **Options**: `--file`, `-f` is a JSON file with an array of ideas (each with `idea`, `source`, `confidence_score`). `--idea` appends one idea quickly. `--source-type` defaults to `YT Comments`. `--best-formats` is comma-separated, from: YT video, YT short, LinkedIn post, Twitter thread, IG carousel, Substack newsletter, Reddit post.

### [archive_reviewed_ideas.py](../ideas/archive_reviewed_ideas.py)
Moves every Ideas row that has a Decision to the Ideas Archive tab, stamped with the review date, so the Ideas tab only holds ideas still to review. The archive keeps the decisions and reasons as labelled examples of which ideas get picked. Only the archived rows are touched: they're emptied and moved to the bottom of the tab, so its dropdowns stay on every row and a decision made on the phone meanwhile isn't overwritten.

* **CLI Command**: `phantom ideas archive [--dry-run] [--sheet-id <id>]`
* **Options**: `--dry-run` only reports what would be moved.
