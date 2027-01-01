# HANDOFF: YouTube repurposing pipeline (Shorts first)

The goal: upload a long-form YouTube video as usual, and have it repurposed for every platform with as little input from Hassan as possible. Some platforms can run by themselves, others get a human review step. Shorts come first because they bring the most reach. Hassan expects 5-10 Shorts a day at his peak, so token cost per Short matters.

How things work today is documented elsewhere, not here:

- Commands, sheet columns, sync and posting rules: `docs/shorts.md`
- The flow, step by step: `.claude/skills/repurpose-shorts/SKILL.md`
- Per-Short B-roll: `.claude/skills/shorts-broll/SKILL.md` (kit in `broll_kit/shorts/`)

## Decisions

- **The hook always shows his face** (face or stacked beats only). `build.py` enforces it.
- **Sonnet builds the B-roll.** Hassan reviewed its Shorts next to an Opus one and found them all good enough.
- **Two Shorts a day**, at a random minute around 13:00 and 18:00 (`DEFAULT_TIME` in `shorts/post.py`). YouTube publishes them by itself; nothing has to run later.
- **YouTube only** while Hassan tunes quality.
- **The ranker stays as is.** It tends to drop list-style clips Hassan likes ("a list with no payoff"). Revisit if it keeps doing that.
- Word-level trims (starting a clip mid-sentence) are only worth building if weak openers keep showing up.

## Still to do

1. **Re-planning a project with rendered Shorts**: `--replan` gives tightened twins of rendered clips new IDs, so the old rows become `replaced` and the twins come in as new Candidates. If this comes up often, match new clips to rendered ones by sentence overlap.
2. **More platforms**, each as `phantom shorts post <platform>`. They need per-platform status, because today's Status and Posted URLs columns are YouTube's.
   - TikTok: the official API is private-only until audited, so browser automation in Hassan's Chrome.
   - X: `phantom publish x` may need video upload.
   - IG Reels last: the Graph API needs a Business/Creator account, a Facebook Page and a public video URL.
3. **Plan by itself**: run planning and the sheet sync after the long video is published.
4. **Feedback loop**: feed winners and losers (`phantom studio videos --type shorts`, `phantom studio retention <video>`) into `agentic/prompts/rank_shorts_clips.md` as examples.
5. **The rest of the repurposing pipeline**: one manifest per project (transcript, summary, metadata) that every platform step reads.
   - Text platforms (mostly prompts plus review): X, Substack Notes, LinkedIn. Threads has no poster.
   - Long form (most likely to need review): Substack newsletter, dev.to (`publish devto`). Hashnode and the Hassandev blog have no poster.

## Gotchas

- Face detection (Haar) is frontal-only. Pieces with no detected face reuse the previous position. Hassan drifts left and right, so never hardcode it.
- `TRANSITION = 0.45` in `make.py` assumes the excalidraw kit's slide length (about 0.3s). If the kit changes, recheck the frames around switches.
- OpenCV is pinned to `<5`, because 5.x dropped the Haar cascades.
- Each Short's `broll/scripts/` is a copy of the kit from when `setup.py` ran. Re-run `setup.py` to pick up kit fixes (it never overwrites `scenes.py`).
- `make.py`'s stdout is buffered when piped: a background run's log stays empty until it ends.
- Test planning changes on a symlinked copy of a project (`final.mp4`, `final-face.mp4`, `trimmed-1word.srt`, `metadata.json`, `outline.md`, `summary.md`, `broll/`) so the real `plan.json` isn't touched.
- Check video work by eye: contact sheets of frames (ffmpeg `tile`), especially around layout switches. Hassan notices broken transitions.
