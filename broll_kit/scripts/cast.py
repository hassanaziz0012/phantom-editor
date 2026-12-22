"""The cast: two recurring characters who act. `bot` = the AI agent (same robot as D.robot), `me` = Hassan in his cap.

    b = cast.bot(k, 'rb', 720, 620, s=1.0, mood='calm', t=t0, enter='walk')
    b.mood('sneaky', t1); b.walk(900, t2, d=1.2); b.hop(t3); b.shake(t4); b.look(-1, t5)
(cx, cy) = hip line, like D.robot: the character spans about cy-220*s .. cy+40*s. Times are absolute.
Moods: calm happy smug sneaky shock panic sleep sad strain. One mood change per beat, on the word that causes it.
"""
import math

from plumbing.core import sfx
from plumbing import theme
from sketch import INK, CLAUDE, CLAUDE_BG, est_w

MOODS = ('calm', 'happy', 'smug', 'sneaky', 'shock', 'panic', 'sleep', 'sad', 'strain')
ARMS = {  # hand positions (left, right) relative to the shoulders, in units before scale
    'calm': ((-34, 46), (34, 46)), 'happy': ((-46, -44), (46, -44)), 'smug': ((-40, 30), (12, 30)),
    'sneaky': ((-14, 6), (44, -8)), 'shock': ((-52, -20), (52, -20)), 'panic': ((-30, -78), (30, -78)),
    'sleep': ((-22, 56), (22, 56)), 'sad': ((-24, 56), (24, 56)), 'strain': ((-46, -66), (46, -66))}


class Actor:
    def __init__(self, k, sid, cx, cy, s, ink):
        self.k, self.sid, self.x0, self.x, self.cy, self.s, self.ink = k, sid, cx, cx, cy, s, ink
        self.cur, self.face, self._y = None, 1, 0
        self.used = {}

    def _p(self, d, sw=3, fill='none', stroke=None):
        return '<path d="%s" fill="%s" stroke="%s" stroke-width="%.1f" stroke-linecap="round" stroke-linejoin="round"/>' % (d, fill, stroke or self.ink, sw * max(0.8, self.s ** 0.5))

    def _pt(self, x, y):
        return '%.1f %.1f' % (self.x0 + x * self.s, self.cy + y * self.s)

    def _dot(self, x, y, r, fill=None, stroke='none', sw=0):
        return '<ellipse cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f" fill="%s" stroke="%s" stroke-width="%.1f"/>' % (
            self.x0 + x * self.s, self.cy + y * self.s, r * self.s, r * self.s, fill or self.ink, stroke, sw)

    def eyes(self, m, ex, ey, my):
        """Eyes at (+-ex, ey) and a mouth at my."""
        P, D, p = self._p, self._dot, self._pt
        W = self.eye_white
        o = ''
        if m in ('calm', 'happy', 'sad', 'strain', 'smug'):
            if m == 'happy':
                o += ''.join(P('M%s Q%s %s' % (p(q * ex - 9, ey + 4), p(q * ex, ey - 10), p(q * ex + 9, ey + 4)), 3.4) for q in (-1, 1))
            elif m == 'strain':
                o += P('M%s L%s L%s' % (p(-ex - 9, ey - 8), p(-ex + 8, ey), p(-ex - 9, ey + 8)), 3.4) + P('M%s L%s L%s' % (p(ex + 9, ey - 8), p(ex - 8, ey), p(ex + 9, ey + 8)), 3.4)
            elif m == 'smug':
                o += ''.join(D(q * ex + 3, ey + 2, 6.5) + P('M%s L%s' % (p(q * ex - 11, ey - 6), p(q * ex + 11, ey - 6)), 3.6) for q in (-1, 1))
            else:
                o += D(-ex, ey, 8) + D(ex, ey, 8)
            if m == 'sad':
                o += P('M%s L%s' % (p(-ex - 10, ey - 12), p(-ex + 8, ey - 18)), 3) + P('M%s L%s' % (p(ex + 10, ey - 12), p(ex - 8, ey - 18)), 3)
        elif m == 'sneaky':
            o += ''.join(D(q * ex + 5, ey, 6) for q in (-1, 1))
            o += P('M%s L%s' % (p(-ex - 13, ey - 15), p(-ex + 11, ey - 5)), 4.2) + P('M%s L%s' % (p(ex + 13, ey - 15), p(ex - 11, ey - 5)), 4.2)
        elif m == 'sleep':
            o += ''.join(P('M%s Q%s %s' % (p(q * ex - 9, ey), p(q * ex, ey + 9), p(q * ex + 9, ey)), 3.4) for q in (-1, 1))
        else:   # shock, panic
            o += ''.join(D(q * ex, ey, 13, W, self.ink, 3) + D(q * ex, ey, 4) for q in (-1, 1))
        mouths = {'calm': 'M%s L%s' % (p(-13, my), p(13, my)), 'happy': 'M%s Q%s %s' % (p(-16, my - 4), p(0, my + 15), p(16, my - 4)),
                  'smug': 'M%s Q%s %s' % (p(-10, my + 2), p(8, my + 6), p(18, my - 7)), 'sneaky': 'M%s Q%s %s' % (p(-16, my - 3), p(2, my + 11), p(18, my - 6)),
                  'sad': 'M%s Q%s %s' % (p(-13, my + 5), p(0, my - 8), p(13, my + 5)),
                  'panic': 'M%s L%s L%s L%s L%s' % (p(-16, my), p(-8, my - 6), p(0, my + 3), p(8, my - 6), p(16, my)),
                  'strain': 'M%s L%s M%s L%s M%s L%s' % (p(-15, my), p(15, my), p(-5, my - 5), p(-5, my + 5), p(6, my - 5), p(6, my + 5))}
        if m in mouths:
            o += P(mouths[m], 3.2)
        elif m == 'shock':
            o += D(0, my + 1, 8)
        elif m == 'sleep':
            o += D(0, my + 1, 4.5)
        return o

    def _emit(self, body, moods, legs, t, enter, first):
        """body: static svg; legs: (left, right) svgs with their hip x; moods are drawn hidden and switched."""
        k, S = self.k, '@@-' + self.sid
        faces = ''.join('<g id="%s-%s" opacity="%d">%s</g>' % (S, m, m == first, self._face(m)) for m in moods)
        lg = ''.join('<g id="%s-l%d">%s</g>' % (S, i, g) for i, g in enumerate(legs))
        svg = ('<svg id="%s" class="sv" viewBox="0 0 %d %d" data-k="cast"><g id="%s-m" data-an="1"><g id="%s-b" data-an="1">'
               '%s%s%s</g></g></svg>') % (S, 1920, 1080, S, S, lg, body, faces)
        self.idx = len(k.parts)
        k.keep.add(self.idx)        # characters carry their final colours in both themes
        k.parts.append(svg)
        k.when[self.sid] = t
        self.cur = first
        o = '%.1f %.1f' % (self.x0, self.cy + 40 * self.s)
        if t is not None:
            lt = k.L(t)
            if enter == 'walk':
                k.js("tl.fromTo('#%s',{opacity:0},{opacity:1,duration:0.12},%.3f);" % (S, lt))
                self.x = self.x0 - 330 * self.s
                self.walk(self.x0, t, 0.9)
            elif enter == 'rise':     # peeks up from below (behind something drawn after it)
                k.js("tl.fromTo('#%s-m',{y:%.0f},{y:0,duration:0.5,ease:'back.out(1.5)'},%.3f);" % (S, 230 * self.s, lt))
            elif enter == 'fall':
                k.js("tl.fromTo('#%s-m',{y:-900},{y:0,duration:0.34,ease:'power2.in'},%.3f);" % (S, lt - 0.34 if lt > 0.36 else lt))
            else:
                k.js("tl.fromTo('#%s',{opacity:0},{opacity:1,duration:0.1},%.3f);tl.fromTo('#%s-b',{scale:0.5,svgOrigin:'%s'},{scale:1,svgOrigin:'%s',duration:0.45,ease:'back.out(1.9)'},%.3f);"
                     % (S, lt, S, o, o, lt))
        return self

    # -- acting
    def mood(self, m, t, hop=True):
        """Switch expression and arms at t (with a small squash so the eye catches it)."""
        S = '@@-' + self.sid
        if m not in self.moods:
            raise ValueError('%s: list mood %r in moods=(...)' % (self.sid, m))
        lt = self.k.L(t)
        self.k.js("tl.set('#%s-%s',{opacity:0},%.3f);tl.set('#%s-%s',{opacity:1},%.3f);" % (S, self.cur, lt, S, m, lt))
        self.cur = m
        if hop:
            o = '%.1f %.1f' % (self.x0, self.cy + 40 * self.s)
            self.k.js("tl.fromTo('#%s-b',{scaleY:1,svgOrigin:'%s'},{scaleY:0.88,svgOrigin:'%s',duration:0.07,ease:'power2.out',immediateRender:false},%.3f);"
                      "tl.fromTo('#%s-b',{scaleY:0.88,svgOrigin:'%s'},{scaleY:1,svgOrigin:'%s',duration:0.32,ease:'back.out(3)',immediateRender:false},%.3f);" % (S, o, o, lt, S, o, o, lt + 0.07))
        return self

    def walk(self, x, t, d=1.0):
        """Walk so the character's centre ends at canvas x."""
        S, a, z, lt = '@@-' + self.sid, self.x - self.x0, x - self.x0, self.k.L(t)
        steps = max(2, round(d / 0.2))
        self.k.js("tl.fromTo('#%s-m',{x:%.1f},{x:%.1f,duration:%.2f,ease:'none',immediateRender:%s},%.3f);"
                  % (S, a, z, d, 'true' if self.x == self.x0 - 330 * self.s else 'false', lt))
        q = d / steps
        for i in range(steps):
            g = 1 if i % 2 == 0 else -1
            p0, p1 = (0 if i == 0 else -g * 24), (0 if i == steps - 1 else g * 24)
            for j, sg in ((0, 1), (1, -1)):
                hip = '%.1f %.1f' % (self.x0 + (-1 if j == 0 else 1) * self.hip * self.s, self.cy)
                self.k.js("tl.fromTo('#%s-l%d',{rotation:%.0f,svgOrigin:'%s'},{rotation:%.0f,svgOrigin:'%s',duration:%.3f,ease:'sine.inOut',immediateRender:false},%.3f);"
                          % (S, j, p0 * sg, hip, p1 * sg, hip, q, lt + i * q))
            self.k.js("tl.fromTo('#%s-b',{y:0},{y:%.1f,duration:%.3f,ease:'sine.out',immediateRender:false},%.3f);tl.fromTo('#%s-b',{y:%.1f},{y:0,duration:%.3f,ease:'sine.in',immediateRender:false},%.3f);"
                      % (S, -7 * self.s, q / 2, lt + i * q, S, -7 * self.s, q / 2, lt + i * q + q / 2))
            if i % 2 == 0:
                sfx('click-soft', t + i * q + q, 0.1)
        self.x = x
        return self

    def hop(self, t, h=46, n=1):
        S, lt = '@@-' + self.sid, self.k.L(t)
        for i in range(n):
            a = lt + i * 0.36
            self.k.js("tl.fromTo('#%s-b',{y:0},{y:%.1f,duration:0.16,ease:'power2.out',immediateRender:false},%.3f);tl.fromTo('#%s-b',{y:%.1f},{y:0,duration:0.17,ease:'power2.in',immediateRender:false},%.3f);"
                      % (S, -h * self.s, a, S, -h * self.s, a + 0.16))
        return self

    def shake(self, t, d=0.6, amp=6):
        S, lt = '@@-' + self.sid, self.k.L(t)
        n = max(2, round(d / 0.06))
        prev = 0
        for i in range(n):
            x = 0 if i == n - 1 else amp * self.s * (1 if i % 2 == 0 else -1)
            self.k.js("tl.fromTo('#%s-b',{x:%.1f},{x:%.1f,duration:0.06,ease:'none',immediateRender:false},%.3f);" % (S, prev, x, lt + i * 0.06))
            prev = x
        return self

    def squash(self, t, to=0.8, d=0.12):
        """Gets heavier: stays squashed at `to` of its height (chain with rising weight)."""
        S, o, a = '@@-' + self.sid, '%.1f %.1f' % (self.x0, self.cy + 40 * self.s), getattr(self, '_sq', 1.0)
        self.k.js("tl.fromTo('#%s-b',{scaleY:%.2f,scaleX:%.2f,svgOrigin:'%s'},{scaleY:%.2f,scaleX:%.2f,svgOrigin:'%s',duration:%.2f,ease:'power3.out',immediateRender:false},%.3f);"
                  % (S, a, 1 + (1 - a) * 0.5, o, to, 1 + (1 - to) * 0.5, o, d, self.k.L(t)))
        self._sq = to
        return self

    def sweat(self, t, side=1, n=2, y=-170):
        """Drops fly off the head."""
        for i in range(n):
            x, yy = self.x0 + side * (70 + 16 * i) * self.s, self.cy + (y + 34 * i) * self.s
            r = 9 * self.s
            sid = '%s-sw%d%d' % (self.sid, int(t * 10) % 1000, i)
            self.k.keep.add(len(self.k.parts))
            self.k.parts.append('<svg id="@@-%s" class="sv" viewBox="0 0 1920 1080" data-k="cast"><path data-an="1" d="M%.1f %.1f q%.1f %.1f 0 %.1f q%.1f %.1f 0 %.1f z" fill="#74c0fc" stroke="%s" stroke-width="2.5"/></svg>'
                                % (sid, x, yy - r, r * 1.3, r * 1.6, r * 2.2, -r * 1.3, -r * 0.6, -r * 2.2, self.ink))
            a = self.k.L(t) + i * 0.12
            self.k.js("tl.fromTo('#@@-%s',{opacity:0,x:0,y:0},{opacity:1,x:%d,y:-14,duration:0.18,ease:'power2.out'},%.3f);tl.to('#@@-%s',{opacity:0,x:%d,y:40,duration:0.5,ease:'power1.in'},%.3f);"
                      % (sid, side * 14, a, sid, side * 26, a + 0.22))
        return self

    def zzz(self, t, n=3):
        for i in range(n):
            self.k.text('%s-z%d%d' % (self.sid, int(t * 10) % 1000, i), self.x0 + (50 + 34 * i) * self.s, self.cy - (225 + 40 * i) * self.s, 'z', int((44 + 12 * i) * max(1, self.s)), t=t + i * 0.35, anim='pop')
        return self


class _Bot(Actor):
    hip, eye_white = 24, '#ffffff'

    def __init__(self, k, sid, cx, cy, s=1.0, mood='calm', moods=None, t=None, enter='pop'):
        super().__init__(k, sid, cx, cy, s, theme.color(INK))
        self.moods = tuple(dict.fromkeys((mood,) + tuple(moods or MOODS)))
        k_, c = k, theme.color
        ink, bg, dot = c(INK), c(CLAUDE_BG), c(CLAUDE)
        X, Y = lambda v: cx + v * s, lambda v: cy + v * s
        g = k_.g('line', [X(0), Y(-205), X(0), Y(-178)], stroke=ink, sw=3)
        g += k_.g('ellipse', [X(0), Y(-212), 16 * s, 16 * s], stroke=ink, sw=2.4, fill=dot, fs='solid')
        g += k_.g('rectangle', [X(-48), Y(-92), 96 * s, 92 * s], stroke=ink, sw=3, fill=bg, fs='hachure')
        g += k_.g('rectangle', [X(-58), Y(-178), 116 * s, 80 * s], stroke=ink, sw=3, fill=bg, fs='solid')
        self.eye_white = '#ffffff' if not theme.DARK else '#121212'
        legs = [self._p('M%s L%s L%s' % (self._pt(q * 24, 0), self._pt(q * 24, 34), self._pt(q * 24 + 10, 34)), 3.2) for q in (-1, 1)]
        self._emit(g, self.moods, legs, t, enter, mood)

    def _face(self, m):
        a = ''
        for q, (hx, hy) in zip((-1, 1), ARMS[m]):
            a += self._p('M%s Q%s %s' % (self._pt(q * 48, -76), self._pt(q * 48 + hx * 0.75, -76 + hy * 0.3), self._pt(q * 48 + hx, -76 + hy)), 3.2)
        return a + self.eyes(m, 24, -142, -114)


class _Me(Actor):
    hip, eye_white = 16, '#ffffff'

    def __init__(self, k, sid, cx, cy, s=1.0, mood='calm', moods=None, t=None, enter='pop'):
        super().__init__(k, sid, cx, cy, s, theme.color(INK))
        self.moods = tuple(dict.fromkeys((mood,) + tuple(moods or MOODS)))
        self.line = '#1e1e1e'
        X, Y, p = (lambda v: cx + v * s), (lambda v: cy + v * s), self._pt
        ink = self.ink
        hair, skin, cap, jacket = '#2b2320', '#c68a5e', '#f1ead8', '#cdb892'
        g = self._p('M%s L%s Q%s %s L%s Z' % (p(-34, 0), p(-40, -78), p(0, -100), p(40, -78), p(34, 0)), 3, jacket)      # jacket
        g += self._p('M%s L%s L%s' % (p(-15, -89), p(0, -62), p(15, -89)), 2.6)                                         # collar
        g += ''.join(self._dot(x, y, r, hair, ink, 2) for x, y, r in ((-45, -152, 15), (45, -152, 15), (-47, -134, 11), (47, -134, 11)))
        g += '<ellipse cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f" fill="%s" stroke="%s" stroke-width="3"/>' % (X(0), Y(-138), 46 * s, 45 * s, skin, ink)
        g += ''.join(self._dot(x, -166, 10, hair) for x in (-30, -14, 2, 18, 32))
        g += self._p('M%s C%s %s %s Q%s %s Z' % (p(-50, -164), p(-46, -218), p(46, -218), p(50, -164), p(0, -180), p(-50, -164)), 3, cap)
        g += self._p('M%s Q%s %s Q%s %s' % (p(20, -172), p(76, -178), p(84, -158), p(52, -160), p(20, -172)), 3, cap)     # brim
        legs = [self._p('M%s L%s L%s' % (p(q * 16, 0), p(q * 16, 36), p(q * 16 + 12, 36)), 3.2) for q in (-1, 1)]
        self._emit(g, self.moods, legs, t, enter, mood)

    def _face(self, m):
        a = ''
        for q, (hx, hy) in zip((-1, 1), ARMS[m]):
            a += self._p('M%s Q%s %s' % (self._pt(q * 40, -72), self._pt(q * 40 + hx * 0.8, -72 + hy * 0.3), self._pt(q * 40 + hx, -72 + hy)), 3.4)
        keep, self.ink = self.ink, self.line       # dark features on skin, in both themes
        f = self.eyes(m, 17, -140, -114)
        self.ink = keep
        return a + f


def bot(k, sid, cx, cy, s=1.0, mood='calm', moods=None, t=None, enter='pop'):
    """The AI robot, able to act. enter: walk | pop | rise | fall. moods=(...) limits the expressions drawn."""
    return _Bot(k, sid, cx, cy, s, mood, moods, t, enter)


def me(k, sid, cx, cy, s=1.0, mood='calm', moods=None, t=None, enter='pop'):
    """Hassan: curly hair, cream cap, beige jacket. Same moods and moves as bot()."""
    return _Me(k, sid, cx, cy, s, mood, moods, t, enter)


def domino(k, sid, x, ground, w, h, label, stroke=INK, fill='#fff', color=None, size=40):
    """A standing domino with its label written up its face; bottom-left at (x, ground). Falls with topple().
    A label too long for the domino is set smaller."""
    size = min(size, int(size * (h - 48) / max(1.0, est_w(label, size) * 1.12)))
    c = theme.color
    g = k.g('rectangle', [x, ground - h, w, h], stroke=c(stroke), fill=c(fill), fs='solid', sw=3)
    tx, ty = x + w / 2 + size * 0.33, ground - 26
    g += ('<text transform="translate(%.1f %.1f) rotate(-90)" font-family="Excali" font-size="%d" fill="%s">%s</text>'
          % (tx, ty, size, c(color or stroke), label))
    k.keep.add(len(k.parts))
    k.parts.append('<svg id="@@-%s" class="sv" viewBox="0 0 1920 1080" data-k="cast"><g id="@@-%s-r" data-an="1">%s</g></svg>' % (sid, sid, g))
    k.when[sid] = None
    return dict(sid=sid, x=x, w=w, h=h, ground=ground, rot=0.0)


def tilt(k, dom, deg, t, d=0.4, ease='power2.in'):
    """Rotate a domino about its bottom-right corner to `deg` (chain in time order)."""
    o = '%.1f %.1f' % (dom['x'] + dom['w'], dom['ground'])
    k.js("tl.fromTo('#@@-%s-r',{rotation:%.1f,svgOrigin:'%s'},{rotation:%.1f,svgOrigin:'%s',duration:%.3f,ease:'%s',immediateRender:false},%.3f);"
         % (dom['sid'], dom['rot'], o, deg, o, d, ease, k.L(t)))
    dom['rot'] = deg


def rest_angle(dom, gap):
    """Angle at which a fallen domino leans on the next fallen one, `gap` px between their left edges."""
    return round(90 - math.degrees(math.asin(min(1.0, dom['w'] / gap))) * 0.97, 1)


def topple(k, doms, t, gap=0.30, d=0.36, hit=26):
    """The whole row falls, one domino every `gap` s from `t` on (evenly spaced, closer than their height); the last
    lands flat with a hit and a big jolt. Returns when it lands."""
    r = rest_angle(doms[0], doms[1]['x'] - doms[0]['x'])
    for i, dom in enumerate(doms):
        a = t + gap * i
        sfx('pop-low', a + d * 0.62, 0.3)
        if i < len(doms) - 1:
            tilt(k, dom, 24, a, d * 0.62)
            tilt(k, dom, r, a + d * 0.62, d * 0.9, 'power1.in')
            k.jolt(a + 0.26, 6 + 2 * i, 3)
        else:
            tilt(k, dom, 90, a, d * 1.5)
    end = t + gap * (len(doms) - 1) + d * 1.5
    k.jolt(end, hit)
    sfx('impact-bass-1', end, 0.34)
    return end


def load(k, who, items, w=400, size=52):
    """Boxes fall on a character's head and pile up; each one squashes it further. items = [(sid, label, t, stroke,
    fill), ...] in time order; the last is the big one (wider, taller). Set moods yourself; needs `who` standing still."""
    y, dy, ids, n = who.cy - 224 * who.s, 0, [], len(items)
    for i, (sid, label, t, stroke, fill) in enumerate(items):
        big = i == n - 1 and n > 1
        h, bw = (170, w * 1.6) if big else (100, w)
        y -= h
        k.box(sid, who.x - bw / 2, y, bw, h - 4, label, size * 1.7 if big else size, stroke=stroke, fill=fill, fs='solid', sw=3.4)
        lt, nd = k.L(t), dy + (46 if big else 12 + 2 * i)
        k.js("tl.set('#@@-%s',{y:-1100},0);tl.fromTo('#@@-%s',{y:-1100},{y:%d,duration:0.32,ease:'power2.in',"
             "immediateRender:false},%.3f);" % (sid, sid, dy, lt - 0.32))
        ids.append(sid)
        for s_ in ids:      # what already lies there sinks under the new weight
            k.js("tl.fromTo('#@@-%s',{y:%d},{y:%d,duration:0.12,ease:'power3.out',immediateRender:false},%.3f);" % (s_, dy, nd, lt))
        who.squash(t, 0.62 if big else max(0.76, 0.95 - 0.065 * i))
        who.sweat(t + 0.2, side=(-1) ** i)
        sfx('impact-bass-1', t, min(0.34, 0.2 + 0.04 * i))
        k.jolt(t, min(26, 8 + 6 * i))
        dy = nd
    return ids
