# Colour grading the talking head

The grade made for the "Freelance intro" video (January 2027), which Hassan approved ("I love it"). Most videos are
recorded in the same setup: same two room lights, same angle, same wall and posters. So start from this grade, look at
frames, and tweak only if the footage differs.

## What it fixes

The raw footage is flat and slightly cool. The face is darker than the white and blue posters behind it, so the eye
goes to the posters. The grade does three things:

1. **Lifts the midtones**, where the skin sits, and deepens the blacks a little.
2. **Warms the midtones** and adds a little colour.
3. **Dims the edges and the whites**, so the posters stop competing with the face.

It should look like better lighting, not like a filter. Keep his natural skin tone: don't keep brightening to make the
face "pop". Dim the background instead.

## The grade

ffmpeg filters for a 1920x1080 frame. The conversion to RGB and back is part of it: without the explicit bt709 matrices
the colours can shift.

```text
scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=gbrp,
curves=master='0/0 0.09/0.065 0.3/0.335 0.53/0.585 0.82/0.81 1/0.94',
colorbalance=rm=0.055:gm=0:bm=-0.04:rh=0.02:bh=-0.025,
vibrance=intensity=0.18,
vignette=angle=PI/6,
scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,
setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709
```

| Part | Job | To tweak |
|---|---|---|
| `curves` 0.3 and 0.53 points | Face brightness | Move the second number by 0.01 to 0.02 |
| `curves` 0.09 point | Depth of the blacks | Raise towards 0.09 if the hair loses detail |
| `curves` 0.82 and 1 points | Holds the posters down | Lower if the posters still glare |
| `colorbalance` `rm`, `bm` | Skin warmth | Halve both if the skin looks orange or yellow |
| `vibrance` | Colour | 0.10 is subtle, 0.25 was too much |
| `vignette` angle | Edge dimming | `PI/7` is softer. `PI/4.5` was visibly dark in the corners |

**Keep the vignette centred** (no `x0`/`y0`). ffmpeg paints everything further from the centre than half the frame's
diagonal pure black, so an off-centre vignette puts black wedges in the far corners.

## When to grade: before the B-roll

Grade the face-only `final.mp4` **after** the edit and any straightening or cropping, and **before** `broll_kit/setup.sh`.
Setup copies that file to `broll/assets/video/face.mp4` and cuts the corner square (`pip.mp4`) from it, and `render.sh`
keeps it as `final-face.mp4`, which the Shorts are cut from. So one pass covers the full-screen face, the corner square,
the slide transitions and the Shorts, and the B-roll is never touched.

This is the recommended order. It has not been run end to end yet: the freelance intro was graded after its B-roll was
finished, which was much more work (see "Grading a finished B-roll cut").

## Steps

### 1. Look at frames

Take 4 to 6 single frames across the video, including one where he leans or turns. Compare them with these averages
(R/G/B, 0 to 255) from the freelance intro at 43.3 s:

| Area (x, y, width, height) | Before | After |
|---|---|---|
| Forehead (960,430,90,40) | 139/117/106 | 156/127/108 |
| Cheek (905,600,50,50) | 182/153/139 | 193/161/142 |
| White poster (450,150,200,200) | 216/237/253 | 189/199/208 |
| Wall, left (60,300,200,300) | 181/177/173 | 140/133/127 |
| Hair (1000,200,120,120) | 41/42/49 | 40/36/42 |

The poster and the wall don't move, so they are the best check that the lighting and the phone's exposure match. If
their "before" values are within about 10, use the grade as it is. The face boxes only fit when his head is in that spot,
so move them onto the skin (at 57 s the forehead box lands partly on hair).

If they are further off, correct exposure or white balance first (an extra `curves` or `colorbalance` in front) until
the poster matches, then apply the grade.

### 2. Try it on stills

Save the grade as one line, without line breaks, in `grade.txt`. Then, for each time:

```bash
ffmpeg -v error -y -ss 43.3 -i final.mp4 -filter_complex "[0]split[a][b];[b]$(cat grade.txt)[g];[a][g]hstack" -frames:v 1 compare.png
```

Look at the **whole** frame, corners included. Cropped stills hid the black wedges the first time. Check that the skin
isn't orange, the hair still has curls, and the corners don't look like a filter. Show Hassan the before/after if you
changed the grade.

### 3. Grade the video

```bash
ffmpeg -y -v error -i final.mp4 -vf "$(cat grade.txt)" -c:v libx264 -preset veryfast -crf 15 -g 30 -keyint_min 30 -c:a copy -movflags +faststart graded.mp4
```

`-g 30` matters: `setup.sh` copies the file without re-encoding only when keyframes are at most about 1 s apart.

### 4. Check and swap

- Same frame count as the original, and the same sound (`ffmpeg -i X -map 0:a -c copy -f md5 -` on both).
- A before/after sheet from the finished file, not only from the stills.
- Keep the old file as `final-ungraded.mp4`, then move `graded.mp4` to `final.mp4`.

## Running it on Colab (when the PC is busy)

A plain CPU session is enough.

```bash
colab new -s grade
colab upload -s grade <local file> /content/<name>
colab exec -s grade -f script.py
colab download -s grade /content/graded.mp4 graded.mp4
colab stop -s grade
```

- **Always stop the session** at the end, then confirm with `colab sessions`.
- Split big uploads (`split -b 20M -d`), send four at once with `xargs -P 4`, join them on the VM and compare the
  sha256. 330 MB went up this way without trouble.
- `colab exec` gives up after 30 s without output, but the work carries on. Start long jobs detached
  (`subprocess.Popen(..., start_new_session=True)`), write to a log and read it with short `exec` calls.
- `colab ssh` needs a key in `~/.ssh`, and this PC has none. Use `exec`.
- For anything that uses the kit's `assemble.py`, install a current ffmpeg on the VM, because it uses recent options:
  the `linux64-gpl` build from `github.com/BtbN/FFmpeg-Builds`.
- To stop a job, kill its `ffmpeg` process too and check with `ps`. A leftover one halved the speed of the next job.

## Grading a finished B-roll cut

Only for a video whose B-roll is already done. Don't grade the whole `final.mp4`, because that changes the B-roll colours
too. The face is in three places:

1. **Full-screen stretches** come from `assets/video/face.mp4`: apply the grade.
2. **The corner square** comes from `assets/video/pip.mp4`, a 360x360 centre crop: same grade, but with
   `vignette=angle=0.36302`, so it darkens exactly as that part of the full frame does.
3. **The slides** are the trap. About 0.7 s of face, plus the card sliding over it, is baked into `renders/packed.mp4` at both
   ends of every B-roll window. Left alone, the colour jumps at each transition.

For the slides, build a mask for each frame in the first and last 35 frames of each window: compare the packed frame
with the same frame of `face.mp4`, keep pixels that differ by more than 28 **and** are darker than 60, and take the convex
hull. That is the card. Grade everything outside it with `maskedmerge`. Without the "darker than 60" test the card's soft
shadow counts as card and leaves a thin ungraded strip next to it. This relies on the dark theme: light cards need
another test.

Copy the sound from the old cut (`-c:a copy`). The working scripts are in that video's `broll/research/grade/`
(`assemble_graded.py`, `polys.py` with `fix.py`, `patch2.py`). Video folders get archived and deleted, so copy them out
if you need them. Running `render.sh` again drops a grade made this way.

## Still open

- The freelance intro's `final-face.mp4` is ungraded, so Shorts cut from it would be ungraded too. Grade that file first.
- The grade isn't part of the pipeline yet. If it holds up over a few videos, make it a `phantom` step that runs before the
  B-roll, with the frame check above.
- It has only been used on one video.
