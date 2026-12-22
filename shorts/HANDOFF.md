# HANDOFF: YouTube repurposing pipeline (Shorts first)

The long-term goal: upload a long-form YouTube video as usual, and have it repurposed for every platform with as little input from Hassan as possible. Some platforms can run autonomously; others get a human review step. Target platforms:

- YouTube videos (already done: `phantom projects process`, `phantom publish yt`)
- **YT Shorts / TikTok / IG Reels / X video** ← in progress, this file
- X/Twitter + Threads + Substack Notes
- Substack newsletter, dev.to / hashnode crossposts, Hassandev blog
- LinkedIn

Shorts were picked first because they bring the most reach. Hassan expects 5-10 Shorts a day at his peak, so token cost per Short matters.

## Where it stands

How the code works today (it is kept current; dated project state lives in the log at the end).

### `phantom shorts make [<project>]` (code: `shorts/make.py`, docs: `docs/shorts.md`)

Produces files only. Nothing is posted.

- **Clip picking, two passes** (Sonnet 5.5 High via BrowserLLM, over `trimmed-1word.srt` split into sentences):
  - Pass 1, `agentic/prompts/pick_shorts_clips.md`: finds every candidate, no fixed count (`--count` is only a hint).
  - Pass 2, `agentic/prompts/rank_shorts_clips.md`: sees each candidate as it would play, may tighten the hook/body ranges, scores `hook`, `standalone`, `payoff`, `pull` and an overall `score` (1-10), gives a verdict `keep` / `maybe` / `drop` (dropping duplicates too), and writes title, description and hashtags.
  - `shorts/plan.json` = `clips` (ranked: keep, then maybe, by score), `dropped`, `candidates`. Clip numbers are ranks. `--replan` keeps the old plan as `plan.prev.json`.
  - A ranking table prints on every run. `--plan-only` = plan + ranking + sheet sync, no render. Without `--only` / `--selected`, the `keep` clips render.
  - **Clip IDs** (`shorts/plan.py`): `b45_48h46` = body sentences 45-48, hook 46. Stored in `plan.json` as `id`, never recomputed. A re-plan that finds the same ranges gets the same ID. `--only` takes ranks or IDs; dropped clips only have IDs.
  - **Folders** are `shorts/<id>-<slug>/` (saved as the clip's `dir`), so they never move on `--replan` (the old `_replaced/` shuffle is gone). Pre-ID `NN-<slug>` folders are linked by `dir` when rank + title match.
- **Checking**: `phantom shorts check [<project>] [--only <ids>]` re-runs the flash check (`shorts/qc.py`: a face shot a few frames long) on Shorts already rendered; exit code 1 if any has one. `make` runs it after every render.
- **Cutting**: halfway into the silence around the words, 12 ms audio fades.
- **Layouts** (1080x1920): `face` (9:16 crop of `final-face.mp4`, or `final.mp4` when there is no long-form B-roll), `stacked` (B-roll top half, face bottom half), `broll` (full-screen B-roll). Per-Short B-roll (below) is used when it was built for the same segments. Otherwise the long-form B-roll is used, stacked.
- **Face position**: OpenCV Haar, per layout piece, deterministic (`shorts/face.py`). Hassan drifts left and right, so never hardcode it.
- **Captions**: `shorts/captions.py`, one line with the active word highlighted, placed off the face.
- **Output**: `<project>/shorts/<id>-<slug>/short.mp4` + `meta.json` (id, title, description, hashtags, rank, score, scores, verdict, segments, transcript, layout, `status: pending_review`).

### Short Videos sheet tab (`shorts/sheet.py`, `phantom shorts sync [<project>...]`)

- Tab "Short Videos" in the content calendar (`CONTENT_CALENDAR_SHEET_ID`). One row per clip (keep, maybe, then dropped), keyed by Project + Clip ID. Columns: Project, Clip ID, Rank, Score, Verdict, Duration (s), Decision (Selected / Discarded), Status (Candidate / Rendered / Approved / Rejected / Scheduled / Posted), Title, Hook line, Hook, Alone, Payoff, Pull, Idea, Reason, Transcript, Source times, B-roll, Short path, Long video URL, Posted URLs, Publish date, Notes, Drive file ID (`shorts/drive.py`: private Drive copies for the phone app, see `docs/shorts.md`). Found by header name; missing headers are added.
- Sync never writes Decision, Notes, Posted URLs, Publish date; Title only while empty; Status only Candidate → Rendered (when `short.mp4` exists). Rows whose clip left the plan get Verdict `replaced`, Rank cleared.
- `phantom shorts make` syncs after planning and after rendering (`--no-sheet` to skip; a sheet error only warns). `phantom shorts make --selected [<project>]` renders Selected rows with Status Candidate, using the sheet's Title (the ranker writes no title for dropped clips, so type one before selecting a dropped clip; its description and hashtags stay empty).
- "Finalize the selected Shorts" is documented in the `shorts-broll` skill: `make --selected`, then one Sonnet subagent builds the B-roll and recomposes with `--only <id>`.
- `setup.py` takes an ID or a rank and writes `research/brief.md`. Per Short, `tools.py check` (anchors, build, share, layout, snap) and `broll_kit/shorts/finish.sh` (render, compose, switch sheet; returns within ~4 min, re-run on RUNNING; `--force` retries a failed render; renders queue one at a time on the shared `heavy.sh` lock) replace the separate commands. Builds run as one `shorts-broll-builder` subagent per clip.
- Tested with a fake Sheets service on symlinked copies of the pilot (ranked-test plan, and the old plan with its 01-05 folders). Synced to the real sheet for the pilot (below).

### Per-Short 9:16 B-roll: `shorts-broll` skill (`.claude/skills/shorts-broll`, kit in `broll_kit/shorts/`)

- Shared kit with long-form at `broll_kit/`.
- **Hassan's rule:** the hook always shows his face (face or stacked beats only). `build.py` enforces it.
- **Sonnet is good enough.** Short 03 was built by Opus. Shorts 01, 02, 04 and 05 were built by one Sonnet subagent (~17 min, ~164k tokens for all four, 2-3 fix rounds each). Hassan reviewed all five: all good enough to use. Default to a Sonnet subagent per batch.
- The mistakes from the Sonnet run are now caught by tools: `tools.py anchors` checks `board()` phrases (AMBIGUOUS / NOT FOUND with closest words), `build.py` stops without `research/storyboard.md` or with out-of-order beats, `k.fill()` for blackout beats, documented slam size and robot extent, plus skill rules on staggers, facts vs screenshots, and checking video assets.

## Next steps, in order

0. **Done:** the select → finalize → approve → post flow works end to end (see the dated log at the end for which projects it has run on).
1. **Re-planning a project that already has rendered Shorts**: `--replan` gives new IDs to tightened twins of rendered clips, so the rendered rows become `replaced` and the twins come in as new Candidates. Sync never deletes or reorders rows (new rows go at the bottom). If this comes up often, match new clips to rendered ones by sentence overlap on `--replan` (the pilot's twins overlapped 57-100%).
2. **Review gate: mostly done.** `phantom shorts status [<project>] --approve <ids|all> --reject <ids>` lists the rows and writes Approved / Rejected to the sheet's Status and to each `meta.json`. Still missing: playing a `short.mp4` for you, re-cutting one, and editing its title.
3. **Posting** (partly done: YouTube only):
   - **YouTube Shorts: done.** `phantom shorts post yt [<project>...]` (`shorts/post.py`, docs in `docs/shorts.md`) uploads every Approved row in one run, scheduled one a day via `publishAt` (no cron needed), sets each Short's related video to the long video on Studio's edit page with Playwright (plain HTTP can't: Studio drops `videoLinkageShortsAttribution` without a BotGuard attestation), then reads it back over HTTP, and writes Status = Scheduled, Publish date and Posted URLs. `phantom shorts post yt --reschedule` (uploads nothing) moves every Scheduled Short that is not public yet onto the `--time` windows in publish order, updating `publishAt`, the sheet and `meta.json`; run it with `--dry-run` first. It never announces anything (no X / Substack / email). A Short is only uploaded once its project's `metadata.json` has the long video's `videoId` (`--long-video` sets it) and that video is public or unlisted. Proven on a test Short (uploaded private, linked, read back, deleted).
   - **Later** (Hassan wants YouTube alone while he tunes quality): TikTok (official API is private-only until audited, so browser automation in Hassan's Chrome), X (`phantom publish x` may need video upload), IG Reels last (Graph API needs a Business/Creator account, a Facebook Page and a public video URL; browser automation is the alternative). Add each as `phantom shorts post <platform>`. They will need per-platform status, because today's Status/Posted URLs columns are YouTube's.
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

## Dated log (snapshots; they go stale, trust the code and the sheet over this)

### Pilot project: `~/Videos/YT Projects/we are in the singularity` (state as of 2026-12-06)

- **Old Shorts archived** in `<project>/shorts-old/`: the five one-pass Shorts `01`-`05` (rendered, per-Short B-roll builds, approved by Hassan, never posted), `plan.onepass.json` and `plan.merged.json` (a short-lived hand merge with the ranked plan). Hassan chose to start over from the two-pass ranking.
- `shorts/plan.json` is now `plan.ranked-test.json` plus clip IDs (14 ranked: 6 keep, 8 maybe; 5 dropped). 10 Shorts are rendered (`shorts/<id>/short.mp4`). Sheet (checked 2026-12-06): 19 rows for the pilot; Hassan marked 10 Selected and 9 Discarded, and the 10 Selected are Approved.
- `shorts/plan.ranked-test.json` (kept as is, same as `plan.json` without IDs): the two-pass result on this video (19 candidates → 14 ranked, 6 keep, 5 dropped). It found two strong new clips (90-year math problem in 88 hours; Riemann hypothesis proof). Known miss: it **dropped "eight frontier models in one week"** (= Short 03, which Hassan liked) as "a list with no payoff". Hassan said leave the ranker as is for now; revisit if it keeps dropping list-style clips.
- `metadata.json` has no `videoId`, so `phantom studio retention` can't be used for this video.

- 2026-12-06: the select, finalize, approve flow has run on the pilot (10 Approved). A second project (*The T3 code drama is missing the real point*) has 7 Shorts Scheduled through `phantom shorts post yt`.
