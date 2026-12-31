"""Excalidraw-style sketch kit for this video's B-roll scenes.

Shapes come from rough.js (scripts/node/rough_server.js, seeded, so builds are repeatable) and are
drawn on with stroke-dash animation; hachure fills fade in behind the outline. Text is Excalifont.

Every B-roll scene is a sheet of "paper" over the face footage:
  face -> B : the sheet slides in from the right        (whoosh)
  B -> face : the sheet slides out to the left          (low whoosh)
  B -> B    : the camera pans right along the whiteboard (short whoosh)

Unless a scene's board() entry has face=False, the user's face sits in a rounded square at the bottom
right (PIP, drawn by build.py over the scene), so the scene keeps that corner empty.

Usage inside a scene function (see scenes.md, or `tools.py api`):
    k = Sk(c, 'name', kw['prev_face'], kw['next_face'], tag=(3, 'Topic label'), face=kw.get('face', True))
    k.rect('box', x, y, w, h, t=T('word'), fill=BLUE_BG)
    k.text('lbl', x, y, 'hello', 48, t=T('hello'))
    return k.done()
All times passed to Sk are ABSOLUTE seconds (T(...) values); None means "already there".
"""
import json, os, re, subprocess, sys, math, html as _html

from plumbing.core import sfx, path as root_path
from plumbing import theme

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- palette (Excalidraw light)
# Always write scenes in these light colours. research/theme.txt = dark remaps every colour the kit emits
# (plumbing/theme.py, Excalidraw's own dark mode), so scene code is the same for both themes.
INK, GREY, LGREY, FAINT = '#1e1e1e', '#868e96', '#ced4da', '#e9ecef'
RED, RED_BG = '#e03131', '#ffc9c9'
GREEN, GREEN_BG = '#2f9e44', '#b2f2bb'
BLUE, BLUE_BG = '#1971c2', '#a5d8ff'
ORANGE, YEL_BG = '#f08c00', '#ffec99'
VIOLET, VIO_BG = '#6741d9', '#d0bfff'
CLAUDE, CLAUDE_BG = '#d97757', '#f9dccf'
PAPER = '#ffffff'

W, H = 1920, 1080

# Face picture-in-picture: build.py puts the user's face in a rounded square at the bottom right of every
# B-roll scene, unless its board() entry has face=False. Scenes that show it keep their content out of
# the corner x > PIP_CLEAR[0] and y > PIP_CLEAR[1] (layout.py reports anything there as under_face).
PIP = (1512, 672, 360, 360)          # x, y, w, h of the face square on the 1920x1080 canvas
PIP_CLEAR = (1480, 640)              # PIP plus a 32 px gap

# Canvas and pacing. Long-form uses these defaults; a Shorts build calls configure() before importing scenes.
#   w, h        canvas size
#   transition  'paper': paper slides in/out from the face, camera pans between scenes (long-form)
#               'cut':   hard cuts with a quick punch-in on every scene (Shorts; make.py does face <-> B-roll)
#   speed       draw / write / reveal durations are divided by this (Shorts draw ~2x faster)
#   pip         whether scenes can show the face square
CANVAS = dict(w=1920, h=1080, transition='paper', speed=1.0, pip=True)


def configure(**kw):
    """Change the canvas before scenes are built (Shorts: configure(w=1080, h=1920, transition='cut', speed=2, pip=False))."""
    global W, H, FONT_CSS
    unknown = set(kw) - set(CANVAS)
    if unknown:
        raise TypeError('unknown canvas keys: %s' % sorted(unknown))
    CANVAS.update(kw)
    W, H = CANVAS['w'], CANVAS['h']
    FONT_CSS = _font_css()


def VB():
    """viewBox of a full-canvas svg."""
    return '0 0 %d %d' % (W, H)


# ---------------------------------------------------------------- rough.js bridge
_node = None


def rough(op, args, **o):
    global _node
    if _node is None:
        _node = subprocess.Popen(['node', os.path.join(HERE, 'node', 'rough_server.js')], cwd=os.path.join(HERE, 'node'),
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    _node.stdin.write(json.dumps({'op': op, 'args': args, 'o': o}) + '\n')
    _node.stdin.flush()
    out = json.loads(_node.stdout.readline())
    if isinstance(out, dict) and 'error' in out:
        raise RuntimeError(out['error'])
    return out


def esc(s):
    return _html.escape(s, quote=False)


def est_w(s, size):
    """Rough Excalifont text width (calibrated by eye on snapshots)."""
    return len(s) * size * 0.5


# ---------------------------------------------------------------- shared css / js (injected via setup)
def _font_css():
    return theme.recolor("""
@font-face{font-family:'Excali';src:url('assets/fonts/excalifont.woff2') format('woff2');font-display:block}
@font-face{font-family:'Shanns';src:url('assets/fonts/comicshanns.woff2') format('woff2');font-display:block}
#root{background:transparent}
.paper{position:absolute;inset:0;background:#fff;overflow:hidden;box-shadow:0 0 70px rgba(0,0,0,.35)}
.grid{position:absolute;top:0;left:-%(hw)dpx;width:%(w2)dpx;height:%(h)dpx;
  background-image:radial-gradient(circle,#d5d8dc 1.7px,transparent 2px);background-size:40px 40px;background-position:20px 20px}
.cam{position:absolute;inset:0}
.sv{position:absolute;left:0;top:0;width:%(w)dpx;height:%(h)dpx;overflow:visible;pointer-events:none}
.tx{position:absolute;font-family:'Excali',sans-serif;color:#1e1e1e;white-space:pre;line-height:1.18}
.tx.code{font-family:'Shanns',monospace}
.bx{position:absolute;display:flex;align-items:center;justify-content:center;text-align:center;font-family:'Excali',sans-serif;line-height:1.15;color:#1e1e1e}
.bx>.sv{left:0;top:0}
.bx>.lb{position:relative;padding:0 18px}
.im{position:absolute;overflow:hidden;background:#fff}
.im img{position:absolute;left:0;top:0;width:100%%;height:100%%;object-fit:cover;object-position:top left;transform-origin:0 0}
.lg{position:absolute}
.lg svg{width:100%%;height:100%%;display:block}
""" % dict(w=W, h=H, hw=W // 2, w2=2 * W))


FONT_CSS = _font_css()

SK_JS = r"""
const SKD=(s,t,d=0.5,fd=null)=>{DRAW(s+' .o path',t,d,'power1.inOut');if(Q(s+' .f').length)tl.fromTo(s+' .f',{opacity:0},{opacity:1,duration:fd??Math.max(0.25,d*0.7),ease:'power1.out'},t+d*0.45)};
// WRITE reveals text like handwriting, line by line: line 1 left to right, then line 2, ... (never all lines at
// once). Lines are measured from the rendered text on every frame (Range rects, so wrapped and \n lines both work),
// and the clip is a staircase polygon. It runs from a GSAP modifier, which fires on every seek (callbacks don't).
const WLINES=el=>{const r=el.getBoundingClientRect(),k=(el.offsetWidth||r.width||1)/(r.width||1),rg=document.createRange(),L=[];
 rg.selectNodeContents(el);for(const b of rg.getClientRects()){if(b.width<1||b.height<1)continue;
 const y0=(b.top-r.top)*k,y1=(b.bottom-r.top)*k,x0=(b.left-r.left)*k,x1=(b.right-r.left)*k,c=(y0+y1)/2;
 const m=L.find(l=>Math.abs((l[0]+l[1])/2-c)<(y1-y0)*0.45);
 if(m){m[0]=Math.min(m[0],y0);m[1]=Math.max(m[1],y1);m[2]=Math.min(m[2],x0);m[3]=Math.max(m[3],x1)}else L.push([y0,y1,x0,x1])}
 return L.sort((a,b)=>a[0]-b[0])};
const WCLIP=(el,p)=>{if(p<=0)return 'polygon(0 0,0 0,0 0)';if(p>=1)return 'inset(-30% -3% -30% -3%)';
 const L=WLINES(el),B=9999;if(!L.length)return 'inset(-30% -3% -30% -3%)';
 const tot=L.reduce((a,l)=>a+l[3]-l[2],0);let g=p*tot,i=0;while(i<L.length-1&&g>L[i][3]-L[i][2]){g-=L[i][3]-L[i][2];i++}
 const top=i?(L[i-1][1]+L[i][0])/2:-B,bot=i<L.length-1?(L[i][1]+L[i+1][0])/2:B,x=L[i][2]+g,f=v=>v.toFixed(1)+'px';
 return 'polygon('+[[-B,-B],[B,-B],[B,top],[x,top],[x,bot],[-B,bot]].map(q=>f(q[0])+' '+f(q[1])).join(',')+')'};
const WRITE=(s,t,d=0.6)=>Q(s).forEach(el=>{const o={p:0};el.style.clipPath=WCLIP(el,0);
 tl.fromTo(o,{p:0},{p:1,duration:d,ease:'power1.inOut',modifiers:{p:v=>{el.style.clipPath=WCLIP(el,+v);return v}}},t)});
const FADE=(s,t,d=0.35)=>tl.fromTo(s,{opacity:0},{opacity:1,duration:d,ease:'power1.out'},t);
const POPIN=(s,t,o={})=>tl.fromTo(s,{opacity:0,scale:o.s??0.6,rotation:o.r??0},{opacity:1,scale:1,rotation:0,duration:o.d??0.5,ease:o.e??'back.out(1.7)',stagger:o.st??0},t);
const RISE=(s,t,o={})=>tl.fromTo(s,{opacity:0,y:o.y??30,filter:'blur(6px)'},{opacity:1,y:0,filter:'blur(0px)',duration:o.d??0.5,ease:'expo.out',stagger:o.st??0},t);
"""


# ---------------------------------------------------------------- the per-scene builder
def ring_points(x, y, w, h, sw=4):
    """Points of k.ring's pen path around the box (x, y, w, h): a superellipse through a point `m` px
    outside every corner, so the box (and the rough jitter of the stroke) is always inside it. Wide or tall
    boxes get a flatter, squarer loop that hugs their long sides; near-square ones an oval. The path starts
    at the top, goes round once and overshoots its start, spiralling out a little so the overlap shows."""
    m = sw / 2 + 6                          # past the box: half the stroke + rough.js's jitter
    long_, short = max(w, h) / 2 + m, min(w, h) / 2 + m
    f = min(1.0, max(0.0, (max(w, h) / max(1.0, min(w, h)) - 1) / 3))   # 0 square .. 1 at 4:1 and wider
    n = 2.4 + 3.6 * f                       # 6 (a rounded pill) for a line of text
    q = 2 ** (-1 / n)                       # even split: the corner at the same fraction of both radii
    rs = q + (0.93 - q) * f                 # wide: little room on the short side, more along the long one
    rl = (1 - rs ** n) ** (1 / n)
    a, b = (long_ / rl, short / rs) if w >= h else (short / rs, long_ / rl)
    cx, cy, e = x + w / 2, y + h / 2, 2 / n
    t0, over, steps = -0.62 * math.pi, 0.4, 84
    pts = []
    for i in range(steps + 1):
        th = t0 + (2 * math.pi + over) * i / steps
        grow = 1 + 0.045 * max(0.0, (th - t0 - 2 * math.pi + 0.9) / (0.9 + over))   # only the tail, only outwards
        c, s = math.cos(th), math.sin(th)
        pts.append((round(cx + grow * a * math.copysign(abs(c) ** e, c), 1),
                    round(cy + grow * b * math.copysign(abs(s) ** e, s), 1)))
    return pts


def png_size(p):
    """(width, height) of a PNG from its header (no PIL needed)."""
    with open(p, 'rb') as f:
        head = f.read(24)
    if head[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('%s is not a PNG' % p)
    import struct
    return struct.unpack('>II', head[16:24])


class Shot:
    """A placed screenshot: maps image pixels and shoot.py's measured boxes to canvas coordinates."""
    def __init__(self, src, x, y, scale, boxes, w, h, lines=None):
        self.src, self.x, self.y, self.s, self.boxes, self.w, self.h = src, x, y, scale, boxes, w, h
        self.line_boxes = lines or {}

    def pt(self, px, py):
        return round(self.x + px * self.s), round(self.y + py * self.s)

    def r_img(self, px, py, pw, ph, pad=0):
        """Canvas box (x, y, w, h) of an image-pixel box, for assets with no measured json (e.g. Chrome shots)."""
        x, y = self.pt(px, py)
        return x - pad, y - pad, round(pw * self.s) + 2 * pad, round(ph * self.s) + 2 * pad

    def r(self, key, pad=8):
        b = self.boxes.get(key)
        if not b:
            b = next((v for k_, v in self.boxes.items() if v and k_.startswith(key)), None)
        if not b:
            raise KeyError('%s: no measured box %r (have %s); add it to "texts" in the shoot.py targets'
                           % (self.src, key, sorted(self.boxes)))
        x, y = self.pt(b[0], b[1])
        return x - pad, y - pad, round(b[2] * self.s) + 2 * pad, round(b[3] * self.s) + 2 * pad

    def lines(self, key):
        """Canvas boxes (x, y, w, h[, baseline, font size]), one per rendered line, of a measured phrase (for
        k.underline_text). A json measured before shoot.py saved lines gives the phrase's box as one line."""
        key_ = key if key in self.line_boxes else next((k_ for k_ in self.line_boxes if k_.startswith(key)), None)
        if key_ is None:
            return [self.r(key, pad=0)]
        return [(*self.pt(b[0], b[1]), round(b[2] * self.s), round(b[3] * self.s))
                + ((b[4] * self.s, b[5] * self.s) if len(b) > 5 else ()) for b in self.line_boxes[key_]]


class Sk:
    _whoosh = 0

    def __init__(self, c, name, prev_face=False, next_face=False, tag=None, face=True, layout=None):
        self.c, self.name = c, name
        self.prev_face, self.next_face = prev_face, next_face
        self.face = face and CANVAS['pip']   # the face square covers the bottom-right corner (see PIP_CLEAR)
        self.layout = layout   # Shorts: 'stacked' (top 1080x960 only) or 'full' (whole 1080x1920)
        self.sp = CANVAS['speed']
        self.seed = 1 + sum(ord(ch) for ch in name) * 37
        self.parts, self.jsl, self.cssl = [], [], []
        self._op = {}        # sid -> opacity set by k.focus
        self._lifted, self._dim = [], False   # k.lift
        self.when = {}       # sid -> absolute start time (None = there from the start), for k.ghost
        self.view = False    # True once the scene uses the camera (push / pull / look / jolt)
        self._cam = (1.0, 0.0, 0.0)
        self.over = set()    # indexes of parts that stay put while the camera moves (k.pin)
        self.keep = set()   # indexes of parts emitted in their final colours (theme.recolor skips them)
        if tag:
            self._tag(*tag)

    # -- time
    def L(self, t):
        return self.c.L(t)

    def _d(self, d):
        """An animation length scaled by the canvas speed."""
        return d / self.sp

    def _o(self, d):
        """Option object for POPIN / RISE at this speed ('' at speed 1, so long-form output is unchanged)."""
        return '' if self.sp == 1 else ',{d:%.3f}' % (d / self.sp)

    def _seed(self):
        self.seed += 7
        return self.seed

    # -- low level: svg group for one rough shape
    def g(self, op, args, stroke=INK, fill=None, fs='hachure', sw=2.6, rough_=1.1, bow=1.0, gap=None, fw=None,
          angle=-41, dash=None):
        o = dict(seed=self._seed(), stroke=stroke, strokeWidth=sw, roughness=rough_, bowing=bow,
                 preserveVertices=False)
        if fill:
            o.update(fill=fill, fillStyle=fs, hachureAngle=angle, hachureGap=gap or 9, fillWeight=fw or 2.2)
        if dash:
            o.update(strokeLineDash=dash)
        paths = rough(op, args, **o)
        fills, outs = [], []
        for p in paths:
            if p['stroke'] == 'none' or (p['fill'] not in (None, 'none') and p['stroke'] in (None, 'none')):
                fills.append('<path d="%s" fill="%s" stroke="none"/>' % (p['d'], p['fill']))
            elif p['stroke'] == stroke and p['fill'] in (None, 'none') and abs(p['sw'] - sw) < 1e-6:
                outs.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s" stroke-linecap="round" stroke-linejoin="round"%s/>'
                            % (p['d'], p['stroke'], p['sw'], ' stroke-dasharray="%s"' % ' '.join(map(str, dash)) if dash else ''))
            else:  # hachure / zigzag fill lines
                fills.append('<path d="%s" fill="%s" stroke="%s" stroke-width="%s" stroke-linecap="round"/>'
                             % (p['d'], p['fill'] or 'none', p['stroke'], p['sw']))
        return ('<g class="f">%s</g>' % ''.join(fills) if fills else '') + '<g class="o">%s</g>' % ''.join(outs)

    def svg(self, sid, inner, t=None, d=0.5, extra=''):
        """Full-canvas svg holding `inner` (one or more g() groups)."""
        self.when[sid] = t
        self.parts.append('<svg id="@@-%s" class="sv" viewBox="%s"%s>%s</svg>' % (sid, VB(), extra, inner))
        if t is not None:
            self.jsl.append("SKD('#@@-%s',%.3f,%.3f);" % (sid, self.L(t), self._d(d)))
        return sid

    # -- shapes (x, y in canvas px)
    def rect(self, sid, x, y, w, h, t=None, d=0.5, **kw):
        return self.svg(sid, self.g('rectangle', [x, y, w, h], **kw), t, d, ' data-k="rect"')   # data-k: layout.py

    def ellipse(self, sid, cx, cy, w, h, t=None, d=0.5, k_='ellipse', **kw):
        return self.svg(sid, self.g('ellipse', [cx, cy, w, h], **kw), t, d, ' data-k="%s"' % k_)

    def line(self, sid, x1, y1, x2, y2, t=None, d=0.35, k_='line', **kw):
        return self.svg(sid, self.g('line', [x1, y1, x2, y2], **kw), t, d, ' data-k="%s"' % k_)   # layout.py: line_on_text

    def poly(self, sid, pts, t=None, d=0.5, closed=False, **kw):
        return self.svg(sid, self.g('polygon' if closed else 'linearPath', [[list(p) for p in pts]], **kw), t, d, ' data-k="poly"')

    def curve(self, sid, pts, t=None, d=0.5, k_='curve', **kw):
        return self.svg(sid, self.g('curve', [[list(p) for p in pts]], **kw), t, d, ' data-k="%s"' % k_)

    def _head(self, p_from, p_to, size, kw):
        ang = math.atan2(p_to[1] - p_from[1], p_to[0] - p_from[0])
        a1, a2 = ang + math.radians(152), ang - math.radians(152)
        x, y = p_to
        return self.g('linearPath', [[[x + size * math.cos(a1), y + size * math.sin(a1)], [x, y],
                                      [x + size * math.cos(a2), y + size * math.sin(a2)]]],
                      **{k: v for k, v in kw.items() if k not in ('fill',)})

    def arrow(self, sid, pts, t=None, d=0.45, head=24, curved=None, both=False, **kw):
        """Arrow through pts; curved=True uses a rough curve through all points."""
        self.when[sid] = t
        curved = len(pts) > 2 if curved is None else curved
        shaft = self.g('curve' if curved else 'linearPath', [[list(p) for p in pts]], **kw)
        # direction of the last bit: for curves sample near the end
        hd = self._head(pts[-2], pts[-1], head, kw)
        tail = self._head(pts[1], pts[0], head, kw) if both else ''
        self.parts.append('<svg id="@@-%s" class="sv" viewBox="%s" data-k="arrow"><g id="@@-%s-s">%s</g><g id="@@-%s-h">%s%s</g></svg>'
                          % (sid, VB(), sid, shaft, sid, hd, tail))
        if t is not None:
            d = self._d(d)
            self.jsl.append("DRAW('#@@-%s-s .o path',%.3f,%.3f,'power1.inOut');DRAW('#@@-%s-h .o path',%.3f,%s,'power1.out');"
                            % (sid, self.L(t), d, sid, self.L(t) + d - 0.02, '0.16' if self.sp == 1 else '%.3f' % self._d(0.16)))
        return sid

    def check(self, sid, x, y, s=1.0, t=None, color=GREEN, sw=4.5, snd=True):
        pts = [[x - 20 * s, y], [x - 5 * s, y + 17 * s], [x + 24 * s, y - 22 * s]]
        self.svg(sid, self.g('linearPath', [pts], stroke=color, sw=sw, rough_=0.7), t, 0.22)
        if t is not None and snd:
            sfx('click-soft', t + 0.12, 0.3)
        return sid

    def cross(self, sid, x, y, s=1.0, t=None, color=RED, sw=4.5, snd=True):
        a = self.g('line', [x - 20 * s, y - 20 * s, x + 20 * s, y + 20 * s], stroke=color, sw=sw, rough_=0.8)
        b = self.g('line', [x + 20 * s, y - 20 * s, x - 20 * s, y + 20 * s], stroke=color, sw=sw, rough_=0.8)
        self.parts.append('<svg id="@@-%s" class="sv" viewBox="%s"><g id="@@-%s-a">%s</g><g id="@@-%s-b">%s</g></svg>'
                          % (sid, VB(), sid, a, sid, b))
        if t is not None:
            q = '0.14' if self.sp == 1 else '%.3f' % self._d(0.14)
            self.jsl.append("DRAW('#@@-%s-a .o path',%.3f,%s);DRAW('#@@-%s-b .o path',%.3f,%s);"
                            % (sid, self.L(t), q, sid, self.L(t) + self._d(0.13), q))
            if snd:
                sfx('pop-low', t + 0.1, 0.22)
        return sid

    def strike(self, sid, x, y, w, t=None, color=RED, sw=4):
        return self.line(sid, x - 8, y + 4, x + w + 8, y - 4, t, 0.3, k_='strike', stroke=color, sw=sw, rough_=1.4)

    def underline(self, sid, x, y, w, t=None, color=ORANGE, sw=5, d=0.35):
        return self.curve(sid, [[x, y], [x + w * 0.5, y + 6], [x + w, y - 2]], t, d, k_='underline', stroke=color, sw=sw, rough_=1.2)

    def ring(self, sid, x, y, w, h, t=None, color=RED, sw=4, d=0.5):
        """Hand circle around a box (x, y, w, h): the whole box stays inside it, corners included. Wide boxes
        (a headline, a line of text) get a rounded, squarish oval that hugs the text; rounder boxes an oval.
        The pen overshoots its start a little, like a real hand circle. Put it on a measured box
        (`s.r('text')`), never on guessed pixels. For one line inside a paragraph use k.underline or k.mark:
        any ring there crosses the lines above and below (layout.py flags that as ring_cuts_text)."""
        return self.curve(sid, ring_points(x, y, w, h, sw), t, d, k_='ring', stroke=color, sw=sw, rough_=0.9, bow=0.6)

    def underline_text(self, sid, lines, t=None, color=RED, sw=4, d=0.35):
        """Underline a phrase line by line: `lines` = s.lines('phrase') (a screenshot) or [(x, y, w, h), ...].
        Each line's underline sits just under its glyphs, in the gap above the next line, and draws after the
        one before. Use it for a phrase inside a paragraph, where any k.ring crosses the lines around it."""
        for i, ln in enumerate(lines):
            x, y, w, h = ln[:4]
            # a typographic underline: baseline + 0.12 em when shoot.py measured it, else the bottom of the line box
            yy = min(y + h, y + ln[4] + 0.12 * ln[5]) + sw / 2 if len(ln) > 5 else y + h + sw / 2
            self.curve('%s%d' % (sid, i), [[x - 2, yy], [x + w * 0.5, yy + 2], [x + w + 2, yy - 1]],
                       None if t is None else t + i * d * 0.9, d, k_='uline', stroke=color, sw=sw, rough_=0.8)
        return sid

    def mark(self, sid, x, y, w, h, t=None, color=YEL_BG, d=0.4):
        """Highlighter behind text: solid rough fill, wiped in."""
        inner = self.g('rectangle', [x, y, w, h], stroke='none', fill=color, fs='solid', rough_=1.4)
        self.parts.append('<svg id="@@-%s" class="sv" viewBox="%s" style="opacity:.85">%s</svg>' % (sid, VB(), inner))
        if t is not None:
            self.jsl.append("tl.fromTo('#@@-%s',{clipPath:'inset(0 %.1fpx 0 %.1fpx)'},{clipPath:'inset(0 %.1fpx 0 %.1fpx)',duration:%.2f,ease:'power2.inOut'},%.3f);"
                            % (sid, W - x + 4, x - 6, W - x - w - 10, x - 6, self._d(d), self.L(t)))
        return sid

    # -- text
    def text(self, sid, x, y, s, size=48, t=None, color=INK, w=None, align='l', anim='write', d=None, code=False,
             style='', cls=''):
        """x, y = top-left (align l), top-centre (c) or top-right (r)."""
        self.when[sid] = t
        css = 'top:%dpx;font-size:%dpx;color:%s;' % (y, size, color)
        if align == 'c':
            w = w or min(1600, W - 120)
            css += 'left:%dpx;width:%dpx;text-align:center;' % (x - w / 2, w)
        elif align == 'r':
            w = w or min(1600, W - 120)
            css += 'left:%dpx;width:%dpx;text-align:right;' % (x - w, w)
        else:
            css += 'left:%dpx;' % x + ('width:%dpx;white-space:normal;' % w if w else '')
        self.parts.append('<div id="@@-%s" class="tx%s%s" style="%s%s">%s</div>'
                          % (sid, ' code' if code else '', ' ' + cls if cls else '', css, style, s if '<span' in s else esc(s)))
        if t is not None:
            lt = self.L(t)
            if anim == 'write':
                dd = d or min(1.1 + 0.4 * s.count('\n'), max(0.28, 0.035 * len(s)))   # lines write one after another
                self.jsl.append("WRITE('#@@-%s',%.3f,%.3f);" % (sid, lt, self._d(dd)))
            elif anim == 'pop':
                self.jsl.append("POPIN('#@@-%s',%.3f%s);" % (sid, lt, self._o(0.5)))
            elif anim == 'rise':
                self.jsl.append("RISE('#@@-%s',%.3f%s);" % (sid, lt, self._o(0.5)))
            else:
                self.jsl.append("FADE('#@@-%s',%.3f,%.3f);" % (sid, lt, self._d(d or 0.3)))
        return sid

    def box(self, sid, x, y, w, h, label, size=44, t=None, stroke=INK, fill=None, fs='hachure', anim='draw',
            d=0.45, color=INK, sw=2.6, shape='rectangle', code=False, rough_=1.1, lstyle=''):
        """Shape with a centred label. anim: draw (outline draws, label writes) | pop (whole box pops)."""
        self.when[sid] = t
        if shape == 'ellipse':
            inner = self.g('ellipse', [w / 2, h / 2, w - 8, h - 8], stroke=stroke, fill=fill, fs=fs, sw=sw, rough_=rough_)
        else:
            inner = self.g('rectangle', [5, 5, w - 10, h - 10], stroke=stroke, fill=fill, fs=fs, sw=sw, rough_=rough_)
        self.parts.append(
            '<div id="@@-%s" class="bx" style="left:%dpx;top:%dpx;width:%dpx;height:%dpx;font-size:%dpx;color:%s">'
            '<svg class="sv" style="width:%dpx;height:%dpx" viewBox="0 0 %d %d">%s</svg>'
            '<div class="lb%s" id="@@-%s-l" style="%s">%s</div></div>'
            % (sid, x, y, w, h, size, color, w, h, w, h, inner, ' code' if code else '', sid,
               ("font-family:'Shanns',monospace;" if code else '') + lstyle, label if label.startswith('<') else esc(label)))
        if t is not None:
            lt = self.L(t)
            if anim == 'pop':
                self.jsl.append("POPIN('#@@-%s',%.3f%s);" % (sid, lt, self._o(0.5)))
            else:
                d = self._d(d)
                self.jsl.append("SKD('#@@-%s',%.3f,%.3f);WRITE('#@@-%s-l',%.3f,%.3f);"
                                % (sid, lt, d, sid, lt + d * 0.55, self._d(min(0.8, max(0.25, 0.03 * len(label))))))
        return sid

    # -- media
    def img(self, sid, src, x, y, w, h, t=None, url=None, frame=True, d=0.5, img_css='', bar=52):
        """Screenshot in a sketchy browser window. The image sits at (x, y + bar) w x (h - bar)."""
        if frame:
            fr = self.g('rectangle', [x - 6, y - 6, w + 12, h + 12], stroke=INK, sw=3, rough_=0.9)
            fr += self.g('line', [x - 4, y + bar, x + w + 4, y + bar], stroke=INK, sw=2.4, rough_=0.8)
            for i, col in enumerate(('#ff8787', '#ffd43b', '#69db7c')):
                fr += self.g('ellipse', [x + 30 + i * 30, y + bar / 2, 17, 17], stroke=INK, sw=1.8, fill=col, fs='solid',
                             rough_=0.6)
            if url:
                fr += self.g('rectangle', [x + 140, y + 11, min(w - 200, 640), bar - 22], stroke=LGREY, sw=2, rough_=0.7)
            self.parts.append('<svg id="@@-%s-fr" class="sv" viewBox="%s">%s</svg>' % (sid, VB(), fr))
            if url:
                self.parts.append('<div id="@@-%s-url" class="tx" style="left:%dpx;top:%dpx;font-size:28px;color:%s">%s</div>'
                                  % (sid, x + 160, y + bar / 2 - 15, GREY, esc(url)))
        iy, ih = (y + bar, h - bar) if frame else (y, h)
        self.parts.append('<div id="@@-%s" class="im" style="left:%dpx;top:%dpx;width:%dpx;height:%dpx">'
                          '<img id="@@-%s-i" src="%s" alt="" style="%s"/></div>' % (sid, x, iy, w, ih, sid, src, img_css))
        if t is not None:
            lt, d = self.L(t), self._d(d)
            if frame:
                self.jsl.append("SKD('#@@-%s-fr',%.3f,%.3f);" % (sid, lt, d))
                if url:
                    self.jsl.append("FADE('#@@-%s-url',%.3f);" % (sid, lt + d * 0.6))
            self.jsl.append("tl.fromTo('#@@-%s',{opacity:0,clipPath:'inset(0 0 100%% 0)'},{opacity:1,clipPath:'inset(0 0 0%% 0)',duration:%.2f,ease:'power2.out'},%.3f);"
                            % (sid, self._d(0.55), lt + (d * 0.5 if frame else 0)))
        return sid

    def video(self, sid, src, x, y, w, t, dur, vw=1440, vh=900, url=None, media_start=0.0, bar=52):
        """A screen recording (scripts/plumbing/record.py) playing inside the sketchy browser frame.
        w = frame width; the height follows from vw x vh. t = absolute time the frame lands; the video starts
        playing 0.25 s later and runs `dur` seconds (from media_start). Returns (x, y, w, h) of the video area."""
        h = round(w * vh / vw) + bar
        self.img(sid, 'assets/img/blank.png', x, y, w, h, t=t, url=url, bar=bar)
        lt = self.L(t) + 0.25
        dur = min(dur, self.c.dur - lt)
        self.parts.append('<video id="@@-%s-v" class="clip" src="%s" muted playsinline data-start="%.3f" data-duration="%.3f" '
                          'data-media-start="%.3f" data-track-index="5" style="position:absolute;left:%dpx;top:%dpx;width:%dpx;'
                          'height:%dpx;object-fit:cover;z-index:2"></video>' % (sid, src, lt, dur, media_start, x, y + bar, w, h - bar))
        return (x, y + bar, w, h - bar)

    def post(self, sid, src, x, y, w, crop, t=None, url=None):
        """A post screenshot (e.g. an X post's public embed) shown w wide and cut off below image px `crop`
        (keep text + media, drop the footer). Returns pt(px, py, pw=0, ph=0, pad=0) -> canvas (x, y, w, h)
        of an image-pixel box, for k.postvid and rings."""
        iw, _ = png_size(root_path(src))
        sc = w / iw
        self.img(sid, src, x, y, w, round(crop * sc) + 52, t=t, url=url)

        def pt(px, py, pw=0, ph=0, pad=0):
            return (x + px * sc - pad, y + 52 + py * sc - pad, pw * sc + 2 * pad, ph * sc + 2 * pad)
        return pt

    def postvid(self, sid, pt, box, src, t, media_start=0.0):
        """Play a post's real video (assets/video/x.mp4) inside its media box. pt from k.post, box = the media
        element's PNG px (x, y, w, h). Starts at t (absolute) and runs to the scene's end."""
        x, y, w, h = pt(*box)
        lt = self.L(t)
        self.parts.append('<video id="@@-%s-v" class="clip" src="%s" muted playsinline data-start="%.3f" data-duration="%.3f" '
                          'data-media-start="%.3f" data-track-index="5" style="position:absolute;left:%dpx;top:%dpx;width:%dpx;'
                          'height:%dpx;object-fit:cover;z-index:2;border-radius:10px"></video>'
                          % (sid, src, lt, self.c.dur - lt, media_start, round(x), round(y), round(w), round(h)))
        return x, y, w, h

    def shot(self, sid, src, x, y, w=None, h=None, t=None, url=None, frame=True, d=0.5, bar=52):
        """Screenshot in a browser frame, sized from the PNG itself: give w OR h (the frame's outer size, bar
        included) and the other side follows, so the image is never cropped by object-fit. Returns a Shot:
        shot.r('text') -> (x, y, w, h) canvas box of a text measured by shoot.py (<src minus .png>.json),
        shot.pt(px, py) -> canvas point of an image pixel. Use them for rings / marks / arrows:
            s = k.shot('sh', 'assets/img/side.png', 160, 100, w=900, url='site.com')
            k.ring('r1', *s.r('Possible scam', pad=10), t=...)"""
        iw, ih = png_size(root_path(src))
        top = bar if frame else 0
        if w is None and h is None:
            raise ValueError('k.shot needs w or h')
        if w is None:
            w = round((h - top) * iw / ih)
        h = round(w * ih / iw) + top
        self.img(sid, src, x, y, w, h, t=t, url=url, frame=frame, d=d, bar=bar)
        side = root_path(src)[:-4] + '.json'
        meta = json.load(open(side)) if os.path.exists(side) else {}
        boxes, lines = meta.get('boxes', {}), meta.get('lines', {})
        return Shot(src, x, y + top, w / iw, boxes, w, h - top, lines)

    def logo(self, sid, name, x, y, size, t=None, color=None, anim='pop'):
        """Brand logo. `name` = a simple-icons slug (claude, upwork, cloudflare, notion, github, ...; see
        https://simpleicons.org) or a file assets/logos/<name>.svg you added yourself. Brand colour by default
        (exact in both themes); one that would vanish on the paper (near-white, or near-black in the dark theme)
        falls back to ink. A slug simple-icons doesn't have (it drops brands, e.g. slack) prints a WARNING with
        near slugs and draws the name as text instead."""
        p = root_path('assets/logos/%s.svg' % name)
        if os.path.exists(p):
            svg, col = open(p).read(), color or LOGO_COLORS.get(name, INK)
        else:
            ic = rough('icon', [name])
            if ic.get('missing'):
                # simple-icons drops brands (slack, ...): don't crash the build, draw the name as a wordmark
                print('WARNING k.logo(%r, %r): no simple-icon with that slug%s. Drawing the name as text; add '
                      'assets/logos/%s.svg or pick another slug.' % (sid, name, ' (near: %s)' % ', '.join(ic['near'])
                                                                     if ic['near'] else '', name), file=sys.stderr)
                label = esc(name.replace('-', ' ').title())
                svg = ('<svg viewBox="0 0 100 100" xmlns="http://www.w3.org/2000/svg"><text x="50" y="50" '
                       'text-anchor="middle" dominant-baseline="central" font-family="Excali,sans-serif" '
                       'font-size="%d">%s</text></svg>' % (min(48, 170 // max(len(label), 1)), label))
                col = color or INK
            else:
                svg, col = ic['svg'], color or LOGO_COLORS.get(name) or '#' + ic['hex']
                r, g, b = (int(col[i:i + 2], 16) for i in (1, 3, 5))
                lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
                if (lum < 45) if theme.DARK else (lum > 215):
                    col = INK
        svg = svg.replace('<svg ', '<svg fill="%s" ' % (theme.color(INK) if col == INK else col), 1)
        self.keep.add(len(self.parts))   # brand colours stay exact in the dark theme
        self.parts.append('<div id="@@-%s" class="lg" style="left:%dpx;top:%dpx;width:%dpx;height:%dpx">%s</div>'
                          % (sid, x, y, size, size, svg))
        if t is not None:
            if anim == 'pop':
                self.jsl.append("POPIN('#@@-%s',%.3f%s);" % (sid, self.L(t), self._o(0.5)))
            else:
                self.jsl.append("FADE('#@@-%s',%.3f%s);" % (sid, self.L(t), '' if self.sp == 1 else ',%.3f' % self._d(0.35)))
        return sid

    # -- the board is never empty: pencil outlines of what is coming
    def ghost(self, *sids, t=None, d=0.7, step=0.12, dash='14 12', color='#5c636a'):
        """Pencil outline (dashed, no fill) of shapes / boxes / arrows already added with a later `t`. It sketches
        itself in at the scene's start (or at `t`) and gives way to the inked shape on that shape's own word.
        Use it whenever a scene's first element would land more than ~0.7 s in (layout.py: empty_board)."""
        t0 = self.c.t0 + (0.1 if self.prev_face else 0.05) if t is None else t
        for i, sid in enumerate(sids):
            if self.when.get(sid) is None:
                raise ValueError('ghost(%r): add the shape first, with a t (it is there from the start otherwise)' % sid)
            src = next(p for p in self.parts if 'id="@@-%s"' % sid in p)
            pos = re.match(r'<div [^>]*style="([^"]*?)font-size', src)       # k.box: its own small svg
            m = re.search(r'<svg [^>]*?(viewBox="[^"]*")', src)
            paths = ''.join(re.findall(r'<path d="[^"]*" fill="none" stroke="[^"]*" stroke-width="[^"]*"[^>]*/>',
                                       ''.join(re.findall(r'<g class="o">(.*?)</g>', src))))
            paths = re.sub(r'stroke="[^"]*" stroke-width="[^"]*"', 'stroke="%s" stroke-width="3" stroke-dasharray="%s"' % (color, dash), paths)
            svg = '<svg class="sv" %s%s>%s</svg>' % (m.group(1), ' style="width:100%;height:100%"' if pos else '', paths)
            self.parts.append('<div id="@@-%s-gh" class="gh" data-ghost="1" style="position:absolute;%s">%s</div>'
                              % (sid, pos.group(1) if pos else 'inset:0', svg))
            a, z = self.L(t0 + i * step), self.L(self.when[sid])
            self.jsl.append("tl.fromTo('#@@-%s-gh',{opacity:0,clipPath:'inset(0 100%% 0 0)'},{opacity:1,clipPath:'inset(0 0%% 0 0)',"
                            "duration:%.2f,ease:'power1.inOut'},%.3f);tl.to('#@@-%s-gh',{opacity:0,duration:0.3},%.3f);"
                            % (sid, d, a, sid, max(z + 0.15, a + d + 0.05)))
        return sids

    # -- camera: moves on a word, then holds. Nothing creeps.
    def _cam_to(self, end, t, d, ease, snd):
        self.view = True
        s = self._cam
        for el in ('view', 'gridv'):
            self.jsl.append("tl.fromTo('#@@-%s',{scale:%.4f,x:%.1f,y:%.1f,transformOrigin:'0 0'},{scale:%.4f,x:%.1f,y:%.1f,"
                            "transformOrigin:'0 0',duration:%.3f,ease:'%s',immediateRender:false},%.3f);" % ((el,) + s + end + (d, ease, self.L(t))))
        self._cam = end
        if snd:
            sfx('whoosh-short', t + d * 0.5, 0.14)

    def _cam_for(self, box, z, at):
        x, y, w, h = box
        ax, ay = at or ((760, 500) if self.face else (W / 2, H / 2))      # left of the face square
        z = z or max(1.0, min(1.9, 1250.0 / w, 760.0 / h))
        return (round(z, 4), round(ax - (x + w / 2) * z, 1), round(ay - (y + h / 2) * z, 1))

    def look(self, box, z=None, at=None):
        """Open the scene already framed on `box` (call it before any push)."""
        self.view = True
        self._cam = self._cam_for(box, z, at)
        for el in ('view', 'gridv'):
            self.jsl.append("tl.set('#@@-%s',{scale:%.4f,x:%.1f,y:%.1f,transformOrigin:'0 0'},0);" % ((el,) + self._cam))

    def push(self, box, t, z=None, d=1.2, ease='power2.inOut', at=None, snd=True):
        """Camera glides so `box` (x, y, w, h in canvas px, e.g. s.r('phrase')) fills the view; z=None fits it (max 1.9x).
        It arrives on the word if t = word - d. Chain pushes in time order; k.pull(t) goes back to the full board.
        A punch in the hook or on a payoff: d=0.4, ease='expo.inOut'."""
        self._cam_to(self._cam_for(box, z, at), t, d, ease, snd)

    def pin(self, n=1):
        """The last n added parts stay put on screen while the camera moves (a mini-map, a running title)."""
        self.over |= set(range(len(self.parts) - n, len(self.parts)))

    def crop_ok(self, *sids):
        """These may be cut by the frame edge while the camera is zoomed in (layout.py's zoom_cut stops the render otherwise)."""
        for sid in sids:
            self.jsl.append("document.getElementById('@@-%s').dataset.crop='1';" % sid)

    def pull(self, t, d=0.9, ease='power2.inOut', snd=True):
        """Camera back to the whole board."""
        self._cam_to((1.0, 0.0, 0.0), t, d, ease, snd)

    def travel(self, views, stops, d=0.8, ease='expo.inOut'):
        """One big map explored by the camera. views = {'name': (x, y, w, h, zoom)}, stops = [(t, 'name'), ...] in time
        order; 'all' = the whole board. A first stop with t=None is where the scene opens."""
        for t, name in stops:
            if name == 'all':
                if t is not None:
                    self.pull(t, d=d, ease=ease)
            elif t is None:
                self.look(views[name][:4], z=views[name][4])
            else:
                self.push(views[name][:4], t, z=views[name][4], d=d, ease=ease)

    def pulse(self, sid, cx, cy, w, h, t, color=GREY, hold=1.6):
        """An outline around something already drawn, to point at it again; fades after `hold` s."""
        self.ellipse(sid, cx, cy, w, h, t=t, stroke=color, sw=8, d=0.5)
        self.jsl.append("tl.to('#@@-%s',{opacity:0,duration:0.4},%.3f);" % (sid, self.L(t) + hold))

    # -- attention: what is being said is lit, the rest steps back
    def focus(self, on, t, among=(), lo=0.22, d=0.3):
        """Everything is inked early, then the words light parts up: at `t` the sids in `on` are lit and the others in
        `among` dim to `lo`. Only sids that have finished appearing. focus(None, t) lights everything again."""
        for sid in dict.fromkeys(list(among) + list(self._op) + list(on or ())):
            to, was = (1 if on is None or sid in on else lo), self._op.get(sid, 1)
            if to != was:
                self.jsl.append("tl.fromTo('#@@-%s',{opacity:%s},{opacity:%s,duration:%.2f,immediateRender:false},%.3f);"
                                % (sid, was, to, d, self.L(t)))
            self._op[sid] = to

    def lift(self, sid, shot, box, t, x, y, w, out=None, tilt=0):
        """Pull a line out of a screenshot as a big card: the page dims and `box` (canvas px, e.g. s.r('phrase')) flies
        to (x, y), w wide. Returns a Shot of the card, so card.r / card.lines / card.r_img place marks on it (keep
        tilt=0 then, and add them after this call). out = when it leaves; k.unlift(t) clears all and lights the page.
        Add everything that belongs to the page before the first lift: later parts sit above the dim layer."""
        bx, by, bw, bh = box
        px, py = (bx - shot.x) / shot.s, (by - shot.y) / shot.s
        z = w * shot.s / bw                 # card px per image px
        h, lt = round(bh * w / bw), self.L(t)
        if not self._dim:
            self._dim = True
            self.parts.append('<div id="@@-dim" data-an="1" style="position:absolute;left:-960px;top:-540px;width:3840px;'
                              'height:2160px;background:rgba(0,0,0,.72)"></div>')
            self.jsl.append("FADE('#@@-dim',%.3f,0.3);" % lt)
        self.parts.append('<div id="@@-%s" class="im" style="left:%dpx;top:%dpx;width:%dpx;height:%dpx;border-radius:14px;'
                          'box-shadow:0 0 0 4px #1e1e1e,0 18px 50px rgba(0,0,0,.45)"><img src="%s" alt="" style="width:%.1fpx;'
                          'height:%.1fpx;left:%.1fpx;top:%.1fpx;max-width:none"/></div>'
                          % (sid, x, y, w, h, shot.src, shot.w / shot.s * z, shot.h / shot.s * z, -px * z, -py * z))
        self.jsl.append("tl.fromTo('#@@-%s',{opacity:0},{opacity:1,duration:0.08},%.3f);tl.fromTo('#@@-%s',{x:%.1f,y:%.1f,"
                        "scale:%.3f,rotation:0},{x:0,y:0,scale:1,rotation:%s,duration:0.5,ease:'back.out(1.25)'},%.3f);"
                        % (sid, lt, sid, bx + bw / 2 - x - w / 2, by + bh / 2 - y - h / 2, bw / w, tilt, lt))
        self.when[sid] = t
        sfx('whoosh-short', t + 0.1, 0.18)
        sfx('pop', t + 0.3, 0.2)
        if out is None:
            self._lifted.append(sid)
        else:
            self._drop_card(sid, out)
        card = Shot(shot.src, x - px * z, y - py * z, z, shot.boxes, shot.w / shot.s * z, shot.h / shot.s * z, shot.line_boxes)
        return card

    def _drop_card(self, sid, t):
        self.jsl.append("tl.to('#@@-%s',{opacity:0,y:-60,duration:0.25,ease:'power2.in'},%.3f);" % (sid, self.L(t)))

    def unlift(self, t):
        """The cards still up leave and the page lights up again (fade your own marks on the cards yourself)."""
        for sid in self._lifted:
            self._drop_card(sid, t)
        self._lifted = []
        self.jsl.append("tl.fromTo('#@@-dim',{opacity:1},{opacity:0,duration:0.3,immediateRender:false},%.3f);" % self.L(t))

    def jolt(self, t, amp=14, n=5):
        """The board jumps when something heavy lands (0.35 s, dies out)."""
        self.view = True
        sgn = [1, -1, 0.6, -0.45, 0.25, -0.15][:n]
        prev = (0.0, 0.0)
        for i, g in enumerate(sgn + [0]):
            cur = (round(amp * g * 0.5, 1), round(amp * abs(g) * (1 if i % 2 == 0 else -0.6), 1))
            self.jsl.append("tl.fromTo('#@@-jolt',{x:%.1f,y:%.1f},{x:%.1f,y:%.1f,duration:0.055,ease:'none',immediateRender:false},%.3f);"
                            % (prev + cur + (self.L(t) + i * 0.055,)))
            prev = cur

    # -- weight: things fall, get hit, topple
    def drop(self, sids, t, h=700, d=0.34, step=0.0, hit='impact-bass-1', vol=0.22, jolt=12):
        """Elements (added with t=None) fall in from above and land ON `t`."""
        for i, sid in enumerate([sids] if isinstance(sids, str) else sids):
            a = max(self.L(t) - d + i * step, 0.02)
            self.jsl.append("tl.fromTo('#@@-%s',{y:%d,opacity:0},{y:0,duration:%.3f,ease:'power2.in'},%.3f);"
                            "tl.fromTo('#@@-%s',{opacity:0},{opacity:1,duration:0.05,immediateRender:true},%.3f);" % (sid, -h, d, a, sid, a))
        if hit:
            sfx(hit, t, vol)
        if jolt:
            self.jolt(t, jolt)

    def slam(self, sid, x, y, text, size, t, color=INK, align='c', w=None, hit='impact-bass-1', vol=0.22, jolt=0):
        """Big text that lands on the word with a hit."""
        self.text(sid, x, y, text, size, t=None, color=color, align=align, w=w)
        self.when[sid] = t
        self.jsl.append("SLAM('#@@-%s',%.3f);" % (sid, self.L(t)))
        if hit:
            sfx(hit, t + 0.04, vol)
        if jolt:
            self.jolt(t + 0.1, jolt)
        return sid

    def raw(self, h):
        self.parts.append(h)

    def fill(self, sid, color, t=None, d=0.2):
        """Solid colour over the whole canvas (a GO DARK / blackout beat), under everything added after it.
        Use this, not a canvas-sized rect: layout.py flags that as off_canvas. Black stays black in the dark theme."""
        if color.lower() in ('#000', '#000000', 'black'):
            self.keep.add(len(self.parts))
        self.parts.append('<div id="@@-%s" style="position:absolute;left:0;top:0;width:%dpx;height:%dpx;'
                          'background:%s"></div>' % (sid, W, H, color))
        if t is not None:
            self.jsl.append("FADE('#@@-%s',%.3f,%.3f);" % (sid, self.L(t), self._d(d)))
        return sid

    def js(self, code):
        self.jsl.append(code)

    def css(self, code):
        self.cssl.append(code)

    # -- chapter tag in the corner of every B-roll scene of a point
    def _tag(self, n, label):
        self.parts.append('<div id="@@-tag" class="tx" style="left:96px;top:58px;font-size:34px;color:%s">'
                          '<span style="color:%s">#%d</span>  %s</div>' % (GREY, INK, n, esc(label)))

    # -- assemble
    def done(self):
        c = self.c
        js = []
        if CANVAS['transition'] == 'cut':
            return self._done_cut()
        if self.prev_face:
            js.append("tl.fromTo('#@@-paper',{x:2060,rotation:2.2},{x:0,rotation:0,duration:0.6,ease:'expo.out'},0);")
            sfx('whoosh', c.t0 + 0.06, 0.32)
        else:
            js.append("tl.fromTo('#@@-cam',{x:460,opacity:0,filter:'blur(10px)'},{x:0,opacity:1,filter:'blur(0px)',duration:0.55,ease:'expo.out'},0);"
                      "tl.fromTo('#@@-grid',{x:460},{x:0,duration:0.55,ease:'expo.out'},0);")
            Sk._whoosh += 1
            sfx(('whoosh-short', 'whoosh-high')[Sk._whoosh % 2], c.t0 + 0.02, 0.2)
        js += self.jsl
        end = c.dur
        if self.next_face:
            js.append("tl.to('#@@-paper',{x:-2060,rotation:-1.8,duration:0.42,ease:'power3.in'},%.3f);" % (end - 0.45))
            sfx('whoosh-low', c.t0 + end - 0.08, 0.3)
        else:
            js.append("tl.to('#@@-cam',{x:-460,opacity:0,filter:'blur(10px)',duration:0.3,ease:'power3.in'},%.3f);"
                      "tl.to('#@@-grid',{x:-460,duration:0.3,ease:'power3.in'},%.3f);" % (end - 0.33, end - 0.33))
        return self._out(js)


    def _out(self, js):
        """(body, css, js) with every colour in the project's theme (plumbing/theme.py)."""
        parts = [p if i in self.keep else theme.recolor(p) for i, p in enumerate(self.parts)]
        if self.view:   # camera wrappers only where a scene uses them, so every other scene is unchanged
            css = '#@@-grid{left:-1920px;top:-1080px;width:5760px;height:3240px}\n' + '\n'.join(self.cssl)
            body = ('<div id="@@-paper" class="paper"><div id="@@-gridv" class="cam"><div id="@@-grid" class="grid"></div></div>'
                    '<div id="@@-cam" class="cam" data-layout-allow-overlap><div id="@@-view" class="cam vw"><div id="@@-jolt" class="cam vw">'
                    '\n%s\n</div></div>\n%s</div></div>' % ('\n'.join(p for i, p in enumerate(parts) if i not in self.over),
                                                              '\n'.join(p for i, p in enumerate(parts) if i in self.over)))
            return body, theme.recolor(css), theme.recolor('\n'.join(js))
        body = ('<div id="@@-paper" class="paper"><div id="@@-grid" class="grid"></div>'
                '<div id="@@-cam" class="cam" data-layout-allow-overlap>\n%s\n</div></div>' % '\n'.join(parts))
        return body, theme.recolor('\n'.join(self.cssl)), theme.recolor('\n'.join(js))

    def _done_cut(self):
        """Shorts: the scene is there from its first frame (make.py hard-cuts between face and B-roll), with a
        quick punch-in on the visible part of the canvas and a short whoosh. No exit: the next cut replaces it."""
        c = self.c
        origin = '50% 25%' if self.layout == 'stacked' else '50% 50%'
        js = ["tl.fromTo('#@@-cam',{scale:1.09,transformOrigin:'%s'},{scale:1,transformOrigin:'%s',duration:0.28,ease:'expo.out'},0);"
              % (origin, origin)]
        Sk._whoosh += 1
        sfx(('whoosh-short', 'whoosh-high')[Sk._whoosh % 2], c.t0 + 0.02, 0.14)
        js += self.jsl
        return self._out(js)


LOGO_COLORS = dict(claude='#D97757', upwork='#14a800', cloudflare='#F38020', googlechrome='#4285F4', github='#181717',
                   reddit='#FF4500', youtube='#FF0000', anthropic='#191919')
