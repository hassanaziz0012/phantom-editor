---
name: shorts-broll
description: Use when the user asks for B-roll for their Shorts (vertical, 9:16, TikTok/Reels), or to make the Shorts from `phantom shorts make` more visual or fast-paced. Builds fast, Excalidraw-style B-roll per Short (stacked top-half and full-screen beats) that `phantom shorts make --only N` composes with the face and captions.
---

# Shorts B-roll (vertical, fast-paced)

> **Editing this skill:** same rule as excalidraw-broll: state each rule once, as a rule, no dates or
> stories. If a tool already checks it (layout.py, `tools.py share/anchors`), don't also describe it here.

`phantom shorts make <project>` cuts Shorts from a finished long video into `<project>/shorts/NN-<slug>/`
(`short.mp4` + `meta.json`). This skill gives each Short its own B-roll, drawn for 1080x1920 and paced for
short-form viewers: a new picture every ~2 s, each landing on its word with a hit. make.py then composes
three layouts per beat: **face** (face full screen), **stacked** (B-roll top half, face bottom half),
**full** (B-roll full screen, face hidden). Captions, the face crop and the voice stay make.py's job.

`KIT=/home/hassan/Desktop/programming/phantom-editor/broll_kit` (shared with excalidraw-broll).

## Defaults (don't ask)

- Which Shorts: the ones the user names, else all in `<project>/shorts/`. Projects live in
  `~/Videos/YT Projects/<name>/`; match a loose name with `ls`. If `shorts/` has no `meta.json`, run
  `phantom shorts make "<project>"` first.
- About 70% of each Short is B-roll (stacked + full), with 2-4 full-screen beats per Short. Quiet BGM
  (the long video's) plus SFX, mixed by make.py.
- Reuse first: the long-form build's real assets are already hard-linked into each Short. Fetch new ones
  only when a beat really needs a picture the long video didn't have.
- Work end to end without asking, unless a needed asset only the user can supply. Don't upload or post.

## Token budget

- Don't load the `hyperframes*` skills or open the kit source. `tools.py api [names]` prints signatures,
  `tools.py api --src NAME` one function's source; punch.py's docstring is its whole API.
- Read the long-form storyboard only for the scenes `research/source.md` lists. Read the long-form
  scenes.py only for those functions (`rg -n "def s_name" -A40`), and only to see which assets and boxes
  they used.
- Write each Short's `scenes.py` in one or two `Write` calls. Apply fix rounds as one replace script.
- Several Shorts: do them one after another in this session (they share the long video's context), and
  run the renders in the background while you write the next Short.
- Don't poll background jobs.

## Steps (per Short; `B=<project>/shorts/NN-<slug>/broll`)

Keep `$B/HANDOFF.md` updated after each step.

1. **Setup**: `python3 $KIT/shorts/setup.py "<project>" N` (or `all`; ~30 s each). It writes the transcript
   in Short time (`T('phrase')` works as in long-form, hook first), `research/source.md` (title, hook, and
   the long-form scenes over these spans), links the assets, and copies the scenes template.
2. **Read**: `research/source.md`, `cd $B && python3 scripts/tools.py plan`, the listed storyboard entries,
   and the long-form `research/assets.md` table.
3. **Beat board**: write `$B/research/storyboard.md`, one line per beat in order: scene id, time window,
   FACE / stacked / full, the one thing on screen (exact text, what a ring or push targets), the word it
   lands on, the asset. Follow *Pacing* below.
4. **Assets** (only if new ones are needed): write `$B/research/assets-request.md` and spawn Agent
   `subagent_type: "broll-assets"`, `model: "haiku"` with `$B` and the request file, as in excalidraw-broll
   step 3. Ask the user only for assets only they can supply.
5. **Scenes**: Read `.claude/skills/excalidraw-broll/scenes.md` sections *Screenshots* and *API cheat
   sheet* once (its canvas numbers are long-form; use *Canvas* below), and the template in
   `$B/scripts/scenes.py`. Write `board()` plus one function per B-roll beat. Then
   `python3 scripts/tools.py anchors` (fix all it prints), `python3 scripts/build.py && python3 scripts/tools.py share`
   (fix every short/long beat and a B-roll share outside 60-80%).
6. **Review**: `python3 scripts/plumbing/layout.py` (fix every must-fix; it measures scenes un-zoomed, so a
   `P.push` is fine). Then `bash $KIT/snap.sh "$B"` and spawn Agent `subagent_type: "broll-reviewer"`,
   `model: "sonnet"` with `$B`, the snap folder and the storyboard, and tell it: frames are 9:16 Shorts
   beats, a stacked beat only shows its top half (y < 960), a frame after a `P.push` shows the zoomed view
   on purpose, and judge pacing as short-form (one bold thing per beat). Apply the fixes you agree with in one replace script.
7. **Render**: `bash $KIT/shorts/render.sh "$B"` with `run_in_background` (~1-2 min). Read
   `research/final-sheet.jpg` once.
8. **Compose**: `phantom shorts make "<project>" --only N`. make.py uses the Short's B-roll only when it was
   built for the same segments (it warns when stale: re-run setup, re-check anchors, rebuild). Check the
   result with one contact sheet of frames around every layout switch (ffmpeg `tile`).
9. **Report**: per Short the path, the face / stacked / full split, new assets fetched, and anything for
   the user to check (illustrative numbers, hedged claims).

## Pacing (the point of this skill)

- **Beats of 1.2-4 s**, one idea each. Something new appears at least every ~2 s: a new element, a push
  onto a detail, a counter, or the next cut. Long ideas become several beats, not one long scene.
- **Hook** (the moved hook segment, else the first sentence): the face is always visible, so the Short
  opens on a person, not on faceless graphics. Use face or stacked beats only (build.py stops on a
  full-screen beat inside the hook). Within that, cut fast: the strongest picture of the Short goes in the
  top half from the first frame. Never a slow reveal.
- **Face beats** (~30%): the hook line when it's said to camera, punchlines, jokes, the closing line.
  At most ~4 s each.
- **Full-screen beats** (2-4 per Short, any time after the hook): the biggest moments: the hero number, the real screenshot pushed
  onto its detail, the before/after. **Stacked**: everything else.
- **Entrances**: hero items slam (`P.slam`) or pop; screenshots appear fast, then `P.push` onto the
  circled detail; numbers count (`D.counter`). Drawing and writing already run 2x faster than long-form.
  Vary the entrance from beat to beat; no two consecutive beats share a composition.
- **Sound**: the kit adds a whoosh on every cut. Add a hit only where something visibly lands (a slam,
  a stamp, a number). Don't stack more than one hit in half a second.
- **Words**: pictures over text. At most ~6 words per beat, except where the text is the subject (a quote,
  a prompt). Captions already show every spoken word.
- Same style as long-form (Excalidraw light, Excalifont, rough strokes, hatched pastels), recomposed for
  vertical: never copy long-form coordinates.
- Facts: as excalidraw-broll (only numbers the user said or a real screenshot shows).

## Canvas

1080x1920, times in Short seconds. Centre most things on x 540 (`align='c'`).

- **stacked**: only the top 1080x960 is seen. Content inside x 48-1032, y 130-850 (the caption line sits on
  the seam). A 16:9 screenshot at `w=984` fits.
- **full**: content inside x 60-1020, y 150-1520, out of the caption band y 1250-1440 and the platform's
  buttons (x > 930, y > 1000). Put the hero high, the detail in the middle.
- Text at least 48 px; labels 64-100 px; hero numbers and words 160-300 px.
- No face square, no corner tag, no list cards (`blocks`): Shorts don't use them.

## Gotchas

- `@@` in scenes.py is the scene-id marker (`#@@-sid`): never use it as a placeholder in a replace script.
- On a 1.2-2 s beat whose key word comes late, `at()` lands too close to the cut: time the element from
  the beat start (`c.t0 + 0.1`) instead, so it is on screen for most of the beat.
- Long-form scenes.py helpers (`rel`, `fit`, `stamp`, ...) belong to that video, not the kit: copy the few
  lines you need into this Short's scenes.py.
