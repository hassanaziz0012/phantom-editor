# Shorts

Cuts vertical Shorts / TikToks / Reels out of a finished long-form project.

## Scripts

### [make.py](../shorts/make.py)
Picks clips with an LLM, cuts them at word boundaries (each cut snapped to the real pause in final.mp4's audio, since the transcript's word times can run into the next word), composes them at 1080x1920 and burns in captions.

* **CLI Command**: `phantom shorts make [<project>] [arguments]`
* **Needs**: `final.mp4`, `final-face.mp4` and `trimmed-1word.srt` in the project. `broll/scene-list.txt` is optional: when present, its B-roll scenes get the stacked layout. Per Short, an optional B-roll build in `shorts/<id>-<slug>/broll/` (made by the `shorts-broll` skill, `.claude/skills/shorts-broll`): `renders/broll.mp4` (1080x1920, silent, in Short time), `renders/fx.m4a` (SFX and background music, no voice) and `research/render-plan.json`.
* **How it works**:
  1. Splits `trimmed-1word.srt` into sentences and picks clips in two Claude passes (BrowserLLM, Sonnet 5.5 High). A clip is a **body** (a run of sentences in order) plus an optional **hook** sentence that is moved to the front.
     - Pass 1 (`agentic/prompts/pick_shorts_clips.md`) finds every candidate. There is no fixed count: as many as the video supports.
     - Pass 2 (`agentic/prompts/rank_shorts_clips.md`) sees each candidate exactly as it would play. It may tighten the hook/body ranges, scores it 1–10 on `hook`, `standalone`, `payoff` and `pull` plus an overall `score`, gives a verdict (`keep`, `maybe`, `drop`, also dropping duplicates of a better clip) and writes the title, description and hashtags.
     - The ranked plan is cached in `shorts/plan.json`: `clips` (keep first, then maybe, each by score; clip numbers are these ranks), `dropped` and pass 1's `candidates`. A keep clip outside 15–60s is demoted to maybe. `--replan` keeps the old plan as `plan.prev.json`. The ranking table (with clip IDs) is printed on every run.
     - **Clip IDs** ([plan.py](../shorts/plan.py)): ranks change on every `--replan`, so every clip also gets a stable ID from its sentence ranges, e.g. `b45_48h46` = body sentences 45–48, hook sentence 46. A re-plan that picks the same ranges gets the same ID, so its sheet row (and your Decision) and its folder carry over. The ID is stored in `plan.json` as `id` and never recomputed, so editing a clip's ranges by hand keeps it.
     - After planning, every clip is synced to the **Short Videos** sheet tab (see [sheet.py](#sheetpy) below), unless `--no-sheet`.
  2. Cuts each run of sentences halfway into the silence around it, so no word is clipped.
  3. Layout: there are three layouts. `face` is a 9:16 crop of `final-face.mp4` around your face. `stacked` has B-roll on the top half and the face crop on the bottom half. `broll` is full-screen B-roll with no face. Where the B-roll comes from:
     - Per-Short B-roll (preferred): if the clip's `broll/renders/broll.mp4` and `broll/research/render-plan.json` exist, the layout pieces come from the plan's `beats` (in Short time, kind `face`, `stacked` or `broll`). `stacked` uses the top 1080x960 of `broll.mp4` over the face crop, `broll` uses the whole frame. Beats are split at segment boundaries and pieces shorter than 0.5s are merged into the previous one. If `fx.m4a` exists it is mixed under the voice (`amix` with `normalize=0`, then `alimiter` at 0.95; the voice level is unchanged). The plan is only used if its `segments` match the clip's segments (within 0.02s). Otherwise it is stale: a warning is printed and the long-form B-roll is used. `--no-short-broll` forces the long-form B-roll.
     - Long-form B-roll (no per-Short build): B-roll parts are timed from `broll/scene-list.txt` and are `stacked`. The top half comes from `broll/renders/packed.mp4` (B-roll without the face bubble, mapped through `broll/research/render-plan.json`), or from `final.mp4` with the bubble covered when those are missing. The first and last 0.45s of each B-roll run play as full face, because `final.mp4` slides between face and B-roll there.
  4. Face position: detected for every `face` and `stacked` layout piece with OpenCV's Haar face detector ([face.py](../shorts/face.py), frames sampled every 0.5s): the median horizontal centre for the crop, plus the face's top and bottom (10th/90th percentile over the frames) for caption placement. It's deterministic, so the same input always gives the same crop, and it follows you if you drift during a recording. The values used are saved in `meta.json` under `layout` (`face_x`, `face_top`, `face_bottom`, `face_found`).
  5. Burns in captions with [captions.py](../shorts/captions.py), built from the word timings (no new transcription). See below.
* **Output**: `<project>/shorts/<id>-<slug>/short.mp4` and `meta.json` (`id`, title, description, hashtags, `rank`, `score`, `scores`, `verdict`, hook, source segments, transcript, `layout`, `broll_source` (`short` or `long`), `status: pending_review`). The folder name is saved in `plan.json` as the clip's `dir`. Folders are keyed by ID, so they never move on `--replan`. Folders from before clip IDs (`shorts/NN-<slug>/`) keep their names: a ranked clip whose rank and title match one is linked to it through `dir`. After rendering, the clip's sheet row gets Status = Rendered, its Short path and B-roll (Short / Long-form).
* **Arguments**:
  - `--count N`: A rough number of candidates for pass 1 to look for. Default: no number, as many as the video supports.
  - `--replan`: Ask the LLM again instead of reusing `shorts/plan.json`. To tweak a clip by hand, edit its `hook`/`body` sentence ids in `plan.json` and rerun with `--only`.
  - `--only 1,b45_48h46`: Render only these clips, by rank or ID (dropped clips have no rank, so use their ID). Without `--only` or `--selected`, every clip ranked `keep` is rendered.
  - `--selected`: Render the rows marked Decision = Selected in the Short Videos tab whose Status is still Candidate (or empty). With a project, only that project's rows; without one, every project in the sheet (found by name in the YT Projects folder). The row's Title is used for the Short, so a title you edited, or typed in for a dropped clip (the ranker writes none for those), is the one rendered. A Selected row whose clip left `plan.json` is skipped with a warning.
  - `--no-sheet`: Don't read or update the sheet.
  - `--captions STYLE`: Caption look, `pill` (default), `punch` or `anton`. Saved in `meta.json` as `caption_style`.
  - `--face-x F`: Force the horizontal centre of your face, 0–1, instead of detecting it.
  - `--no-short-broll`: Ignore the per-Short B-roll in the clip's `broll/` folder and use the long-form B-roll.
  - `--dry-run`: Plan if needed, then print the ranking (rank, id, verdict, score, length, title) and a one-line sheet-sync preview without rendering. Nothing is written to the sheet.
  - `-v`, `--verbose`: Default output is compact (ranking, one `✅ <id>  <folder>  (<len>)` line per rendered clip, warnings). `-v` adds the LLM passes, per-clip hook and segments, sub-scores and sheet row changes.
  - `--profile`: BrowserLLM profile.

### [sheet.py](../shorts/sheet.py)
The **Short Videos** tab of the content calendar sheet (`CONTENT_CALENDAR_SHEET_ID`, service account, as for the YouTube tab). It's where Shorts are chosen: every candidate with its length and scores, one row per clip. `plan.json` stays the machine copy.

* **Review**: `phantom shorts status [<project>]` lists the project's rows (id, Status, Decision, title). `phantom shorts status [<project>] --approve <ids|all> --reject <ids> [--dry-run]` sets Status = Approved / Rejected on those rows and `status: approved` / `rejected` in each clip's `meta.json`; `all` approves every Rendered row not named in `--reject`. The project defaults to the current directory. One line per changed row (`b29_32h27  Rendered -> Approved`).
* **CLI Command**: `phantom shorts sync [<project>...] [--dry-run] [--sheet-id <id>]`. Without a project, every project in the YT Projects folder that has a `shorts/plan.json`. `phantom shorts make` also syncs after planning and after rendering.
* **Columns** (found by header name, so they can be reordered; missing ones are added at the end of row 1, and the tab is created on the first sync): Project, Clip ID, Rank, Score, Verdict, Duration (s), **Decision** (dropdown: Selected / Discarded, you fill it), **Status** (dropdown: Candidate, Rendered, Approved, Rejected, Scheduled, Posted), Title, Hook line, Hook, Alone, Payoff, Pull (the four sub-scores), Idea, Reason, Transcript (as it plays, hook first, parts joined by `…`), Source times (in the long video), B-roll (Short / Long-form, once rendered), Short path, Long video URL (from `metadata.json`'s `videoId`), Posted URLs, Publish date, Notes.
* **Rows**: keyed by Project + Clip ID. Ranked clips (keep, then maybe) first, then the dropped ones (Verdict `drop`, no Rank) so a clip the ranker dropped can still be picked. New rows go below the last row.
* **Sync rules**:
  - Decision, Notes, Posted URLs and Publish date are never written.
  - Title is only written while empty, so a title edited in the sheet sticks (and `make --selected` renders it).
  - Status goes Candidate → Rendered when the clip's `short.mp4` exists. Any other Status (Approved, Rejected, Scheduled, Posted) is left alone.
  - Every other column follows `plan.json` and the clip's folder.
  - A row whose clip is no longer in `plan.json` (after `--replan`) is kept, with Rank cleared and Verdict `replaced`.
* **Flow**: `phantom shorts make <project> --dry-run` (plans and syncs) → mark rows Selected in the sheet → in a Claude session, "finalize the selected Shorts": `phantom shorts make --selected`, then the `shorts-broll` skill builds each selected Short's B-roll (Sonnet subagent) and recomposes it with `--only <id>`.

### [post.py](../shorts/post.py)
Uploads the Shorts marked **Approved** in the Short Videos tab to YouTube in one run, each scheduled to go public on its own day. YouTube only for now (TikTok, IG Reels and X later).

* **CLI Command**: `phantom shorts post yt [<project>...] [--start <YYYY-MM-DD>] [--time <HH:MM[-HH:MM]>] [--every <days>] [--long-video <id|url>] [--limit <int>] [--dry-run] [--test] [--sheet-id <id>]`. Without a project, every project with Approved rows.
* **Queue**: rows with Status = Approved, by project, then rank. For each: `<project>/shorts/<id>-<slug>/short.mp4`, the sheet's Title (else `meta.json`'s), `meta.json`'s description with its hashtags appended, and the hashtags (without `#`) as tags.
* **Schedule**: one Short every `--every` days (default 1) at a random minute of the `--time` window, local time (default `18:00-18:30`, so the times look less automated; a single `HH:MM` gives a fixed time), from `--start` (default tomorrow, or the day after the latest Publish date already in the tab, so batches never overlap). Each is uploaded private with `publishAt` (`upload_video()` in `youtube_api/upload_video.py`), and YouTube makes it public then. Nothing has to run later.
* **No announcements**: it calls `upload_video()` directly, never `phantom publish yt`, so no X / Substack / email / LinkedIn post goes out.
* **Related video**: right after each upload, the Short's "Related video" is set to the project's long video (`metadata.json` `videoId`; if missing, the ID in its top-level `url`, which `phantom publish yt` writes, and `videoId` is saved from it; `--long-video` overrides it) and read back. The Data API has no field for it, and Studio's `video_manager/metadata_update` silently drops `videoLinkageShortsAttribution` unless the request carries a BotGuard attestation from Studio's page. So `youtube_api/studio/related.py` sets it on Studio's edit page with Playwright in the p9222 Chrome profile (started headless if it isn't running), and `get_related_video()` in `youtube_api/studio/content.py` reads it back over HTTP. It retries for about 2 minutes while the upload processes. A Short is never uploaded without a long video, and **the long video must be public or unlisted** (Studio's picker skips private and scheduled videos), so post the Shorts after the long video is live.
* **Writes**: the row's Status = Scheduled, Publish date (`YYYY-MM-DD HH:MM`), Posted URLs (`https://youtube.com/shorts/<id>`) and Long video URL. In `meta.json`: `status: scheduled`, `source_video_id`, and a `youtube` block (`video_id`, `url`, `publish_at`, `related_video_id`, `related_linked`).
* **Resuming**: re-run the same command. Scheduled/Posted rows are skipped. A Short whose `meta.json` already has a `youtube.video_id` is never uploaded again (only its row and link are fixed). A Scheduled Short whose link wasn't confirmed gets the link retried.
* `--dry-run` prints each Short's file, title, description, tags, publishAt and related video, plus any problem (missing file, title over 100 chars, no long video ID, long video private or not on the channel), and changes nothing.
* `--test` uploads the first queued Short as private with no schedule and a `[TEST]` title, sets and reads back the related video, then deletes it. Nothing is written.

### [captions.py](../shorts/captions.py)
Shorts captions, written as an ASS file where every word is placed by hand, then burned in by ffmpeg's `subtitles` filter.

* **Lines**: one line at a time, up to 3 words (2 for `anton`). A new line starts after punctuation, a pause over 0.35s, a layout switch, or when the next word wouldn't fit in 900px. Words are never split: a line too wide for one long word shrinks instead (down to 55%). Trailing `. , ; :` are dropped.
* **Active word**: the word being spoken is highlighted for exactly its time in `trimmed-1word.srt`, with a quick pop. A new line fades in over 70ms.
* **Placement** (per layout piece, so it changes when the layout does, even in the middle of a line):
  - `stacked`: on the seam between the B-roll and the face, moved up if the face reaches the seam.
  - `face`: under the chin if there's room above the Shorts title overlay (y < 1500), otherwise above the hairline (y > 250). On a typical desk recording the face fills the 9:16 crop and the chin sits about 86% down the frame, so this is usually above the head. If neither zone fits, the line shrinks into the roomier one. It never covers the face.
  - `broll` (full-screen B-roll): lower third (70% down).
* **Looks** (`STYLES`):
  - `pill` (default): Poppins Black, normal case, white with a dark outline and soft shadow. The active word sits on a violet rounded box.
  - `punch`: Montserrat Black capitals, thick black outline, soft shadow, active word in yellow.
  - `anton`: Anton capitals, two words at a time, active word in green.
* **Fonts**: bundled in `shorts/fonts` (SIL Open Font License, see the `OFL-*.txt` files) and passed to ffmpeg as `fontsdir`, so nothing needs installing. Text is measured with the font's own metrics (libass sizes text so that `\fs` equals the font's win ascent + descent), which is what lets each word be positioned exactly.
* The long-form `longs` preset in `video_editing/auto_caption.py` is unchanged.
