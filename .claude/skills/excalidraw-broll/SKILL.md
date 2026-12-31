---
name: excalidraw-broll
description: Use when the user asks to create Excalidraw-style (hand-drawn, whiteboard, sketchy) B-roll for a YT video project, or to turn a talking-head final.mp4 into a face/B-roll cut. Replaces <project>/final.mp4 with a cut where full-screen HyperFrames B-roll alternates with the user's face, and the face stays visible in a rounded square at the bottom right during B-roll.
---

# Excalidraw B-roll for a talking-head video

> **Editing this skill:** state each rule once, in the one place it belongs, as a rule: no dates, no
> "video X shipped with...", no stories of how it was learned. If a tool already checks it (layout.py,
> `tools.py anchors/check/share`), don't also describe it here. Replace or merge existing text instead of
> adding a new bullet. How to fetch assets goes in `.claude/agents/broll-assets.md`, how to judge the look
> in `broll-reviewer.md`, the scene API in `scenes.md`, kit internals in `render.md`.

The user records face-only talking-head videos. This skill turns `final.mp4` into a B-roll cut: about 80%
of the runtime is full-screen Excalidraw-style B-roll made with HyperFrames, the rest is the face
full screen. During B-roll the face stays in a rounded square at the bottom right. Audio is the original
voice plus quiet BGM and SFX. No captions.

`final.mp4` is always the video that gets uploaded. render.sh delivers the cut as `final.mp4` and keeps
the face-only original as `final-face.mp4`, which the kit then uses as its source. If `final-face.mp4` is
gone (the pipeline deletes it when it re-encodes `final.mp4`), `broll/` is out of date: delete it and
start again.

The plumbing is built and proven in `$KIT`. Your job is the creative part: a storyboard and scenes unique
to this video. The reference build is in `reference/`.

`KIT=/home/hassan/Desktop/programming/phantom-editor/broll_kit` (shared with the shorts-broll skill)

## Defaults (don't ask)

- Inputs: `<project>/final.mp4` (or `final-face.mp4`), `trimmed.srt` (you read it), `trimmed-1word.srt`
  (the kit reads it). Projects live in `~/Videos/YT Projects/<name>/`; match a loose name with `ls`.
- B-roll share 80-85%. Quiet BGM and SFX. setup.sh picks a random track from `~/Videos/Asset Library/BGM`
  (never one of the last two videos' tracks) and saves it in `<project>/bgm.json`, so a re-run keeps it; pass a
  file name to setup.sh only when the user names a track.
- Real assets first: a drawing is the backup for when the real thing can't be had (see *Real assets*).
- Ask once, up front, about real assets (step 2b). Otherwise ask only when a required input is missing or
  the user's message conflicts with these defaults, and work end-to-end. Don't upload, post or publish.

- Heavy commands (setup, layout.py, snap.sh, render.sh, any long ffmpeg/Chrome run) always go through
  `bash $KIT/heavy.sh <cmd>`: one heavy job at a time across sessions, core 0 left free, nice 19, CPU and
  memory capped. Running them bare at full tilt once got GNOME Shell SIGKILLed (real-time KMS thread
  starved), logging the user out. A queued job just waits for the lock; don't poll it.

## Token budget

- Don't load the `hyperframes*` skills or open the kit source. `tools.py api [names]` prints every
  scene-API signature, `tools.py api --src NAME` one function's source. (Exception: render.md, *When
  something breaks*.)
- Don't read `reference/idle-agents-scenes.py` top to bottom: `rg -n "def s_"` it and read one or two
  scenes for the pattern. Look at `reference/look-1.jpg` once.
- Read the transcript once with `tools.py plan`, plus `outline.md` if it exists. Get all anchors in one
  call: `tools.py find "phrase 1" "phrase 2" ...`. `tools.py words FROM TO` only for a gap you can't
  phrase. Never dump all the words.
- Write `scenes.py` in 2-3 big `Write` calls (Read the template once first). Your own fixes go in one
  Python string-replace script, not many small `Edit`s.
- A third-party clip that plays with its own sound (a quote from another video) goes in before setup.sh:
  `phantom edit insert-clip <project> <clip> --at <time|"phrase">`. Keep the board a face segment while it plays.
- Subagents do the bulky work: `broll-assets` fetches and checks assets, `broll-reviewer` looks at contact
  sheets. Don't redo their image reads.
- No test render for a normal video. Render once, then one Read of `research/final-sheet.jpg`.
- Don't poll background jobs (setup, layout, render, subagents): you are notified when they finish.

## Steps

Keep `broll/HANDOFF.md` updated after each step so a run can resume after rate limits.

1. **Setup**: `bash $KIT/heavy.sh bash $KIT/setup.sh "<project>"` with `run_in_background` (about 2 min; safe to re-run).
   It creates `<project>/broll/` and writes the transcript in its first seconds, so go straight on to
   step 2: `BROLL="<project>/broll" python3 $KIT/scripts/tools.py plan` waits for it.
   Theme: dark by default (no `theme.txt` = dark). Only if the user asks for light:
   `echo light > <project>/broll/research/theme.txt` (any time; the next build picks it up). Write scenes exactly the same either way: see Colours in `scenes.md`.
2. **Storyboard**: decide the face segments and B-roll scenes (rules below). Write
   `broll/research/storyboard.md`, one entry per segment in board order: scene id, time window, FACE or
   concept, **what happens** (one verb: falls, cracks, gets buried, sneaks in, is pulled out, tips over), what must be
   visible (exact on-screen text, what each ring/arrow points at), the real assets
   it needs, face square on/off. The reviewer works from it.
2b. **Ask about real assets** (one message, before writing scenes): list the scenes where a real asset
   beats a drawing, in two groups: ones the agent can fetch (say from where) and ones only the user can
   supply (phone screenshots, private dashboards, a video link, a repo you can't find). Also ask the user
   to confirm the spelling of every name, domain or title you only know from the transcript (speech-to-text
   gets these wrong). Images pasted into chat aren't saved: ask for a file path. Start step 3 for the
   first group while you wait.
3. **Assets**: never fetch, crop or check an asset yourself, for the whole run. Write
   `broll/research/assets-request.md`, one entry per asset: name, what it should show and for which scene,
   the source (URL, local path, YouTube link, logo slug, or "logged-in page: <where>"), texts to measure
   for rings, crop/privacy notes (for a recording, the record.py steps). Include every logo slug you plan
   to use. Spawn Agent `subagent_type: "broll-assets"`, `model: "haiku"`, in the background, with the broll
   path and the request file. For anything later (the 2b answer, a re-shoot, stricter privacy), append to
   the request and SendMessage the same agent. Work from the table it returns (also in
   `research/assets.md`); don't Read the asset images (one Read of `research/montage-assets.jpg` is fine
   if a composition depends on how an image looks). Turn failed assets into drawings, or ask the user.
4. **Scenes**: Read `scenes.md` once and run `python3 scripts/tools.py api doodles` once. Write
   `broll/scripts/scenes.py` from the template there: `board()` plus one function per scene. Then:
   `python3 scripts/tools.py anchors` (silent = good; fix everything it prints), then
   `python3 scripts/build.py && python3 scripts/tools.py share`. Adjust the board until the split is
   80-85% and no scene is flagged short.
5. **Review**:
   - Geometry: `bash $KIT/heavy.sh python3 scripts/plumbing/layout.py` in the background (pass scene ids to re-check only
     those). Fix everything it prints, except `text_on_image` for a callout you placed on purpose.
   - Look: `bash $KIT/heavy.sh bash $KIT/snap.sh "<project>/broll"`, then update the storyboard if scenes changed and spawn
     Agent `subagent_type: "broll-reviewer"`, `model: "sonnet"`, with the broll path, the snap folder and
     the storyboard. Don't Read the contact sheets yourself. Pass the findings you
     agree with (plus layout.py's) to Agent `subagent_type: "broll-fixer"` with the broll path. It edits scenes.py, so don't touch
     that file meanwhile. You keep the storyboard, new scenes and render.sh; for a second round SendMessage the same fixer.
   - `bash $KIT/heavy.sh python3 scripts/tools.py check` (it opens Chrome): fix errors and `line_unread` warnings.
   - After fixes: layout.py on the changed scenes (and every scene whose asset arrived or was re-shot since), `bash $KIT/heavy.sh bash $KIT/snap.sh <broll> snap2 "t1,t2,..."`, and
     SendMessage the same reviewer the snap2 folder plus the scene ids in frame order.
6. **Render**: `bash $KIT/heavy.sh bash $KIT/render.sh "<project>/broll"` with `run_in_background` (15-30 min). It renders,
   QCs every frame, delivers `final.mp4`, and writes `research/final-sheet.jpg`: Read it once. If QC fails
   (exit 1), the render breaks, or you change the kit's render path, Read `render.md` first. When the user
   asks how far along it is: `python3 $KIT/progress.py "<project>/broll"` (the Phantom app also shows it as a bar on the video's card).
7. **Report**: the path, the B-roll %, and what the user should check: illustrative numbers, hedged
   claims, the real assets used, what the agent cropped from private pages, and scenes that are still
   drawings because the real asset couldn't be had.

## Storyboard rules

These are defaults. If the user asks for something else (a raw intro, 60% B-roll), do that and scale the
other rules to fit.

- **Hook (first 10 s)**: the most heavily edited part. Open on the face for at most ~2 s, then cut fast:
  at least two B-roll scenes and more than half the time on B-roll. Face beats may be 1.5 s, B-roll
  scenes 2.3-4 s. Use the strongest pictures in the video (the big number, the real screenshot, the
  before/after), one bold element each, landing on its word with an SFX hit.
- **Face** (~20%): the like/subscribe ask, the outro, punchlines, jokes and swearing, the sharpest bits of
  a rant. Most opinions, personal stories and "comment below" asks still get a picture. Outside the hook,
  face segments last at least ~2.5 s.
- **B-roll** (~80%): anything that explains, lists, compares, or shows a product, process, number or
  prompt. Consecutive B-roll scenes pan into each other, so long stretches are fine.
- One scene = one idea, about 5-15 s and ~19 spoken words. Longer is fine when parts are revealed in
  stages.
- Every element lands on the word that names it (`A(c, 'word')`).
- Listicles: `blocks.s_listcard` at each "Number N", a corner tag on that item's scenes, a recap at the
  end. Other videos skip blocks but still need some running structure.

## The face square

build.py puts the face in a rounded 360 px square at x 1512-1872, y 672-1032 on every B-roll scene. It
sits above the scene, so anything drawn under it is hidden.

- Keep every element out of the corner **x > 1480 and y > 640**: put wide rows and charts higher, end low
  axes and arrows before x 1480, centre hero items left or high. Full-width screenshots stop at y 640 or
  sit left of x 1480. `k.face` tells a scene whether the square is shown.
- Turn it off only when a scene truly needs the whole canvas (prefer redesigning), or the user names the
  scene: `(T('phrase'), s_dashboard, {'face': False})`.

## Keep it moving

Default in every video. Working scenes for each pattern are in `reference/motion.py` (`rg -n "^def s_"`, read the one you need).

- **The board is never bare.** Either pencil outlines of what is coming, inked on their words (`k.ghost`), or everything
  inked early and then lit part by part as it is named (`k.focus`). layout.py fails a board bare for over 0.8 s
  (`empty_board`).
- **Nothing holds for more than 4 s** (`long_hold`): glide to the thing being named, or light it up.
- **Real screenshots**: a line the user quotes or names is lifted out of the page as a big card (`k.lift`); to walk
  through a page, glide between its parts (`k.push`). Every screenshot gets one of the two. Quick camera punches only
  in the hook and on a payoff.
- **Draw the verb.** Each scene's "what happens" is seen happening, not labelled: a row of dominoes lands and topples
  (`cast.topple`), a load drops on someone box by box (`cast.load`), a lock lands. Boxes joined by arrows are the last
  resort. One big payoff (dominoes, load, `k.slam`) about every 60-90 s; more than that stops being one.
- **The cast acts.** The AI agent is always `cast.bot`, the user is `cast.me`. The robot alone with changing moods suits a
  single line; you against the robot suits a stretch of lines, as one running story on one set. They change mood on the
  word that causes it and react to each other. Never stand one there as decoration.
- **One map, for explainers only**: when a video teaches how a few ideas relate, draw them once as one big map, keep
  everything learned on it, and move the camera around it (`k.travel`, `k.pulse`).

## Make it unique (not templated)

The style is fixed: Excalidraw (dark, or light per `research/theme.txt`), Excalifont, rough strokes, hatched pastels, dotted grid, paper/pan
transitions. The compositions must come from this video's content.

- Pick the shape of the information first, then draw it: a number that lands, a myth struck through and
  rewritten, before vs after, many funnelled into few, one chosen out of many, a growing pipeline, a loop,
  a versus split, a timeline or race, a real screenshot with the detail circled, a typed prompt, a quote,
  a checklist, a decision fork, a rising chart. Similar lines get different pictures.
- Pictures over text: the viewer already hears the words. Draw the thing itself (person, laptop, inbox,
  clock, money, robot) from `k.*` shapes, `D` doodles and logos. Text is labels only, ~12 words per scene
  at most, except where text is the subject (a prompt, a quote, a hero number, a list card). A title plus
  lines or labelled boxes gets redrawn as a picture.
- When you draw something reusable, add it to `$KIT/scripts/doodles.py` with a one-line docstring
  (signature + anchor point).
- No two consecutive scenes share a layout. No "title + three boxes".
- Don't reuse the reference video's layouts (it also predates the face square); use it for API usage and
  pacing only.
- Facts: only numbers the user said or read from a real screenshot. Label data-free charts
  "(illustrative)". Don't soften the user's claims or invent product names; draw unclear tools generically.

## Real assets

Request these from `broll-assets` before drawing anything. Use the user's own material freely (they review
the video), and list what was used and cropped in the report.

- Their own sites, products, apps, skills, scripts, repos, logged-in pages (usage, dashboards, claude.ai):
  give the agent the URL, path or repo and the state to show.
- A video they mention: ask for the link if not given; write its real title, not the transcript's.
- Tools they name: the real site or logo.
- Posts they mention (tweet, Reddit thread, article, doc page): the real post. If it has a video, play it
  inside the post (`k.post` + `k.postvid`); a still frame only if the download fails.
- Every claim the user gave a source for is shown with that source every time it comes up, hook and
  recaps included; drawings may only sit beside it as callouts. Before step 4, check every source URL in
  `script.md`/`outline.md` against the storyboard.
- Drawings are for ideas with no real-world picture: processes, comparisons, metaphors, numbers. The best
  scenes often mix both: a real screenshot with hand-drawn rings, arrows and labels.

## Other files

- `scenes.md`: at step 4, once. Scene API, screenshots, render-safe JS, motion, gotchas.
- `render.md`: only when QC fails, the render breaks, or you change the render path or the kit.
- Shorts get their own vertical B-roll from the `shorts-broll` skill, on the same kit (`$KIT/shorts/`).
  Kit changes must keep the long-form build byte-identical unless the change is meant for it.
