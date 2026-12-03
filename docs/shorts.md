# Shorts

Cuts vertical Shorts / TikToks / Reels out of a finished long-form project.

## Scripts

### [make.py](../shorts/make.py)
Picks clips with an LLM, cuts them at word boundaries, composes them at 1080x1920 and burns in captions.

* **CLI Command**: `phantom shorts make [<project>] [arguments]`
* **Needs**: `final.mp4`, `final-face.mp4` and `trimmed-1word.srt` in the project. `broll/scene-list.txt` is optional: when present, its B-roll scenes get the stacked layout.
* **How it works**:
  1. Splits `trimmed-1word.srt` into sentences and asks Claude (BrowserLLM, prompt `agentic/prompts/pick_shorts_clips.md`) for clips. A clip is a **body** (a run of sentences in order) plus an optional **hook** sentence that is moved to the front. The answer is cached in `shorts/plan.json`.
  2. Cuts each run of sentences halfway into the silence around it, so no word is clipped.
  3. Layout: talking-head parts are a 9:16 crop of `final-face.mp4` around your face. B-roll parts have the B-roll on the top half and the face crop on the bottom half. The top half comes from `broll/renders/packed.mp4` (B-roll without the face bubble, mapped through `broll/research/render-plan.json`), or from `final.mp4` with the bubble covered when those are missing. The first and last 0.45s of each B-roll run play as full face, because `final.mp4` slides between face and B-roll there.
  4. Face position: detected for every layout piece with OpenCV's Haar face detector (median centre over frames sampled every 0.5s). It's deterministic, so the same input always gives the same crop, and it follows you if you drift left or right during a recording. The values used are saved in `meta.json` under `layout`.
  5. Burns in captions with the `shorts` preset from `auto_caption.py`, built from the word timings (no new transcription).
* **Output**: `<project>/shorts/NN-<slug>/short.mp4` and `meta.json` (title, description, hashtags, hook, source segments, transcript, `status: pending_review`).
* **Arguments**:
  - `--count N`: How many clips to ask for (default `5`).
  - `--replan`: Ask the LLM again instead of reusing `shorts/plan.json`. To tweak a clip by hand, edit its `hook`/`body` sentence ids in `plan.json` and rerun with `--only`.
  - `--only 1,3`: Render only these clip numbers.
  - `--face-x F`: Force the horizontal centre of your face, 0–1, instead of detecting it.
  - `--dry-run`: Print the plan (segments, hook, length) without rendering.
  - `--profile`: BrowserLLM profile.
