#!/usr/bin/env python3
"""Regenerate compositions/ + index.html + render.html from scenes.py for ONE Short. Run from the Short's broll/:
    python3 scripts/build.py            # everything
    python3 scripts/build.py s07 s12    # rewrite only these scene files (index is always rewritten)
Never hand-edit compositions/ or index.html.

The canvas is 1080x1920. A 'stacked' beat only shows its top 1080x960 (make.py puts the face crop under it),
a 'full' beat shows all of it (the face is hidden). FACE beats render nothing: make.py shows the face there.
Writes research/render-plan.json (beats + SFX/BGM for make.py) and research/canvas.json (layout.py's rules)."""
import json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sketch  # noqa: E402

SPEED = 2.0   # drawing / writing runs this much faster than long-form
sketch.configure(w=1080, h=1920, transition='cut', speed=SPEED, pip=False)

from plumbing import core, theme  # noqa: E402
from plumbing.anchors import read_words  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, '..'))
FPS = 30
SHORT = json.load(open(os.path.join(ROOT, 'research/short.json')))
TOTAL = math.floor(SHORT['total'] * FPS) / FPS
# The film's end as the scenes see it: core.setup takes the total rounded to the ms, so the last scene ends there.
# A render window that ends on it must end on this same value, not on TOTAL: when TOTAL's frame count is 2 mod 3
# (e.g. 1334 frames = 44.4666.. s) round() goes up to 44.467 and the last scene would stick out of its window.
END = round(TOTAL, 3)

# Where things may go, per layout. y ranges leave room for the Shorts top bar (~150 px), the captions
# (stacked: on the seam at y 960; full: centred at 70% = y 1344) and the like/comment rail on the right.
GEOMETRY = {
    'stacked': dict(frame=[0, 0, 1080, 960], safe=[48, 130, 1032, 850],
                    keepouts=[[0, 850, 1080, 960, 'under_captions', 'the caption band on the seam']]),
    'full': dict(frame=[0, 0, 1080, 1920], safe=[60, 150, 1020, 1520],
                 keepouts=[[0, 1250, 1080, 1440, 'under_captions', 'the caption band'],
                           [930, 1000, 1080, 1920, 'under_ui', "the platform's like/comment buttons"]]),
}
MIN_TEXT = 48              # px on the 1080-wide canvas
MIN_SCENE, MAX_SCENE = 1.2, 4.5   # beat length, seconds (tools.py share flags others)
SHARE = (60, 80)                  # target B-roll %, stacked + full (tools.py share warns outside it)
LATE = 0.4                        # layout.py: an element starting this close to its beat's end is late

core.setup(
    root=ROOT, total=END, fps=FPS, width=sketch.W, height=sketch.H,
    transcript='research/words.txt',
    voice='assets/audio/voice.m4a',
    bgm='assets/audio/bgm.m4a', bgm_volume=0.072, bgm_fade_in=0.4,
    peaks='research/sfx-peaks.json',
    bg=theme.color('#fff'),   # make.py pads stacked beats with the canvas colour it samples
    css=sketch.FONT_CSS,
    js=sketch.SK_JS,
)

import scenes  # noqa: E402

if not os.path.exists(os.path.join(ROOT, 'research/storyboard.md')):
    raise SystemExit('research/storyboard.md is missing: write the beat board there first (skill step 3)')
board = scenes.board()
for t, fn, kw in board:
    if fn is not None and kw.get('layout', 'stacked') not in GEOMETRY:
        raise SystemExit('%s: layout must be stacked or full, not %r' % (fn.__name__, kw.get('layout')))
for (ta, fa, _), (tb, fb, _) in zip(board, board[1:]):
    if tb <= ta:
        raise SystemExit('board(): %s at %.2f s does not come after %s at %.2f s. A phrase probably matched an '
                         'earlier sentence: use T(phrase, after=...) (tools.py anchors lists them)'
                         % (getattr(fb, '__name__', 'F'), tb, getattr(fa, '__name__', 'F'), ta))


def hook_end():
    """End of the hook in Short time: make.py's hook_end (its last word, even for a multi-sentence hook that opens
    the body); for an older meta.json, the moved hook segment, else the first sentence."""
    if SHORT.get('hook_end') is not None:
        return SHORT['hook_end']
    if SHORT.get('hook') and len(SHORT['segments']) > 1:
        a, z = SHORT['segments'][0]
        return z - a
    for a, b, w in read_words(os.path.join(ROOT, 'research/words.txt')):
        if w.rstrip('"\')').endswith(('.', '?', '!')):
            return b
    return 3.0


# The hook always shows the face (face or stacked beats): a full-screen opening reads as faceless AI content.
HOOK_END = hook_end()
for i, (t, fn, kw) in enumerate(board):
    if fn is not None and kw.get('layout') == 'full' and t < HOOK_END - 0.05:
        raise SystemExit('%s at %.2fs is full-screen inside the hook (0-%.2fs): the hook must show the face, '
                         'make it stacked or a face beat' % (fn.__name__, t, HOOK_END))
scenes.register()
core.build(only=set(sys.argv[1:]) or None)

# beats for make.py, in Short time: [start, end, 'face' | 'stacked' | 'broll'] (make.py's name for full-screen)
beats = []
for i, (t, fn, kw) in enumerate(board):
    t1 = board[i + 1][0] if i + 1 < len(board) else TOTAL
    kind = 'face' if fn is None else ('broll' if kw.get('layout', 'stacked') == 'full' else 'stacked')
    if beats and beats[-1][2] == kind:
        beats[-1][1] = round(t1, 3)
    else:
        beats.append([round(t, 3), round(t1, 3), kind])

# render.html: only the stacked / full-screen beats, scenes only, no audio. Face beats are never read by make.py,
# so Chrome doesn't draw them. Each window is a run of such beats plus PAD_BLANK of blank paper either side (make.py
# folds a face piece shorter than 0.5 s into its neighbour, which then shows that blank), on the frame grid, packed
# back to back: window [a, z, o] = Short time a..z sits at o in renders/broll.mp4. Same sampling as a whole-Short
# render: a frame's scene time is the same, only the file offset moves. make.py maps through plan['windows'].
PAD_BLANK = 0.6
exact, packed, packed_total = core.pack_windows(beats, PAD_BLANK)
core.write_packed('render.html', exact, '', max(packed_total, 1.0 / FPS))
json.dump(dict(fps=FPS, total=round(TOTAL, 3), segments=SHORT['segments'], beats=beats, windows=packed,
               packed_total=round(packed_total, 3), audio=core.audio_events()),
          open(os.path.join(ROOT, 'research/render-plan.json'), 'w'), indent=1)

# layout.py rules per scene
rows = [l.split() for l in open(os.path.join(ROOT, 'scene-list.txt')) if l.strip()]
json.dump(dict(w=1080, h=1920, min_text=MIN_TEXT, min_scene=MIN_SCENE, max_scene=MAX_SCENE, share=SHARE, late=LATE,
               default=GEOMETRY['stacked'],
               scenes={r[0]: GEOMETRY['full' if 'full' in r[3:] else 'stacked'] for r in rows if r[2] != 'FACE'}),
          open(os.path.join(ROOT, 'research/canvas.json'), 'w'), indent=1)
share = {k: sum(z - a for a, z, kk in beats if kk == k) for k in ('face', 'stacked', 'broll')}
print('%d beats in %d layout runs: face %.1fs, stacked %.1fs, full %.1fs (b-roll %.0f%%)'
      % (len(board), len(beats), share['face'], share['stacked'], share['broll'], 100 * (share['stacked'] + share['broll']) / TOTAL))
