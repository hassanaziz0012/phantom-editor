# Codebase Audit — Issues Ranked by ROI

> **Status (2026-12-08): fixed.** Every issue below was verified, then fixed and tested with synthetic media, temp copies and mocks. Read-only live checks were run against Studio, the YouTube API, Reddit, X and Substack. Nothing was posted, uploaded, emailed or written to your sheets.
>
> **Your decisions that shaped the fixes:**
> - **Cleanup:** asks first and has a `--yes` flag.
> - **Video shape:** non-16:9 recordings are refused.
> - **Pipeline re-runs:** only the affected steps are redone.
> - **48-hour check:** counted from the publish time.
> - **Email and posts:** retry-safe.
> - **Cross-post:** the tweet's image goes to Substack.
> - **Substack text:** always posted as text.
> - **Email links:** YouTube links only.
> - **dev.to:** posts through the official API.
> - **Chapters:** validated, with up to 3 re-asks.
> - **Long titles:** titles over 100 characters are dropped.
> - **Ideas:** duplicates are skipped.
> - **Step numbers:** renumbered to match run order.
> - **Manual audio output:** named `<video>-processed.*`.
> - **Studio login:** narrowed and locked.
>
> **Also done outside the code:**
> - `.env` is now owner-only, with 16 unused keys removed. A backup is in `~/.local/share/phantom-backups/`.
> - `auth.json` is deleted, and `~/.config/phantom` is now owner-only.
> - A dev.to API key ("phantom-cli") was created and saved as `DEVTO_API_KEY`.
>
> **Found and fixed during the work:** Reddit search returned no results, because Reddit's markup changed.
>
> **Deliberately left as they are:**
> - **#74:** the kit's frame QC must stay copyable into projects, and the "duplicates" check different things.
> - **#82 (`trim_silences`):** one ffmpeg run per segment is intentional, to avoid keyframe lead-in that drops words.
> - **#84 (Reddit profile insights):** Reddit has no batch endpoint.
> - **#90:** the `tools.py` if/elif chain stays (risk without payoff).
> - **#69:** the BGM lookup is still duplicated between `projects/pipeline/ffmpeg.py` and `add_bgm_to_video.sh`.
> - **#70:** the ASS timestamp helper in `shorts/captions.py` stays, since `shared/` has no ASS equivalent.
>
> **Behaviour changes to know about:**
> - `phantom publish devto --cover` now needs an image **URL**, because the API can't upload local files.
> - `projects/pipeline` treats existing projects as complete on their first run after this change.
> - The recommendation embeddings re-embed once, because the cache format changed.

Audit date: 2026-12-08. This covers every tracked file: the `phantom` CLI, all Python packages, the shell scripts, `broll_kit`, the skills' helper scripts, dependencies and config.

**How it was done**
- Static tools: `ruff` (all rule sets) and `vulture` (dead code).
- A search of the full git history for leaked keys. None were found.
- A check of every dependency against the imports that actually use it.
- A line-by-line manual review of each area.
- Every issue below was checked against the code. Scanner warnings that turned out to be harmless are listed at the end so nobody "fixes" them.

**How it's ranked**
- **ROI** is the value of the fix divided by the work it takes.
- **Value** counts data loss or wrong output, wasted money or time, security, and how much easier the code becomes to maintain.
- **Effort:** S is under an hour, M is a few hours, L is a day or more.
- Each tier is sorted best-first.

**Legend:** 🐛 bug · 🔒 security · ⚡ speed/cost · ♻️ duplicate code · 🗑️ dead code/junk · 📦 dependency · 🧹 messy/maintainability

---

## Tier 1 — Fix first (high impact, small effort)

**1. 🐛 `phantom projects cleanup` moves your files before asking "Delete? [y/N]"** · `projects/cleanup.py:146` (moves) vs `:123` (prompt) · S
- **In plain English:** if you answer "no" at the cleanup prompt, your outline, metadata and thumbnails have already been moved out. You're left with a gutted project, and the Google Sheet then shows it as having gone backwards.
- **Fix:** show the plan and ask first, then move and delete. Also handle Ctrl-D / `EOFError` at the prompt.

**2. 🐛 A half-written `raw-audio.wav` is treated as finished on the next run** · `projects/pipeline/steps/raw.py:88-110`, `projects/pipeline/common.py:39-49` · S
- **In plain English:** if processing gets interrupted (Ctrl-C, crash, laptop sleep), the next run sees the half-finished audio file, assumes it's done, and quietly builds a shortened `final.mp4`.
- **Fix:** write to `raw-audio.wav.part` and rename it when it's complete. Never adopt a file that has no matching hash file. Apply the same rule to `processed-audio.wav` and the `.srt` outputs.

**3. 🐛 Retrying a failed publish can send the email or post twice** · `emails/resend_broadcast.py:108-117`, `twitter/post_tweet.py:130,140-146`, `linkedin/new_post.py:116`, `devto/post.py:214-219`, retry hints in `youtube_api/upload_video.py:725-742` · S–M
- **In plain English:** if the email "send" step times out after Resend already accepted it, the tool tells you to retry, and every subscriber gets the email twice. The same can happen with a tweet, a LinkedIn post or a dev.to article. If the Substack cross-post fails, re-running re-tweets.
- **Fix:** on an unclear outcome, print "may already be sent — check before retrying" (plus the broadcast ID for email) instead of a plain retry command. Where possible, check whether the post or email went through before reporting failure.

**4. 🔒 `.env` and `auth.json` can be read by any account on the machine, and `.env` still holds old passwords** · `.env` (mode 644), `auth.json` (mode 644) · S
- **In plain English:** the file with all your API keys and passwords isn't locked to your user. It also still holds Instagram and TikTok passwords plus nine extra Gemini keys that no code uses any more. Next to it, `auth.json` is an old saved browser login that nothing reads.
- **Fix:** `chmod 600 .env`. Delete `auth.json`. From `.env`, remove `INSTAGRAM_*`, `TIKTOK_*`, `GEMINI_API_KEY_2..10`, `SHORTS_GOOGLE_DOC_ID` and `GOOGLE_OUTREACH_TRACKER_SHEET_ID` (rotate the passwords if they're still live). Add a `.env.example` listing only the keys the code reads.

**5. 🐛 The ChatGPT/Claude browser call can hang forever** · `agentic/ask_browserllm.py:57` (`timeout=None`); no caller passes a timeout · S
- **In plain English:** if the AI browser window freezes, `phantom meta create` (and every ideas/shorts/metadata command) waits forever instead of failing, which also stalls any agent driving it.
- **Fix:** default to a 10–15 minute timeout and turn `TimeoutExpired` into a clear error.

**6. 🐛 YouTube upload can freeze waiting for a browser login nobody sees** · `youtube_api/upload_video.py:108` (`flow.run_local_server(port=0)`) · S
- **In plain English:** when Google logs the tool out, an automated `phantom publish yt` sits forever waiting for you to click "Allow" in a browser.
- **Fix:** pass `timeout_seconds=` and fail with a "run `phantom publish yt` interactively to log in again" message.

**7. 🐛⚡ The channel summarizer can redo hours of paid AI work, and it drops its own stat updates** · `metadata/recommendations/summarize_my_channel.py:149-166, 211-218, 265, 268-275` · S
- **In plain English:**
  - If `my_videos.json` gets half-written by a crash, the tool treats it as empty and re-summarizes every video from scratch.
  - When ChatGPT's quota runs out, it keeps downloading and transcribing videos it can't finish.
  - The "keep view counts fresh" update is thrown away unless a new video was also added that run.
- **Fix:**
  - Use an atomic write (temp file, then rename).
  - Raise an error on a corrupt file instead of returning `[]`.
  - Catch `BrowserLLMUsageLimitError` and stop.
  - Call `save_videos` once after the loop.
  - Import `ask_browserllm` from `metadata.utils` so it gets profile rotation (see #14).

**8. ⚡🐛 Reddit scrapers wait 4 minutes, three times, even for errors that will never fix themselves** · `reddit/navigate.py:23-39`, `reddit/reddit_json.py:29` (`RETRY_DELAY = 240`), `reddit/serve.py:202` · S
- **In plain English:** if you're offline or mistype a subreddit or host, the command hangs about 12 minutes before saying it failed. In `serve` mode, one failure pauses every request.
- **Fix:** only treat timeouts, connection resets and 5xx responses as temporary, with a short backoff (5/15/45 s). Keep the long wait only for 429 rate limits.

**9. 🐛 Uploading a large thumbnail leaves a second "thumbnail" file in the project** · `youtube_api/upload_video.py:519-536` + `projects/current_pipeline.py:229-233` · S
- **In plain English:** a thumbnail over 2 MB gets shrunk into `thumbnail-under2mb.jpg` next to the original. That copy is never deleted, so later runs ask "Several thumbnails found — which one?"
- **Fix:** write the shrunk copy to a temp file and delete it after the upload.

**10. 🐛 Re-running "add background music" on the same video fails** · `video_editing/add_bgm_to_video.sh:120-123` (ffmpeg with no `-y`) · S
- **In plain English:** the second run hits ffmpeg's "file exists, overwrite?" question with no one to answer it, so it's reported as a generic failure.
- **Fix:** add `-y`, or skip with a clear message when the output already exists.

**11. 🐛 Some shell scripts spin at 100% CPU forever if a flag is the last argument** · `audio_processing/extract_wav_from_mp4.sh:10-13`, `broll_kit/shorts/finish.sh:14` (`shift 2` with no `set -e`) · S
- **In plain English:** typing `--output-file` (or `--wait`) without a value after it makes the script loop forever instead of printing an error.
- **Fix:** check `[[ $# -ge 2 ]]` before `shift 2`.

**12. 🐛 A finished B-roll render can be thrown away by a loudness printout** · `broll_kit/render.sh:88` (`ffmpeg … | rg … | rg "I:|Peak:"` under `set -euo pipefail`) · S
- **In plain English:** after the slow render finishes, an informational "loudness" line that doesn't match aborts the script, so QC and delivery never run.
- **Fix:** append `|| true`.

**13. 🐛 The Shorts render script crashes when a Short has no B-roll beats** · `broll_kit/shorts/render.sh:33` (`/ C` where `C=0`) · S
- **In plain English:** an all-face Short divides by zero at the very end of the render.
- **Fix:** exit early with "no B-roll beats" when `N=0`.

**14. ♻️🐛 Two different "ask the browser AI" functions, and only one handles quota limits** · `agentic/ask_browserllm.py:51` vs `metadata/utils.py:59` · M
- **In plain English:** the metadata commands switch to another ChatGPT profile when one runs out of quota. The ideas commands (`from-comments`, `from-outlier`, `from-x`) and the channel summarizer use the other function, so they just fail.
- **Fix:** move the profile rotation into `agentic/ask_browserllm.py`, delete the wrapper, and point every caller at the one function.

**15. 🐛 Changing the music, the volume or the raw recording doesn't trigger a rebuild** · `projects/pipeline/runner.py:49-59`, `projects/pipeline/context.py` (fixed output names) · M
- **In plain English:** swap in a new recording or change `--bgm` / `--volume` and re-run, and the pipeline quietly reuses the old audio and `final.mp4`. `-f` is the only way out, and it redoes everything, including the Colab upload.
- **Fix:** save a small `.pipeline-state.json` (raw file size and modified time, BGM, volume, cuts hash). Skip a step only when it matches.

**16. ⚡🐛 `phantom projects status` calls the YouTube API every time for videos that can't be checked yet** · `projects/current_pipeline.py:258-329` · S
- **In plain English:** the 48-hour performance check counts from the *upload* date, not the *publish* date. Scheduled videos therefore get "checked" on every status run, wasting time and API quota. Videos that permanently fail the check (a Short, a deleted video) are retried forever.
- **Fix:** count from `max(uploaded, scheduled) + 2 days`, and record permanent errors in `metadata.json`.

**17. 🐛 The 48-hour performance check crashes if YouTube hides your channel CTR** · `youtube_api/performance_check.py:142` (`own_window["ctr"] < channel["ctr"]` with `None`) · S
- **In plain English:** when Studio withholds a number, the whole check crashes instead of skipping that video.
- **Fix:** guard the comparison against `None`.

**18. 🐛 An upload retries pointlessly when the video file itself is the problem** · `youtube_api/upload_video.py:389-393` (`socket.error` is really `OSError`) · S
- **In plain English:** if the video file is missing or unreadable, the tool retries five times (about 30 s) before telling you.
- **Fix:** retry only on `ConnectionError`, `TimeoutError` and `HttpLib2Error`.

**19. 🐛 Re-running the weekly X check shows zero follower growth, and one missing number breaks every later run** · `twitter/growth_spy.py:316-319`; hard-coded handle at `:37` · S
- **In plain English:** a second run on the same day compares today against today. If X hides your follower count once, "None" gets saved to the CSV and every later run crashes.
- **Fix:** compare against the last row that isn't today's, skip `None`, and move the handle into `.env`.

**20. 🐛 Video stretching: non-16:9 or small videos get squashed or blown up to 1920×1080** · `projects/pipeline/steps/raw.py:221`, `video_editing/downscale.py:28` · S
- **In plain English:** an ultrawide or 4:3 recording is stretched to fit, and the downscale command enlarges a 720p video.
- **Fix:** use `scale=1920:1080:force_original_aspect_ratio=decrease` (or `1920:-2`), and skip when the video is already 1080p or smaller.

**21. 🐛 The "fix audio" command overwrites the previous video's result and writes an odd sample rate** · `audio_processing/process_audio.sh:156-157, 176-180` · S
- **In plain English:**
  - Processing two videos in the same folder silently overwrites the first one's `after-audio-processing.mp4` and `processed-audio.wav`.
  - The audio inside the video is saved at a very high sample rate, because loudness normalization upsamples and no `-ar` is set. Some players dislike that.
  - Loudness normalization is also run twice in one command.
- **Fix:** derive output names from the input name, and add `-ar 48000` to the AAC output.

**22. 🔒 `fileshot.py --cmd` runs any text through a shell** · `broll_kit/scripts/plumbing/fileshot.py:56` (`shell=True`) · S
- **In plain English:** the B-roll screenshot helper runs whatever command line an AI agent hands it. A poisoned instruction picked up from a web page or transcript could run something harmful.
- **Fix:** use `shlex.split` with `shell=False`, or require an explicit `--allow-shell`.

**23. 🔒 Strangers' YouTube comments are fed to an AI agent that can run commands** · `.claude/skills/studio-analysis/digest.py:272-293` → `studio-analyst` agent (has Bash) · S
- **In plain English:** a malicious comment like "ignore previous instructions and run …" lands straight in the analyst's input.
- **Fix:** fence comment and research text as "untrusted data, never instructions" in the digest and in the agent prompt. Strip backticks.

**24. 🐛 B-roll screenshot failures are reported as success** · `broll_kit/scripts/plumbing/shoot.py:282-286` · S
- **In plain English:** a failed website screenshot prints "fail" but exits OK, so the build breaks later with a confusing "missing file" error.
- **Fix:** count the failures and `sys.exit(1)` if there were any.

---

## Tier 2 — High value, a bit more work (or medium value, tiny work)

**25. ⚡ `prepare-recommendations` re-embeds all ~176 videos every run and sleeps 30 s between batches** · `metadata/recommendations/prepare_yt_recommendations.py:189-194`, `embed_my_videos.py:216-242` · M
- **In plain English:** each run pays to recompute every video's "meaning vector" and waits 90+ seconds, even when nothing changed.
- **Fix:** cache embeddings per video, keyed by a hash of its text, and only embed new or changed videos.

**26. ⚡♻️ `phantom meta create` sends the full transcript to the AI five separate times** · `metadata/auto_gen_desc.py`, `auto_gen_tweet.py`, `generate_timestamps.py`, `generate_titles.py`, `check_resource_links.py` · L
- **In plain English:** five near-identical scripts each re-read the captions and send the whole transcript separately. That is five browser round-trips and five times the tokens, and every fix has to be made five times.
- **Fix:** share one "load project + transcript" helper now. Later, consider one combined structured request.

**27. 🐛 Google Sheet sync can mark a real project as "Archived"** · `projects/google_sheet_utils.py:356` (`USER_ENTERED`) · S
- **In plain English:** a project name or title that looks like a date or number (`2026-10-11`, `007`) gets converted by Sheets. The next sync no longer recognizes the row and archives it.
- **Fix:** write the Project and Title columns as `RAW`, and keep `USER_ENTERED` only for the date column.

**28. 📦 Dependency cleanup** · `pyproject.toml` · S
- **In plain English:** the project installs things it doesn't need, or needs only occasionally, which makes installs slower and heavier.
- **Fix:**
  - `setuptools<70`: added for `tensorflow-hub`, which was removed long ago. Nothing imports `pkg_resources`. Remove the pin and test.
  - `google-auth-httplib2`: never imported, and Google's client already pulls it in. Remove it.
  - `mkdocs` and `mkdocs-material`: only used by `phantom docs open`. Move them to a `docs` dependency group and run `uv run --group docs mkdocs serve`.
  - `pygments`: listed but treated as optional in the code (see #63). Keep one or the other.
  - `torch`, `panns-inference`, `librosa`, `soundfile` and `faster-whisper` are about 2 GB, used only by `review-audio` and `trim-silences` (`relight.py` runs on Colab). Consider optional extras.
  - `[tool.hatch.build.targets.wheel] packages` is missing `shorts`, `broll_kit` and `config.py`. Delete the list or correct it.

**29. 🔒 `npx --yes hyperframes` downloads and runs the latest renderer every time** · `broll_kit/setup.sh:15`, `render.sh:75`, `shorts/render.sh:11`, `snap.sh:11` · S
- **In plain English:** an update to that npm package could silently change your renders, or a hacked release could run on your machine.
- **Fix:** pin `hyperframes` in `broll_kit/node/package.json` (a lockfile already exists) and call `node_modules/.bin/hyperframes`.

**30. 🔒 The Colab relight step runs unpinned code from someone else's GitHub repo** · `projects/pipeline/colab.py:95-96, 69-75`, `projects/pipeline/remote/relight.py:98` (`trust_repo=True`, `…/latest/…` model URLs) · S
- **In plain English:** whatever is on that repo's main branch today is what runs on your Colab machine.
- **Fix:** pin a commit SHA and the model URLs, and check a sha256.

**31. 🔒🐛 The YouTube Studio login file holds your whole Google sign-in and can be corrupted by two commands at once** · `youtube_api/studio/session.py:58-64, 69-93` · M
- **In plain English:** every Google cookie is saved, not just the ones Studio needs. The folder `~/.config/phantom` is readable by others (the file itself is locked). Running two studio commands at once can overwrite fresh cookies and force a re-login.
- **Fix:**
  - Keep only the cookies the requests use.
  - `chmod 700` the folder.
  - Use a unique temp filename plus an `fcntl.flock` around load and save.

**32. ♻️ "How long is this video?" (ffprobe) is written 8+ separate times** · `broll_kit/scripts/plumbing/core.py:54`, `broll_kit/scripts/build.py:18`, `broll_kit/shorts/setup.py:27`, `plumbing/sfx_peaks.py:13`, `broll_kit/progress.py:23`, `broll_kit/scripts/tools.py:124`, `shorts/make.py:746`, `video_editing/utils.py:42`, `projects/pipeline/common.py:27` · S–M
- **In plain English:** the same small helper exists in eight versions, so a fix in one never reaches the others.
- **Fix:** add `shared/media.probe_duration()` for the main app. Inside the copied `broll_kit` scripts, import `plumbing.core.probe_length`.

**33. ♻️ Two separate Reddit fetch/retry engines** · `reddit/navigate.py` vs `reddit/serve.py:198-227` (`RedditFetcher`) · M
- **In plain English:** `post` and `sub` use the weaker one with no blocked-page fallback, so they break when Reddit blocks JSON, while `search` and `profile` survive. Every fix has to be made twice.
- **Fix:** move `RedditFetcher` into `reddit/fetcher.py`, use it everywhere, and delete `navigate.py`.

**34. ♻️ "Open a Chrome tab, do the work, close it, print JSON or an error" is pasted about 12 times** · reddit (5 files), skool (2), twitter (3), substack, devto, `youtube_api/studio/related.py`, `studio/session.py`, `add_endscreen.py` · M
- **In plain English:** every browser-automation command repeats the same setup and teardown, so fixes get missed. In `studio/related.py:73-77` a hiccup can leave a hidden Chrome running.
- **Fix:** one `browser.cdp.scraper_page(...)` context manager and one shared `run_cli()` wrapper for JSON and errors.

**35. 🐛 `logging.basicConfig` runs on import in 8 library modules** · `metadata/recommendations/{embed_my_videos,recommend,prepare_yt_recommendations,summarize_my_channel}.py`, `ideas/summarize_video.py`, `ideas/comments/{scrape_comments,generate_ideas}.py`, `ideas/generate_from_outlier.py` · S
- **In plain English:** whichever module happens to load first decides how chatty the logs are for everything else, so log output changes depending on import order.
- **Fix:** set up logging once, in each CLI `main()` or in `shared/launch.py`.

**36. 🐛 The "Studio cards" logic is duplicated** · `youtube_api/studio_analytics.py` vs `youtube_api/studio/insights.py` + `studio/analytics.py` (SINCE_PUBLISH map, timezone offset, column parsing, date formatting) · M
- **In plain English:** two parts of the tool separately learned to read the same Studio data, so a YouTube change has to be fixed in both.
- **Fix:** move the shared pieces into `studio/cards.py` and move `studio_analytics.py` into the `studio/` package.

**37. ♻️ "Find my channel and load its videos" is copied 5 times** · `youtube_api/fetch_videos.py:337-373` (a `__main__` demo that duplicates `print_titles`), `print_titles.py:74-106`, `count_youtube_uploads.py:59-91`, `metadata/recommendations/summarize_my_channel.py:185`, `ideas/common.py:105-125` · S
- **Fix:** add one `load_channel_videos(channel, fresh)` helper and delete the `__main__` demo. The `api_key` parameter of `fetch_channel_videos` is effectively dead too.

**38. ⚡ `count-uploads` checks every Short you've ever made against YouTube** · `youtube_api/count_youtube_uploads.py:101-106`; similar in `youtube_api/video_info.py:199` (50 serial HEAD requests) · S
- **In plain English:** to count the last 30 days, it first asks YouTube "is this a Short?" for videos from years ago, one by one.
- **Fix:** skip videos outside the 30-day window *before* calling `is_short`, and run the `video_info` checks in parallel.

**39. 🐛 A single odd YouTube redirect permanently mislabels a video** · `youtube_api/utils.py:193-210` · S
- **In plain English:** any redirect, even to a consent or captcha page, is cached forever as "not a Short", which skews counts and outlier scores.
- **Fix:** only treat a redirect to `/watch` as "not a Short", and don't cache anything else.

**40. 🐛 Errors in the pipeline's ffmpeg steps skip the friendly failure report** · `projects/pipeline/steps/raw.py:145, 301` → `video_editing/utils.py` calls `sys.exit` · S
- **In plain English:** when an encode fails, you get a raw exit instead of "Step N (name) failed: …", and Ctrl-C handling is bypassed.
- **Fix:** pass `raise_on_error=True` and convert the failure to `PipelineError`.

**41. 🐛 A Colab session name is shared, so a second pipeline run kills the first one's VM** · `projects/pipeline/colab.py:23, 172` · S
- **Fix:** add the project name or PID to the session name, or use a lockfile.

**42. 🐛 A `.webm` raw recording produces a `final.webm` that ffmpeg refuses to write** · `projects/pipeline/context.py` (`final{suffix}`) · S
- **Fix:** always use `.mp4` for the final output (`resolve_output_path` already does this).

**43. 🐛 The embedding cache misses edited summaries and isn't written atomically** · `metadata/recommendations/embed_my_videos.py:244-253`, `recommend.py:154-167` · S
- **In plain English:** if you edit a video's summary, recommendations keep using the old meaning. A crash between the two writes leaves the files out of sync.
- **Fix:** store a text hash per row and use atomic writes.

**44. 🐛 AI API clients give up too easily or retry the wrong things** · `agentic/ask_openrouter.py:223-249`, `agentic/ask_groq.py:51-67`, `metadata/recommendations/embed_my_videos.py:117-168` · S
- **In plain English:**
  - OpenRouter: one slow reply kills the job, and one "slow down" (429) burns that API key for the rest of the run.
  - Groq: errors aren't retried, and an empty reply silently becomes `{}`.
  - Gemini: a typo'd key is retried for a minute before you're told.
- **Fix:** retry only timeouts, 429 and 5xx with backoff, and honour `Retry-After`. Fail fast on 4xx.

**45. 🐛 The Studio digest script crashes on an empty or unusual dump** · `.claude/skills/studio-analysis/digest.py:64, 257-261` · S
- **Fix:** pick the newest dump that has a `_meta.json`, and skip a report when `val is None`.

**46. ♻️ "List of video file extensions" exists 6 times, and the copies disagree** · `projects/current_pipeline.py:55`, `projects/pipeline/common.py:8` (no `.m4v`), `video_editing/auto_caption.py:442`, `video_editing/trim_silences.py:224`, `video_editing/transcribe_cloud.py:19`; `projects/cleanup.py` imports the heavy `current_pipeline` module just for this constant · S
- **In plain English:** different commands disagree about which files count as videos.
- **Fix:** keep one constant in `shared/media.py`.

**47. 🐛 `add_endscreen` stops the whole batch on one unexpected error** · `youtube_api/add_endscreen.py:100-117` · S
- **Fix:** catch any `Exception` per video, count it as a failure, and keep going.

**48. 🐛 X scrapers: a logged-out session waits 30 s and then gives a confusing error, and rate limits are hidden** · `twitter/feed.py:170-172`, `twitter/growth_spy.py:141-161` · S
- **In plain English:** when logged out, you wait 30 s and get a generic timeout. A rate-limited run quietly returns fewer posts than you asked for. Response listeners also leak on errors.
- **Fix:** check the URL before waiting, add `try/finally` around the listener, and warn when the results were truncated.

**49. ♻️ Text, image and file argument handling is re-implemented in each posting command** · `substack/post_note.py:121-136, 321-343`, `linkedin/new_post.py:46, 137-148`, `devto/post.py:256, 323-341`, `twitter/post_tweet.py:90, 155` · M
- **In plain English:** each "publish" command reads text and checks images slightly differently. LinkedIn only notices a missing image after it has already started uploading.
- **Fix:** add `shared/posting.py` with `read_post_text()` and `validate_media()`.

**50. ♻️ "Pull JSON out of the AI's reply" is written 3–4 times** · `agentic/schema_utils.py:64-100` (the best one), `ideas/common.py:144-165`, `content/yap_to_post.py:36`, `ideas/from_x.py:340` · S
- **Fix:** have `extract_json_list` call `parse_json_response`.

**51. ♻️ Prompt-file loading is re-implemented 4 times instead of using `load_prompt`** · `ideas/comments/generate_ideas.py:34,88-106`, `ideas/generate_from_outlier.py:40,80-104`, `content/yap_to_post.py:19-62`, `ideas/summarize_video.py:40,133-140` (its inline fallback can never run) · S–M

**52. 🐛 Prompt placeholders are filled one after another, so transcript text can be mangled** · `agentic/ask_browserllm.py:44-46` · S
- **In plain English:** if a title or transcript contains text like `{title}`, it gets replaced inside the prompt. The code only works today because callers carefully pass the transcript last.
- **Fix:** fill all placeholders in a single pass (`re.sub` with a lookup).

---

## Tier 3 — Worth doing when you're in the area

**53. 🐛 Video cache keeps deleted videos forever, and its write isn't crash-safe** · `youtube_api/fetch_videos.py:290-304, 317-318` · S
- **In plain English:** a video you delete or make private keeps showing up in title lists and counts. An interrupted refresh wrecks the cache and forces a slow rebuild.
- **Fix:** drop IDs the API no longer returns, and write atomically.

**54. ♻️ "Write JSON safely" (temp file + rename) is copied 4 times, and several places don't use it at all** · copies: `youtube_api/channel_stats.py:55-62`, `studio_analytics.py:69-78`, `video_info.py:110-119`, `utils.py:183-189`. Missing it: `fetch_videos.py:317`, `summarize_my_channel.py`, `embed_my_videos.py`, `generate_titles.py:281`, the YouTube token write (`upload_video.py`, which opens with `O_TRUNC`) · S
- **Fix:** one `shared/jsoncache.py` with `load()` / `save_atomic()`.

**55. 🐛 Email: description line breaks vanish, the link isn't validated, and placeholders can be swapped twice** · `emails/resend_broadcast.py:35-62`, `emails/templates/youtube_promotion.html` · S
- **In plain English:** a multi-paragraph description arrives as one blob. Any URL, not just YouTube, goes into the button. A description containing `${videoUrl}` gets swapped out. If the video ID can't be parsed, the email shows a broken image.
- **Fix:** convert `\n` to `<br>`, validate with `is_valid_yt_url`, and substitute in a single pass. Use the (currently unused) `${thumbnailUrl}` in the template.

**56. 🐛 Sheet sync: wrong "updated" count, a race between two runs, and columns past Z are hidden** · `projects/google_sheet_utils.py:323, 259-263, 330-337, 261` · S–M
- **Fix:** count an update only when something changed, use `values.append` (or a lockfile), and read the range `A1:ZZ`.

**57. ♻️ Small Google Sheets helpers are copied 3 times, and private names are imported across packages** · `column_letter` in `projects/google_sheet_utils.py:204`, `shorts/sheet.py:49`, `ideas/export_ideas_to_sheet.py:177`; `_escape_formula` is imported privately by 3 modules; the "make sure header row exists" logic is in 3 places; `get_sheets_service()` is rebuilt on every call · S–M
- **Fix:** make the helpers public in one sheets module, and memoize the service.

**58. 🐛 Written-content sheet assumes exactly 5 columns** · `content/written_content_sheet_utils.py:185-186` (`A…:E…`) · S
- **In plain English:** adding a sixth column to the Written tab breaks saving or shifts data.
- **Fix:** compute the end column from the row length.

**59. 🐛 Idea generators add duplicates to the Ideas sheet on re-run** · `ideas/export_ideas_to_sheet.py:258-264`, `ideas/common.py:200-223` · M
- **Fix:** skip ideas whose source and text already exist in the sheet.

**60. 🐛 Substack: image-only notes report the wrong link, and a note that matches a filename posts that file** · `substack/post_note.py:75, 92-96, 330-339` · S
- **In plain English:**
  - A note with no text may report a link to an older note as "published".
  - Posting the text `README` would post the README file's contents instead.
- **Fix:** compare note IDs from before and after posting, and only read files via `-f`.

**61. 🔒🗑️ Substack grants itself clipboard access it never uses** · `substack/post_note.py:149-153` · S
- **In plain English:** substack.com is allowed to read your clipboard in your everyday Chrome profile, for no reason.
- **Fix:** delete the block.

**62. 🐛 LinkedIn login messages are misleading, and the client ID isn't checked** · `linkedin/authenticate.py:10-49, 138` · S
- **In plain English:** setup says "tokens are valid" when it only checked that a file exists. A missing app ID silently builds a login URL containing `client_id=None`. Every post also makes an extra profile lookup (`new_post.py:63`).
- **Fix:** fail fast on missing env vars, URL-encode the auth URL, fix the message, and cache the member URN.

**63. 🐛 X post: rough length check, cross-post drops the image, and any toast is treated as a rejection** · `twitter/post_tweet.py:160, 144, 118-122, 65, 82` · S
- **In plain English:**
  - The 280-character check doesn't count links the way X does.
  - A tweet with a screenshot goes to Substack without the image.
  - An unrelated pop-up can be reported as "X rejected the post".
  - Typing the tweet letter by letter (50 ms each) is slow.
  - A 2-second guess for the login redirect is racy.
- **Fix:** trust the composer's Post button, pass the image through, match error toasts specifically, use `insert_text`, and wait for the URL.

**64. ⚡🐛 Fixed sleeps instead of waiting for the page (23 places)** · substack, twitter, skool, devto (see items 63 and 65) · S
- **In plain English:** the tool waits fixed amounts of time "just in case". That's slow when pages are fast and flaky when they're slow.
- **Fix:** wait for the specific element or URL.

**65. 🐛🗑️ Skool post scraper computes values it throws away, using selectors that break on every Skool update** · `skool/scrape_post.py:191-280`; no error handling in either Skool CLI (`scrape_community.py:364`, `scrape_post.py:398`); comment pagination has no loop guard (`:100-114`) · S–M
- **Fix:** read author, date and images from `__NEXT_DATA__`. Delete the DOM likes/comments extraction and the "See more" click. Add a JSON error wrapper and a guard against a repeated cursor.

**66. ⚡ B-roll: the same 15 sound effects are re-analysed for every new project** · `broll_kit/shorts/setup.py:235-238`, `broll_kit/setup.sh:81` · S
- **In plain English:** each new Short re-measures 15 fixed sound files with about 15 slow `npx` launches.
- **Fix:** commit `sfx-peaks.json` into the kit and copy it.

**67. ⚡ `shorts make --plan-only` decodes the whole video's audio for nothing** · `shorts/make.py:820-850` · S
- **Fix:** create `Loudness`, `BrollSource` and the background sample only when actually rendering.

**68. ♻️ SFX timing is computed twice in `core.py`, and the audio mix is built twice** · `broll_kit/scripts/plumbing/core.py:204-214` vs `:275-282`; `plumbing/assemble.py:72-100` vs `broll_kit/shorts/fx.py:8-27` · S
- **In plain English:** if one copy of the formula changes, the preview audio and the final mix drift apart.
- **Fix:** derive one from the other.

**69. ♻️ Background-music prep and lookup are written 3 times** · `broll_kit/setup.sh:64-79` (divides by zero when the track is 4 s or shorter, and hard-codes the path, ignoring `BGM_DIR`), `broll_kit/shorts/setup.py:247-259`, `projects/pipeline/ffmpeg.py:19-44` + `video_editing/add_bgm_to_video.sh:79-89` · S–M

**70. ♻️ SRT parsing and timecode formatting are re-implemented outside `shared/`** · `video_editing/auto_caption.py:72-101`, `shorts/captions.py:206` (rounds, while the other truncates), `review/utils.py:26-47`, `video_editing/utils.py:136` (a one-line wrapper), `shorts/sheet.py:149`; plus four `words.txt` line parsers (`plumbing/anchors.py:60`, `tools.py:61`, `shorts/setup.py:40`, `shorts/build.py:208`) · S each
- **Fix:** use `shared.srt` and `shared.timecodes` everywhere outside the copied `broll_kit` scripts.

**71. 🐛 Shorts sheet can show times like "0:60.0"** · `shorts/sheet.py:149-150` · S
- **Fix:** use `shared.timecodes.format_timestamp(t, decimals=1)`.

**72. 🐛 A resumed Short upload can write `https://youtu.be/None` into the sheet** · `shorts/post.py:463-488` · S
- **Fix:** block the upload when the long-video ID is missing.

**73. ♻️ Shorts: folder lookup and `meta.json` loading are copied 3–5 times** · `shorts/post.py:132-141, 159, 396, 538`, `shorts/plan.py:102-111`, `broll_kit/shorts/setup.py:284-303`, `shorts/sheet.py:189`, `shorts/status.py:212`; private helpers imported across modules (`qc._layout_times`, `sheet._range`) · S
- **Fix:** put `find_folder()` and `load_meta()` in `shorts/plan.py`.

**74. ♻️ Black-frame and freeze detection exists in 4 places with different rules** · `shared/ffmpeg_qc.py`, `broll_kit/scripts/plumbing/qc.py:189-219`, `shorts/qc.py`, `projects/pipeline/steps/raw.py` · M

**75. ♻️ ANSI colour codes are redefined in 4 places, and `shared/colors.py` ignores piped output** · `youtube_api/video_info.py:55-66`, `channel_stats.py:120-130`, `count_youtube_uploads.py:50-57`, `review/utils.py:7`, `ideas/common.py:20` · S
- **In plain English:** colour codes leak into files when you save output, and the fix lives in only two copies.
- **Fix:** add a terminal check to `shared/colors.py` and use it everywhere.

**76. 🐛 Pipeline: the review step is skipped if it never ran, and a corrupt raw video isn't rejected** · `projects/pipeline/steps/review.py:40-45`, `projects/pipeline/cli.py:96` · S
- **Fix:** save a "reviewed" marker, and raise `PipelineError` when the width or duration is 0.

**77. ⚡ Pipeline planning runs ffprobe twice per step and has side effects** · `projects/pipeline/runner.py:49-59, 262-270`; side effects at `raw.py:104-109` and `repetition.py:300`; Silero VAD is re-run when step 2 is skipped (`raw.py:206-210`) · S–M
- **Fix:** make the skip checks pure and cache the probe results per file.

**78. 🔒 Terminal escape codes from YouTube comments are printed raw** · `ideas/comments/scrape_comments.py:239-267` · S
- **In plain English:** a crafted comment can recolour, hide text or retitle your terminal when you view it.
- **Fix:** strip control characters before printing.

**79. 🔒 AI-generated ideas from comments and X posts go straight into your sheet** · `ideas/comments/generate_ideas.py:94-106`, `ideas/from_x.py:311-337` · M
- **In plain English:** a malicious comment could get the AI to write spam or a scam link into your Ideas sheet. That is all it can do: formula injection is already blocked.
- **Fix:** fence untrusted text in the prompt, and validate the URL field against the real post URLs.

**80. 🐛 Metadata edge cases** · S each
- `recommend.py:83-89`: a corrupt custom `--metadata` file is replaced by a near-empty one.
- `generate_titles.py:281`: `titles.json` is written even when `save=False`.
- `generate_timestamps.py:23-49`: chapters aren't checked for order or YouTube's minimum of 3, so YouTube may silently ignore them all.
- Titles over 100 characters aren't rejected (`generate_titles.py:217`, `approve_title.py:431`).
- `auto_gen_tweet.py:174`: uses a 28-character sample URL where X counts 23.
- `read_metadata.py:55-73`: any `.json` file can be picked as "metadata".
- `auto_create_metadata.py:188-199`: when the description step fails, the recommender quietly regenerates it.

**81. 🐛 `ideas` commands break `--json` output on some errors, and hide YouTube API errors** · `ideas/comments/generate_ideas.py:268-270`, `ideas/generate_from_outlier.py:240`, `ideas/common.py:79-80` (logged at DEBUG) · S
- **In plain English:** a wrong YouTube key silently falls back to a slower path, and scripts expecting JSON get a crash dump.

**82. ⚡ Small speed wins in the review and editing tools** · S–M
- `review/audio_review.py:103-125`: holds every analysis window in RAM (about 1 GB for a 1-hour file).
- `review/video_inspector.py:128-134`: decodes audio it discards (no `-an`) and probes twice.
- `video_editing/trim_silences.py:139-160`: launches one ffmpeg per speech segment, while the pipeline does it in one pass.

**83. 🐛 Small shell-script edge cases** · S each
- `add_bgm_to_video.sh:204`: folder mode keeps `.webm`/`.avi` extensions with AAC audio, and clips with no audio fail.
- `noise_reduction.sh:56-100`: only correct for WAV input, and saves to the current folder.
- `finish.sh:29-47`: two calls at once can start two renders; it also runs `phantom shorts make ""` if `short.json` can't be read.
- `render.sh:29-33`: the kit refresh relies on a fragile text marker.
- `docs_open` in `phantom`: fixed `sleep 2`.
- `phantom <group>` with no subcommand prints an empty "Unknown subcommand".

**84. 🐛 Small Python edge cases** · S each
- `video_editing/utils.py:326`: `process` can be undefined on an early Ctrl-C.
- `video_editing/transcribe_cloud.py:144`: the error-text check can never match, because stderr is discarded.
- `broll_kit/scripts/plumbing/record.py:391-396`: temp frames leak on failure, plus an `IndexError` when there are no frames.
- `youtube_api/studio/content.py:120`: the made-for-kids check is a hack and reads the field twice.
- `youtube_api/utils.py:51-60`: falls back to a 100-quota fuzzy channel search, and `except HttpError: pass` hides the error.
- `reddit/scrape_reddit_post.py:104-105`: output shows the share link instead of the resolved URL.
- `reddit/serve.py:315`: no cap on concurrent requests.
- `reddit/scrape_profile.py:632-643`: one request per post for insights.

**85. 🔒 Temp and lock files with guessable names in shared `/tmp`** · `broll_kit/shorts/setup.py:36-45` (also leaks on failure), `broll_kit/shorts/finish.sh:39`, `browser/cdp.py:158`, `broll_kit/scripts/tools.py:347` (deprecated `mktemp`) · S
- **In plain English:** on a single-user laptop the risk is tiny, but these could be hijacked by another user, and one is left behind on errors.
- **Fix:** use `tempfile.TemporaryDirectory` / `mkstemp`, and put lock files in `$XDG_RUNTIME_DIR` or `~/.cache/phantom`.

**86. 🧹 dev.to posting clicks through the website instead of using dev.to's official API** · `devto/post.py` · M
- **In plain English:** any dev.to redesign breaks posting, while their API handles title, tags, cover, canonical URL and series directly.
- **Also:** front-matter cover URLs are silently ignored (`:340`), and YAML list tags are rejected (`:56-59`).

---

## Tier 4 — Dead code, junk and tidy-ups (quick deletes, low risk)

**87. 🗑️ Code that can never run, or is never called**
- `audio_processing/process_audio.sh:76-89` `use_existing_raw_wav`: it always looks in a brand-new empty temp folder, so it never reuses anything.
- `broll_kit/scripts/plumbing/shoot.py:92-95` `browser_context()`: never called.
- `broll_kit/scripts/plumbing/layout.py:46` `STROKES`: never used, and duplicated in the JS at `:177`. `tools.py:151` `LAYOUT_HARD` copies `layout.HARD`.
- `review/audio_review.py`: an unreachable `if not windows:` branch (`:120-123`), an unused `win_sec` parameter (`:150`), and two flags that do the same thing, `--output` and `--json-out`.
- `agentic/ask_browserllm.py:140-168` `main()`: a CLI with no `phantom` command.
- `content/written_content_sheet_utils.py:49-68` `WrittenPostRecord.to_row`: never called. `list_written_posts` and its `main()` have no `phantom` command.
- `metadata/auto_create_metadata.py:70-89` `ensure_browserllm_ready`: always returns True, the result is ignored, and it calls a bare `browserllm` instead of `BROWSERLLM_BIN`.
- Unused `title` variables at `metadata/auto_gen_desc.py:293` and `auto_gen_tweet.py:192`. Redundant `setdefault` calls in `auto_create_metadata.py:155-157`.
- `shared/terminal.py:64-88`: a 25-line regex fallback for when `pygments` is missing, but `pygments` is always installed. The `shared/__init__.py` docstring is also stale.
- `youtube_api/__init__.py`: lazy exports with zero users. `models.py:55-56` re-exports `VideoMetadata` unused. `Video.url` is a constructor argument that is always overwritten. Emptying `__init__.py` also removes a circular-import workaround in `metadata/read_metadata.py:195`.
- `emails/resend_broadcast.py:37-61`: thumbnail placeholders the template never uses, and every placeholder appears in two spellings.
- `projects/google_sheet_utils.py:138-162`: the `"proj"` fallback can never trigger, and the `description` mapping is never read.
- `ideas/summarize_video.py:133-140`: an inline fallback prompt for a file that always exists.
- `metadata/recommendations/prepare_yt_recommendations.py:63-124`: 60 lines of file-descriptor juggling to silence output, plus duplicate `success`/`status` fields.
- `twitter/post_tweet.py:86`: a redundant `temp_image_path = None`.

**88. 🗑️ Junk files and stale config**
- `.vscode/settings.json`: tracked, and only points at `performance_report.html`, which is no longer generated.
- `.gitignore` stale entries: `Kokoro-82M`, `.next`, `# NextJS`, `performance_report.html`, `review/reports/`, `*.ass`. `metadata/recommendations/my_videos_embeddings.npy` is redundant with `*.npy`.
- `.gitignore` broad patterns: unanchored `cache` and `temp_*` could hide real files.
- `.ruff_cache` and `site/` are only ignored via `.git/info/exclude`.
- `phantom:125` `REMOVED=(…)`: a list of long-deleted commands kept only to say "was removed".
- `install.sh`: only makes a symlink. It doesn't check for `uv`, `ffmpeg`, `deep-filter`, `node` or `rg`, and doesn't run `uv sync`.

**89. 🧹 Stale or misleading comments**
- `youtube_api/add_endscreen.py:29`: an orphaned "Chrome profile on port 9222" comment.
- `reddit/reddit_json.py:26`: describes retry sharing that isn't true.
- `reddit/scrape_reddit_post.py:65`: "role-based selectors", but it now reads JSON.
- `reddit/scrape_profile.py:60`: an empty section header.
- `skool/scrape_community.py:101, 141`; `skool/scrape_post.py:28-31, 147`: describe removed code.
- `ideas/generate_from_outlier.py:274-318`: old step numbers.
- `metadata/recommendations/summarize_my_channel.py:213`: "keep stats fresh" (see #7).
- `embed_my_videos.py:65`: the error names only one of the three accepted env vars.
- `projects/pipeline/cli.py:46-48` and `docs/pipelines.md:215`: call `--raw` "for older callers", but it's the normal usage.
- `.claude/skills/excalidraw-broll/SKILL.md:44`: tells agents to `grep` instead of `rg`.

**90. 🧹 Naming and structure tidy-ups**
- Pipeline steps are numbered 1,2,3,4,5,7,6,8 (`projects/pipeline/steps/__init__.py:21-25`).
- `outputs.step2` is a file path; rename it `raw_audio`.
- The status display depends on the message text `"already complete"` (`status.py:306`).
- `RULE = "=" * 60` is defined twice.
- The literal `48000` is used instead of `AUDIO_RATE` (`raw.py:229`).
- `run_command` is duplicated in `steps/review.py:25-31`.
- The audio-cleanup recipe (`loudnorm=I=-16…`) is repeated 5 times with different orderings in `process_audio.sh` and `broll_kit/setup.sh`.
- Render-failure and contact-sheet blocks are copied between `broll_kit/render.sh` and `broll_kit/shorts/render.sh`.
- `broll_kit/scripts/tools.py:196-370`: `main()` is one 170-line if/elif chain.
- `metadata/create_metadata.py:54-127`: the multi-line input loop is written 3 times.
- Four separate "find the project's metadata.json" resolvers in `metadata/`.
- `youtube_api/addtoplaylist.py:37-50`: pages every playlist even when given an ID.
- `youtube_api/video_info.py:161-167`: `baselines.json` grows forever (31 channels and about 10k lines so far).
- `youtube_api/video_info.py:127`: re-implements the uploads-playlist trick. `shorts/post.py:100` and `metadata/recommendations/recommend.py:107` have weaker video-ID regexes than `youtube_api/video_id.py`.
- `reddit/analyze_post.py:87, 91, 210`: the model name is repeated, and one f-string has no placeholder.
- `twitter/growth_spy.py:302-365`: opens the browser connection twice per run.
- `shorts/HANDOFF.md`: still useful, but missing `phantom shorts check` and `--reschedule`, and its dated "pilot" status will go stale.

---

## Checked and fine — don't "fix" these

- **No unused imports** anywhere (ruff F401 is clean).
- **No secrets committed**, in the current tree or the full git history. Token files are 0600 and gitignored.
- **vulture "unused variables"** in `reddit/scrape_profile.py` and the `sentiment` field in `agentic/ask_groq.py` / `ask_openrouter.py` are Pydantic model fields, so they are used.
- **`broll_kit/scripts/doodles.py`** functions are used by AI-written scene files through the skill docs, and `sketch.est_w`, `r_img` and `postvid` are used as well. Not dead.
- **ruff B023** hits (`layout.py:264`, `google_sheet_utils.py:284`, `written_content_sheet_utils.py:264`): each closure is called in the same loop iteration, so it is harmless.
- **ruff S310 `urlopen`** hits use hard-coded HTTPS URLs, so they are safe.
- **`reddit/serve.py`** speaks over stdin/stdout with no network port. **`rough_server.js`** is the same.
- **Chrome debug port 9222** binds to localhost only. That's acceptable for this design, but never add `--remote-debugging-address`.
- **All 19 prompt files** in `agentic/prompts/` are used. **`print_titles.py`, `count_youtube_uploads.py`, `studio_analytics.py`** are all live.
- **No shell injection** in any `subprocess` call except `fileshot.py` (#22). The Colab commands are `shlex.quote`d.
- **Email HTML** escapes every value, so a title can't inject markup.

---

## Suggested order of attack

1. **One afternoon:** #1–#13 and #17–#21. These are mostly one-line fixes that stop data loss, hangs and double-sends.
2. **Next session:** #4 (secrets hygiene), #14, #15, #16, #25, #28. These are where the biggest cost and time savings are.
3. **Refactor pass:** the ♻️ items, starting with #32, #33, #34, #26 and #54. Each one turns several copies into one, so later fixes only happen once.
4. **Any time:** Tier 4 deletes. They're safe, quick, and make the codebase smaller and easier to read.
