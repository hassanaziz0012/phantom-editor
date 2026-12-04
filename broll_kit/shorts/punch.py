"""Shorts motion helpers: fast, hit-on-the-word moves for 1080x1920 beats. Times are ABSOLUTE (T()/at() values).

    P.slam(k, 'n', 540, 300, '166,000', 220, t=at(c, 'hundred'), color=RED)   # big text slams in + bass hit
    P.push(k, t=at(c, 'brain'), box=s.r('Neurons'), z=1.8)                     # camera zooms onto a detail
    P.push(k, t=at(c, 'flies'), box=None)                                      # ...and back out
"""
from plumbing.core import sfx
import sketch as sk

REGION = {'stacked': (540, 480), 'full': (540, 960)}   # centre of what the viewer sees


def slam(k, sid, x, y, text, size, t, color='#1e1e1e', align='c', w=None, hit='impact-bass-1', vol=0.22):
    """Text that lands with a scale-down slam (0.24 s) and an SFX hit. x, y as k.text (align c: x = centre, y = top).
    Its box: ~1.26 * size tall per line (y to y + 1.26*size) and est_w(text, size) wide. Check that box against
    the canvas bands before picking size: a 300 px slam at y 1000 already reaches the caption band (y 1250)."""
    k.text(sid, x, y, text, size, t=None, color=color, align=align, w=w)
    k.js("SLAM('#@@-%s',%.3f);" % (sid, k.L(t)))
    if hit:
        sfx(hit, t + 0.04, vol)
    return sid


def push(k, t, box, z=1.7, d=0.45):
    """Zoom the whole scene so `box` (x, y, w, h canvas px) sits in the middle of the visible area at scale z.
    box=None zooms back out to the full view. Chain pushes in time order within one scene."""
    rx, ry = REGION.get(k.layout or 'stacked', REGION['stacked'])
    if box is None:
        end = (1.0, 0.0, 0.0)
    else:
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        w, h = sk.W, sk.H   # keep the paper covering the whole canvas (no edge sliding into view)
        end = (z, min(0.0, max(w - w * z, rx - cx * z)), min(0.0, max(h - h * z, ry - cy * z)))
    start = getattr(k, '_push', (1.0, 0.0, 0.0))
    k.js("tl.fromTo('#@@-paper',{scale:%.3f,x:%.1f,y:%.1f,transformOrigin:'0 0'},{scale:%.3f,x:%.1f,y:%.1f,"
         "transformOrigin:'0 0',duration:%.3f,ease:'expo.inOut'},%.3f);" % (start + end + (d, k.L(t))))
    k._push = end
    sfx('whoosh-short', t + d * 0.5, 0.12)
