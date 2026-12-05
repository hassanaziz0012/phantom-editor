# Codebase audit: 2026-12-05

Each issue was checked by reading the code path. Items marked **(reproduced)** were also triggered with a small snippet or test file.

Issues are ordered by severity and ROI: high-impact, cheap fixes come first. Effort: **S** < 1 h, **M** a few hours.

---

## Tier 1: fix first (real impact, small fixes)

### 1. `parse_json_response` breaks on curly quotes inside JSON strings (reproduced) [S]
**In plain terms:** When the AI writes a title with fancy quotation marks, the title/description generator crashes.

[agentic/schema_utils.py:81](agentic/schema_utils.py:81)

**Problem:**
- The function swaps `“ ” ‘ ’` for ASCII quotes over the whole reply, including inside string values.
- `extract_json_block` starts at the first `[` or `{`, so a reply that has prose with brackets before the JSON fails.

**Reproduced:**
- `{"title": "The “best” tool"}` raised `Expecting ',' delimiter`.
- `Sure [see note]. {"a": 1}` raised `Expecting value`.

**Impact:** every structured LLM call goes through this function: titles, description, tweet, recommendations and the Shorts plan. A curly-quoted phrase in a title crashes the step.

**Fix:**
- Try `json.loads` on the raw block first, and only fall back to the quote replacement if that fails.
- On a failure, try the next `{` or `[` start position.

### 2. `--bgm` in the main pipeline drops the voice by about 6 dB [S]
**In plain terms:** Adding background music makes your voice noticeably quieter in the final video.

- [projects/pipeline/steps/raw.py:204](projects/pipeline/steps/raw.py:204)
- [video_editing/add_bgm_to_video.sh:159](video_editing/add_bgm_to_video.sh:159) and [line 166](video_editing/add_bgm_to_video.sh:166)

**Problem:** `amix=inputs=2` runs without `normalize=0`, so ffmpeg scales each input by 1/2. A sine test went from -18.1 dB alone to -23.3 dB after the mix.

**Impact:** every `final.mp4` made with background music has the voice about 6 dB under the level `process_audio.sh` normalized it to.

**Fix:** add `normalize=0` and follow it with `alimiter=limit=0.95`. Shorts ([shorts/make.py:552](shorts/make.py:552)) and broll_kit already do this.

### 3. `finish.sh` mangles project paths that contain `$` (reproduced) [S]
**In plain terms:** B-roll fails to render for any video whose name has a dollar sign in it, like your "$15,000" video.

[broll_kit/shorts/finish.sh:29-40](broll_kit/shorts/finish.sh:29)

**Problem:** the detached render is a single-quoted `bash -c '…'` with `$B`, `$KIT`, `$R` and `$STAT` spliced in, so the inner shell parses the path a second time.

**Impact:** a real project, `I vibe-coded my way out of $15,000 a year in creator costs`, becomes `…out of 5,000 a year…`. The render fails, and the builder agent can't recover. A path containing `"` or a backtick would also break.

**Fix:** pass the values as arguments, `bash -c '…"$1"…' _ "$KIT" "$B" "$R" "$STAT" "$SLOTS"`.

### 4. `broll_kit/setup.sh` background face re-encode breaks on apostrophes and can hang `render.sh` forever (reproduced) [S]
**In plain terms:** B-roll can freeze forever for videos with an apostrophe in the name, like "A beginner's guide".

- [broll_kit/setup.sh:36](broll_kit/setup.sh:36) and [lines 46-48](broll_kit/setup.sh:46)
- [broll_kit/render.sh:50](broll_kit/render.sh:50)

**Problems:**
- `sh -c "ffmpeg -i '$SRC' …"` fails on any apostrophe. Real projects have them: "A beginner's guide…" and "Closed-source doesn't…".
- `pgrep -f "face.tmp.mp4"` matches *any* project's encode, so a second project quietly skips its own encode.
- `render.sh` then waits on `while [ ! -f assets/video/face.mp4 ]; do sleep 10; done` with no timeout.

**When it happens:** only for an older `final.mp4` whose keyframes are more than 1.05 s apart. When it does, the render hangs silently.

**Fix:**
- Use `bash -c '…' _ "$SRC" "$B"`.
- Run `pgrep -f "$B/assets/video/face.tmp.mp4"` so it matches only this project.
- Add a timeout to the wait loop, and fail if `face-encode.log` is non-empty.

### 5. `render.sh` runs `kill 0` (the whole process group) if it exits before Chrome starts (reproduced) [S]
**In plain terms:** When the B-roll render fails early, it also kills the program that started it, hiding the real error.

[broll_kit/render.sh:47](broll_kit/render.sh:47)

**Problem:** `trap 'kill ${PROG:-0} …' EXIT` runs before `PROG` is set ([line 61](broll_kit/render.sh:61)). Any early `exit 1` or `set -e` abort therefore SIGTERMs the caller's process group, which includes the agent's background shell.

**Reproduced:** the outer shell printed "Terminated" and exited 143, and the real error message was lost.

**Fix:** `trap '[ -n "${PROG:-}" ] && kill "$PROG" 2>/dev/null; true' EXIT`.

### 6. Short B-roll build fails when the last beat is B-roll, for about 1 in 3 lengths (reproduced) [S]
**In plain terms:** About a third of Shorts can't get B-roll if they end on a B-roll shot, due to a tiny rounding mismatch.

- [broll_kit/scripts/plumbing/core.py:352](broll_kit/scripts/plumbing/core.py:352)
- [broll_kit/shorts/build.py:88](broll_kit/shorts/build.py:88)

**Problem:**
- The window end is the unrounded `TOTAL`, for example 1334/30 = 44.46667.
- The last host ends at `CFG['total'] = round(TOTAL, 3)`, which is 44.467.
- The `+ 1e-6` tolerance is smaller than that rounding error, so the check raises `scene sNN is not inside one render window`.

**Impact:** 300 of 900 candidate lengths fail. Shorts that end on a face beat are unaffected, which is probably why the pilot passed.

**Fix:** pass `round(TOTAL, 3)` as the window end, or use a tolerance of 1e-3.

### 7. Recommended videos aren't checked against the shortlist (reproduced) [S]
**In plain terms:** The "watch these next" links in your YouTube description can point to videos that don't exist.

[metadata/recommendations/recommend.py:258-275](metadata/recommendations/recommend.py:258)

**Problem:** an LLM-returned `video_id` that isn't in `candidate_map` is still accepted, with an empty title and a made-up URL. Nothing removes duplicates or caps the count.

**Impact:** the "WATCH THESE NEXT" section of a public description can ship with a dead or wrong link.

**Fix:** skip IDs that aren't in `candidate_map`, remove duplicates, and cap the list at 3.

### 8. Pipeline Step 1 forces a full re-run whenever the raw `.srt` is missing [S]
**In plain terms:** Re-running processing can redo the whole hour-long job just because one unused file is missing.

[projects/pipeline/steps/\_\_init\_\_.py:28](projects/pipeline/steps/__init__.py:28)

**Problem:**
- Step 1 (Groq raw transcription to `<stem>.srt` / `<stem>-1word.srt`) keeps the default `invalidates_downstream=True`.
- Nothing reads those files: `rg` finds no consumer, and Step 7 makes its own `trimmed.srt`.
- If they are missing, because Step 1 failed earlier, the raw file was renamed, or they were deleted, the next `phantom projects process` redoes VAD, DeepFilterNet, the full encode and the metadata LLM calls.

**Fix:** set `invalidates_downstream=False`, or drop Step 1 entirely if the raw transcript has no remaining use.

### 9. `phantom shorts make` requires `final-face.mp4`, which only exists after long-form B-roll [S]
**In plain terms:** Making Shorts fails for any video that doesn't have long-form B-roll yet.

[shorts/make.py:598-600](shorts/make.py:598)

**Problem:**
- `final-face.mp4` is created by `broll_kit/render.sh` on delivery and deleted by the pipeline on re-encode ([raw.py:125](projects/pipeline/steps/raw.py:125)).
- A project with no long-form B-roll exits with "not found", which contradicts HANDOFF ("projects without broll/ render as all face").
- With `--selected`, that `sys.exit` also aborts every remaining project in the loop.
- `broll_kit/shorts/setup.py` already falls back to `final.mp4`.

**Fix:** use `final-face.mp4` if it exists, otherwise `final.mp4`.

### 10. Ideas and content sheet writers don't escape formulas [S]
**In plain terms:** A YouTube comment starting with "=" can turn into a live spreadsheet formula in your Ideas sheet.

- [ideas/export_ideas_to_sheet.py:290](ideas/export_ideas_to_sheet.py:290)
- [content/written_content_sheet_utils.py:220](content/written_content_sheet_utils.py:220)
- [ideas/archive_reviewed_ideas.py](ideas/archive_reviewed_ideas.py)

**Problem:** they write untrusted YouTube-comment and LLM text with `USER_ENTERED`. A cell starting with `=`, `+`, `-` or `@` is parsed as a formula, from `#ERROR!` up to `=IMPORTDATA(…)` written from a stranger's comment.

[projects/google_sheet_utils.py:213](projects/google_sheet_utils.py:213) already has `_escape_formula`. These writers were never brought in line with it.

**Fix:** reuse `_escape_formula` on the free-text columns.

### 11. `archive_reviewed_ideas` can delete every unreviewed idea [S]
**In plain terms:** If your internet hiccups while archiving ideas, all your unreviewed ideas can be wiped from the sheet.

[ideas/archive_reviewed_ideas.py:78-90](ideas/archive_reviewed_ideas.py:78)

**Problem:** it runs `clear(A2:…)` and then `update(remaining)`. If the update fails (network or quota), the unreviewed rows are gone, and no copy exists anywhere. The comment claims rows would be "duplicated rather than lost", but that only holds for the reviewed rows.

**Fix:** write `remaining` plus blank padding in a single `update` over the old range.

### 12. A test render corrupts `render-plan.json` for `shorts make` [S]
**In plain terms:** After a quick test render, Shorts can silently show the wrong B-roll in the top half.

- [shorts/make.py:405-421](shorts/make.py:405)
- [broll_kit/scripts/build.py:105-135](broll_kit/scripts/build.py:105)

**Problem:** `render.sh --test FROM TO` overwrites `research/render-plan.json` with only the test windows, but the full `packed.mp4` is kept. `BrollSource` ignores the plan's `span`, so it then cuts the stacked top half from the wrong offsets, silently.

**Fix:** reject plans whose `span` doesn't cover `[0, total]`, or write test plans to a different file.

---

## Tier 2: worth fixing (moderate impact or edge cases)

### 13. `phantom edit caption --preview` corrupts the real caption cache [S]
**In plain terms:** Previewing captions saves a 5-second caption file that later gets stamped onto the whole video.

[video_editing/auto_caption.py:198-215](video_editing/auto_caption.py:198)

**Problem:** the SRT path and output path are computed before `video_path` is swapped for the 5-second preview clip.

**Impact:**
- A preview run saves a 5-second transcript as `<video>.srt`. The next full run prints "already exists, skipping" and burns those 5 seconds of captions onto the whole video.
- A preview run also overwrites an existing `<stem>_captioned.mp4`.

### 14. ASS caption timestamps can be off by 0.9 s (reproduced) [S]
**In plain terms:** A few captions per video show up almost a second too early.

[video_editing/auto_caption.py:73-76](video_editing/auto_caption.py:73)

**Problem:** `round(ms/10)` gives 100 for ms 995-999, so `00:00:01,996` becomes `0:00:01.100`.

**Fix:** use `min(99, ms // 10)`.

### 15. `video_inspector` reports 0 s duration for MKV and ignores ffmpeg failures (reproduced on MKV) [S]
**In plain terms:** The video glitch checker can say "all good" on a broken file, and shows 0 seconds for MKV recordings.

[review/video_inspector.py:71-111](review/video_inspector.py:71) and [~142-219](review/video_inspector.py:142)

**Problems:**
- It returns the stream even without a stream-level `duration`, so the format-level fallback never runs.
- The ffmpeg return code is never checked, so a corrupt file prints "SUCCESS: No video glitches" and exits 0. The pipeline's review step relies on a non-zero exit to fail.
- `dur` is shadowed by the glitch loop variable at lines 254 and 263, so the `--json-out` `"duration"` field holds the last glitch's length.

### 16. `extract_wav_from_mp4.sh` exits 0 on failure [S]
**In plain terms:** If pulling audio out of a video fails, the script says so but carries on as if it worked.

[audio_processing/extract_wav_from_mp4.sh:42-46](audio_processing/extract_wav_from_mp4.sh:42)

**Problem:** it prints "Extraction failed." and exits 0. `process_audio.sh` (lines [122](audio_processing/process_audio.sh:122) and [165](audio_processing/process_audio.sh:165)) therefore carries on with a missing or truncated `raw-audio.wav`.

**Fix:** add `exit 1` to the failure branch.

### 17. `ideas` commands export the LLM's raw reply as an idea when parsing fails [S]
**In plain terms:** If the AI's reply is garbled or a refusal, that junk text gets saved to your Ideas sheet as an idea.

[ideas/common.py:127-142](ideas/common.py:127)

**Problem:** a refusal or error text is written to the Ideas sheet as a real row, with `source: "BrowserLLM Raw Response"`.

**Fix:** return `[]` and print a warning instead.

### 18. `--profile-dir` and `--no-chrome` on the ideas commands do nothing [S]
**In plain terms:** Two options on the idea commands look like they work but are silently ignored.

[ideas/comments/generate_ideas.py:338](ideas/comments/generate_ideas.py:338), [ideas/generate_from_outlier.py:317](ideas/generate_from_outlier.py:317)

**Problem:** both flags go into `ask_browserllm(**kwargs)`, which never reads them.

**Fix:** forward them to browserllm, or delete the flags.

### 19. `research reddit analyze --json` doesn't output valid JSON [S]
**In plain terms:** The Reddit analyze command's "machine-readable" output has extra text mixed in, so other tools can't read it.

[reddit/analyze_post.py:172-214](reddit/analyze_post.py:172)

**Problem:** the banner and `[*]` progress lines go to stdout, and the call doesn't pass `quiet=args.json` the way the sibling scrapers do.

### 20. `scrape_subreddit` misreads URLs (reproduced) [S]
**In plain terms:** Pasting some Reddit links scrapes the wrong subreddit without any warning.

[reddit/scrape_subreddit.py:67-72](reddit/scrape_subreddit.py:67)

**Problems:**
- `https://old.reddit.com/r/webdev` resolves to r/`https`.
- `reddit.com/r/webdev` resolves to r/`reddit`, which is a real subreddit, so the wrong one is scraped silently.
- An unknown feed such as `top-week` silently becomes `best`.

**Fix:** parse with `urlparse`, and raise an error on an unknown feed.

### 21. Studio client crashes on dropped connections and timeouts [S]
**In plain terms:** One dropped connection to YouTube Studio can crash a full data download near the end.

[youtube_api/studio/session.py:214-240](youtube_api/studio/session.py:214)

**Problem:** `_post` only catches `HTTPError` and `URLError`. `RemoteDisconnected` and `TimeoutError` (both reproduced against a local socket) get through without a retry. `cmd_dump`'s `save()` only catches `StudioError`, so one flaky request out of about 100 aborts the whole `phantom studio dump`, which the studio-analysis skill depends on.

**Fix:** catch `OSError` and `http.client.HTTPException`, retry, and then raise `StudioError`.

### 22. Substack posts a text-only note when the media input is missing [S]
**In plain terms:** A Substack post can go out without its image/video while the tool says it succeeded.

[substack/post_note.py:200-219](substack/post_note.py:200)

**Problem:** if the upload `<input type=file>` isn't found, the script warns, posts without the media, and still prints "Note published successfully!".

**Fix:** raise before clicking Post whenever media was requested.

### 23. `phantom meta manual` overwrites an existing `metadata.json` [S]
**In plain terms:** The manual metadata command can erase a project's existing titles, timestamps and upload info.

[metadata/create_metadata.py](metadata/create_metadata.py)

**Problem:** it builds a fresh dict and asks "Write? [Y/n]", where Enter means yes. On a project that already has metadata, that wipes `titles`, `timestamps`, `recommendations`, `url`, `uploadedDate` and `performanceCheck`.

**Fix:** merge into the existing file.

### 24. The timestamps step ignores the captions file the orchestrator already found [S]
**In plain terms:** Timestamp generation can pay to re-transcribe a video even though a transcript already exists.

[metadata/generate_timestamps.py](metadata/generate_timestamps.py) vs [metadata/auto_create_metadata.py](metadata/auto_create_metadata.py)

**Problem:** the other generators use `resolve_project_paths`. The timestamps step only looks for `trimmed.srt`, and otherwise runs a new cloud transcription of `final.mp4`, retried up to 3 times.

**Fix:** pass `captions_path` through.

### 25. `fetch_videos` cache marks stale stats as fresh [S]
**In plain terms:** Your channel's view counts in the local cache can stay out of date for up to two days.

[youtube_api/fetch_videos.py:~326](youtube_api/fetch_videos.py)

**Problem:** `fetched_at` is rewritten whenever there is a new upload, even though the cached videos' stats weren't refreshed. View counts can stay stale for up to about 48 h.

**Fix:** only update `fetched_at` when stats were actually refreshed.

### 26. Ideas from `from-comments` and `from-outlier`: dead `--fresh-summary` flag and dead outlier badges [S]
**In plain terms:** An idea-command option and the "outlier video" badge exist but never do anything.

[ideas/generate_from_outlier.py:238-239](ideas/generate_from_outlier.py:238)

**Problems:**
- `--fresh-summary` does nothing, but the `phantom` usage line still advertises it.
- `is_outlier` is always `False` and `outlier_score` is always `None`, so the "[OUTLIER VIDEO]" badge and the matching JSON fields can never appear.

### 27. `browser/cdp.py` deletes Chrome's profile locks without checking that Chrome is dead [S-M]
**In plain terms:** Starting two scrapers at once can open two Chromes on one profile and risk logging you out of sites.

[browser/cdp.py:123-155](browser/cdp.py:123)

**Problem:** if `/json/version` doesn't answer within 1 s, the code removes `SingletonLock`, `SingletonSocket` and `SingletonCookie` and launches another Chrome on the same profile. When two scrapers start together, or Chrome is slow to start, the result is two Chromes sharing one profile and a risk of lost logins.

**Fix:** check the PID in the `SingletonLock` symlink target before removing anything, and hold an `flock` around the launch.

### 28. `--clean-intermediates` deletes `raw-audio.wav` even when the run failed [S]
**In plain terms:** A cleanup option can delete an intermediate audio file even when processing failed, forcing a longer redo.

[projects/pipeline/cli.py:140-150](projects/pipeline/cli.py:140)

**Problem:** the cleanup runs in a `finally` and only checks that a `final.mp4` exists, which can be a stale one from an earlier run.

**Fix:** clean up only after a successful run with `encode_integrity_ok`.

### 29. Removing `cuts.txt` doesn't undo the cuts [S]
**In plain terms:** Deleting your cuts file doesn't bring the cut parts back; the old cut version is reused.

[projects/pipeline/steps/raw.py](projects/pipeline/steps/raw.py) (`extract_speech_skip_reason`)

**Problem:** Step 2 is only invalidated when `cuts.txt` is newer than `raw-audio.wav`. After deleting `cuts.txt`, the cut output is reused.

**Fix:** store a hash of the applied cuts next to `raw-audio.wav` and compare it on each run.

### 30. `shorts make` crashes on malformed LLM ranges (reproduced) [S]
**In plain terms:** A slightly malformed AI reply can crash Shorts planning and throw away both AI passes.

[shorts/make.py:250-255](shorts/make.py:250)

**Problems:**
- `_range(46, n)` raises `TypeError`, which the callers don't catch, so both LLM passes are lost.
- `_range("12", n)` silently returns `(1, 2)`.

**Fix:** validate the input and raise `ValueError` on anything that isn't a list of 1-2 ints.

### 31. `finish.sh` can't retry a transient render failure, and misses some inputs [S]
**In plain terms:** A one-off render crash keeps being reported as failed until you edit a file, and some edits don't trigger a re-render.

[broll_kit/shorts/finish.sh:22-27](broll_kit/shorts/finish.sh:22)

**Problems:**
- After a failure (for example a Chrome OOM) with no input change, it reports RENDER FAILED on every run until someone touches `scenes.py`.
- `INPUTS` omits `scripts/doodles.py`, `sketch.py` and `plumbing/*`, so edits there don't trigger a re-render.

**Fix:** add a `--force` flag, and include those files in `INPUTS`.

---

## Tier 3: low severity

- **`trim_silences` forces 30 fps.** [video_editing/trim_silences.py](video_editing/trim_silences.py) `cut_video_with_ffmpeg(fps=30)` is never called with any other fps, so 60 fps sources are converted to 30 without a warning. *In plain terms: Trimming silences turns smooth 60fps footage into 30fps without asking.*
- **`audio_review` skips the end of the file.** [review/audio_review.py:113](review/audio_review.py:113) `make_windows` stops before the final partial window, so up to `hop` seconds at the end are never scanned. *In plain terms: A cough or noise in the last second of a recording won't be flagged.*
- **`process_audio.sh` trap breaks on apostrophes.** In [audio_processing/process_audio.sh](audio_processing/process_audio.sh), `trap "rm -rf '$TEMP_DIR'" EXIT` fails for paths with an apostrophe, which leaves a `.process-audio.*` directory behind. Also, `-R` combined with `--pipeline-mode` writes WAV data to `.mp4` names. *In plain terms: Videos with an apostrophe in the name leave a hidden temp folder behind.*
- **Studio dump truncation is silent.** [youtube_api/studio/analytics.py](youtube_api/studio/analytics.py) `query` caps results at `MAX_ROWS=10000` without a warning. `video_daily_lifetime` is already at 4,973 rows, so digest.py's d2/d7/d28 comparisons will undercount silently once it passes 10k. *In plain terms: Once your channel's data gets big enough, the analysis will quietly use incomplete numbers.*
- **Studio re-login stampede.** In [youtube_api/studio/session.py](youtube_api/studio/session.py) `_with_relogin`, every failing worker thread runs its own headless-Chrome `login()` one after another. With 8 workers that is up to 8 logins. *In plain terms: If your Studio login expires mid-download, it can log in up to 8 times in a row and slow everything down.*
- **Email broadcast can report a false success.** [emails/resend_broadcast.py](emails/resend_broadcast.py): if `Broadcasts.create` returns no `id`, nothing is sent, but the script still prints "sent successfully". *In plain terms: An email announcement can fail to send while the tool says it went out.*
- **OpenRouter null content.** In [agentic/ask_openrouter.py:165](agentic/ask_openrouter.py:165), `content: null` (which free models return) causes an obscure `AttributeError`, with no retry on 5xx responses. *In plain terms: Some free AI models can make the OpenRouter helper crash with a confusing error.*
- **Reddit scrapers exit 0 on failure.** With `--json`, the scrapers exit 0 on failure (`{"error":…}` plus `sys.exit(0)`), so exit-code checks see success. *In plain terms: Reddit scrapers report success to other tools even when they failed.*
- **Token files are world-readable.** `youtube_api/tokens/token.json` ([upload_video.py](youtube_api/upload_video.py)) and `linkedin_tokens.json` are written 0644. Both are gitignored, so they don't leak into git, but the Studio session file is already 0600. LinkedIn OAuth also has no `state` parameter. *In plain terms: Your YouTube and LinkedIn login tokens can be read by any other user account on this computer.*
- **Stale Chrome profile in `reddit/.reddit_user`.** It is 160 MB, gitignored, and contains cookies and Login Data, and nothing references it. Delete it and its `.gitignore` line. *In plain terms: An old 160 MB browser profile with your Reddit logins is sitting unused in the repo folder.*
- **`digest.py` latent crash.** [.claude/skills/studio-analysis/digest.py:~215](.claude/skills/studio-analysis/digest.py) formats `end_sec` with `:.0f`, but `insights._moment` can emit `None`. No current dump has a null value, so it hasn't crashed yet. *In plain terms: The channel analysis report could crash on one rare kind of data point.*
- **Wrong error for zero-length face scenes.** [broll_kit/scripts/plumbing/core.py:375](broll_kit/scripts/plumbing/core.py:375): a zero-length FACE scene raises `AttributeError` (`None.__name__`) instead of the intended `ValueError`. *In plain terms: A rare B-roll setup mistake gives a confusing error message instead of a helpful one.*
- **Wrong command in the status hint.** [projects/current_pipeline.py:556](projects/current_pipeline.py:556) tells the user to run "`phantom process` or `process_video.py`". Neither works: the command is `phantom projects process`. *In plain terms: The status command tells you to run a command that doesn't exist.*
- **Raw-video detection is too broad.** In [projects/current_pipeline.py:48](projects/current_pipeline.py:48), `GENERATED_PREFIXES` uses `startswith`, so raw recordings named `template-…`, `finale…` or `preview-…` aren't counted as raw. The project then shows the wrong stage. *In plain terms: A recording named something like "preview-…" isn't recognised, so the project shows the wrong stage.*
- **Stage 5 ("Processed") can never be reached.** It depends on `to-review.mp4`, which nothing produces any more ([current_pipeline.py](projects/current_pipeline.py), [docs/pipelines.md:87](docs/pipelines.md)). *In plain terms: The status board has a stage no project can ever reach any more.*
- **`--volume` has no range check.** [projects/pipeline/cli.py:55](projects/pipeline/cli.py:55) accepts `--volume 1000` (10x music) or a negative value. *In plain terms: A typo in the music volume (like 1000) can make the music ten times too loud.*
- **Wrong render progress during QC.** [broll_kit/progress.py:104](broll_kit/progress.py:104) doesn't know the `qc` stage and prints a bogus "chrome 100%" line. *In plain terms: The render progress display shows a wrong "100%" line during the final check.*
- **Snapshot errors are discarded.** [broll_kit/snap.sh:11](broll_kit/snap.sh:11) throws away all `hyperframes snapshot` output, so `tools.py check` can only say "snapshot failed". *In plain terms: When a B-roll screenshot fails, the reason gets thrown away.*
- **Temp files aren't cleaned up.** `/tmp/shorts-words-<pid>.txt` ([broll_kit/shorts/setup.py:36](broll_kit/shorts/setup.py:36)) and the `fileshot.py` mkdtemp directory are never removed. *In plain terms: A couple of small temp files are left behind after each run.*
- **`shorts post` and `status` ignore legacy folders.** `find_folder` in [shorts/post.py:125](shorts/post.py:125) ignores `clip["dir"]`, so legacy `NN-slug` folders show "no short.mp4". Old folders only. *In plain terms: Very old Shorts folders show as missing their video when posting or checking status.*

---

## Dead and unused code (each checked with `rg` across the whole repo, including `.claude/` and `docs/`)

**In plain terms:** Leftover code that nothing uses any more; deleting it makes the project easier to work on but changes no behaviour.

| What | Where |
|---|---|
| `boxes.py` (says "SUPERSEDED" in its own docstring) | [broll_kit/scripts/plumbing/boxes.py](broll_kit/scripts/plumbing/boxes.py) |
| `load_boxes`, `box`, `box_px`, `pan_js`, `inline_svg`, `seeded`; the whole caption path (`cap`, `write_captions`, `words`, `CAPTIONS`, `caption_*` CFG keys, `_default_caption_anim`) because nothing calls `cap()` | [broll_kit/scripts/plumbing/core.py](broll_kit/scripts/plumbing/core.py) |
| `word_times` (re-exported, never called) | [broll_kit/scripts/plumbing/anchors.py](broll_kit/scripts/plumbing/anchors.py) |
| `duration_similarity`, `recency_score`, `popularity_score` | [youtube_api/utils.py:215-240](youtube_api/utils.py:215) |
| `VideoSeed`, `VideoMetadata.to_seed`, `RankedVideo` and their re-exports | [youtube_api/models.py](youtube_api/models.py), [youtube_api/\_\_init\_\_.py](youtube_api/__init__.py) |
| `resolve_api_keys` and unused `re` import | [metadata/recommendations/embed_my_videos.py:72](metadata/recommendations/embed_my_videos.py:72) |
| `get_sheet_tab_info` | [projects/google_sheet_utils.py:129](projects/google_sheet_utils.py:129) |
| `Scripts.add_bgm` (existence-checked only; BGM is mixed inline) | [projects/pipeline/context.py:53](projects/pipeline/context.py:53) |
| `add_bgm_to_video.sh` `--pipeline-mode` / `--processed-audio` (parsed, never honored) | [video_editing/add_bgm_to_video.sh](video_editing/add_bgm_to_video.sh) |
| `normalize_audio.sh` (no caller; `process_audio.sh` does the loudnorm inline) | [audio_processing/normalize_audio.sh](audio_processing/normalize_audio.sh) |
| `append_idea` | [ideas/export_ideas_to_sheet.py:207](ideas/export_ideas_to_sheet.py:207) |
| `update_written_post` | [content/written_content_sheet_utils.py:299](content/written_content_sheet_utils.py:299) |
| `GROQ_LIMIT_BYTES`, unused `temp_files` param | [video_editing/transcribe_cloud.py](video_editing/transcribe_cloud.py) |
| `gc` import, `is_recursive` param, `name_no_ext`/`ext`, the `-trim-silenced` skip (nothing produces that suffix) | [video_editing/trim_silences.py](video_editing/trim_silences.py) |
| `VideoInfo.codec`, `VideoInfo.pix_fmt` | [video_editing/utils.py](video_editing/utils.py) |
| `rapidfuzz` dependency (no import anywhere) | [pyproject.toml:24](pyproject.toml:24) |
| `.claude/skills/excalidraw-broll/kit` symlink (only mentioned in HANDOFF) | `.claude/skills/excalidraw-broll/kit` |
| Stray unused imports (`shutil`, `os`, `subprocess`, `asdict`, `Optional`, `Any`, `YT_PROJECTS_DIR`, `est_w`, `D`, `VIO_BG`) | `uvx ruff check --select F401` lists them all |

---

## Docs drift

**In plain terms:** The help pages describe things that are out of date or missing, so they can mislead you or an agent.

- **`docs/filmora-automation.md`** and its `mkdocs.yml` nav entry document scripts that were removed in `4ce71ab`. `docs/index.md` still lists them.
- **`docs/pipelines.md`:**
  - It says "9-stage", but its own table has 10 stages.
  - It says "7-step pipeline", but there are 8 steps; the repetition review is missing.
  - `--skip-review` doesn't mention that it also skips the repetition review.
  - `projects cleanup` and `status --no-sync` aren't documented.
- **`docs/audio-processing.md`:**
  - It says the WAV is stereo; it is mono (`-ac 1`).
  - It describes a `temp/` folder; the code uses a hidden `.process-audio.*` directory next to the input.
  - It omits `--pipeline-mode` and `--output-file`, which the pipeline always passes.
- **`docs/video-editing.md`:**
  - It describes `utils.py` features that don't exist (slug generation, Google Docs).
  - It says transcription uses "10-minute chunks"; the code uses 300 s chunks cut at silences.
  - `transcribe-cloud -t`, `downscale --crf` and `--preset` aren't documented.
- **`docs/review.md`** only covers `inspect-video` and misses `--json-out` / `-sw`. `edit review-audio` and `edit review-repetition` aren't documented anywhere.
- **`docs/reddit.md` and `docs/substack.md`** give the profile path as `…/browser-profiles/cdp`; the code uses `…/p9222`. `reddit serve` has no section.
- **Commands with no docs at all:** `meta recommend`, `publish email`, `publish yap`, `research skool *`, `ideas *` (there is no ideas page), `yt titles`, `yt summarize`, `yt comments`.
- **`docs/index.md`** doesn't link `shorts.md` or `studio.md`, though both are in the nav.
- **`shorts/HANDOFF.md`:**
  - It says "34 commits ahead, not pushed"; it is 0 ahead.
  - It says "nothing rendered yet"; 10 pilot Shorts are rendered.
  - It lists `phantom shorts review` as to-do, but `phantom shorts status` already does that job.
- **`phantom` usage strings are missing real flags:**
  - `publish yt --skip-socials/--skip-email`
  - `projects newvideo --dir`
  - `edit add-bgm -R`
  - `studio query --asc`
  - `ideas from-outlier --model/--sheet-id`
  - `publish linkedin --title/--description/--thumbnail`
