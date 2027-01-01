# Excalidraw B-roll: render, QC and kit internals

Read only when QC fails, the render breaks, or you change the render path or the kit. Same editing rule as
SKILL.md: one place per rule, no dates or stories.

## Render details

**Render**: run `bash $KIT/render.sh "<project>/broll"` with `run_in_background`. Chrome only renders
   the B-roll windows (`render.html`, packed back to back, no face square, no audio). Every scene is a
   piece, cached by content in `renders/win/<sha1>.mp4`; all missing pieces are drawn in one Chrome run and split at their keyframes, so
   after a scene fix a re-run draws only the scenes that changed (`research/render-windows.log`; `WIN_CACHE=0` = no cache).
   `assemble.py` then rebuilds the film with ffmpeg (face gaps from face.mp4, face square from pip.mp4, voice + BGM + SFX).
   After a fix it encodes only the seconds that changed and copies the rest from the last `renders/broll.mp4` (what each second was made of is in
   `research/broll.mp4.recipe.json`; `ASSEMBLE_FULL=1` = whole film). Untagged clips (no color range / bt709) break the face square's pop-in.
   It waits for the face encode, delivers the result as `<project>/final.mp4` (the face-only original
   becomes `final-face.mp4`), prints duration and loudness, writes `research/final-sheet.jpg` (24 frames)
   and prints a timing table per stage (wait-face, build, chrome, assemble, verify, qc, sheet, deliver), also
   appended to `research/render-timings.log`. Read the sheet once. If something is wrong, fix and re-render.
   **QC** (`scripts/plumbing/qc.py`, ~1.5 min) checks every frame of the cut before delivery: black frames,
   the face frozen outside B-roll, and the face a frame off `face.mp4` at each B-roll cut (a stutter). On a
   failure render.sh does NOT deliver: it prints the film times, keeps `renders/broll.mp4`, writes
   `research/qc.txt`, and exits 1. Report it to the user and find the cause; `QC_FORCE=1` delivers anyway
   (only when the user says so). Run it by hand on any cut: `cd <broll> && python3 $KIT/scripts/plumbing/qc.py ../final.mp4`.
   Typical: a 7 min video at 86% B-roll takes ~14.5 min (chrome ~43 s of video per minute, assemble ~1.5x
   realtime). Time scales with B-roll seconds + film length. `--test FROM TO` renders just that span to `renders/test.mp4` (not delivered; its plan goes to `research/render-plan.test.json`, so the real plan is untouched) with its own
   `research/test-sheet.jpg`. After changing the render path, render the full film with `--test 0 <end>` and
   run `tools.py compare renders/test.mp4 ../final.mp4` against a known-good cut (in sync: mean SSIM ~0.99+).
   A short test can pass while the full film drifts.
   **Progress**: when the user asks how far along it is, run `python3 $KIT/progress.py "<project>/broll"`
   (one line: stage, % done, speed, minutes left; about 0.2 s, safe to repeat). While it runs, the user
   sees it live in the Phantom app too: a bar with the percent and minutes left on the video's card and page. render.sh
   writes `research/progress.json` (the bar) and `research/progress.txt` (the line, to `cat`) every 3 s. Don't count frames or read logs by hand.

## Setup outputs

setup.sh makes `broll/` (HyperFrames project, kit scripts, symlinked node tools, fonts, SFX + peaks),
`voice.m4a`, `words.txt`, a looped BGM, `face.mp4` (a stream copy of the face video, or a ~4 min
background re-encode if its keyframes are over 1 s apart) and `pip.mp4` (the face square's 360x360 crop,
~1 min). Re-running it on an older project only adds what is missing, unless the source video changed
(`research/source.stamp`: its size and mtime), which remakes voice, BGM, face.mp4 and pip.mp4. Naming a BGM
track remakes bgm.m4a.

## The face square in the kit

- The constants live in `sketch.py` (`PIP`, `PIP_CLEAR`). Previews (index.html: snap.sh, layout.py) show
  it as `<video>` clips from build.py; the final render draws it with ffmpeg in `plumbing/assemble.py`
  (same box, rounded border + shadow, same pop in/out). Change both if you change its look.

## Theme (light / dark) in the kit

- `research/theme.txt` (`light` or `dark`; missing = dark, the default) is read by `plumbing/theme.py`. `Sk.done()` runs every
  emitted part, k.css and k.js through `theme.recolor()` (Excalidraw's `invert(93%) hue-rotate(180deg)`
  on each colour value), so scenes and doodles keep using the light palette. Not recoloured: images,
  videos, `k.logo` brand colours (near-black ones fall back to ink), `k.fill('#000')`. Also themed: the
  Shorts page bg (make.py samples it for padding), `fileshot.py`'s editor look, X embeds in `shoot.py`.
  The face square border stays `#1e1e1e` in both. shorts/setup.py copies the long-form theme.txt. setup.sh writes `dark` for a new build and pins
  `light` on an older one (scenes.py, no theme.txt) so it keeps its look.

## When something breaks that SKILL.md and these files don't cover

Only then load `/hyperframes-cli` (CLI and render errors) or `/hyperframes` (the composition contract), and
read only the section you need. Fix generic bugs in `$KIT` (not just in the project copy) and add a line to
Gotchas so the next run inherits the fix.

## Gotchas (already solved; don't re-learn)

- Rings: `k.ring` encloses its whole box (a superellipse through points outside every corner); the old
  flat oval clipped wide boxes. A ring on a phrase inside a paragraph cuts the lines around it whatever its
  shape: use `k.underline_text` with `s.lines()` (shoot.py saves per-line boxes + baseline; re-measure an
  older shot with `shoot.py --boxes-only`). layout.py `ring_cuts_text` reads the screenshot's pixels under
  every ring.
- render.sh's `layout` stage runs layout.py on the whole film before Chrome and stops on every HARD code
  (`layout_codes.py`: overlapping text, rings through text, text under the face square...); qc.py fails
  the cut on the same lines in research/layout.txt. A scene changes without an edit to its code when its
  screenshot arrives or is re-shot (the image's boxes move arrows and labels), so scene-scoped layout runs
  during review are not enough. Fix the scene; `QC_FORCE=1` only for a finding you checked is wrong.

- HyperFrames needs keyframes at most ~1 s apart or face clips freeze. The pipeline encodes `final.mp4`
  with `-g 30`, so setup.sh just copies its video stream. It re-encodes only an older `final.mp4` whose
  keyframes are seconds apart. build.py only puts face
  clips where the face is visible. One long `<video>` hits PLAN_TOO_LARGE (a 2 GB cap that can't be raised
  from the CLI).
- `hyperframes render --start/--end` still extracts all video frames and mixes the whole film's audio.
  Use `render.sh <broll> --test FROM TO` instead: it builds a render.html with only the windows touching
  that span (RENDER_SPAN), so a test costs what its frames cost.
- The face square is a second set of `<video>` clips (ids `pipNN`, track 3, z-index 3) placed only over
  B-roll runs, and animated from the main timeline in index.html (`core.CFG['main_js']`). They play
  `pip.mp4`, a 360x360 crop that setup.sh makes, never `face.mp4`: the renderer extracts video frames at
  the source size, and 1080p frames under every B-roll scene came to 4 GB, twice the PLAN_TOO_LARGE cap.
  This now only matters for previews: render.sh renders render.html, which has no face square and only
  the face footage inside B-roll windows (the paper slide edges).
- Root-level clip times (face clips, scene hosts, face squares) go through `core.clip_span(t0, t1)` and
  `core.media_start(t)`, never a hand-written `"%.3f"`. Edges rounded to ms on their own landed just after their
  frame: back-to-back face clips left one frame no clip covered (a black flash at a window start). HyperFrames also floors the media time, so a media start rounded down
  (621.333 for 621.3333) showed the previous frame: the face inside a window ran a frame behind face.mp4, a
  stutter at the cut. build.py fails with "covered by no clip" if render.html still has an uncovered frame.
- `tools.py check` hides two expected findings (`EXPECTED` in tools.py): `multiple_root_compositions`
  (build.py writes index.html + render.html on purpose; render.sh passes `-c render.html`) and
  `nested_media_start_basis_ambiguous` (`k.video` clips use scene-local `data-start`; verified in the
  packed render).
- qc.py re-checks each face-only freeze against `face.mp4` at the same film time and only notes it
  ("source freeze ... ignored") when the recording itself is frozen there.
