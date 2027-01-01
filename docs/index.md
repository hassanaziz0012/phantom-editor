# Phantom Editor Documentation

Welcome to the documentation for **Phantom Editor**, a comprehensive suite of automation scripts (both deterministic and LLM-based) designed to streamline content creation workflows across multiple social media platforms.

Whether you're processing audio, editing video segments, or publishing to various networks, these tools are built to automate the repetitive parts of the creation pipeline.

---

## 🛠️ Modules & Scripts

The project is structured into several modular directories, each responsible for a distinct part of the media creation and distribution lifecycle:

Every top-level directory is a Python package, and the repo is installed into its venv in editable mode (`uv sync`), so modules import each other as `from metadata.utils import ...` with no `sys.path` changes. Run them through the `phantom` CLI, which loads `.env` once (see `shared/launch.py`). To run a module that has no `phantom` command: `uv run python -m shared.launch <module> [args]`, e.g. `uv run python -m shared.launch youtube_api.fetch_videos`. `./install.sh` links `phantom` into `~/.local/bin`.

The YT Projects folder defaults to `~/Videos/YT Projects`; set `PHANTOM_PROJECTS_DIR` (in `.env` or the shell) to move it. `phantom projects cleanup` archives finished projects to `~/Videos/YT Archive` by default (it shows the plan and asks first; `--yes` skips the question); set `PHANTOM_ARCHIVE_DIR` to move that. The app [deletes finished projects by itself](pipelines.md#deleting-finished-videos-delete_finishedpy). The Chrome profile the browser automations share defaults to `~/Desktop/browser-profiles/p9222`; set `PHANTOM_CDP_PROFILE` to move it.

### 🎬 [Content Pipelines](pipelines.md)
End-to-end orchestration for the 9-stage YouTube content lifecycle and single-pass video masking/trimming.

* **Main Scripts**: [current_pipeline.py](../projects/current_pipeline.py), [process_video.py](../projects/process_video.py) (with the `pipeline/` package), and [newvideo.py](../projects/newvideo.py)

### 🎙️ [Audio Processing](audio-processing.md)
Tools for extracting, clean-up, and normalizing audio tracks.

* **Pipeline**: WAV extraction $\rightarrow$ Deep Filter noise reduction $\rightarrow$ loudness levelling (measured gain + true-peak limiter) $\rightarrow$ video track replacement.
* **Main Script**: `process_audio.sh`

### 🎬 [Video Editing & Automation](video-editing.md)
Automation scripts to handle video rendering, splitting, and effects.

* **Main Scripts**: automated subtitle generation, rendering workflows, and timeline parsing.

### 📱 [Shorts](shorts.md)
Cut a long video into vertical Shorts, review them in a sheet, and post them to YouTube.

* **Main Scripts**: [make.py](../shorts/make.py), [status.py](../shorts/status.py), [drive.py](../shorts/drive.py), [post.py](../shorts/post.py)

### 🔍 [Video Quality Review](review.md)
Inspect final videos for aspect ratio, resolution, and glitchy frames (black screen and freeze frames), noise events such as coughs, and repeated passages before distribution.

* **Main Scripts**: [video_inspector.py](../review/video_inspector.py), [audio_review.py](../review/audio_review.py), [repetition_review.py](../review/repetition_review.py)

### 💡 [Video Ideas](ideas.md)
Generate video ideas from comments, outlier videos and your X feed, and keep them in a Google Sheet.

* **Main Scripts**: [generate_ideas.py](../ideas/comments/generate_ideas.py), [generate_from_outlier.py](../ideas/generate_from_outlier.py), [from_x.py](../ideas/from_x.py)

---

## 📢 Platform Integrations & Uploaders

Automatic publishing and uploading scripts to distribute finalized content across platforms:

* 🎥 **[YouTube API](youtube-api.md)**: Upload videos, configure metadata, and manage YouTube uploads.
* 📊 **[YouTube Studio](studio.md)**: Live channel and video analytics, reports, comments and retention from YouTube Studio.
* 🐦 **[Twitter / X](twitter.md)**: Post scheduling and media tweeting workflows.
* 💼 **[LinkedIn](linkedin.md)**: Share posts and updates automatically.
* 📝 **[Substack](substack.md)**: Post Substack Notes with optional images and video.
* 👩‍💻 **[DEV Community](devto.md)**: Publish, schedule or draft dev.to posts from Markdown files.
* 🤖 **[Reddit](reddit.md)**: Scrape posts/feeds and analyze community sentiment with Groq.
* 🏫 **[Skool](skool.md)**: Scrape community posts and comments.

---

## 🚀 Getting Started

To read the details about any script, choose a section from the navigation sidebar or tabs at the top. Every document includes usage flags, requirements, and examples.

---

## 📖 Serving Documentation

You can preview the documentation locally using the `phantom` CLI wrapper:

```bash
phantom docs open
```

This starts the MkDocs development server (if not already running) at `http://127.0.0.1:8000` and automatically opens the home page in your web browser. If the server is already active, it will directly open the browser.

