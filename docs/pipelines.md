# 🎬 Content & Video Processing Pipelines

The **Pipelines** module provides an end-to-end orchestration suite for creating, processing, tracking, and scheduling YouTube videos. It automates the multi-stage lifecycle from initial project creation, outline scripting, and single-pass FFmpeg editing to quality review, metadata authoring, Google Sheets project synchronization, and publishing.

---

## 🏗️ Architecture & Pipeline Lifecycle

The content pipeline follows a structured 9-stage lifecycle (plus two post-upload flags, **Needs Repackaging** and **Repurpose**), automatically tracking asset presence across your project workspace (`~/Videos/YT Projects/` by default, or `PHANTOM_PROJECTS_DIR`). The thumbnail is designed before recording: it's much easier to shape a recording to deliver on a strong thumbnail than to design a strong thumbnail for a finished recording.

```mermaid
flowchart LR
    S1[1: New] --> S2[2: Needs Thumbnail]
    S2 --> S3[3: Needs Recording]
    S3 --> S4[4: Recorded]
    S4 --> S5[5: B-roll]
    S5 --> S6[6: Needs Details]
    S6 --> S7[7: Ready to Schedule]
    S7 --> S8[8: Scheduled]
    S8 --> S9[9: Uploaded]
    S9 -.-> S10[10: Needs Repackaging]
    S9 -.-> S11[11: Repurpose]

    classDef stage fill:#1e293b,stroke:#3b82f6,stroke-width:2px,color:#f8fafc;
    classDef done fill:#064e3b,stroke:#10b981,stroke-width:2px,color:#f8fafc;
    class S1,S2,S3,S4,S5,S6,S7,S8,S10,S11 stage;
    class S9 done;
```

---

## 🛠️ CLI Quick Reference

All pipeline subcommands are accessible via the `phantom projects` CLI:

```bash
# Check status and overview of all YouTube projects
phantom projects status

# Create a brand new YouTube video project workspace
phantom projects newvideo "My New Video Title"

# Run automated video processing (transcription, silence trim, audio cleanup, BGM)
phantom projects process /path/to/raw.mp4 --bgm lofi-chill

# Let a video go without B-roll, so it doesn't wait at that stage (--undo takes it back)
phantom projects skip-broll "My New Video Title"

# Archive one video now: shows what happens and asks once (the app does it by itself, see below)
phantom projects archive "My New Video Title"

# What the app would archive by itself, and why every other video stays
phantom projects archive --auto --dry-run

# Bring an archived video back
phantom projects restore "My New Video Title"
```

---

## 📊 Pipeline Status Tracker: [`current_pipeline.py`](../projects/current_pipeline.py)

The status tracker scans project folders, validates required assets, synchronizes project status with Google Sheets, and displays an overview with progress bars, file checklists, and actionable next steps.

### CLI Usage

```bash
# View human-readable terminal dashboard
phantom projects status

# Filter by stages
phantom projects status --new
phantom projects status --needs-thumbnail
phantom projects status --pending
phantom projects status --broll
phantom projects status --finished
phantom projects status --repackage

# Skip the 48h performance check (it reads YouTube Studio)
phantom projects status --no-analytics

# Skip syncing the status to Google Sheets
phantom projects status --no-sync

# Show concise one-line summary
phantom projects status --less

# Show detailed file listings per project
phantom projects status --verbose

# Custom project directory
phantom projects status --dir /custom/path/to/projects

# Output complete pipeline state as JSON (for scripting/integrations)
phantom projects status --json
```

### The Pipeline Stages

| Stage | Name | Trigger / File Requirements | Next Action Required |
| :---: | :--- | :--- | :--- |
| **1** | **New** | Newly created folder, missing a filled-in `outline.md` (the video script), and no recording. | Write `outline.md`. |
| **2** | **Needs Thumbnail** | No `thumbnail*` image, and either recorded (however far it is after that) or scripted: an `outline.md` whose `# Hook` and `# Outline` sections both have text, and which contains a `[LIKE / SUBSCRIBE]` marker where the video asks viewers to engage. An `.excalidraw` presentation is optional, since B-roll is generated from the outline. | Design the thumbnail (e.g. `thumbnail.png`). |
| **3** | **Needs Recording** | Scripted, with a thumbnail; no recording. | Record the video so it delivers on the thumbnail, and save it as `raw.mp4`. |
| **4** | **Recorded** | The recording, `raw.mp4`, and a thumbnail are present; no `final.mp4`. Only a video named `raw` counts: reference clips, B-roll and other videos in the folder are ignored. | Run `phantom projects process`. |
| **5** | **B-roll** | `final.mp4` exists without B-roll: there's no `final-face.mp4` next to it, which is where the render keeps the face-only video when it delivers. | Run the `excalidraw-broll` skill, or skip it with `phantom projects skip-broll <project>`. |
| **6** | **Needs Details** | B-roll made or skipped, with a thumbnail; `metadata.json` is missing, or has one of `title`, `titles`, `description`, `tweetTemplate`, `recommendations` and `timestamps` absent, blank or a placeholder (the default tweet template), no `resources` list, or a blank resource `url`. | Create `metadata.json`, fill in the missing keys, or fill in the resource URLs. |
| **7** | **Ready to Schedule** | `final.mp4` + complete `metadata.json` (all required keys) + thumbnail image present. | Ready for YouTube upload (`phantom publish yt`) or set publishDate in `metadata.json`. |
| **8** | **Scheduled** | Ready to Schedule, with a `publishDate` in `metadata.json`. An unfinished project with a `publishDate` stays at its real stage, with the date added to its next step. | Upload video to YouTube (`phantom publish yt`), which schedules it to go public on that date. |
| **9** | **Uploaded** | `metadata.json` contains a valid YouTube URL, and Shorts have been built from it. | 🎉 Pipeline complete! |
| **10** | **Needs Repackaging** | 48h after publish, its first 2 days' CTR was below the channel's 28-day CTR. A post-upload flag, so it isn't counted in "Stage n/8". | Rework the title & thumbnail on YouTube, or skip it with `phantom meta skip-repackage <project>`. |
| **11** | **Repurpose** | Uploaded, but no Shorts built from it yet: no clip folder under `shorts/` (a `shorts/plan.json` alone doesn't count). A post-upload flag; Needs Repackaging comes first when a video needs both. List them with `phantom projects status --repurpose`. | Run the `repurpose-shorts` skill on it. It moves to **Uploaded** once `phantom shorts make` has rendered at least one clip. |

A stage never claims something that isn't there. A video without a thumbnail stays at **Needs Thumbnail** however far the rest is, and moves straight to where its files are once it has one; without a title or any other detail it stays at **Needs Details**. It can still be edited and get its B-roll meanwhile: those go by the files, and the next step says what's left.

### Skipping the B-roll

Almost every video gets B-roll. For one that doesn't, `phantom projects skip-broll <project>` (or **Skip** in the app) sets `brollSkipped` in `metadata.json` and the video moves on to its details and upload. It can be said at any time before the upload, also before recording; `--undo` takes it back. Processing a video again removes `final-face.mp4`, so its B-roll is due again. List the videos that wait for it with `phantom projects status --broll`, which also lists the ones without a thumbnail. Videos already on YouTube are never sent back.

### 48h Performance Check

Once an uploaded video has been public for 48 hours (counted from its scheduled `publishDate` when it has one, so scheduled videos aren't checked early), `status` reads its analytics live from YouTube Studio (over HTTP with the saved Studio session, like `phantom yt info`; see [YouTube Studio](studio.md)) and stores them in `metadata.json` under `performanceCheck`, along with the full `yt info` payload. The check runs once per video; later runs use the stored result, so `status` stays instant. A video that can never be checked (a Short, a deleted video, one not on your channel) gets `performanceCheckSkipped` with the reason instead and is never retried; delete that key to try again.

The video's CTR over its first 2 Pacific-time days since publish (the publish day and the day after) is compared with the channel's long-form CTR over the last 28 days, the number on the Videos card of Studio's Content tab (see `phantom yt channel-stats`). If it's lower, the video moves to **Needs Repackaging**. Impressions, views, and average view duration are stored on both sides for reference, under `video` and `channel_28d`. The video's average view duration is Studio's since-publish figure at check time, since Studio's average isn't simply watch time divided by views and can't be recomputed for the 2-day window. Shorts aren't checked, since the channel stats cover long-form videos.

While a video needs repackaging, every `status` run compares its live YouTube title with the `metadata.json` title and its live thumbnail with every local `thumbnail*` image (by perceptual hash, since YouTube re-encodes thumbnails). Once either differs, the change is recorded under `performanceCheck.repackaged` and the video goes back to **Uploaded**. So when you repackage, change the title and thumbnail on YouTube but leave `metadata.json` and the local thumbnails as the originals. To keep the original title and thumbnail instead, run `phantom meta skip-repackage <project>`: it sets `performanceCheck.repackagingSkipped` and the video goes back to **Uploaded** (`--undo` flags it again). To run the check again, delete the `performanceCheck` key. See `youtube_api/performance_check.py`.

### Sample Terminal Output

```text
==============================================================================
 🎬  YOUTUBE CONTENT PIPELINE SUMMARY
 Directory: /home/hassan/Videos/YT Projects
==============================================================================
1. My new app changes YouTube forever
   Stage 2/9: [Needs Thumbnail]
   Pipeline: ✓1 ➔ [2:Thumb] ➔ ✓3 ➔ ✓4 ➔ ✓5 ➔ 6:Details ➔ 7:Ready ➔ 8:Sched ➔ 9:Upload
   ➜ Next Step: Design the thumbnail (e.g. thumbnail.png) AND Create metadata.json file (title, titles, description, tweetTemplate, recommendations, timestamps, resources)
   Files: [✗ outline.md] | [3 raw file(s)] | [✓ final.mp4] | [✗ metadata.json] | [✗ thumbnail]
------------------------------------------------------------------------------
📊 PIPELINE OVERVIEW & STATS
 Total Projects: 1
 New: 0 | Needs thumbnail: 1 | Needs recording: 0 | Recorded: 0 | B-roll: 0 | Needs details: 0 | Ready: 0 | Scheduled: 0 | Uploaded: 0 | Repackage: 0
 ⚡ Action Required: 1 video(s) in progress / awaiting next steps
==============================================================================
```

---

## 📁 Project Initialization: [`newvideo.py`](../projects/newvideo.py)

Creates a standardized workspace folder inside `~/Videos/YT Projects/<project_name>` (or a custom directory), verifying that the directory does not already exist and printing onboarding instructions.

### CLI Usage

```bash
phantom projects newvideo "How to Build AI Agents"
```

### Options

| Option | Short | Type | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `name` | | Positional | | Name of the new video project (required). |
| `--dir` | `-d` | Path | `~/Videos/YT Projects` | Base directory for YouTube projects. |

---

## 🗄️ Archiving finished videos: [`archive.py`](../projects/archive.py)

A project takes several GB, and much of it is the same film more than once. The app archives finished videos by itself on
the PC (**Settings → Storage**): it looks once a day, takes one video at a time at the lowest priority, and goes on within the hour while more are due.

**When.** Everything has to be true:

* YouTube Studio itself lists the video as public for 30 days (`storage.after_days`), and its length matches `final.mp4`. The link in `metadata.json`
  says which video it is, or a title it has or had when the link was never written down. No answer from Studio: nothing is archived.
* It has its Shorts and its title and thumbnail need no rework. A video that still waits for one of those gets three times as long.
* No Short you picked is still to be posted.
* Nothing in the folder changed in the last two days, and no program uses it. A video you brought back starts counting again.

**What goes.** Copies, and what Phantom makes again from what stays, by exact name and only when that source is there:

| File | Why it can go |
| :--- | :--- |
| `broll/renders/broll.mp4` | The same file as `final.mp4` (compared byte by byte) |
| `broll/assets/video/face.mp4`, `pip.mp4` | Made from `final-face.mp4` by the B-roll's `setup.sh` |
| `broll/renders/packed.mp4`, `win/`, `test.mp4` (also in Shorts) | Drawn from `scripts/scenes.py` |
| `raw-audio.wav`, `processed-audio.wav` | Made from `raw.mp4` by the edit |

**Recordings and finished videos** (`raw.mp4`, `final.mp4`, `final-face.mp4`) go by `storage.recordings`, or `--recordings`:

| | |
| :--- | :--- |
| `keep` (default) | Stay as they are |
| `small` | Swapped for HEVC copies with every frame and sound track. A copy only takes the original's place after its frames, sound and picture were checked against it |
| `delete` | `raw.mp4` and `final-face.mp4` are deleted for good, `final.mp4` becomes a smaller copy |

Every other file stays as it is, also videos and sound Phantom doesn't know. The folder then moves to `~/Videos/YT Archive`, or to a `YT Archive` next to
the projects when those are on another disk (`PHANTOM_ARCHIVE_DIR` overrides it). `.phantom-archive.json` in it says what was done. The sheet's row becomes `Archived`.

It can be cut off at any point and run again. `phantom projects cleanup` is the same command under its old name. It used to delete every video and
sound file, the recording too; now that takes `--recordings delete`.

---

## ⚡ Video Processing Engine: `projects/process_video.py`

`phantom projects process` runs an 8-step pipeline that turns raw footage into `final.mp4`, reviews it automatically, generates `metadata.json`, and writes a `summary.md` run report. The code lives in the `projects/pipeline/` package; `process_video.py` is only the entry point.

It takes a single pre-composed recording (e.g. an OBS recording with scene switches) and trims its silences. Only the speech audio is extracted up front; the video is encoded once, at the end, straight from the source.

### Pipeline Steps

| # | Step | What it does |
| :--- | :--- | :--- |
| 1 | Silence trim | Silero VAD + audio-only extraction -> `raw-audio.wav` |
| 2 | Audio processing (`process_audio.sh`) | DeepFilterNet + one measured gain and a true-peak limiter -> `processed-audio.wav` (`PHANTOM_FAST_LOUDNESS=0`: the old dynamic loudnorm, ~4x slower) |
| 3 | Metadata (`auto_create_metadata.py`) | Transcribes `processed-audio.wav` (the final cut's voice track, same timeline) -> `trimmed.srt`, then generates everything from it; background thread, overlapping the encode |
| 4 | Audio review (`audio_review.py`) | Flags noises in `processed-audio.wav`; background thread overlapping the encode (with `--encoder local` it runs after the encode instead, which would fight it for the CPU) |
| 5 | Final output | Single-pass encode + mux (+ BGM mixed inline, black-frame QC inline) -> `final.mp4`. Encodes on this machine's Intel iGPU (VAAPI) by default; `--relight` uses a free Colab T4 (NVENC), where the face is relit too |
| 6 | Verify | Structural check that `final.mp4` is not truncated or stuck on one frame |
| 7 | Video review (`video_inspector.py`) | Only when the encode didn't already check black frames inline |
| 8 | Repetition review (`repetition_review.py`) | Finds repeated passages in `trimmed.srt` -> `repetition.json`; waits for the metadata step |

With `--encoder local` the audio review moves after the verify step, so the numbers shift. The raw recording is no longer transcribed on its own (nothing read that `.srt`).

**Encoders** (`--encoder`): `vaapi` (default) encodes on the Intel iGPU (`/dev/dri/renderD129`, h264_vaapi qp 22: VMAF 93.8 against 92.0 for the old x264 CRF 20, files ~1.5x bigger) and falls back to x264 if the iGPU can't encode (`PHANTOM_X264=1` forces x264). Frames are decoded and cut on the CPU and only uploaded to the GPU as the last filter, so the A/V timing is exactly the x264 path's. `colab` uploads to a Colab T4 (the default with `--relight`): the upload starts once the speech intervals are known and sends only the keyframe-aligned speech spans of the raw (stream-copied, frame-identical; ~35-50% smaller), and WAV inputs go as FLAC. `local` is x264 on the CPU.

The recording must be 16:9 (a tiny rounding difference such as 1920x1088 is fine). Anything else, or a file with no readable video, is refused before any step runs: fix the recording first. Recordings larger than 1080p are downscaled to 1920x1080 in the encode step; smaller ones keep their size (never upscaled).

### Manual Cuts

To cut bad takes, put a `cuts.txt` next to the raw video with one `START-END` range per line, on the raw recording's timeline (`MM:SS` or `HH:MM:SS`, fractional seconds allowed, `#` comments ignored):

```text
02:05-02:17
06:30-06:37.5
```

The ranges are removed from the speech intervals before the speech and encode steps cut, so they cost no extra encode. They are listed in the pre-run overview and in `summary.md`. A malformed line stops the run before anything is processed. All metadata (description, tweet, chapters) is generated from `trimmed.srt`, so cut takes never reach it.

### Face Relight (`--relight`)

Makes the talking head look lit by a soft key light in a dimmer room: the face gets a skin-only retouch (pores and natural shine kept), a gentle key light and sharper eyes, and the room is dimmed and desaturated. An AI matte (RobustVideoMatting) finds the person, but it is only used through a wide, feathered light-falloff map, so nothing changes sharply at the outline and matte errors never show as edges. No background blur, no colour cast. Posters and other faces on the wall are ignored: only matte regions connected to the tracked face or the body count.

It runs inside the encode step on the Colab T4: the cut timeline is decoded with NVDEC, `remote/relight.py` processes the frames, and the usual NVENC encode (audio, BGM, black-frame QC) takes them. The script, its models and mediapipe are installed over `colab exec` while the raw video uploads. On a free T4 it runs at about 80 fps for 1080p (2.7x realtime: a 17-minute recording takes ~6.5 minutes). If the relight fails, the encode step retries as a plain Colab encode.

### Smart Resumption

Each finished step is recorded in the project's `.pipeline-state.json`, with what it was made from: the raw video's name, size and modified time, the `cuts.txt` ranges, the BGM file and volume, and the encoder options (`--encoder`, `--relight`). A step is skipped only when its outputs are valid and its record matches. When an input changed, that step and the later steps it affects re-run, and the run prints why (e.g. `Running Step 5: BGM volume changed since the last run`). Metadata is regenerated only when the speech cut changes (new raw video or `cuts.txt`), never for a music or encoder change, and it merges into the existing `metadata.json`, keeping an approved title and upload details. A step's record is removed when it starts and written only after it finishes, and outputs are written under a `.part` name and renamed once complete, so an interrupted run never leaves a half-written file that a later run trusts. The speech step also records its speech intervals, so a later encode doesn't re-run the VAD. The video review runs once per `final.mp4` and the audio review once per `processed-audio.wav`; when skipped, `summary.md` repeats its earlier flags with a note. Projects processed before the state file existed keep outputs that are provably complete. Pass `--force` to re-run everything.

### Code Layout (`projects/pipeline/`)

| Module | Responsibility |
| :--- | :--- |
| `cli.py` | Argument parsing, input validation, building the run context, writing `summary.md` |
| `runner.py` | `Step` definition and the runner: skipping, timing, background steps, failure attribution |
| `steps/__init__.py` | The step list (names, outputs, background/ordering) |
| `steps/*.py` | One module per step (`raw.py` holds Steps 2 and 4) |
| `state.py` | `.pipeline-state.json`: what each finished step was made from, for the skip and re-run decisions |
| `cuts.py` | Parsing `cuts.txt` and removing its ranges from the speech intervals |
| `context.py` | `PipelineContext`, output paths and external script paths |
| `status.py` | Pre-run overview and confirmation prompt |
| `summary.py` | `RunSummary`, review flags and the `summary.md` report |
| `ffmpeg.py`, `common.py` | Shared FFmpeg presets and helpers (`PipelineError`, output validation) |
| `colab.py` | The encode on a Colab T4: VM start, upload of the precut speech spans (from `precut.py`) once the speech step is done, NVENC encode, download; relight setup |
| `precut.py` | Stream-copies the keyframe-aligned speech spans of the raw for the Colab upload, and maps the cut onto them |
| `remote/relight.py` | Face relight script that runs on the VM only (torch, mediapipe, RobustVideoMatting) |

### CLI Options

```bash
phantom projects process <raw_video> [options]
```

| Option | Short | Type | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `raw_video` | | Positional | | Path to the pre-composed recording. Can also be passed as `--raw <raw_video>` / `-r <raw_video>`. A symlink is not followed: the outputs go next to the link, never into the project it points to. |
| `--title` | `-t` | str | `None` | Optional custom title for the video project (defaults to folder name). |
| `--bgm` | `--bgm-track` | str | `None` | Background music track name or file path. |
| `--volume` | | int (0–100) | `10` | Volume percentage for background music. |
| `--skip-review` | | flag | `False` | Skip the review steps: the audio review, the video review and the repetition review. |
| `--encoder` | | `vaapi`/`colab`/`local` | `vaapi` (`colab` with `--relight`) | Where the encode runs: this machine's Intel iGPU, a free Colab T4 (NVENC), or local x264. `vaapi` falls back to x264 if the iGPU can't encode; `colab` falls back to a local encode if the T4 is unavailable. |
| `--relight` | | flag | `False` | Relight the face during the encode on the Colab T4 (see below). 1080p only; implies `--encoder colab`. |
| `--clean-intermediates` | | flag | `False` | Delete the speech step's intermediate (`raw-audio.wav`) once `final.mp4` exists. |
| `--yes` | `-y` | flag | `False` | Skip interactive confirmation prompts and run automatically. |
| `--force` | `-f` | flag | `False` | Force re-execution of all pipeline steps regardless of cached files. |

---

## 🔌 Google Sheets Backend: [`google_sheet_utils.py`](../projects/google_sheet_utils.py)

The backend driver powering Google Sheets synchronization:

* **Google Service Account Authentication**: Authenticates securely and permanently using headless Google Cloud Service Account credentials (`GOOGLE_SERVICE_ACCOUNT_EMAIL` and `GOOGLE_PRIVATE_KEY`), eliminating the need for expiring user tokens or interactive browser logins.
* **Dynamic Header & Schema Mapping**: Detects existing sheet headers (`Title`, `Description`, `URL`, `Publish Date`, `Platform`, `Next step`) or initializes default columns if the sheet is empty.
* **Default Worksheet**: Synchronizes with the `YouTube` sheet tab by default.
* **Project Synchronization**: One-way sync from local project folders to the sheet via `sync_projects_to_sheet()` during `phantom projects status`. The `Next step` column holds the same next step the tracker prints, as plain text; it's found by its exact name (ignoring case) and added after the last used column if missing. Rows are never deleted: a row whose project folder is gone gets the Status `Archived` and an empty Next step. Text cells are written as-is (RAW), so a name like `2026-10-11` or `007` isn't turned into a date or number; only Publish Date is parsed as a date. Two syncs on the same machine wait for each other (a lock file), so a new project can't be appended twice. The sync is skipped when `--dir` isn't the projects folder, and refused when no projects are found (e.g. the drive isn't mounted).
* **Written Content Synchronization**: [`content/written_content_sheet_utils.py`](../content/written_content_sheet_utils.py) holds the sheet utilities for tracking written social posts across platforms (Substack, LinkedIn).

### Configuration

Ensure your `.env` file contains your Google Service Account credentials and Google Sheet ID:

```bash
GOOGLE_SERVICE_ACCOUNT_EMAIL=your-service-account@<project>.iam.gserviceaccount.com
GOOGLE_PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n"
CONTENT_CALENDAR_SHEET_ID=your_google_sheet_id_here
```

> [!NOTE]
> Make sure the target Google Sheet is shared with `GOOGLE_SERVICE_ACCOUNT_EMAIL` as an **Editor**.
