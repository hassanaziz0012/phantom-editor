"""THIS SHORT's beat board + scenes. The only file you write per Short (plus, rarely, a new doodle).

Contract:
  * board() returns [(start_seconds, scene_fn or F, kwargs)] in time order, in SHORT time (0 = first frame).
    F (= None) is a face beat: make.py shows the face full screen there. A beat lasts until the next entry.
  * kwargs {'layout': 'stacked'} (default): only the TOP 1080x960 is shown, the face is under it.
    {'layout': 'full'}: all of 1080x1920 is shown and the face is hidden.
  * Times: T('phrase') (first match in the Short) or, inside scenes, at(c, 'phrase') / A(c, 'phrase').
  * Every element id passed to k.* must be unique within the scene.
Delete the EXAMPLE scenes below once you have written your own.
"""
from plumbing.core import S, T, sfx
from sketch import (Sk, esc, est_w, INK, GREY, LGREY, FAINT, RED, RED_BG, GREEN, GREEN_BG, BLUE, BLUE_BG, ORANGE,
                    YEL_BG, VIOLET, VIO_BG, CLAUDE, CLAUDE_BG)
import doodles as D
import punch as P

F = None


def A(c, phrase, end=False, back=0.3):
    """Anchor searched from just before this scene's start (phrases repeat)."""
    return T(phrase, after=c.t0 - back, end=end)


def at(c, phrase, off=0.0, lo=0.08):
    """A(c, phrase) + off, but never before `lo` s into the beat. Use it for element times."""
    return max(A(c, phrase) + off, c.t0 + lo)


def K(c, kw, name):
    return Sk(c, name, kw.get('prev_face', False), kw.get('next_face', False), layout=kw.get('layout', 'stacked'))


# ================================================================ EXAMPLE scenes (delete)
def s_example_stacked(c, **kw):        # visible area: x 48-1032, y 130-850
    k = K(c, kw, 'example_stacked')
    P.slam(k, 'n', 540, 260, '166,000', 210, t=c.t0 + 0.1, color=RED)
    k.text('l', 540, 560, 'neurons', 90, t=at(c, 'neurons'), align='c')
    return k.done()


def s_example_full(c, **kw):           # visible area: x 60-1020, y 150-1520, minus captions y 1250-1440
    k = K(c, kw, 'example_full')
    s = k.shot('sh', 'assets/img/example.png', 90, 260, w=900, t=c.t0 + 0.05)
    k.ring('r', *s.r('Some text'), t=at(c, 'phrase'))
    P.push(k, at(c, 'phrase', 0.3), s.r('Some text'), z=1.8)
    return k.done()


# ================================================================ beat board
def board():
    return [
        (0.0, F, {}),
        # (T('first visual phrase'), s_example_stacked, {}),
        # (T('a full-screen phrase'), s_example_full, {'layout': 'full'}),
        # (T('back to face phrase'), F, {}),
    ]


def register():
    b = board()
    for i, (t, fn, kw) in enumerate(b):
        if fn is None:
            S(t, None)
            continue
        prev_face = i == 0 or b[i - 1][1] is None
        next_face = i + 1 >= len(b) or b[i + 1][1] is None
        S(t, fn, prev_face=prev_face, next_face=next_face, **kw)
