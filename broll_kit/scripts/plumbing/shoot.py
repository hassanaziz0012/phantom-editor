#!/usr/bin/env python3
"""Screenshot web pages with Playwright: <name>.png (viewport) and <name>-tall.png (top of the full page).

Usage:
  python3 shoot.py OUT_DIR name=https://example.com other=https://...
  python3 shoot.py OUT_DIR targets.json          # {"name": "url"} or {"name": {"url": ..., "texts": [...]}}
Options (env): VIEW=1600x1000  SCALE=1.25  TALL=3200 (css px)  WAIT=4500 (ms, the network-idle timeout)  SHOOT_JOBS=3 (pages at once)
Images are VIEW * SCALE pixels (default 2000x1250). Cookie banners are clicked away when possible.

targets.json entries can do everything a scene usually needs, cropped AT CAPTURE so no ffmpeg crop is needed
and the measured boxes stay exact (write straight into assets/img):
  {"filters": {"url": "https://site/", "view": "1600x2200",      # viewport (css px), optional
               "click": ["Show likely scams", "css=#accept"],    # clicked in order, failures only warn
               "scroll": "Remote region",                        # scroll so this is near the top
               "element": "css=aside",                           # shoot only this element (+ "pad": 24 css px);
                                                                 # a list crops to the union, e.g. a heading and
                                                                 # its first item: ["css=#free-models", "css=#free-models + ul li"]
               "clip": [x, y, w, h],                             # or an explicit page-css-px crop
               "texts": ["Possible scam", "Paid", "css=.price"],  # measure these
               "wait": 3}}                                       # seconds to wait after load (animated heroes)
  element and clip crops scroll to the box and shoot it in view, so they work anywhere on very tall pages.
  Selectors: "css=..." is CSS, anything else is the first element containing that text.
Every target writes <name>.png and <name>.json: {"w", "h", "boxes": {text: [x, y, w, h] in image px or null},
"lines": {text: [[x, y, w, h, baseline (px below y), font size] per rendered line]}} (plain-text phrases only).
A plain text box is the phrase itself (one word or a few, even across tags), the occurrence inside the crop
first, so a ring or push can target "17 million lines" inside a paragraph; "css=..." boxes the element.
  python3 shoot.py --boxes-only OUT_DIR targets.json   re-measures texts into the existing <name>.json (merged)
                                                       without rewriting the PNG: phrase boxes for an asset
                                                       you already placed (warns if the page's crop changed)
In scenes, k.shot() places the image and reads that json, so rings and marks land on the measured boxes.
X/Twitter post URLs (x.com/<user>/status/<id>) are shot through the public embed automatically, cropped to the
post: put them in the same targets.json, no Chrome needed.
Plain "name=url" targets keep the old behaviour (<name>.png viewport + <name>-tall.png).
"""
import asyncio, json, os, re, sys

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plumbing import theme  # noqa: E402
from plumbing.chrome import chrome_path  # noqa: E402

VW, VH = (int(x) for x in os.environ.get('VIEW', '1600x1000').split('x'))
SCALE = float(os.environ.get('SCALE', '1.25'))
BOXES_ONLY = False   # --boxes-only
TALL = int(os.environ.get('TALL', '3200'))
WAIT = int(os.environ.get('WAIT', '4500'))
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36'
CONSENT = ['Accept all', 'Accept All', 'Accept', 'I agree', 'Agree', 'Allow all', 'Got it', 'OK', 'Accept Cookies']
BANNERS = ("()=>document.querySelectorAll('[id*=onetrust],[class*=cookie-],[id*=cookie],[id*=truste],"
           ".truste_overlay,.truste_box_overlay,[class*=CookieBanner]').forEach(e=>e.remove())")


def targets(args):
    """name=url args or one JSON file -> {name: {"url": ..., "texts": [...]}}"""
    if len(args) == 1 and args[0].endswith('.json'):
        raw = json.load(open(args[0]))
    else:
        raw = dict(a.split('=', 1) for a in args)
    return {n: x_embed(v if isinstance(v, dict) else {'url': v}) for n, v in raw.items()}


def x_embed(t):
    """An x.com / twitter.com post URL becomes its public embed (no login, no Chrome), cropped to the post."""
    m = re.match(r'https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/[^/]+/status(?:es)?/(\d+)', t.get('url', ''))
    if m:
        t = dict(t, url='https://platform.twitter.com/embed/Tweet.html?id=%s&theme=%s&dnt=true' % (m.group(1), theme.name()))
        t.setdefault('view', '560x1200')
        t.setdefault('element', 'css=article')
        t.setdefault('wait', 2)
    return t


async def open_page(ctx, url):
    """New page at url, waited, consent clicked, banners removed, scrolled to top."""
    p = await ctx.new_page()
    await p.goto(url, wait_until='domcontentloaded', timeout=30000)
    # Settled, not a fixed sleep: network idle (WAIT ms at most; pages that never go idle cost the old wait),
    # then fonts, then a short beat for the last paint.
    try:
        await p.wait_for_load_state('networkidle', timeout=WAIT)
    except Exception:
        pass
    try:
        await p.evaluate('document.fonts.ready.then(() => true)')
    except Exception:
        pass
    await p.wait_for_timeout(400)
    for t in CONSENT:
        el = p.get_by_role('button', name=t, exact=True).first
        try:
            if await el.is_visible():
                await el.click(timeout=2000)
                await p.wait_for_timeout(800)
                break
        except Exception:
            pass
    await p.evaluate(BANNERS)
    await p.evaluate('window.scrollTo(0,0)')
    await p.wait_for_timeout(300)
    return p


def loc(p, sel):
    """'css=.foo' -> CSS selector; anything else -> first element containing that text."""
    return (p.locator(sel[4:]) if sel.startswith('css=') else p.get_by_text(sel, exact=False)).first


# every on-screen occurrence of a phrase as a DOM Range box (page css px): the phrase itself, not the paragraph
# that contains it. Case- and whitespace-insensitive, may span tags ("<b>17</b> million lines").
FIND = r"""
(q) => {
  const nodes = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let raw = '', n;
  while ((n = w.nextNode())) { nodes.push([n, raw.length]); raw += n.textContent; }
  let s = '', map = [], sp = false;
  for (let i = 0; i < raw.length; i++) {
    if (/\s/.test(raw[i])) { if (sp) continue; s += ' '; sp = true; } else { s += raw[i].toLowerCase(); sp = false; }
    map.push(i);
  }
  const at = (i) => { let lo = 0, hi = nodes.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (nodes[m][1] <= i) lo = m; else hi = m - 1; }
    return [nodes[lo][0], i - nodes[lo][1]]; };
  const qq = q.trim().replace(/\s+/g, ' ').toLowerCase(), out = [];
  for (let i = s.indexOf(qq); i >= 0 && out.length < 40; i = s.indexOf(qq, i + 1)) {
    const a = at(map[i]), b = at(map[i + qq.length - 1]);
    const r = document.createRange(); r.setStart(a[0], a[1]); r.setEnd(b[0], b[1] + 1);
    const rs = [...r.getClientRects()].filter((x) => x.width > 0 && x.height > 0);
    if (!rs.length) continue;
    const x0 = Math.min(...rs.map((x) => x.left)), y0 = Math.min(...rs.map((x) => x.top));
    const x1 = Math.max(...rs.map((x) => x.right)), y1 = Math.max(...rs.map((x) => x.bottom));
    const lines = [];   // one box per rendered line (rects of inline tags on one line merged)
    for (const x of rs) {
      const l = lines.find((m) => Math.abs(m[1] - x.top) < 3 || Math.abs(m[3] - x.bottom) < 3);
      if (l) { l[0] = Math.min(l[0], x.left); l[1] = Math.min(l[1], x.top); l[2] = Math.max(l[2], x.right); l[3] = Math.max(l[3], x.bottom); }
      else lines.push([x.left, x.top, x.right, x.bottom]);
    }
    // baseline: an inline box's top is its baseline minus the font's ascent (canvas measures the ascent)
    const el = a[0].parentElement, cs = getComputedStyle(el), cx = document.createElement('canvas').getContext('2d');
    cx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;   // cs.font is '' with a font-stretch
    const asc = cx.measureText('Hg').fontBoundingBoxAscent, em = parseFloat(cs.fontSize);
    out.push({box: [x0 + scrollX, y0 + scrollY, x1 - x0, y1 - y0],
              lines: lines.map((l) => [l[0] + scrollX, l[1] + scrollY, l[2] - l[0], l[3] - l[1],
                                       Math.min(asc, l[3] - l[1]), em])});
  }
  return out;
}
"""


async def text_box(p, sel, clip=None):
    """Box of a "texts" entry in page css px, or None. Plain text -> the phrase itself (DOM Range), preferring
    an occurrence inside clip; falls back to the first element containing it. "css=..." -> that element."""
    if not sel.startswith('css='):
        hits = await p.evaluate(FIND, sel)
        hits = [h['box'] + [h['lines']] for h in hits]   # [x, y, w, h, lines]
        if clip:
            inside = [b for b in hits if clip[0] - 2 <= b[0] and b[0] + b[2] <= clip[0] + clip[2] + 2
                      and clip[1] - 2 <= b[1] and b[1] + b[3] <= clip[1] + clip[3] + 2]
            hits = inside or hits
        if hits:
            return hits[0][:4], hits[0][4]
    b = await page_box(p, sel)
    return b, None


async def page_box(p, sel):
    """Element box in page CSS px (x, y, w, h), or None."""
    try:
        bb = await loc(p, sel).bounding_box(timeout=4000)
    except Exception:
        return None
    if not bb:
        return None
    sx, sy = await p.evaluate('[scrollX, scrollY]')
    return [bb['x'] + sx, bb['y'] + sy, bb['width'], bb['height']]


async def shoot_clip(p, path, measure, vw, vh):
    """Screenshot a page-css-px box from measure() without a full-page capture (which breaks on very tall pages:
    lazy content shifts and Chromium blanks captures past ~16k px): grow the viewport to fit the box, scroll it
    into view, measure again (layout may have moved), then shoot it in viewport coordinates. Returns the box
    in page css px, so text boxes measured afterwards line up with the image."""
    clip = await measure()
    if clip[3] > vh or clip[0] + clip[2] > vw:
        await p.set_viewport_size({'width': max(vw, int(clip[0] + clip[2]) + 1), 'height': max(vh, int(clip[3]) + 1)})
    await p.evaluate('y=>{document.documentElement.style.scrollBehavior="auto";window.scrollTo(0,y)}', max(0, clip[1]))
    await p.wait_for_timeout(700)
    clip = await measure()
    sy = await p.evaluate('scrollY')
    vp = p.viewport_size
    if clip[1] < sy or clip[1] + clip[3] > sy + vp['height']:   # scroll was clamped at the page end: try again
        await p.evaluate('y=>window.scrollTo(0,y)', max(0, clip[1] + clip[3] - vp['height']))
        await p.wait_for_timeout(400)
        clip = await measure()
        sy = await p.evaluate('scrollY')
    await screenshot(p, path, clip={'x': clip[0], 'y': clip[1] - sy, 'width': clip[2], 'height': clip[3]})
    return clip


async def screenshot(p, path, **kw):
    """Written under another name, then moved over: a Short's assets are hard links to the long-form's."""
    tmp = path + '.tmp.png'
    await p.screenshot(path=tmp, **kw)
    os.replace(tmp, path)


def same_picture(a, b):
    """SSIM of two images, both scaled to 360x360 (1.0 = identical): does a fresh capture still match a PNG?"""
    import subprocess
    r = subprocess.run(['ffmpeg', '-v', 'info', '-nostats', '-i', a, '-i', b, '-lavfi',
                        '[0]scale=360:360,format=gray[x];[1]scale=360:360,format=gray[y];[x][y]ssim', '-f', 'null', '-'],
                       capture_output=True, text=True)
    m = re.search(r'All:([\d.]+)', r.stderr)
    return float(m.group(1)) if m else 0.0


async def shoot_one(b, out, n, t):
    """One target. Plain url -> old behaviour (<n>.png viewport + <n>-tall.png). With any of view / click /
    scroll / element / clip -> just <n>.png, cropped at capture time, plus <n>.json with measured boxes."""
    vw, vh = (int(x) for x in t.get('view', '%dx%d' % (VW, VH)).split('x'))
    ctx = await b.new_context(viewport={'width': vw, 'height': vh}, device_scale_factor=SCALE, locale='en-US',
                              user_agent=UA)
    try:
        p = await open_page(ctx, t['url'])
        if 'wait' in t:   # seconds: let intro animations / lazy content finish before anything else
            await p.wait_for_timeout(int(float(t['wait']) * 1000))
        for c in t.get('click', []):
            try:
                await loc(p, c).click(timeout=4000)
                await p.wait_for_timeout(int(t.get('click_wait', 900)))
            except Exception as e:
                print('warn %s: click %r failed (%s)' % (n, c, str(e).split('\n')[0][:90]))
        special = any(k in t for k in ('view', 'click', 'scroll', 'element', 'clip'))
        if not special:
            if not BOXES_ONLY:
                await screenshot(p, f'{out}/{n}.png')
                h = await p.evaluate('document.documentElement.scrollHeight')
                await screenshot(p, f'{out}/{n}-tall.png', full_page=True,
                                   clip={'x': 0, 'y': 0, 'width': vw, 'height': min(h, TALL)})
            clip = [0, 0, vw, vh]
        else:
            if 'scroll' in t:
                bb = await page_box(p, t['scroll'])
                if bb:
                    await p.evaluate('y=>window.scrollTo(0,y)', max(0, bb[1] - int(t.get('scroll_margin', 40))))
                    await p.wait_for_timeout(600)
                else:
                    print('warn %s: scroll target %r not found' % (n, t['scroll']))
            sy = await p.evaluate('scrollY')
            pad = int(t.get('pad', 24))
            png = f'{out}/.{n}-boxes-only.png' if BOXES_ONLY else f'{out}/{n}.png'   # boxes-only: thrown away
            if 'element' in t:
                sels = t['element'] if isinstance(t['element'], list) else [t['element']]

                async def measure():
                    bbs = [await page_box(p, x) for x in sels]
                    if not all(bbs):
                        raise RuntimeError('element %r not found' % sels[bbs.index(None)])
                    x0, y0 = min(b[0] for b in bbs), min(b[1] for b in bbs)
                    x1, y1 = max(b[0] + b[2] for b in bbs), max(b[1] + b[3] for b in bbs)
                    return [max(0, x0 - pad), max(0, y0 - pad), x1 - x0 + 2 * pad, y1 - y0 + 2 * pad]
                clip = await shoot_clip(p, png, measure, vw, vh)
            elif 'clip' in t:
                fixed = list(t['clip'])

                async def measure():
                    return fixed
                clip = await shoot_clip(p, png, measure, vw, vh)
            else:
                clip = [0, sy, vw, vh]
                await screenshot(p, png, clip=dict(zip(('x', 'y', 'width', 'height'), [0, 0, vw, vh])))
        sc, old, jf = SCALE, None, f'{out}/{n}.json'
        if BOXES_ONLY:   # keep the existing PNG: measure at its scale and merge into its json
            tmp = f'{out}/.{n}-boxes-only.png'
            old = json.load(open(jf)) if os.path.exists(jf) else None
            if old and os.path.exists(f'{out}/{n}.png'):
                sc = old['w'] / clip[2]
                sim = same_picture(tmp, f'{out}/{n}.png')
                if abs(clip[3] * sc - old['h']) > 0.02 * old['h'] or sim < 0.9:
                    os.remove(tmp)
                    raise RuntimeError('page differs from %s.png now (similarity %.2f), boxes would be off: '
                                       're-shoot it with these texts instead' % (n, sim))
            os.remove(tmp)
        boxes, lines = {}, {}
        px = lambda bb: [round((bb[0] - clip[0]) * sc), round((bb[1] - clip[1]) * sc), round(bb[2] * sc), round(bb[3] * sc)]
        for text in t.get('texts', []):
            bb, ls = await text_box(p, text, clip)
            boxes[text] = bb and px(bb)
            if ls:   # [x, y, w, h, baseline below y, font size], image px
                lines[text] = [px(l[:4]) + [round(l[4] * sc), round(l[5] * sc)] for l in ls]
            if not bb:
                print('warn %s: text %r not found' % (n, text))
        size = [old['w'], old['h']] if old else [round(clip[2] * sc), round(clip[3] * sc)]
        if old:
            boxes = dict(old['boxes'], **boxes)
            lines = dict(old.get('lines', {}), **lines)
        # write a new file, never into the old one: a Short's assets are hard links to the long-form's.
        # "lines": a phrase's box per rendered line (for k.underline_text on a phrase that wraps)
        json.dump({'w': size[0], 'h': size[1], 'boxes': boxes, 'lines': lines}, open(jf + '.tmp', 'w'), indent=1)
        os.replace(jf + '.tmp', jf)
        print('ok', n, '%dx%d' % tuple(size), (await p.title())[:60],
              '| boxes: %d/%d found' % (sum(1 for v in boxes.values() if v), len(boxes)) if boxes else '')
    finally:
        await ctx.close()


async def main(out, tg):
    """Returns the number of targets that failed."""
    failed = 0
    os.makedirs(out, exist_ok=True)
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path=chrome_path(pw))
        sem = asyncio.Semaphore(int(os.environ.get('SHOOT_JOBS', '3')))   # 3 pages at once on the one browser

        async def one(n, t):
            nonlocal failed
            async with sem:
                try:
                    await shoot_one(b, out, n, t)
                except Exception as e:
                    failed += 1
                    print('fail', n, str(e).split('\n')[0][:150])
        await asyncio.gather(*(one(n, t) for n, t in tg.items()))
        await b.close()
    return failed


if __name__ == '__main__':
    BOXES_ONLY = '--boxes-only' in sys.argv
    sys.argv = [a for a in sys.argv if a != '--boxes-only']
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    n_failed = asyncio.run(main(sys.argv[1], targets(sys.argv[2:])))
    if n_failed:
        sys.exit('%d screenshot(s) failed' % n_failed)
