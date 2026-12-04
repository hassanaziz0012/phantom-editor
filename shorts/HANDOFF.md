# HANDOFF: YouTube repurposing pipeline (Shorts first)

The long-term goal: upload a long-form YouTube video as usual, and have it repurposed for every platform with as little input from Hassan as possible. Some platforms can run autonomously; others get a human review step. Target platforms:

- YouTube videos (already done: `phantom projects process`, `phantom publish yt`)
- **YT Shorts / TikTok / IG Reels / X video** ← in progress, this file
- X/Twitter + Threads + Substack Notes
- Substack newsletter, dev.to / hashnode crossposts, Hassandev blog
- LinkedIn

Shorts were picked first because they bring the most reach.

## Where it stands (2026-12-03)

`phantom shorts make [<project>]` works end to end and produces files only. Nothing is posted yet.

- [x] Clip picking: Sonnet 5.5 at High effort through BrowserLLM reads `trimmed-1word.srt` split into sentences and returns clips. Each clip is a body (a run of sentences in order) plus an optional hook sentence moved to the front. Prompt: `agentic/prompts/pick_shorts_clips.md`. The answer is cached in `<project>/shorts/plan.json` (`--replan` asks again; hand-edit sentence ids and rerun `--only N`).
- [x] Cutting: each cut falls halfway into the silence around the words, so no word is clipped. The audio gets 12ms fades at each cut.
- [x] Layouts (1080x1920): **face** is a full 9:16 crop of `final-face.mp4`. **stacked** puts the B-roll on the top half, from `broll/renders/packed.mp4` mapped through `broll/research/render-plan.json` (fallback: `final.mp4` with the face bubble painted over), and the face crop on the bottom half. B-roll timing comes from `broll/scene-list.txt`. The first and last 0.45s (`TRANSITION`) of each B-roll run play as face, because `final.mp4` slides between face and B-roll there. B-roll pieces shorter than 0.5s become face.
- [x] Face position: detected per layout piece, deterministic (OpenCV Haar, median over frames every 0.5s), in `shorts/face.py`. Hassan drifts left and right while recording (0.59 to 0.66 across the pilot), so never hardcode it. `--face-x` overrides it.
- [x] Captions (separate session, commit 99bad52): `shorts/captions.py` shows one tight line with the active word highlighted, in three looks (`--captions pill|punch|anton`). Placement depends on the layout piece and stays off the face: on the seam when stacked, under the chin or above the hairline when face-only, lower third when full-screen B-roll. Fonts are bundled in `shorts/fonts`.
- [x] Output: `<project>/shorts/NN-slug/short.mp4` plus `meta.json` (title, description, hashtags, hook, segments, transcript, layout pieces with face boxes, caption_style, `status: pending_review`).
- [x] Docs: `docs/shorts.md`.

Pilot project: `~/Videos/YT Projects/we are in the singularity`, which has 5 rendered Shorts. Rendering runs at about 1× realtime (≈1 min per clip).

**Git:** 99bad52 (caption redesign) is on local master but **not pushed** as of writing.

## Hassan's verdicts on the pilot

- He likes switching between stacked and face-only, and wants a **full-screen B-roll** layout too, hiding his face for a few beats.
- He hates how **tiny the 16:9 B-roll is** in the top half. The answer is B-roll generated for 9:16. See next step 1.
- He's fine with the clip choices. Only 1 of 5 clips moved a hook to the front. Hook quality is worth watching.
- The captions were redone in the separate session because the old ones covered his mouth and face and split words.

## Next steps, in order

1. **9:16 B-roll**: built as a sibling skill, `shorts-broll` (`.claude/skills/shorts-broll`), on a shared kit.
   - The kit moved from `.claude/skills/excalidraw-broll/kit` to `broll_kit/`. The old path is a symlink, so older projects still work. `sketch.configure()` sets the canvas size, the transition style (`paper` for long-form, `cut` for Shorts) and the drawing speed. The long-form build output stayed byte-identical after this change (checked on the pilot).
   - Per-Short pieces live in `broll_kit/shorts/`: `setup.py` (re-timed transcript, reused assets, `source.md`), `build.py` (1080x1920, beats, `canvas.json` for layout.py), `punch.py` (`slam`, `push`), `render.sh` (`broll.mp4` + `fx.m4a` + a contact sheet) and `fx.py`.
   - The storyboard decides each beat's layout (`face` / `stacked` / `full`). make.py reads the beats from `broll/research/render-plan.json`, and ignores a stale build whose segments no longer match.
   - **Hassan's rule:** the hook always shows his face (face or stacked beats only). A full-screen opening reads as faceless AI slop. The Shorts `build.py` stops on a full-screen beat inside the hook. Full-screen beats are fine anywhere after it.
   - **Status (2026-12-03):** Short 03 is done. Hassan liked it. Its opening beat was then reworked from full-screen to stacked for the hook rule, then re-rendered and recomposed. The face is visible for the whole hook (checked on frames 0-6.8 s). Hassan hasn't watched this version yet. Shorts 01, 02, 04 and 05 have no per-Short B-roll yet: run the `shorts-broll` skill on them.
   - **Not committed:** the kit move (`git mv` staged), the kit changes, `broll_kit/shorts/`, `.claude/skills/shorts-broll/`, `shorts/make.py`, `docs/shorts.md`, `phantom`. Commit with the `commit-changes` skill. The `.claude/skills/excalidraw-broll/kit` symlink is untracked and should be committed too.
   - **Known nits:** layout.py flags falling or animated entrances as `off_canvas` mid-tween (false positive). Short 03 is 88% B-roll vs the 60-80% target (`tools.py share` now warns about this).
2. **Review gate** `phantom shorts review <project>`: play each `short.mp4` (mpv) and record approve / reject / re-cut in `meta.json` `status`, with an option to edit the title. Keep this gate until the reject rate stays low for a few weeks, then make it optional.
3. **Posting queue + scheduler**: a queue of approved Shorts, posted about 1 a day per platform, never all at once. Use a scheduled task or cron to run `phantom shorts post-next`, or similar.
   - **YouTube Shorts:** reuse `youtube_api/upload_video.py`, which already supports scheduling via `publishDate`→`publishAt`. A vertical video under 3 minutes counts as a Short. The "related video" link back to the long video may only be settable in Studio. Check whether `youtube_api/studio` can do it.
   - **TikTok:** the official API only allows private posts until the app passes TikTok's audit, so use browser automation in Hassan's Chrome (same approach as the Substack poster). He must be logged in.
   - **X:** `phantom publish x` may need video upload support added.
   - **IG Reels (last):** the Graph API needs a Business/Creator account linked to a Facebook Page plus a public video URL. Browser automation is the alternative.
4. **Hook in the pipeline:** run `shorts make` automatically after the long video is published (`organize-recordings` skill / `phantom projects process` flow). Later, run picking about 48h after upload and use `phantom studio retention <video>` to prefer sections with retention spikes or rewatches.
5. **Feedback loop:** `phantom studio videos --type shorts` gives Shorts performance. Feed winners and losers back into `pick_shorts_clips.md` as examples.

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

## Conventions for whoever picks this up

- Commit with the `commit-changes` skill: atomic commits, short imperative messages, no Claude attribution or links.
- Use `rg`, not `grep`.
- Check video work visually: contact sheets of frames (ffmpeg `tile`), especially around layout switches. Hassan notices broken transitions.
