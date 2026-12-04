# HANDOFF: YouTube repurposing pipeline (Shorts first)

The long-term goal: upload a long-form YouTube video as usual, and have it repurposed for every platform with as little input from Hassan as possible. Some platforms can run autonomously; others get a human review step. Target platforms:

- YouTube videos (already done: `phantom projects process`, `phantom publish yt`)
- **YT Shorts / TikTok / IG Reels / X video** ← in progress, this file
- X/Twitter + Threads + Substack Notes
- Substack newsletter, dev.to / hashnode crossposts, Hassandev blog
- LinkedIn

Shorts were picked first because they bring the most reach. Hassan expects 5-10 Shorts a day at his peak, so token cost per Short matters.

## Where it stands (2026-12-04)

Everything below is committed on master and **not pushed** (master is ~25 commits ahead of origin).

### `phantom shorts make [<project>]` (code: `shorts/make.py`, docs: `docs/shorts.md`)

Produces files only. Nothing is posted.

- **Clip picking, two passes** (Sonnet 5.5 High via BrowserLLM, over `trimmed-1word.srt` split into sentences):
  - Pass 1, `agentic/prompts/pick_shorts_clips.md`: finds every candidate, no fixed count (`--count` is only a hint).
  - Pass 2, `agentic/prompts/rank_shorts_clips.md`: sees each candidate as it would play, may tighten the hook/body ranges, scores `hook`, `standalone`, `payoff`, `pull` and an overall `score` (1-10), gives a verdict `keep` / `maybe` / `drop` (dropping duplicates too), and writes title, description and hashtags.
  - `shorts/plan.json` = `clips` (ranked: keep, then maybe, by score), `dropped`, `candidates`. Clip numbers are ranks. `--replan` keeps the old plan as `plan.prev.json`.
  - A ranking table prints on every run. `--dry-run` = plan + ranking, no render. Without `--only`, the `keep` clips render.
  - If a rank now names a different clip, an old `NN-*` folder with a `broll/` build is moved to `shorts/_replaced/`, not deleted.
- **Cutting**: halfway into the silence around the words, 12 ms audio fades.
- **Layouts** (1080x1920): `face` (9:16 crop of `final-face.mp4`), `stacked` (B-roll top half, face bottom half), `broll` (full-screen B-roll). Per-Short B-roll (below) is used when it was built for the same segments. Otherwise the long-form B-roll is used, stacked.
- **Face position**: OpenCV Haar, per layout piece, deterministic (`shorts/face.py`). Hassan drifts left and right, so never hardcode it.
- **Captions**: `shorts/captions.py`, one line with the active word highlighted, placed off the face.
- **Output**: `<project>/shorts/NN-slug/short.mp4` + `meta.json` (title, description, hashtags, rank, score, scores, verdict, segments, transcript, layout, `status: pending_review`).

### Per-Short 9:16 B-roll: `shorts-broll` skill (`.claude/skills/shorts-broll`, kit in `broll_kit/shorts/`)

- Shared kit with long-form at `broll_kit/` (old path `.claude/skills/excalidraw-broll/kit` is a symlink).
- **Hassan's rule:** the hook always shows his face (face or stacked beats only). `build.py` enforces it.
- **Sonnet is good enough.** Short 03 was built by Opus. Shorts 01, 02, 04 and 05 were built by one Sonnet subagent (~17 min, ~164k tokens for all four, 2-3 fix rounds each). Hassan reviewed all five: all good enough to use. Default to a Sonnet subagent per batch.
- The mistakes from the Sonnet run are now caught by tools: `tools.py anchors` checks `board()` phrases (AMBIGUOUS / NOT FOUND with closest words), `build.py` stops without `research/storyboard.md` or with out-of-order beats, `k.fill()` for blackout beats, documented slam size and robot extent, plus skill rules on staggers, facts vs screenshots, and checking video assets.

### Pilot: `~/Videos/YT Projects/we are in the singularity`

- `shorts/01`-`05`: rendered with per-Short B-roll, approved by Hassan, not posted. Their `plan.json` is the **old one-pass 5-clip plan**. Don't `--replan` there without reason: ranks would change.
- `shorts/plan.ranked-test.json`: the two-pass result on this video (19 candidates → 14 ranked, 6 keep, 5 dropped). It found two strong new clips (90-year math problem in 88 hours; Riemann hypothesis proof). Known miss: it **dropped "eight frontier models in one week"** (= Short 03, which Hassan liked) as "a list with no payoff". Hassan said leave the ranker as is for now; revisit if it keeps dropping list-style clips.
- `metadata.json` has no `videoId`, so `phantom studio retention` can't be used for this video.

## Next steps, in order

1. **"Short Videos" tab in the content calendar sheet** (next session). The sheet becomes where Hassan sees and decides on candidates; `plan.json` stays the machine copy.
   - Reuse the existing sheet code: `projects/google_sheet_utils.py` (service account, `CONTENT_CALENDAR_SHEET_ID`, `get_sheets_service`) and the per-tab pattern in `content/written_content_sheet_utils.py` (`ensure_*_headers`, header mapping by name, append / list / update). The `Ideas` tab (`ideas/export_ideas_to_sheet.py`, `ideas/archive_reviewed_ideas.py`) has the Decision-column pattern to copy.
   - One row per ranked clip (keep and maybe; dropped ones optional). Columns, roughly: Clip ID, Project, Rank, Score, Verdict, Decision (Hassan fills: Selected / Discarded), Status (Candidate → Rendered → Approved → Scheduled → Posted), Title, Duration (s), Hook line, Hook / Alone / Payoff / Pull scores, Idea, Reason, Transcript as played, Source times, Long video URL, Short path, Posted URLs, Publish date, Notes.
   - **Stable clip ID needed.** Ranks change on `--replan`, so rows can't be keyed by rank. Use something like `<project-slug>:<hook range>/<body range>` and store it in `plan.json` too. Consider naming folders by that ID instead of rank.
   - Sync after planning (`phantom shorts make --dry-run` or a new `phantom shorts sync <project>`). Re-sync updates rows by ID and never overwrites Hassan's Decision or Notes.
   - Then `phantom shorts make --selected [<project>]` (or similar) reads the rows marked Selected and renders those. Write back Status = Rendered and the path.
   - Hassan's target flow: decide in the sheet → in a Claude session "finalize the selected Shorts" → render, run `shorts-broll` on them with a Sonnet subagent, recompose → Status = Rendered, ready for review.
2. **Review gate** `phantom shorts review`: play each `short.mp4`, approve / reject / re-cut, maybe edit the title. Write the result to the sheet's Status and to `meta.json`.
3. **Posting queue + scheduler**: approved Shorts, about 1 a day per platform, never all at once (cron or scheduled task running `phantom shorts post-next`). The sheet is the queue.
   - **YouTube Shorts:** reuse `youtube_api/upload_video.py` (supports `publishAt`). A vertical video under 3 min is a Short. The "related video" link may only be settable in Studio.
   - **TikTok:** the official API is private-only until audited, so browser automation in Hassan's Chrome.
   - **X:** `phantom publish x` may need video upload support.
   - **IG Reels (last):** Graph API needs a Business/Creator account + Facebook Page + public video URL. Browser automation is the alternative.
4. **Hook into the pipeline:** run planning + sheet sync automatically after the long video is published (`organize-recordings` / `phantom projects process`). Fix `videoId` being missing from `metadata.json` so retention data can be used.
5. **Feedback loop** (after a few Shorts are posted): `phantom studio videos --type shorts` (no Shorts data yet) and `phantom studio retention <video>`. Feed winners and losers into `rank_shorts_clips.md` as examples.

Deferred: word-level trims (start a clip mid-sentence to drop "So on October 21,"). The ranker already penalises weak openers. Only build it if weak openers keep showing up.

## After Shorts: the rest of the repurposing pipeline

- **One repurpose manifest per project**, built once from transcript, summary and metadata, that every platform step reads.
- **Text platforms** (cheapest, mostly prompts plus review): X threads/posts (`meta tweet`, `publish x`), Substack Notes (`publish substack`), LinkedIn (`publish linkedin`, `publish yap`). **Threads has no poster** (`phantom threads` was removed), so that needs building.
- **Long form** (most likely to need Hassan's review): Substack newsletter, dev.to (`publish devto` exists), hashnode (no poster yet), Hassandev blog (no integration yet).

## Known limits / gotchas

- Haar detection is frontal-only. Pieces with no detected face reuse the previous position.
- `TRANSITION = 0.45` assumes the excalidraw kit's slide length (about 0.3s). If the kit changes, recheck the frames around switches.
- Projects without `broll/` render as all face. Without `packed.mp4`/`render-plan.json`, the top half falls back to `final.mp4` with a painted patch over the bubble.
- OpenCV is pinned to `<5`, because 5.x dropped the Haar cascades.
- The repo's `phantom` dispatcher table drives help and usage. New commands go in the `COMMANDS` array.
- Each Short's `broll/scripts/` is a copy of the kit from when `setup.py` ran. Re-run `setup.py` to pick up kit fixes (it never overwrites `scenes.py`).
- `make.py`'s stdout is buffered when piped: a background run's log stays empty until it ends.
- Test planning changes on a symlinked copy of a project (`final.mp4`, `final-face.mp4`, `trimmed-1word.srt`, `metadata.json`, `outline.md`, `summary.md`, `broll/`) so the real `plan.json` isn't touched.

## Conventions for whoever picks this up

- Commit with the `commit-changes` skill: atomic commits, short imperative messages, no Claude attribution or links. Small batches can be committed by a Haiku subagent.
- Use `rg`, not `grep`.
- Use Sonnet/Haiku subagents for B-roll builds, asset fetching, reviews and browser work; keep the main session for design.
- Check video work visually: contact sheets of frames (ffmpeg `tile`), especially around layout switches. Hassan notices broken transitions.
