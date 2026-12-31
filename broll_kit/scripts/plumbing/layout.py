#!/usr/bin/env python3
"""Layout check from the real browser: where every element of every B-roll scene actually lands.

Run from the broll/ folder, after a build:
  python3 scripts/plumbing/layout.py            all scenes
  python3 scripts/plumbing/layout.py s05 s12    only these scenes
  --no-cache                                    probe every scene (default: a scene whose composition, canvas and this
                                                script are unchanged reuses its findings from research/.layout-cache.json)

Each scene is opened on its own (no video, a few seconds for the whole film), its timeline is stepped
every 0.5 s, and the position of every text, image, logo and shape is read from the page. Prints one
line per problem:
  off_canvas     part of an element is outside the 1920x1080 frame
  outside_safe   text, image or logo outside the safe area (x 96-1824, y 54-1026)
  text_overlap   two texts are on top of each other at the same moment
  text_on_image  a text sits on a screenshot (fine if it is a callout you placed there on purpose)
  logo_overlap   a logo overlaps a text, an image or another logo
  label_spills   a k.box label is bigger than its box
  crosses_box    a text crosses the edge of a rect / ellipse / box (half in, half out)
  line_on_text   an arrow, line, curve or polyline runs through a text (its real stroke path is sampled, not
                 its bounding box). k.strike and k.underline are exempt; they are meant to touch text.
  ring_cuts_text a k.ring's stroke runs through a text: a page text, or text inside a screenshot (the image's
                 pixels under the stroke are read: many short ink crossings close together = cut glyphs).
                 The ring is off its target (guessed image px) or too tight for a dense layout. Also a
                 k.underline_text line that runs through the next line of a screenshot.
  small_text     text smaller than 28 px
  never_shown    an element that is never fully visible before the scene exits (anchor too late, or past the end?)
  late           an element that starts in the last 0.8 s of the scene
  under_face     an element reaches into the bottom-right corner that the face square covers (x > 1480 and
                 y > 640). Move it, or give the scene face=False in board() if it really needs the full canvas.
  empty_board    nothing is on the board for the first 0.8 s or more (use k.ghost)
  long_hold      nothing on the board changes for more than 4 s (camera moves count as change)
  zoom_cut       while the camera is zoomed in and holding: a drawn text, label, logo or character is cut by the frame
                 edge. Move the camera or the element; k.crop_ok('sid') when the cut is meant. (Pages, screenshots and what a k.focus / k.lift dims may be cut.)
  zoom_under_face  the same, but the zoom puts it behind the face square
  box_cuts_text  the edge of a k.rect runs through text inside a screenshot (table digits, a line of a page)
  cast_on_text   a character's body covers a text
  under_captions / under_ui   (Shorts) an element reaches into the caption band or the platform's buttons
An element still moving fast (a card falling in from above) is measured where it comes to rest, not mid-flight.
Exit code 1 when there is an off_canvas, text_overlap, line_on_text, ring_cuts_text, label_spills, never_shown, under_face,
under_captions, under_ui, zoom_cut or zoom_under_face.

A Shorts build writes research/canvas.json (canvas size, minimum text size and, per scene, the visible frame,
safe area and keep-out zones); without it the long-form 1920x1080 rules above apply.
"""
import asyncio, hashlib, json, math, os, re, subprocess, sys

from playwright.async_api import async_playwright

ROOT = os.getcwd()
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
from sketch import PIP, PIP_CLEAR  # noqa: E402
from plumbing.layout_codes import HARD  # noqa: E402
from plumbing.chrome import chrome_path  # noqa: E402
W, H = 1920, 1080
SAFE = (96, 54, 1824, 1026)
MIN_TEXT = 28
MOVING = 40   # px between two samples (0.5 s apart): faster than any drift or push, slower than a fall
FACE_BOX = [PIP_CLEAR[0], PIP_CLEAR[1], W, H]   # where the face square sits, plus its gap
CANVAS = None   # research/canvas.json (Shorts), loaded by scenes()


def geometry(sid, face):
    """(frame, safe, keepouts) of one scene. keepouts: [x0, y0, x1, y1, code, what]."""
    if CANVAS:
        g = dict(CANVAS['default'], **CANVAS['scenes'].get(sid, {}))
        return g['frame'], g['safe'], g['keepouts']
    keep = [FACE_BOX + ['under_face', "the face square's corner"]] if face else []
    return [0, 0, W, H], SAFE, keep

# Runs in the page. Returns every item under the scene's .cam with its box, relative to the canvas.
PROBE = r"""
(sid) => {
  const cam = document.getElementById(sid + '-cam');
  if (!cam) return null;
  // A path's length and the points along it, in its own coordinates: walked once per shape, not once per sample
  // (getPointAtLength was most of this script's run time). Only the drawn length and the transform change.
  const along = (p, step) => {
    const memo = window.__along || (window.__along = new WeakMap()), d = p.getAttribute('d') + '|' + step;
    let P = memo.get(p);
    if (!P || P.d !== d) memo.set(p, P = {d, L: p.getTotalLength(), xy: []});
    return P;
  };
  const strip = id => (id || '').replace(sid + '-', '');
  const num = v => parseFloat(v) || 0;
  // how much of an item is revealed: opacity chain x the part of its box left by clip-path insets
  const shown = (el, box) => {
    let op = 1, c = [-1e9, -1e9, 1e9, 1e9];
    for (let e = el; e && e !== cam.parentElement; e = e.parentElement) {
      const cs = getComputedStyle(e);
      op *= num(cs.opacity === '' ? 1 : cs.opacity);
      const m = /inset\(([^)]*)\)/.exec(cs.clipPath || '');
      if (m) {
        const r = e.getBoundingClientRect();
        const p = m[1].split(/\s+/).filter(x => x !== 'round');
        const v = (s, dim) => s.endsWith('%') ? num(s) / 100 * dim : num(s);
        const t = p[0] || '0', ri = p[1] || t, b = p[2] || t, l = p[3] || ri;
        c = [Math.max(c[0], r.left + v(l, r.width)), Math.max(c[1], r.top + v(t, r.height)),
             Math.min(c[2], r.right - v(ri, r.width)), Math.min(c[3], r.bottom - v(b, r.height))];
      }
      const g = /polygon\(([^)]*)\)/.exec(cs.clipPath || '');   // WRITE's line-by-line staircase: use its bbox
      if (g) {
        const r = e.getBoundingClientRect(), k = r.width / (e.offsetWidth || r.width || 1);
        const q = g[1].split(',').map(s => s.trim().split(/\s+/).map(num));
        const xs = q.map(a => r.left + a[0] * k), ys = q.map(a => r.top + a[1] * k);
        c = [Math.max(c[0], Math.min(...xs)), Math.max(c[1], Math.min(...ys)),
             Math.min(c[2], Math.max(...xs)), Math.min(c[3], Math.max(...ys))];
      }
    }
    if (!box) { const r = el.getBoundingClientRect(); box = [r.left, r.top, r.right, r.bottom]; }
    const a = (box[2] - box[0]) * (box[3] - box[1]);
    const w = Math.min(box[2], c[2]) - Math.max(box[0], c[0]), h = Math.min(box[3], c[3]) - Math.max(box[1], c[1]);
    return op * (a > 0 ? Math.max(0, w) * Math.max(0, h) / a : 0);
  };
  const drawn = svg => {   // rough shapes draw on with stroke-dashoffset; fills fade in
    const p = svg.querySelector('.o path');
    if (!p) return 1;
    const arr = num(getComputedStyle(p).strokeDasharray), off = num(getComputedStyle(p).strokeDashoffset);
    return arr ? Math.max(0, Math.min(1, 1 - off / arr)) : 1;
  };
  // visible box after overflow:hidden ancestors
  const clipBox = (r, el) => {
    let b = {x0: r.left, y0: r.top, x1: r.right, y1: r.bottom};
    for (let e = el.parentElement; e && e !== cam; e = e.parentElement) {
      if (getComputedStyle(e).overflow !== 'visible' && !e.classList.contains('sv')) {
        const c = e.getBoundingClientRect();
        b = {x0: Math.max(b.x0, c.left), y0: Math.max(b.y0, c.top), x1: Math.min(b.x1, c.right), y1: Math.min(b.y1, c.bottom)};
      }
    }
    return b.x1 > b.x0 && b.y1 > b.y0 ? [b.x0, b.y0, b.x1, b.y1].map(v => Math.round(v * 10) / 10) : null;
  };
  const owner = el => {
    const o = el.closest('.tx,.bx,.im,.lg');
    if (o && cam.contains(o)) return o;
    let e = el;
    while (e.parentElement && e.parentElement !== cam && !e.parentElement.classList.contains('vw')) e = e.parentElement;
    return e;
  };
  const out = [], dim = document.getElementById(sid + '-dim');   // k.lift: the page behind the cards is dimmed
  const dimOn = dim && num(getComputedStyle(dim).opacity) > 0.5;
  const under = el => !!(dimOn && (dim.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_PRECEDING));
  const tw = document.createTreeWalker(cam, NodeFilter.SHOW_TEXT);
  const texts = new Map();
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    if (!n.nodeValue.trim() || n.parentElement.closest('svg,script,style')) continue;
    const o = owner(n.parentElement);
    if (!texts.has(o)) texts.set(o, []);
    texts.get(o).push(n);
  }
  for (const [o, nodes] of texts) {
    const lines = [];
    let size = 1e9;
    for (const n of nodes) {
      const range = document.createRange();
      range.selectNodeContents(n);
      const sc = n.parentElement.getBoundingClientRect().width / (n.parentElement.offsetWidth || 1) || 1;
      size = Math.min(size, num(getComputedStyle(n.parentElement).fontSize) * sc);
      for (const r of range.getClientRects()) {
        const b = clipBox(r, n.parentElement);
        if (b && b[2] - b[0] > 1) lines.push(b);
      }
    }
    if (!lines.length) continue;
    const box = [Math.min(...lines.map(l => l[0])), Math.min(...lines.map(l => l[1])),
                 Math.max(...lines.map(l => l[2])), Math.max(...lines.map(l => l[3]))];
    const it = {kind: 'text', id: strip(o.id) || '?', cam: !!o.closest('.vw'), crop: !!o.dataset.crop, box, lines, shown: shown(o, box), size: Math.round(size),
                txt: o.textContent.trim().replace(/\s+/g, ' ').slice(0, 28)};
    if (o.classList.contains('bx')) {
      const r = o.getBoundingClientRect();
      it.host = [r.left, r.top, r.right, r.bottom];
      const lb = o.querySelector('.lb');
      if (lb) it.shown = shown(lb, box);
    }
    it.under = under(o);
    out.push(it);
  }
  for (const el of cam.querySelectorAll('.im, .lg')) {
    const b = clipBox(el.getBoundingClientRect(), el);
    if (!b) continue;
    const it = {kind: el.classList.contains('im') ? 'image' : 'logo', id: strip(el.id) || '?', cam: !!el.closest('.vw'), crop: !!el.dataset.crop, box: b, shown: shown(el, b)};
    const im = it.kind === 'image' && el.querySelector('img');
    if (im && im.naturalWidth && im.offsetWidth) {   // image px -> canvas (object-fit:cover, top left), for ring_cuts_text
      const r = im.getBoundingClientRect(), k = r.width / im.offsetWidth;
      it.src = im.getAttribute('src');
      it.map = [r.left, r.top, Math.max(im.offsetWidth / im.naturalWidth, im.offsetHeight / im.naturalHeight) * k];
    }
    it.under = under(el);
    out.push(it);
  }
  for (const el of cam.querySelectorAll('img')) {
    if (el.closest('.im,.lg')) continue;
    const b = clipBox(el.getBoundingClientRect(), el);
    if (b) out.push({kind: 'image', id: strip(owner(el).id) || '?', box: b, under: under(el), shown: shown(el, b)});
  }
  for (const svg of cam.querySelectorAll('svg')) {
    if (svg.closest('.lg,.gh') || svg.dataset.k === 'cast') continue;   // pencil ghosts and characters overlap on purpose
    const kids = svg.querySelectorAll('g > *, circle, line, path, rect, ellipse, polygon, polyline');
    const g = svg.querySelector('.o') ? svg.querySelectorAll('.o, .f') : (kids.length ? kids : [svg]);   // raw svgs (gauge needle) are full-canvas boxes
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const e of g) {
      const r = e.getBoundingClientRect();
      if (!r.width && !r.height) continue;
      x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top); x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom);
    }
    if (x1 < x0) continue;
    const b = clipBox({left: x0, top: y0, right: x1, bottom: y1}, svg);
    const host = svg.closest('.bx');
    let pts = null;   // strokes: points along the drawn part of the real path, for line_on_text
    const frame = svg.dataset.k === 'rect' && !svg.querySelector('.f') && cam.querySelector('.im');   // an outline that may sit on a page
    if (!host && (frame || ['arrow', 'line', 'curve', 'poly', 'ring', 'uline'].includes(svg.dataset.k))) {
      pts = [];
      const step = ['ring', 'uline', 'rect'].includes(svg.dataset.k) ? 2 : 5;   // rings: dense enough to see each glyph it crosses
      for (const p of svg.querySelectorAll('.o path')) {
        const P = along(p, step), L = P.L, cs = getComputedStyle(p), m = p.getScreenCTM();
        const arr = num(cs.strokeDasharray), off = num(cs.strokeDashoffset);
        const len = arr ? Math.max(0, Math.min(L, arr - Math.abs(off))) : L;
        for (let s = 0, i = 0; s <= len && pts.length < 4000; s += step, i++) {
          if (i === P.xy.length) { const q = p.getPointAtLength(s); P.xy.push([q.x, q.y]); }
          const [x, y] = P.xy[i];
          pts.push([Math.round(x * m.a + y * m.c + m.e), Math.round(x * m.b + y * m.d + m.f)]);
        }
      }
    }
    if (b) out.push({kind: 'shape', id: strip((host || svg).id) || strip(owner(svg).id) || '?', box: b, pts, under: under(svg),
                     shape: host ? 'box' : (svg.dataset.k || ''), shown: Math.min(shown(svg, b), drawn(svg))});
  }
  for (const e of cam.querySelectorAll('svg[data-k="cast"]:not([id*="-sw"])')) {   // only for zoom_cut and cast_on_text
    const r = (e.querySelector('g') || e).getBoundingClientRect();
    if (r.width && r.height) out.push({kind: 'character', id: strip(e.id) || '?', cam: !!e.closest('.vw'), crop: !!e.dataset.crop, under: under(e),
                                       box: [r.left, r.top, r.right, r.bottom], shown: shown(e, [r.left, r.top, r.right, r.bottom])});
  }
  return out;
}
"""

# A camera scene (k.push / k.jolt) is measured with the camera at rest on the whole board.
PROBE_REST = ("(sid) => { const E = ['view','jolt'].map(n => document.getElementById(sid + '-' + n)).filter(Boolean);"
              " const K = E.map(e => e.style.transform); E.forEach(e => e.style.transform = 'none');"
              " const r = (" + PROBE + ")(sid); E.forEach((e, i) => e.style.transform = K[i]); return r; }")
# The same scene as the viewer sees it, at each time the camera is zoomed in and holding still (null at other times).
# The last time counts even mid-glide: a push that ends as the scene leaves is the last picture the viewer gets.
PROBE_ZOOM = r"""([sid, times]) => {
  const v = document.getElementById(sid + '-view'), j = document.getElementById(sid + '-jolt'), tl = window.__timelines[sid];
  if (!v) return [];
  const probe = %s;
  const at = t => { tl.seek(Math.max(0, t), false); const m = new DOMMatrix(getComputedStyle(v).transform); return [m.a, m.e, m.f]; };
  const same = (a, b) => Math.abs(a[0] - b[0]) < 0.002 && Math.abs(a[1] - b[1]) < 1 && Math.abs(a[2] - b[2]) < 1;
  return times.map((t, i) => {
    const a = at(t - 0.1), b = at(t + 0.1), c = at(t);
    if (same(c, [1, 0, 0]) || (i < times.length - 1 && !(same(a, c) && same(b, c)))) return null;
    const k = j && j.style.transform;
    if (j) j.style.transform = 'none';
    const items = (probe(sid) || []).filter(i => i.cam);
    if (j) j.style.transform = k;
    return {cam: c, items};
  });
}""" % PROBE
# What the viewer sees as movement: one number per moment (positions, reveals and the camera), for long_hold / empty_board.
STATE = r"""(sid) => {
  const cam = document.getElementById(sid + '-cam'); if (!cam) return null;
  let h = 0, n = 0; const mix = v => { h = (h * 31 + Math.round(v)) | 0; };
  const vis = e => { let o = 1; for (; e && e !== cam.parentElement; e = e.parentElement) o *= parseFloat(getComputedStyle(e).opacity || 1); return o; };
  for (const v of cam.querySelectorAll('video')) { mix(window.__timelines[sid].time() * 30); n++; }
  for (const e of cam.querySelectorAll('.tx,.bx .lb,.im,.lg,.sv .o,.sv .f,.gh,[data-an]')) {
    const o = vis(e); if (o < 0.05) continue;
    const r = e.getBoundingClientRect(), p = e.querySelector && e.querySelector('path'), cs = p ? getComputedStyle(p) : null;
    const off = cs && cs.strokeDasharray !== 'none' ? parseFloat(cs.strokeDashoffset) || 0 : 0, len = cs ? parseFloat(cs.strokeDasharray) || 0 : 0;
    if (len > 60 && off >= len * 0.97) continue;                       // not drawn yet
    const cp = getComputedStyle(e.closest('.tx,.bx .lb,.im,.gh') || e).clipPath;
    if (/polygon\(0(px)? 0(px)?, ?0(px)? 0(px)?, ?0(px)? 0(px)?\)/.test(cp) || /inset\(0(px|%)? 100%/.test(cp)) continue;
    n++; mix(r.left); mix(r.top); mix(r.width * 2); mix(o * 20); mix(off); for (const c of cp) h = (h * 33 + c.charCodeAt(0)) | 0;
  }
  return [n, h]; }"""
EMPTY_MAX, HOLD_MAX = 0.8, 4.0    # seconds: a bare board, and a picture on which nothing at all changes


def pacing(states, dur):
    """[(code, message, time)] from [(t, [visible items, state hash])], one sample every 0.2 s."""
    out, run0, still0, last = [], None, None, None
    end = dur - 0.45
    worst = (0, 0)
    first = next((t for t, (n, _) in states if n), end)
    if first > EMPTY_MAX:
        out.append(('empty_board', 'the board is bare for the first %.1f s: k.ghost(...) the first shapes, or open with one already '
                    'drawn (t=None)' % first, 0.0))
    for t, (n, h) in states:
        if h != last:
            still0, last = t, h
        elif t - still0 > worst[0]:
            worst = (t - still0, still0)
    if worst[0] > HOLD_MAX:
        out.append(('long_hold', 'nothing moves for %.1f s from %.1f s: k.push onto the detail being named, or reveal something '
                    '(limit %.0f s)' % (worst[0], worst[1], HOLD_MAX), worst[1]))
    return out


# Shorts: P.push() zooms the paper onto a detail on purpose. Measure the composition un-zoomed.
PROBE_UNZOOMED = ("(sid) => { const p = document.getElementById(sid + '-paper'); const k = p ? p.style.transform : '';"
                  " if (p) p.style.transform = 'none'; const r = (" + PROBE + ")(sid); if (p) p.style.transform = k; return r; }")


def scenes():
    global CANVAS, W, H, MIN_TEXT
    cj = os.path.join(ROOT, 'research', 'canvas.json')
    if os.path.exists(cj):
        CANVAS = json.load(open(cj))
        W, H, MIN_TEXT = CANVAS['w'], CANVAS['h'], CANVAS['min_text']
    if not os.path.exists(os.path.join(ROOT, 'scene-list.txt')):
        sys.exit('no scene-list.txt in %s: run this from the broll/ folder, after python3 scripts/build.py' % ROOT)
    rows = [l.split() for l in open(os.path.join(ROOT, 'scene-list.txt')) if l.strip()]
    html = open(os.path.join(ROOT, 'index.html')).read()
    total = float(re.search(r'data-composition-id="main" data-start="0" data-duration="([\d.]+)"', html).group(1))
    gsap = re.search(r'<script src="([^"]*gsap[^"]*)"', html).group(1)
    out = []
    for i, r in enumerate(rows):
        if r[2] != 'FACE':
            out.append((r[0], r[2], float(r[1]), (float(rows[i + 1][1]) if i + 1 < len(rows) else total) - float(r[1]),
                        'noface' not in r[3:]))
    return out, gsap


def page_html(sid, gsap):
    tpl = open(os.path.join(ROOT, 'compositions/%s.html' % sid)).read()
    body = re.search(r'<template>(.*)</template>', tpl, re.S).group(1)
    return ('<!doctype html><html><head><meta charset="utf-8"><base href="file://%s/">'
            '<style>*{margin:0;padding:0;box-sizing:border-box}html,body{width:%dpx;height:%dpx;overflow:hidden}</style>'
            '<script src="%s"></script><script>window.__timelines={}</script></head><body>%s</body></html>'
            % (ROOT, W, H, gsap, body))


def inter(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def area(a):
    return max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])


def ink(l):
    """A text line box without its line-height padding."""
    p = (l[3] - l[1]) * 0.18
    return [l[0], l[1] + p, l[2], l[3] - p]


def fmt(b):
    return '(%d,%d %dx%d)' % (b[0], b[1], b[2] - b[0], b[3] - b[1])


_PIX = {}


def pixels(src):
    """(w, h, luma bytes, alpha bytes) of an image under ROOT, decoded once with ffmpeg (no PIL here)."""
    if src not in _PIX:
        p = os.path.join(ROOT, src)
        try:
            out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                  'stream=width,height', '-of', 'csv=p=0', p], capture_output=True, text=True, check=True)
            w, h = (int(v) for v in out.stdout.strip().split(',')[:2])
            raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', p, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'ya8', '-'],
                                 capture_output=True, check=True).stdout
            _PIX[src] = (w, h, raw[0::2], raw[1::2]) if len(raw) == 2 * w * h else None
        except (OSError, ValueError, subprocess.CalledProcessError):
            _PIX[src] = None
    return _PIX[src]


RING_INK = 70        # a pixel this far (0-255 luma) from the paper around it is ink (text, an icon's line)
RING_GLYPHS = int(os.environ.get('RING_GLYPHS', 5))    # this many separate ink crossings within RING_SPAN px of
RING_SPAN = float(os.environ.get('RING_SPAN', 140))    # the stroke = the ring cuts text
NICK_GLYPHS, NICK_SPAN = 2, 30   # or this many glyph-sized crossings (not a rule or border) this close: one letter cut
GLYPH_MAX = 42                   # canvas px: ink longer than this in both directions is a rule, a border, a photo edge


_RINGS = {}


def ring_on_image(pts, im, nicks=True):
    """_ring_on_image, remembered: a ring at rest is sampled every 0.5 s with the same stroke over the same image."""
    key = (tuple(map(tuple, pts)), im['src'], tuple(im['map']), tuple(im['box']), nicks)
    if key not in _RINGS:
        _RINGS[key] = _ring_on_image(pts, im, nicks)
    return _RINGS[key]


def _ring_on_image(pts, im, nicks=True):
    """Where a ring's stroke runs through text inside a screenshot: (canvas x, y, image x, y) of the first
    cluster of crossings, else None. Along the stroke, every point over the image is mapped to image px and
    called ink when a pixel under the stroke stands out from the paper around it (the median of a wider
    window that is mostly one flat colour, so a photo's texture doesn't count). Text the ring cuts shows as
    many short ink crossings close together; a ring on empty paper, or one that crosses a single rule or
    border, has none or one."""
    px = pixels(im['src'])
    if not px:
        return None
    iw, ih, lum, alpha = px
    mx, my, sc = im['map']
    x0, y0, x1, y1 = im['box']
    r_in = max(1, round(1.5 / sc))           # under the 3-4 px stroke
    r_bg = max(4, round(10 / sc))            # the paper around it
    st = max(1, r_bg // 5)

    def ink_at(ix, iy):
        vals = [lum[j * iw + i] for j in range(max(0, iy - r_bg), min(ih, iy + r_bg + 1), st)
                for i in range(max(0, ix - r_bg), min(iw, ix + r_bg + 1), st) if alpha[j * iw + i] > 127]
        if len(vals) < 8:
            return False
        vals.sort()
        bg = vals[len(vals) // 2]
        if sum(abs(v - bg) <= 18 for v in vals) < 0.55 * len(vals):   # not flat paper (a photo, a gradient)
            return False
        return any(alpha[j * iw + i] > 127 and abs(lum[j * iw + i] - bg) > RING_INK
                   for j in range(max(0, iy - r_in), min(ih, iy + r_in + 1))
                   for i in range(max(0, ix - r_in), min(iw, ix + r_in + 1)))

    def glyph_like(ix, iy):
        """The ink under the stroke here is a letter, not a rule or a border: its contiguous ink is short both
        across and along (a rule runs on for hundreds of px in one direction)."""
        hits = [(i, j) for j in range(max(0, iy - r_in), min(ih, iy + r_in + 1))
                for i in range(max(0, ix - r_in), min(iw, ix + r_in + 1)) if alpha[j * iw + i] > 127]
        if not hits:
            return False
        bg = sorted(lum[j * iw + i] for j in range(max(0, iy - r_bg), min(ih, iy + r_bg + 1), st)
                    for i in range(max(0, ix - r_bg), min(iw, ix + r_bg + 1), st))
        bg = bg[len(bg) // 2]
        i0, j0 = max(hits, key=lambda q: abs(lum[q[1] * iw + q[0]] - bg))
        ink = lambda i, j: 0 <= i < iw and 0 <= j < ih and abs(lum[j * iw + i] - bg) > RING_INK
        lim = round(GLYPH_MAX / sc)

        def span(di, dj):
            n = 0
            while n < lim and (ink(i0 + di * (n + 1), j0 + dj * (n + 1)) or ink(i0 + di * (n + 2), j0 + dj * (n + 2))):
                n += 1
            return n
        return span(1, 0) + span(-1, 0) < lim and span(0, 1) + span(0, -1) < lim

    runs, prev, last = [], False, None   # runs: path position (px along the stroke) where each crossing starts
    dist = 0.0
    for p in pts:
        if last is not None:
            step = math.hypot(p[0] - last[0], p[1] - last[1])
            dist += step if step < 20 else 0   # the second rough pass starts elsewhere: no jump in distance
            if step >= 20:
                prev = False
        last = p
        if not (x0 + 2 < p[0] < x1 - 2 and y0 + 2 < p[1] < y1 - 2):
            prev = False
            continue
        ix, iy = int((p[0] - mx) / sc), int((p[1] - my) / sc)
        hit = 0 <= ix < iw and 0 <= iy < ih and ink_at(ix, iy)
        if hit and not prev:
            runs.append((dist, p, (ix, iy), glyph_like(ix, iy)))
        prev = hit
    if os.environ.get('RING_DEBUG'):
        print('ring_on_image %s: %d pts over image, crossings at %s' % (im['id'], sum(1 for p in pts if x0 < p[0] < x1 and y0 < p[1] < y1),
              [(round(d), q[0], q[1], g) for d, q, _, g in runs][:30]), file=sys.stderr)
    for i in range(len(runs) - RING_GLYPHS + 1):
        if runs[i + RING_GLYPHS - 1][0] - runs[i][0] <= RING_SPAN:
            (cx, cy), (ix, iy) = runs[i][1], runs[i][2]
            return round(cx), round(cy), ix, iy
    gl = [r for r in runs if r[3]] if nicks else []   # an underline touches its own descenders by design
    for i in range(len(gl) - NICK_GLYPHS + 1):
        if gl[i + NICK_GLYPHS - 1][0] - gl[i][0] <= NICK_SPAN:
            (cx, cy), (ix, iy) = gl[i][1], gl[i][2]
            return round(cx), round(cy), ix, iy
    return None


def analyse(samples, dur, face=False, geo=None):
    """samples: [(t, items)] -> {(code, ids): message}, keeping the first time each problem is seen.
    face: the scene shows the face square, so nothing may reach into FACE_BOX.
    geo: (frame, safe, keepouts) from geometry(); default is the long-form canvas."""
    found = {}
    frame, safe, keepouts = geo or geometry(None, face)

    def add(code, ids, msg, t):
        found.setdefault((code, ids), '%s  @%.1fs' % (msg, t))

    seen, begun, kinds = set(), set(), {}
    # an element that moves more than MOVING px before the next sample is in flight (a card falling in from
    # above, a slam): its geometry is judged where it comes to rest, not mid-flight
    nxt = [{(it['kind'], it['id']): it['box'] for it in items} for _, items in samples[1:]] + [{}]
    for (t, items), after in zip(samples, nxt):
        moving = lambda it, after=after: (it['kind'], it['id']) in after and max(
            abs(a - b) for a, b in zip(it['box'], after[(it['kind'], it['id'])])) > MOVING
        cast, items = [it for it in items if it['kind'] == 'character'], [it for it in items if it['kind'] != 'character']
        if not CANVAS and t <= dur - 0.55:
            for c in (c for c in cast if c['shown'] > 0.85 and not moving(c)):
                w, h = (c['box'][2] - c['box'][0]) * 0.15, (c['box'][3] - c['box'][1]) * 0.08   # its arms and antenna may touch
                if c['box'][2] < 0 or c['box'][0] > W:   # waiting offstage
                    continue
                body = [c['box'][0] + w, c['box'][1] + h, c['box'][2] - w, c['box'][3] - h]
                for it in items:
                    if it['kind'] == 'text' and '-z' not in it['id'] and it['shown'] > 0.85 and not moving(it) and it.get('under') == c.get('under') and any(
                            inter(ink(l), body) > 0.25 * area(ink(l)) for l in it['lines']):
                        add('cast_on_text', ('character ' + c['id'], 'text ' + it['id']), 'character %s stands on text %s "%s" %s'
                            % (c['id'], it['id'], it['txt'], fmt(it['box'])), t)
        if not CANVAS:   # waiting offstage (a box about to drop in, a shield that fell out) is not on screen: ignore it, but
            # an element that never comes on stage still ends as never_shown
            for it in items:
                kinds.setdefault((it['kind'], it['id']), it)
            items = [it for it in items if it['box'][2] > 0 and it['box'][3] > 0 and it['box'][0] < W and it['box'][1] < H]
        vis = [it for it in items if it['shown'] > 0.85 and not moving(it)] if t <= dur - 0.55 else []
        for it in items:
            kinds[(it['kind'], it['id'])] = it
            if it['shown'] > 0.5:
                seen.add((it['kind'], it['id']))
            if it['shown'] > 0.03 and t <= dur - (CANVAS['late'] if CANVAS else 0.8):
                begun.add((it['kind'], it['id']))
        for it in vis:
            b, name = it['box'], '%s %s' % (it['kind'], it['id'])
            label = ' "%s"' % it['txt'] if it['kind'] == 'text' else ''
            if b[0] < frame[0] - 2 or b[1] < frame[1] - 2 or b[2] > frame[2] + 2 or b[3] > frame[3] + 2:
                add('off_canvas', (name,), '%s%s %s leaves the %dx%d frame' % (name, label, fmt(b), frame[2] - frame[0],
                                                                                frame[3] - frame[1]), t)
            elif it['kind'] != 'shape' and (b[0] < safe[0] - 4 or b[1] < safe[1] - 4 or b[2] > safe[2] + 4 or b[3] > safe[3] + 4):
                side = ', '.join(s for s, bad in (('left', b[0] < safe[0] - 4), ('top', b[1] < safe[1] - 4),
                                                  ('right', b[2] > safe[2] + 4), ('bottom', b[3] > safe[3] + 4)) if bad)
                add('outside_safe', (name,), '%s%s %s past the safe area: %s' % (name, label, fmt(b), side), t)
            for kx0, ky0, kx1, ky1, code, what in keepouts:
                fw, fh = min(b[2], kx1) - max(b[0], kx0), min(b[3], ky1) - max(b[1], ky0)
                if fw > 8 and fh > 8:
                    zone = '(x > %d, y > %d)' % (kx0, ky0) if code == 'under_face' else '(%d,%d %dx%d)' % (kx0, ky0, kx1 - kx0, ky1 - ky0)
                    add(code, (name,), '%s%s %s reaches into %s %s' % (name, label, fmt(b), what, zone), t)
            if it['kind'] == 'text':
                if it['size'] < MIN_TEXT and not it['id'].endswith('-url'):   # a browser frame's address bar
                    add('small_text', (name,), '%s%s is %d px' % (name, label, it['size']), t)
                h = it.get('host')
                if h and (b[0] < h[0] - 2 or b[1] < h[1] - 2 or b[2] > h[2] + 2 or b[3] > h[3] + 2):
                    add('label_spills', (name,), 'box %s: label%s %s is bigger than the box %s' % (it['id'], label, fmt(b), fmt(h)), t)
        for i, a in enumerate(vis):
            for b in vis[i + 1:]:
                if a['id'] == b['id'] or a.get('under') != b.get('under'):   # the dimmed page and a card lifted off it
                    continue
                ka, kb = a['kind'], b['kind']
                pair = tuple(sorted(('%s %s' % (ka, a['id']), '%s %s' % (kb, b['id']))))
                if ka == kb == 'text':
                    ov = max(inter(ink(x), ink(y)) / max(1.0, min(area(ink(x)), area(ink(y)))) for x in a['lines'] for y in b['lines'])
                    if ov > 0.12:
                        add('text_overlap', pair, 'text %s "%s" and text %s "%s" overlap' % (a['id'], a['txt'], b['id'], b['txt']), t)
                    continue
                marks = ('ring', 'uline', 'rect')
                rg, im = (a, b) if a.get('shape') in marks else (b, a) if b.get('shape') in marks else (None, None)
                if rg is not None and im['kind'] == 'image' and im.get('src') and rg.get('pts') and inter(rg['box'], im['box']):
                    cut = ring_on_image(rg['pts'], im, nicks=rg['shape'] == 'ring')
                    if rg['shape'] == 'rect':
                        if cut:
                            add('box_cuts_text', pair, 'the edge of rect %s runs through text in screenshot %s at about (%d,%d) (image '
                                'px %d,%d): widen it to the gap between columns or rows' % ((rg['id'], im['id']) + cut), t)
                        continue
                    if cut and rg['shape'] == 'ring':
                        add('ring_cuts_text', pair, 'ring %s cuts through text in screenshot %s at about (%d,%d) (image px '
                            '%d,%d): the ring is not around what it should circle, or the text around it is too close. '
                            'Put it on a measured box (s.r(\'text\')), or k.underline_text a phrase inside a paragraph'
                            % ((rg['id'], im['id']) + cut), t)
                    elif cut:
                        add('ring_cuts_text', pair, 'underline %s runs through text in screenshot %s at about (%d,%d) (image '
                            'px %d,%d): it sits on the next line. Use s.lines() (measured baselines) for its lines'
                            % ((rg['id'], im['id']) + cut), t)
                    continue
                tx, other = (a, b) if ka == 'text' else (b, a) if kb == 'text' else (None, None)
                if tx is not None and other['kind'] == 'image':
                    if sum(inter(ink(l), other['box']) for l in tx['lines']) / max(1.0, sum(area(ink(l)) for l in tx['lines'])) > 0.25:
                        add('text_on_image', pair, 'text %s "%s" sits on image %s' % (tx['id'], tx['txt'], other['id']), t)
                elif tx is not None and other['kind'] == 'shape' and other.get('pts') and other['shape'] != 'rect':
                    for l in tx['lines']:
                        x0, y0, x1, y1 = ink(l)
                        hit = [p for p in other['pts'] if x0 + 3 < p[0] < x1 - 3 and y0 + 3 < p[1] < y1 - 3]
                        if other['shape'] == 'uline':
                            continue   # an underline touches its own text's descenders by design
                        if len(hit) >= 2 and other['shape'] == 'ring':
                            add('ring_cuts_text', pair, 'ring %s runs through text %s "%s" %s at about (%d,%d): ring a box '
                                'that holds the whole text, or underline / mark it instead' % (other['id'], tx['id'], tx['txt'],
                                                                                          fmt(ink(l)), hit[0][0], hit[0][1]), t)
                            break
                        if len(hit) >= 2:
                            add('line_on_text', pair, '%s %s runs through text %s "%s" %s at about (%d,%d): move the text '
                                'clear of the stroke or re-route the %s' % (other['shape'], other['id'], tx['id'], tx['txt'],
                                                                           fmt(ink(l)), hit[0][0], hit[0][1], other['shape']), t)
                            break
                elif tx is not None and other['kind'] == 'shape' and other.get('shape') in ('rect', 'ellipse', 'box'):
                    s = other['box']
                    for l in tx['lines']:
                        l = ink(l)
                        frac = inter(l, s) / max(1.0, area(l))
                        # half in, half out: not a label inside the shape and not a text next to it
                        if 0.2 < frac < 0.8 and (l[2] - l[0]) < (s[2] - s[0]) * 1.5:
                            add('crosses_box', pair, 'text %s "%s" %s crosses the edge of %s %s %s'
                                % (tx['id'], tx['txt'], fmt(l), other['shape'], other['id'], fmt(s)), t)
                            break
                elif 'logo' in (ka, kb) and 'shape' not in (ka, kb):
                    lg, o = (a, b) if ka == 'logo' else (b, a)
                    if inter(lg['box'], o['box']) / max(1.0, min(area(lg['box']), area(o['box']))) > 0.2 and o['kind'] != 'image':
                        add('logo_overlap', pair, 'logo %s overlaps %s %s' % (lg['id'], o['kind'], o['id']), t)
    for key, it in kinds.items():
        if it['kind'] == 'shape' and any(k[1] == key[1] and k[0] != 'shape' for k in kinds):
            continue
        name = '%s %s' % key
        label = ' "%s"' % it['txt'] if it['kind'] == 'text' else ''
        if key not in seen:
            add('never_shown', (name,), '%s%s is never fully visible before the scene exits' % (name, label), dur)
        elif key not in begun:
            late = CANVAS['late'] if CANVAS else 0.8
            add('late', (name,), '%s%s starts in the last %.1f s of the scene' % (name, label, late), dur - late)
    return found


EDGE = 8   # px of an element past the frame edge (or behind the face square) before a zoom counts as cutting it


def analyse_zoom(samples, face):
    """samples: [(t, {'cam', 'items'} or None)] from PROBE_ZOOM -> {(code, ids): message}. An element must stay cut for
    two samples in a row, or at the last one. One that leaves the view entirely is fine."""
    found, run = {}, {}
    for i, (t, s) in enumerate(samples):
        if not s:
            run = {}
            continue
        nxt = samples[i + 1][1] if i + 1 < len(samples) else None
        after = {(it['kind'], it['id']): it['box'] for it in nxt['items']} if nxt and nxt['cam'] == s['cam'] else {}
        now = {}
        for it in s['items']:
            key = (it['kind'], it['id'])
            if it['kind'] not in ('text', 'logo', 'character') or it['id'].endswith('-url') or it.get('under') or it.get('crop') or it['shown'] < 0.85:
                continue
            if key in after and max(abs(a - b) for a, b in zip(it['box'], after[key])) > MOVING:
                continue
            boxes = [ink(l) for l in it['lines']] if it.get('lines') else [it['box']]
            b = [min(q[0] for q in boxes), min(q[1] for q in boxes), max(q[2] for q in boxes), max(q[3] for q in boxes)]
            sides = [n for n, d in (('left', -b[0]), ('top', -b[1]), ('right', b[2] - W), ('bottom', b[3] - H)) if d > EDGE and (n != 'bottom' or it['kind'] != 'character')]   # a figure cut at the waist is framing
            inside = min(b[2], W) - max(b[0], 0) > EDGE and min(b[3], H) - max(b[1], 0) > EDGE
            label = ' "%s"' % it['txt'] if it.get('txt') else ''
            name = '%s %s%s' % (it['kind'], it['id'], label)
            if sides and inside:
                now[('zoom_cut', key)] = ('%s %s is cut by the %s edge while the camera holds at %.2fx'
                                          % (name, fmt(b), '/'.join(sides), s['cam'][0]))
            if face and it['kind'] != 'character' and any(
                    min(q[2], PIP[0] + PIP[2]) - max(q[0], PIP[0]) > EDGE and min(q[3], PIP[1] + PIP[3]) - max(q[1], PIP[1]) > EDGE for q in boxes):
                now[('zoom_under_face', key)] = '%s %s is behind the face square while the camera holds at %.2fx' % (name, fmt(b), s['cam'][0])
        for k, msg in now.items():
            if k in run or i == len(samples) - 1:
                found.setdefault((k[0], k[1]), '%s  @%.1fs' % (msg, run.get(k, t)))
        run = {k: run.get(k, t) for k in now}
    return found


CACHE_FILE = os.path.join(ROOT, 'research', '.layout-cache.json')


def scene_key(sid, name, dur, face, gsap):
    """sha1 of what a scene's findings depend on: its composition, canvas.json, this script (and sketch.py's
    PIP_CLEAR), the scene's length/face flag, the resolved geometry and the gsap build it loads."""
    h = hashlib.sha1()
    for path in (os.path.join(ROOT, 'compositions/%s.html' % sid), os.path.join(ROOT, 'research', 'canvas.json'),
                 os.path.abspath(__file__)):
        h.update(open(path, 'rb').read() if os.path.exists(path) else b'-')
        h.update(b'\0')
    comp = os.path.join(ROOT, 'compositions/%s.html' % sid)
    for ref in sorted(set(re.findall(r'assets/[\w./@%+-]+', open(comp).read() if os.path.exists(comp) else ''))):
        try:   # an image's size decides where its element lands: a re-shot screenshot must re-probe the scene
            st = os.stat(os.path.join(ROOT, ref))
            h.update(('%s:%d:%d;' % (ref, st.st_size, st.st_mtime_ns)).encode())
        except OSError:
            h.update((ref + ':-;').encode())
    h.update(repr((name, round(dur, 3), face, geometry(sid, face), gsap, W, H, MIN_TEXT, PIP_CLEAR)).encode())
    return h.hexdigest()


PAGES = 3   # scenes measured at once, each in its own tab (heavy.sh leaves 3 cores)


async def measure(page, sc, gsap):
    """One scene's findings as [(code, line)], or None when it can't be read."""
    sid, name, t0, dur, face = sc
    tmp = os.path.join(ROOT, 'research', '.layout-%s.html' % sid)
    with open(tmp, 'w') as f:
        f.write(page_html(sid, gsap))
    try:
        await page.goto('file://' + tmp, wait_until='load')
        await page.evaluate('document.fonts.ready.then(() => 1)')
        # every 0.5 s, then 0.85 s before the end (late elements), 0.6 s (what snap.sh shows) and
        # just before the exit animation, which starts 0.45 s before the end
        times = [round(0.7 + 0.5 * i, 2) for i in range(int(max(0, dur - 1.6) / 0.5) + 1)]
        times += [round(max(0.1, dur - x), 2) for x in (0.85, 0.6, 0.47)]
        # The whole sweep runs inside the page: a round trip per seek and per probe was most of the time.
        sweep = ('([sid, times]) => { const probe = %s; const out = []; for (const t of times) {'
                 ' window.__timelines[sid].seek(t, false); const r = probe(sid); if (r === null) break; out.push(r); }'
                 ' return out; }')
        items = await page.evaluate(sweep % (PROBE_UNZOOMED if CANVAS else PROBE_REST), [sid, times])
        samples = list(zip(times, items))
        states, zoomed = [], []
        if not CANVAS:
            grid = [round(0.7 + 0.25 * i, 2) for i in range(int(max(0, dur - 1.25) / 0.25) + 1)] + [round(dur - 0.47, 2)]   # a zoom may hold under 1 s
            zoomed = list(zip(grid, await page.evaluate(PROBE_ZOOM, [sid, grid])))
            ts = [round(0.1 + 0.2 * i, 2) for i in range(int(max(0, dur - 0.5) / 0.2))]
            states = list(zip(ts, await page.evaluate(sweep % STATE, [sid, ts])))
    finally:
        os.remove(tmp)
    if not samples:
        return None
    # In a thread: it decodes screenshots with ffmpeg, and the other tabs can go on meanwhile.
    found = await asyncio.to_thread(analyse, samples, dur, face, geometry(sid, face))
    if any(z for _, z in zoomed):
        found.update(analyse_zoom(zoomed, face))
    for code, msg, tt in pacing(states, dur) if states else []:
        found[(code, ('scene',))] = '%s  (t=%.1f)' % (msg, t0 + tt)
    return [(code, '%s %-18s %-13s %s' % (sid, name[:18], code, msg))
            for (code, _), msg in sorted(found.items(), key=lambda kv: (kv[0][0] not in HARD, kv[0]))]


async def main(only, use_cache=True):
    sc, gsap = scenes()
    if only:
        sc = [s for s in sc if s[0] in only]
    try:
        cache = json.load(open(CACHE_FILE)) if use_cache else {}
    except (OSError, ValueError):
        cache = {}
    new_cache, cached, all_lines = {}, 0, []
    bad = total = 0
    keys = {s[0]: scene_key(*s[:2], *s[3:], gsap) for s in sc}
    todo = [s for s in sc if (cache.get(s[0]) or {}).get('key') != keys[s[0]]]
    fresh = {}
    if todo:   # nothing changed: no Chrome at all
        async with async_playwright() as pw:
            br = await pw.chromium.launch(executable_path=chrome_path(pw))
            queue = list(reversed(todo))

            async def tab():
                page = await br.new_page(viewport={'width': W, 'height': H})
                while queue:
                    s = queue.pop()
                    fresh[s[0]] = await measure(page, s, gsap)
            await asyncio.gather(*(tab() for _ in range(min(PAGES, len(todo)))))
            await br.close()
    for sid, name, *_ in sc:
        if sid not in fresh:   # nothing this scene's findings depend on has changed
            cached += 1
            new_cache[sid] = cache[sid]
        elif fresh[sid] is None:
            print('%s %-18s could not be read (no #%s-cam)' % (sid, name, sid))
            continue
        else:
            new_cache[sid] = {'key': keys[sid], 'lines': fresh[sid]}
        for code, line in new_cache[sid]['lines']:
            print(line)
            all_lines.append(line)
            total += 1
            bad += code in HARD
    if use_cache:   # scenes not in this run (only=...) keep their entries
        json.dump({**{k: v for k, v in cache.items() if k not in new_cache}, **new_cache}, open(CACHE_FILE + '.tmp', 'w'))
        os.replace(CACHE_FILE + '.tmp', CACHE_FILE)
    summary = 'layout: %d scenes, %d findings (%d must fix)' % (len(sc), total, bad)
    print(summary + (', %d unchanged scenes skipped' % cached if cached else ''))
    if not only:   # the whole film: render.sh and qc.py read this and stop on any HARD line
        with open(os.path.join(ROOT, 'research', 'layout.txt'), 'w') as f:
            f.write(''.join('%s\n' % l for l in all_lines) + summary + '\n')
    return 1 if bad else 0


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] in ('-h', '--help'):
        print(__doc__)
        sys.exit(0)
    sys.exit(asyncio.run(main(set(a for a in sys.argv[1:] if not a.startswith('--')), '--no-cache' not in sys.argv)))
