# Phantom app: plan

A desktop app on top of the `phantom` commands. It shows what needs Hassan now, runs the work, and says when something is done. The commands stay: the app runs them, and Claude keeps using them.

## Decisions (Hassan, 2026-12-28)

| Topic | Decision |
|---|---|
| Machines | Used on both. Heavy work (renders, processing) runs only on the PC (`arch`) unless he says otherwise for that job. |
| Files | Nothing is copied. The videos stay on the PC's disk; the laptop mounts it and links its projects folder into it. The laptop gets small previews of finished videos and Shorts. |
| App type | Small desktop window with tray icon and launcher entry. Closing the window frees its memory. The first version used the system's web engine; at about 1 GB with a video open that was too much, so it was rewritten as a native program the same day. |
| Memory | 100 MB at most, with everything open. |
| First draft | Video pipeline, Shorts review, Ideas inbox, Channel stats. |
| Claude jobs | The app runs Claude Code headless, on the plan login (never an API key), shows progress, and lets him answer questions. |
| Google Sheets | Stay the shared store for ideas and Shorts (the phone app reads them). The app keeps a fast local copy. |
| Notifications | Job finished / failed / needs an answer; time to upload; video underperforming; one daily "waiting on you" summary. |
| Autopilot | On: refresh numbers, process recordings. Off: planning Shorts, fetching ideas. Nothing is published without a click. |
| Publishing | One review screen: title, thumbnail, date, and every post/email with its own switch, all on by default. |
| Home screen | Today: what needs him now, each with its action button. |
| Look | Calm dark studio: near-black, thumbnails give the colour, one accent, keyboard-friendly. |

## Shape

One program, `phantom-app` (Rust, in `app/native`), that runs as two processes:

```
window + tray + player (Slint)  ->  engine (`phantom-app serve`, http://127.0.0.1:8765, systemd user service)
                                            |- reads project folders, watches for changes
                                            |- job queue: runs `phantom ...` and `claude -p`
                                            |- caches: sheets, channel numbers
laptop engine  --ssh tunnel-->  PC engine   |- autopilot + notifications (PC decides, both show)
```

Rules that keep it light:

1. Nothing heavy stays loaded. Work that needs Google, YouTube Studio or a browser runs as a short Python process that prints JSON (`app/sheets_worker.py`, `app/channel_worker.py`), so its memory is given back. The same goes for ffmpeg.
2. No polling from the window. One event stream (`/api/events`) says what changed; the window fetches that part again.
3. The window is drawn by the processor, with no graphics driver in memory. Pictures are decoded at the size they're shown.
4. The player keeps at most 30 MB of pictures waiting. A file that needs more (4K, or 1080p with many reference pictures) shows its keyframes only while the engine makes a **light copy** (1080p, one at a time, at idle priority, in `~/.cache/phantom-app/light/`, thrown away after a month unused). Clips to pick Shorts from play from files of their own in `picks/` next to it. Project files are never changed.
5. The rules for a video's stage are in `projects/current_pipeline.py` and once more in `project.rs`. `tests/test_app_engine.py` checks that both agree: change them together.

## Files

| Path | What |
|---|---|
| `app/native/ui/` | The screens (Slint). `theme.slint` holds the colors, `pieces.slint` the shared pieces |
| `app/native/src/ui/` | What the screens do, one file per screen, plus the window and tray (`mod.rs`), pictures and the player |
| `app/native/player/` | Playback: `player.c` on a small FFmpeg that `build-ffmpeg.sh` makes |
| `app/native/winit/` | A fix for winit, the library that makes the window, so fingers work on the title bar GNOME makes it draw. `build.sh` puts it on (run that once before a plain `cargo` command) |
| `app/native/src/engine/server.rs`, `api.rs` | HTTP server, files with Range, thumbnails, event stream, routes |
| `engine/mod.rs` | Settings (`~/.config/phantom/app.json`), data dir (`~/.local/share/phantom-app/`), cache dir (`~/.cache/phantom-app/`); env overrides `PHANTOM_APP_CONFIG_DIR`, `_DATA_DIR`, `_CACHE_DIR`, `_PORT` |
| `engine/project.rs`, `library.rs` | Projects, their stages, details, edits |
| `engine/jobs.rs`, `claude.rs` | Job queue, also Claude jobs |
| `engine/sheets.rs`, `channel.rs` | Local copy of the Ideas / Short Videos tabs with a write queue; channel numbers |
| `engine/attention.rs`, `autopilot.rs`, `notify.rs` | Today list, scheduled work and publishing, desktop notifications |
| `engine/renders.rs` | How far the B-roll renders are, from the file `broll_kit/progress.py` writes |
| `engine/update.rs` | The daily look for a release, and starting `app/shell/update-app.sh` |
| `engine/peer.rs`, `previews.rs` | Laptop <-> PC: tunnel, gateway, small previews, light copies, and the clips to pick Shorts from |
| `engine/phone.rs` | The door for phones: pairing, signatures, what a phone may not do |
| `app/android/` | The Android app (Kotlin, Compose). `net/Link.kt` is the other side of `phone.rs` |
| `app/demo.py` | Demo mode: fake projects, sheets, numbers and jobs; touches nothing real |
| `app/shell/` | Icon, launcher entry, systemd unit, `install-app.sh`, `release-app.sh` (makes a release on GitHub), `update-app.sh` (installs one) |
| `tests/test_app_update.py` | Releases and updates, against a stand-in for GitHub |
| `tests/test_app_phone.py` | The door for phones, from the phone's side |
| `tests/test_app_engine.py`, `test_app_link.py` | The engine, and two of them with a line that gets cut. `cargo test` in `app/native` runs the small ones |

## Commands

`phantom app [open]` opens the window (starting the engine if needed), `phantom app serve [--demo] [--port N]` runs the engine in the foreground, `phantom app install` sets up service + launcher, `phantom app status`.

## API

JSON in and out. Errors: `{"error": "plain sentence"}` with 4xx/5xx. Security: listens on 127.0.0.1 only; rejects a Host header other than `127.0.0.1:<port>` / `localhost:<port>`; every non-GET must carry `X-Phantom: 1` (and a foreign `Origin` is rejected); no CORS headers. File paths from the client are always resolved and must stay inside the project folder.

Project `id` = folder name (URL-encoded in paths). Times are ISO 8601 with offset.

### Reads

`GET /api/state` everything the shell needs at once:
```json
{"machine": {"role": "pc|laptop", "name": "arch", "demo": false,
             "peer": {"name": "arch", "online": true, "last_seen": "..."}},
 "today": [Attention], "jobs": [Job], "counts": {"today": 4, "videos": 12, "shorts": 7, "ideas": 23, "jobs": 1},
 "channel": ChannelBrief, "settings": Settings}
```
`peer` is null on a machine with no peer. `counts.shorts` = Shorts waiting for a decision or approval; `counts.ideas` = undecided ideas.

**Attention** `{"id", "kind", "priority": 1-3, "title", "detail", "project": id|null, "action": {"label", "type": "open|call|job", ...}, "secondary": action|null, "since"}`. Sorted. `open` has `"route"` (a page route), `call` has `"method","path","body"`, `job` has `"spec"` (a POST /api/jobs body). Kinds: `job_failed, claude_question, recording_unsorted, needs_cuts, approve_title, metadata_gaps, ready_to_upload, announce, repackage, shorts_pick, shorts_review, shorts_post, ideas_review, upload_window, schedule_gap, sheets_error, peer_offline`. Never more than one item per project per kind; the wording is plain and says what to do.

`GET /api/projects` -> `{"projects": [Project]}`. **Project** = `current_pipeline.VideoProject.to_dict()` plus `id`, `next` (short next step in plain words, no command names), `action` (as above, or null), `thumb` (media URL or null), `duration` (sec|null), `has_mistakes`, `has_cuts`, `titles_count`, `updated`, `job` (running job id or null), `render` (a B-roll render, from `broll/research/progress.json`: null, `{"state": "running", "share" (0-1), "left" (minutes or null), "text", "test"}` or `{"state": "failed", "text"}`), `steps`: `[{"key","label","done","current"}]` for the 9 stages, and `todo` (`{"action", "text"}`: what's missing from its details or thumbnail, whatever stage it's at, or null), `edit_due` and `broll_due` (by its files, whatever stage it's at) and `meanwhile` (an action, or null: the edit or the B-roll of a video that still needs its thumbnail).

`GET /api/projects/<id>` -> Project plus `outline` (text), `metadata` (raw object), `titles` (`[{rank,title,total}]`), `mistakes` (`[{"label","time"}]`), `cuts` (`[{"start","end"}]` seconds), `summary` (`{"review": [Flag], "repetition": [Flag], "review_note", "repetition_note", "runtime", "final_length"}`, Flag = `{"start","end","kind","text","original_start","original_end"}`), `files` (`[{name,size,mtime,kind}]`), `media` (`{"raw","final"}` URLs or null), `upload` (`{"ready": bool, "problems": [str], "publish_at", "thumbnail", "description_preview", "post_text"}`).

`GET /api/shorts` -> `{"clips": [Clip], "synced_at", "pending_writes", "error"}`. **Clip** = `{"id" (clip id), "project", "rank", "score", "verdict", "duration", "decision", "status", "title", "hook_line", "scores": {"hook","alone","payoff","pull"}, "idea", "reason", "transcript", "source_times", "broll", "long_url", "posted_urls", "publish_date", "notes", "media" (short.mp4 URL or null), "preview" (a pick's own small file, cut out of source_media; URL, or null until it's made), "source_media" (what a pick is cut from: the face-only final-face.mp4 if there is one, else final.mp4; URL or null), "segments": [{"start","end"}]}`.

`GET /api/ideas` -> `{"ideas": [Idea], "synced_at", "pending_writes", "error"}`. **Idea** = `{"id" (stable hash of idea+source), "idea", "source", "source_url", "source_type", "score", "formats": [], "decision", "reason"}`.

`GET /api/channel` -> `{"fetched_at", "stale", "error", "totals": {"impressions","ctr","views","avg_view_duration_ms","watch_time_hours","subscribers"}, "previous": same|null, "daily": [{"date","views","impressions","ctr","subscribers"}], "videos": [{"video_id","title","thumb","published","scheduled","privacy","views","ctr","impressions","avg_view_pct","likes","comments","project", "check": {...}|null}], "next_upload": (studio next-upload JSON)|null, "comments": [{"id","author","text","video_id","video_title","published","url"}]}`. **ChannelBrief** = totals + previous + next_upload verdict + newest video. Unknown values are null, never made up.

`GET /api/jobs` -> `{"jobs": [Job]}` newest first. **Job** = `{"id","kind": "command|claude","title","project","status": "queued|waiting_pc|running|done|failed|needs_answer|cancelled","lane": "heavy|light|publish|claude","command" (display string),"created","started","finished","progress" (0-1|null),"progress_text","result" (short text),"question" (text|null),"error","machine"}`.
`GET /api/jobs/<id>/log?from=<byte>` -> `{"text","next","done"}`.

`GET /api/commands` -> `{"commands": [{"group","name","usage","needs_args","lane","interactive","publishes"}]}` parsed from the COMMANDS table in `phantom`.
`GET /api/settings` -> Settings.
`GET /api/recordings` -> `{"recordings": [{"file","recorded_at","size","has_mistakes","duration","writing","moving"}], "candidates": [project ids without raw]}`, `moving` = the video it's being copied into, or null (OBS files in ~/Videos, as in the organize-recordings skill).
`GET /media/<id>/<path inside project>` file with Range. `GET /thumb/<id>/<path>?w=480` cached resized image.
`POST /api/light` `{url}` (a `/media/` address) -> `{"ready": true}` or `{"making": true}`; the copy is then at `/light/<id>/<path>`, and `event: light` says when it's done.
`GET /small/<id>/<path>` the small preview of a video, 404 when there's none. For phones on mobile data.
`GET /api/phone` -> `{"phones": [{"id","name","paired","seen"}], "address", "open", "pairing": null or {"code","until"}, "problem"}`. Only for the window.
`GET /api/phone/hello?challenge=` -> `{"name","version","proof"}`, `GET /api/phone/notices?after=<seconds since 1970>` -> `{"now","in_use","notices": [{"at","title","body","route"}]}`. Only for phones.
`GET /api/events` server-sent events: `event: change`, `data: {"what": ["projects","shorts","ideas","channel","jobs","today","settings","peer"], "id": optional}`; `event: job` with `{"id","progress","progress_text","status"}` (at most 2 per second per job); `event: render` with `{"id", "render"}` when a B-roll render moves (every 2-3 s); `event: toast` with `{"title","body","route","level"}`.

### Writes

| Call | Body | Does |
|---|---|---|
| `POST /api/projects` | `{name, idea_id?}` | New project folder with an outline.md template; an idea's text goes in as notes |
| `PATCH /api/projects/<id>/metadata` | any of `title, description, tweetTemplate, publishDate, resources, timestamps` | Merges into metadata.json (atomic); a title sets `titleReviewed` true (or false, if that is sent with it) and the one it replaces is kept in `previousTitles`, the latest last |
| `PUT /api/projects/<id>/outline` | `{text, base_mtime}` | Saves outline.md; 409 if the file changed since `base_mtime` |
| `PUT /api/projects/<id>/cuts` | `{cuts:[{start,end}], process: bool}` | Writes cuts.txt; `process` also starts processing |
| `POST /api/projects/<id>/thumbnail` | raw image body, `?name=` | Saves as `thumbnail.<ext>` (an existing one is renamed, never overwritten) |
| `POST /api/projects/<id>/skip-repackage` | | |
| `POST /api/projects/<id>/skip-broll` | `{undo?: bool}` | This video gets no B-roll (`brollSkipped` in metadata.json), or it does after all |
| `POST /api/projects/<id>/upload` | `{keep_checks: bool, announce: {x: bool, substack: bool, email: bool}, publish_at: iso|null, playlist?}` | Starts the upload job; see Publishing |
| `POST /api/announcements/<id>/<channel>` | `{action: "send|dismiss"}` | Sends or drops one pending post |
| `POST /api/update` | `{do: "check|install|wait no more"}` | Looks for a release now, installs it (waits while something runs), or stops waiting. Answers like `GET /api/update`: `{"version", "checked", "problem", "whats_new": null or {"version", "notes": null while they couldn't be had, "problem"}, "next": null or {"version", "notes", "published", "state": "ready|waiting|running|failed", "text"}}`, also in `state.machine.app`. Each machine answers for itself |
| `POST /api/projects/<id>/open` | `{what: "folder|final|raw"}` | xdg-open on this machine |
| `PATCH /api/shorts/<project>/<clip>` | any of `decision, status, title, notes` | `status` only Approved/Rejected. Local at once, sheet in the background |
| `POST /api/ideas` | `{idea, note?, decision?}` | His own idea: a new row in the sheet's Ideas tab, source type "My idea", the note as its source. Answers with the Idea; 409 if it's in the tab already. Local at once, sheet in the background |
| `PATCH /api/ideas/<id>` | `{decision?, reason?}` | Same |
| `POST /api/recordings/assign` | `{file, project}` | Moves the recording (and its .txt) into the project as raw.mp4 / mistakes.txt; never overwrites. To another disk it's copied in the background: the answer then says `moving`, and a copy that was cut off goes on at the next start |
| `POST /api/jobs` | Spec | `{"type":"command","argv":["projects","process","--raw","raw.mp4","-y"],"project":id?,"title"?,"where"?:"pc|local"}` or `{"type":"claude","task":"organize|shorts_plan|shorts_broll|long_broll|thumbnail|studio_analysis|custom","project"?,"prompt"?}` |
| `POST /api/jobs/<id>/cancel`, `/retry`, `/answer` `{text}` , `DELETE /api/jobs/<id>` | | |
| `PATCH /api/settings` | partial Settings | |
| `POST /api/phone` | `{do: "pair|stop|remove", id?}` | Shows a code for a new phone, takes it back, or shuts a phone out |
| `POST /api/phone/pair` | `{secret, name}` | From a phone with the code: gives it its id and key, once |
| `POST /api/refresh` | `{what: "sheets|channel|status|sync"}` | |

**Settings** `{"autopilot": {"refresh","process","plan_shorts","fetch_ideas"}, "notify": {"jobs","upload_window","underperforming","daily","daily_at": "10:30"}, "schedule_goal_per_week": 3, "claude": {"model": "", "permission_mode": "auto"}, "peer": {"role","ssh_host"}}`.

## Behaviour

**Jobs.** Lanes: heavy (1 at a time), publish (1), claude (1), light (3). Each job runs in its own session (`setsid`), stdin closed, output to a log file, and its exit code written to a file by a small wrapper, so a job survives an engine restart and is picked up again (pid + start time). Commands run as `<repo>/phantom <argv>` with no shell. Cancel ends the whole process group.

**Claude jobs.** `claude -p --output-format stream-json --verbose --permission-mode <mode> --add-dir <projects dir>` from the repo, prompt on stdin, with `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` removed from the environment. The prompt names the skill to use, says no one is watching (run long commands in the foreground, publish nothing), and asks for a last line `PHANTOM: DONE` or `PHANTOM: QUESTION`. A question sets `needs_answer`; the reply continues the same session with `--resume`.

**Processing.** Only a project with a raw recording that has stopped changing, no final.mp4 newer than it, and either no mistakes.txt or a cuts.txt. Same rules as the organize-recordings skill. A failed run is not retried on its own.

**Publishing.** The upload job always runs `publish yt <final> --keep-title --skip-socials --skip-email`. The posts and email are then the app's: one pending announcement per switch that was on, sent as soon as the video is up when it's public now, or offered on Today (and by notification) once a scheduled video goes public. Never sent twice: an announcement is marked `sending` before its job starts, and a failed one asks him to check before retrying.

**Refresh** (PC only, gentle): project files every 60 s by mtime and only while something listens or autopilot needs it; sheets every 10 min; channel every 3 h; `projects status` (48 h check + sheet sync) every 3 h. Nothing runs while a machine is on battery below 30%.

**Two machines.** The laptop engine opens `ssh -N -L <port>:127.0.0.1:8765 <host>` and keeps it up. While the PC is reachable, the laptop window shows the PC's state and sends its actions there. While it isn't: last known state, Shorts and ideas picks go to the sheet, video files wait, heavy jobs wait as `waiting_pc`. The laptop never runs `projects status` with sheet sync: without the videos its folders look unfinished and would write wrong stages to the sheet.

**Phones.** A second listener on port 8766, bound to the PC's Tailscale address and device, open only while a phone is paired or being paired. It serves the
same API. Each request carries `X-Phantom-Phone` (its id), `-Time`, `-Once` (random, used once), `-Body` (SHA-256 of the body) and `-Sign`, the HMAC-SHA256 with the phone's key of method, path with query, time, once
and body hash, each on a line. The code he types is 12 letters: 22 bits of the PC's Tailscale address and a 38-bit secret, good for 5 minutes, 5 tries and one phone. The phone checks the PC the same way (`hello`).
`PHANTOM_APP_PHONE_AT=127.0.0.1:8766` puts the door somewhere else for tests.

**Files.** No file sync. A recording filed on the laptop is moved into the PC's folder (copied in the background, then removed).

## Changed while building

- Cuts saved without starting the edit are marked as a draft, and autopilot leaves them alone.
- While the PC is off, the laptop refuses uploads and posts instead of queueing them.
- A post that failed is only sent again after he says he checked it did not go out.

## Not in the first draft

Playing with music/volume per project, editing outlines with AI help, A/B thumbnail tests, LinkedIn / dev.to / Reddit research screens (reachable through All commands), TikTok / Reels, more than two machines.
