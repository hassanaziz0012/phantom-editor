# Shorts

Cuts vertical Shorts / TikToks / Reels out of a finished long-form project.

## Scripts

### [make.py](../shorts/make.py)
Picks clips with an LLM, cuts them at word boundaries, composes them at 1080x1920 and burns in captions.

* **CLI Command**: `phantom shorts make [<project>] [arguments]`
* **Needs**: `final.mp4`, `final-face.mp4` and `trimmed-1word.srt` in the project. `broll/scene-list.txt` is optional: when present, its B-roll scenes get the stacked layout. Per Short, an optional B-roll build in `shorts/NN-<slug>/broll/` (made by the `shorts-broll` skill, `.claude/skills/shorts-broll`): `renders/broll.mp4` (1080x1920, silent, in Short time), `renders/fx.m4a` (SFX and background music, no voice) and `research/render-plan.json`.
* **How it works**:
  1. Splits `trimmed-1word.srt` into sentences and picks clips in two Claude passes (BrowserLLM, Sonnet 5.5 High). A clip is a **body** (a run of sentences in order) plus an optional **hook** sentence that is moved to the front.
     - Pass 1 (`agentic/prompts/pick_shorts_clips.md`) finds every candidate. There is no fixed count: as many as the video supports.
     - Pass 2 (`agentic/prompts/rank_shorts_clips.md`) sees each candidate exactly as it would play. It may tighten the hook/body ranges, scores it 1–10 on `hook`, `standalone`, `payoff` and `pull` plus an overall `score`, gives a verdict (`keep`, `maybe`, `drop`, also dropping duplicates of a better clip) and writes the title, description and hashtags.
     - The ranked plan is cached in `shorts/plan.json`: `clips` (keep first, then maybe, each by score; clip numbers are these ranks), `dropped` and pass 1's `candidates`. A keep clip outside 15–60s is demoted to maybe. `--replan` keeps the old plan as `plan.prev.json`. The ranking table is printed on every run.
  2. Cuts each run of sentences halfway into the silence around it, so no word is clipped.
  3. Layout: there are three layouts. `face` is a 9:16 crop of `final-face.mp4` around your face. `stacked` has B-roll on the top half and the face crop on the bottom half. `broll` is full-screen B-roll with no face. Where the B-roll comes from:
     - Per-Short B-roll (preferred): if the clip's `broll/renders/broll.mp4` and `broll/research/render-plan.json` exist, the layout pieces come from the plan's `beats` (in Short time, kind `face`, `stacked` or `broll`). `stacked` uses the top 1080x960 of `broll.mp4` over the face crop, `broll` uses the whole frame. Beats are split at segment boundaries and pieces shorter than 0.5s are merged into the previous one. If `fx.m4a` exists it is mixed under the voice (`amix` with `normalize=0`, then `alimiter` at 0.95; the voice level is unchanged). The plan is only used if its `segments` match the clip's segments (within 0.02s). Otherwise it is stale: a warning is printed and the long-form B-roll is used. `--no-short-broll` forces the long-form B-roll.
     - Long-form B-roll (no per-Short build): B-roll parts are timed from `broll/scene-list.txt` and are `stacked`. The top half comes from `broll/renders/packed.mp4` (B-roll without the face bubble, mapped through `broll/research/render-plan.json`), or from `final.mp4` with the bubble covered when those are missing. The first and last 0.45s of each B-roll run play as full face, because `final.mp4` slides between face and B-roll there.
  4. Face position: detected for every `face` and `stacked` layout piece with OpenCV's Haar face detector ([face.py](../shorts/face.py), frames sampled every 0.5s): the median horizontal centre for the crop, plus the face's top and bottom (10th/90th percentile over the frames) for caption placement. It's deterministic, so the same input always gives the same crop, and it follows you if you drift during a recording. The values used are saved in `meta.json` under `layout` (`face_x`, `face_top`, `face_bottom`, `face_found`).
  5. Burns in captions with [captions.py](../shorts/captions.py), built from the word timings (no new transcription). See below.
* **Output**: `<project>/shorts/NN-<slug>/short.mp4` and `meta.json` (title, description, hashtags, `rank`, `score`, `scores`, `verdict`, hook, source segments, transcript, `layout`, `broll_source` (`short` or `long`), `status: pending_review`).
* **Arguments**:
  - `--count N`: A rough number of candidates for pass 1 to look for. Default: no number, as many as the video supports.
  - `--replan`: Ask the LLM again instead of reusing `shorts/plan.json`. To tweak a clip by hand, edit its `hook`/`body` sentence ids in `plan.json` and rerun with `--only`.
  - `--only 1,3`: Render only these clip numbers (ranks). Without it, every clip ranked `keep` is rendered. If a rank now names a different clip and the old `NN-*` folder has a `broll/` build, that folder is moved to `shorts/_replaced/` instead of being deleted.
  - `--captions STYLE`: Caption look, `pill` (default), `punch` or `anton`. Saved in `meta.json` as `caption_style`.
  - `--face-x F`: Force the horizontal centre of your face, 0–1, instead of detecting it.
  - `--no-short-broll`: Ignore the per-Short B-roll in the clip's `broll/` folder and use the long-form B-roll.
  - `--dry-run`: Plan if needed, then print the ranking and every clip (segments, hook, length) without rendering. Use it to choose which clips to render.
  - `--profile`: BrowserLLM profile.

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
