"""Style-free HyperFrames build plumbing.

  setup(...)           project paths, size, audio, and the video's own CSS
  S(t, fn, **kw)       register a scene starting at t (s); it lasts until the next scene starts
  sfx(name, hit, vol)  place an SFX so its measured peak lands on `hit`
  build()              write compositions/<id>.html per scene and index.html

A scene function is fn(c, **kw) -> (body_html, css, js). Inside all three, @@ is replaced by the
scene id: prefix every selector/id with it (a bare class selector hits other scenes).
`c` is a Ctx: c.p = scene id, c.t0/c.dur = start/length, c.L(t_abs) = scene-local time,
c.end(back) = local time `back` s before the scene ends. JS runs with `tl` (the scene timeline)
and HELPERS_JS in scope.
"""
import json, math, os, re, subprocess

from .anchors import T, load as load_transcript  # noqa: F401  (re-exported for scenes)

CFG = dict(
    root='.', total=None, fps=30, width=1920, height=1080,
    transcript='research/words.txt',
    voice='assets/audio/voice.m4a', voice_volume=1.0,
    bgm=None, bgm_volume=0.13, bgm_fade_in=1.5,
    peaks='research/sfx-peaks.json',
    css='',           # video's shared CSS, injected into every scene
    js='',            # video's extra shared JS helpers
    head='',          # extra tags for index.html <head> (fonts, ...)
    bg='#000',        # index.html page background (seen only where no scene paints)
    sfx_nudge=None,
    underlay='',      # raw html placed in the root before the scene hosts (e.g. the face <video>)
    overlay='',       # raw html placed in the root after the scene hosts (e.g. a picture-in-picture <video>)
    main_js='',       # js added to the main timeline `tl` in index.html (animates underlay / overlay clips)
)

SCENES, SFX = [], []
HOSTS = []   # (sid, t0, dur, fn name) of every B-roll scene, filled by build()


def setup(**kw):
    unknown = set(kw) - set(CFG)
    if unknown:
        raise TypeError('unknown setup keys: %s' % sorted(unknown))
    CFG.update(kw)
    CFG['root'] = os.path.abspath(CFG['root'])
    if CFG['transcript'] and os.path.exists(path(CFG['transcript'])):
        load_transcript(path(CFG['transcript']))
    if CFG['total'] is None:
        CFG['total'] = round(probe_length(path(CFG['voice'])), 3)


def path(rel):
    return os.path.join(CFG['root'], rel)


def probe_length(p):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


# ---------------------------------------------------------------- registry
def S(t, fn, **kw):
    SCENES.append(dict(t=round(t, 3), fn=fn, kw=kw))


def sfx(name, hit, vol=0.4):
    SFX.append((name, hit, vol))


class Ctx:
    def __init__(self, sid, t0, dur):
        self.p, self.t0, self.dur = sid, t0, dur

    def L(self, t_abs):
        return round(max(0.0, t_abs - self.t0), 3)

    def end(self, back=0.0):
        return round(self.dur - back, 3)


# ---------------------------------------------------------------- shared js (motion only, no look)
HELPERS_JS = r"""
const Q=s=>document.querySelectorAll(s);
const IN=(s,t,o={})=>tl.fromTo(s,{opacity:0,filter:`blur(${o.b??8}px)`,x:o.x??0,y:o.y??0,scale:o.s??1},{opacity:1,filter:'blur(0px)',x:0,y:0,scale:1,duration:o.d??0.55,ease:o.e??'expo.out',stagger:o.st??0},t);
const OUT=(s,t,o={})=>tl.to(s,{opacity:0,filter:`blur(${o.b??6}px)`,duration:o.d??0.22,ease:'power3.in',stagger:o.st??0},t);
const SLAM=(s,t,o={})=>tl.fromTo(s,{opacity:0,scale:o.s??1.4,rotation:o.r??0},{opacity:1,scale:1,rotation:o.r??0,duration:o.d??0.24,ease:'power4.out'},t);
const POP=(s,t,st=0,o={})=>tl.fromTo(s,{opacity:0,scale:o.s??0.55},{opacity:1,scale:1,duration:o.d??0.5,ease:'back.out(1.6)',stagger:st},t);
const WIPE=(s,t,d=0.5,dir='l')=>tl.fromTo(s,{clipPath:dir=='l'?'inset(0 100% 0 0)':'inset(100% 0 0 0)'},{clipPath:'inset(0 0% 0 0)',duration:d,ease:'power3.inOut'},t);
const DRAW=(s,t,d=0.4,e='power2.inOut')=>{Q(s).forEach(el=>{const L=el.getTotalLength?el.getTotalLength():2000;el.style.strokeDasharray=(L+40)+' '+(L+40);tl.fromTo(el,{strokeDashoffset:L+60},{strokeDashoffset:0,duration:d,ease:e},t)})};
const COUNT=(s,t,a,b,d,fmt,e='power2.out')=>{const o={v:a};const els=Q(s);const set=()=>els.forEach(el=>el.textContent=fmt(o.v));set();tl.to(o,{v:b,duration:d,ease:e,onUpdate:set},t)};
const SET=(s,t,v)=>tl.set(s,v,t);
const fmtInt=v=>Math.round(v).toLocaleString('en-US');
"""

BASE_CSS = '#root{position:absolute;inset:0;overflow:hidden}\n'


# ---------------------------------------------------------------- writers
def _comp(cid, css, body, js, root_attrs=''):
    return ('<template>\n<style>\n%s</style>\n'
            '<div id="root" data-composition-id="%s" data-width="%d" data-height="%d"%s>\n%s\n</div>\n'
            '<script>\n(()=>{\nconst tl=gsap.timeline({paused:true});\n%s\nwindow.__timelines["%s"]=tl;\n})();\n</script>\n'
            '</template>\n') % (css, cid, CFG['width'], CFG['height'], root_attrs, body, js, cid)


def _write(rel, text):
    with open(path(rel), 'w') as f:
        f.write(text)


def _lane(lanes, start, end):
    """First lane free at `start`; opens a new lane instead of overlapping."""
    for i, busy_until in enumerate(lanes):
        if busy_until <= start + 1e-6:
            lanes[i] = end
            return i
    lanes.append(end)
    return len(lanes) - 1


def write_scene(sid, body, css, js):
    _write('compositions/%s.html' % sid, _comp(
        sid, BASE_CSS + CFG['css'] + '\n' + css.replace('@@', sid), body.replace('@@', sid),
        HELPERS_JS + CFG['js'] + '\n' + js.replace('@@', sid)))


def write_index(hosts, audio, rel='index.html', total=None, main_js=None):
    _write(rel, """<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=%(w)d, height=%(h)d" />
<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
%(head)s
<style>
*{margin:0;padding:0;box-sizing:border-box}
html,body{margin:0;width:%(w)dpx;height:%(h)dpx;overflow:hidden;background:%(bg)s}
#root{width:100%%;height:100%%}
</style>
</head>
<body>
<div id="root" data-composition-id="main" data-start="0" data-duration="%(total).3f" data-width="%(w)d" data-height="%(h)d">
%(hosts)s
%(audio)s
</div>
<script>
(()=>{
const tl = gsap.timeline({ paused: true });
%(main_js)s
window.__timelines["main"] = tl;
})();
</script>
</body>
</html>
""" % dict(w=CFG['width'], h=CFG['height'], head=CFG['head'], bg=CFG['bg'], total=CFG['total'] if total is None else total,
           hosts='\n'.join(hosts), audio='\n'.join(audio), main_js=CFG['main_js'] if main_js is None else main_js))


def _audio_clips():
    total = CFG['total']
    out = ['<audio id="voice" class="clip" src="%s" data-start="0" data-duration="%.3f" data-track-index="10" data-volume="%.2f"></audio>'
           % (CFG['voice'], total, CFG['voice_volume'])]
    if CFG['bgm']:
        out.append('<audio id="bgm" class="clip" src="%s" data-start="0" data-duration="%.3f" data-track-index="11" '
                   'data-volume="%.2f" data-fade-in="%.2f"></audio>' % (CFG['bgm'], total, CFG['bgm_volume'], CFG['bgm_fade_in']))
    if not SFX:
        return out
    lanes = []
    for k, file, start, slot, vol in _sfx_placed():
        out.append('<audio id="sfx%03d" class="clip" src="%s" data-start="%.3f" data-duration="%.3f" data-track-index="%d" data-volume="%.2f"></audio>'
                   % (k, file, start, slot, 12 + _lane(lanes, start, start + slot), vol))
    return out


def _sfx_placed():
    """Every SFX with its place on the timeline: [(k, file, start, slot, vol)], in time order. The one formula for
    both the preview audio clips and the ffmpeg mix: the peak lands on the hit, the slot is the file's real
    length in whole frames. k numbers the sfx in time order (skipped ones keep their number)."""
    if not SFX:
        return []
    total, fps = CFG['total'], CFG['fps']
    peaks = json.load(open(path(CFG['peaks'])))
    nudge = 1.0 / fps if CFG['sfx_nudge'] is None else CFG['sfx_nudge']
    out = []
    for k, (name, hit, vol) in enumerate(sorted(SFX, key=lambda x: x[1])):
        p = peaks[name]
        start = max(0.0, hit - p['peak'] + nudge)
        slot = min(math.floor(p['duration'] * fps) / fps, total - start)
        if slot > 0:
            out.append((k, p['file'], start, slot, vol))
    return out


def _edge_ms(t):
    """A clip edge at time t, in whole ms: snapped to the nearest frame, then 0.3-1 ms BEFORE that frame.
    HyperFrames shows a clip while start <= t < start + duration and picks a video frame with
    floor((t - start) * fps). Edges rounded to the nearest ms on their own (%.3f) land up to 0.5 ms AFTER
    their frame: back-to-back clips then left one frame that no clip covered (the black page showed: a black
    flash at a window start, Nov 2026), and a late start shows the previous video frame. Up to 8 ms early is
    safe (tested)."""
    fps = CFG['fps']
    k = round(t * fps)
    return max(0, -(-k * 1000 // fps) - 1)


def clip_span(t0, t1):
    """data-start / data-duration attributes for a clip on t0..t1. Clips that meet share one edge exactly."""
    s, e = _edge_ms(t0), _edge_ms(t1)
    return 'data-start="%d.%03d" data-duration="%d.%03d"' % (s // 1000, s % 1000, (e - s) // 1000, (e - s) % 1000)


def shift_span(t0, t1, by):
    """Film span t0..t1 moved by `by` seconds (whole frames), added up in frame numbers. A cut exactly between two
    frames must round once: media_start(t0) and clip_span(t0 + by) can round that tie to different frames, and the
    face then runs one frame off until the clip ends."""
    fps = CFG['fps']
    n = round(by * fps)
    return (round(t0 * fps) + n) / fps, (round(t1 * fps) + n) / fps


def media_start(t):
    """data-media-start value for source time t: its frame plus a quarter frame. HyperFrames floors the media
    time, so 621.333 (%.3f of the frame at 621.3333) showed the frame before it (tested, Nov 2026)."""
    fps = CFG['fps']
    return '%.4f' % ((round(t * fps) + 0.25) / fps)


def check_cover(rel, frames, tracks=('0', '1')):
    """Fail if a frame of root composition `rel` has no clip on these tracks: it would render the black page."""
    fps = CFG['fps']
    spans = sorted((float(m.group(1)), float(m.group(1)) + float(m.group(2))) for m in re.finditer(
        r'<(?:video|div) [^>]*?data-start="([\d.]+)" data-duration="([\d.]+)"[^>]*?data-track-index="(\d+)"',
        open(path(rel)).read()) if m.group(3) in tracks)
    holes, j, reach = [], 0, -1.0
    for n in range(frames):
        t = n / fps
        while j < len(spans) and spans[j][0] <= t:
            reach = max(reach, spans[j][1])
            j += 1
        if not t < reach:
            holes.append('%.3f' % t)
    if holes:
        raise SystemExit('%s: %d frame(s) covered by no clip (black frames) at %s' % (rel, len(holes), ', '.join(holes[:10])))


def _host(sid, start, dur, label):
    return ('<div id="%s" data-composition-id="%s" data-composition-src="compositions/%s.html" %s '
            'data-track-index="1" data-track-kind="graphics" data-width="%d" data-height="%d" '
            'style="z-index:1" data-label="%s"></div>' % (sid, sid, sid, clip_span(start, start + dur),
                                                         CFG['width'], CFG['height'], label))


def audio_events():
    """Everything the film's soundtrack needs, for mixing it with ffmpeg instead of in the browser:
    {'total', 'voice': [file, vol], 'bgm': [file, vol, fade_in] or None, 'sfx': [[file, start, slot, vol], ...]}"""
    total = CFG['total']
    ev = dict(total=total, voice=[CFG['voice'], CFG['voice_volume']],
              bgm=[CFG['bgm'], CFG['bgm_volume'], CFG['bgm_fade_in']] if CFG['bgm'] else None, sfx=[])
    for _, file, start, slot, vol in _sfx_placed():
        ev['sfx'].append([file, round(start, 3), round(slot, 3), vol])
    return ev


def pack_windows(beats, pad):
    """Render windows for a Short's non-face beats: (exact [a, z, o], rounded for render-plan.json, packed length).

    beats: [start, end, 'face' | 'stacked' | 'broll'] in Short time. Each window is a run of B-roll beats plus
    `pad` s of blank either side, with edges on a 3-frame (0.1 s) grid: HyperFrames starts a scene at a whole ms,
    and a shift of a multiple of 100 ms (= 3 frames) keeps that rounding identical to the whole-Short render.
    A window is clamped to the film's end as build() gives it to the last scene, CFG['total'] (rounded to the
    ms). Clamped to the unrounded frame time instead, a last B-roll beat stuck out of its window for every
    length whose frame count is 2 mod 3, and the build failed (render-issues B11).
    Windows are packed back to back: [a, z, o] = Short time a..z sits at o in the packed render."""
    fps, end = CFG['fps'], CFG['total']
    wins = []
    for a, z, k in beats:
        if k == 'face':
            continue
        w = [max(0.0, 3 * math.floor((a - pad) * fps / 3 + 1e-6) / fps),
             min(end, 3 * math.ceil((z + pad) * fps / 3 - 1e-6) / fps)]
        if wins and w[0] <= wins[-1][1] + 1e-6:
            wins[-1][1] = max(wins[-1][1], w[1])
        else:
            wins.append(w)
    o_fr, exact, packed = 0, [], []
    for a, z in wins:
        exact.append([a, z, o_fr / fps])   # unrounded: Chrome's scene placement uses these
        packed.append([round(a, 4), round(z, 4), round(o_fr / fps, 4)])
        o_fr += round((z - a) * fps)
    return exact, packed, o_fr / fps


def write_packed(rel, windows, underlay, total):
    """A second root composition with only the given windows of the film, back to back (no audio, no overlay).
    windows: [(a, z, o)] film span a..z is placed at o in the packed file. Hosts are shifted, scenes unchanged.
    A span may start or end on the cut between two scenes (build.py's pieces), so everything is compared in frames, and
    a scene ends on the frame number the next one starts on: t0 + dur can round a half-frame tie the other way."""
    hosts = []
    fps = CFG['fps']
    begins = [h[1] for h in HOSTS]
    for sid, t0, dur, label in HOSTS:
        end = next((b for b in begins if abs(b - (t0 + dur)) < 1e-6), t0 + dur)
        k0, k1 = round(t0 * fps), round(end * fps)
        for a, z, o in windows:
            if round(a * fps) <= k0 and k1 <= round(z * fps):
                # Shift by whole frames, on the frame numbers: a float sum like o + t0 - a can fall on the other side of
                # a half-frame tie than t0 alone, moving a scene one frame against the same scene in another packing
                # (a Short's per-window render, the long-form window cache) and so its animation too.
                n = round((o - a) * fps)
                ks, ke = k0 + n, k1 + n
                hosts.append(_host(sid, ks / fps, (ke - ks) / fps, label))
                break
        else:
            if any(k0 < round(z * fps) and k1 > round(a * fps) for a, z, _ in windows):
                raise ValueError('scene %s (%.3f-%.3f) is not inside one render window' % (sid, t0, t0 + dur))
            # else: outside every window (a RENDER_SPAN test render): left out
    # root length on the same edge as the last clip, so Chrome renders no frame past the last window
    write_index([underlay] + hosts, [], rel=rel, total=_edge_ms(total) / 1000.0, main_js='')


def build(only=None):
    """Write every scene (or only the ids in `only`) and index.html."""
    if CFG['total'] is None:
        raise RuntimeError('call setup(...) before build()')
    os.makedirs(path('compositions'), exist_ok=True)
    SCENES.sort(key=lambda s: s['t'])
    hosts = []
    HOSTS.clear()
    for i, sc in enumerate(SCENES):
        sid = 's%02d' % (i + 1)
        t0 = sc['t']
        dur = round((SCENES[i + 1]['t'] if i + 1 < len(SCENES) else CFG['total']) - t0, 3)
        if dur <= 0:
            raise ValueError('scene %s (%s) at %.3f has no length' % (sid, sc['fn'].__name__ if sc['fn'] else 'FACE', t0))
        if sc['fn'] is None:          # a gap: nothing hosted, the underlay shows through
            continue
        body, css, js = sc['fn'](Ctx(sid, t0, dur), **sc['kw'])
        if only is None or sid in only:
            write_scene(sid, body, css, js)
        end = SCENES[i + 1]['t'] if i + 1 < len(SCENES) else CFG['total']   # unrounded: hosts meet exactly
        HOSTS.append((sid, t0, end - t0, sc['fn'].__name__))
        hosts.append(_host(sid, t0, end - t0, sc['fn'].__name__))
    write_index([CFG['underlay']] + hosts + [CFG['overlay']], _audio_clips())
    # 4th column 'noface': a B-roll scene registered with face=False (no picture-in-picture over it)
    # 5th column (Shorts): the scene's layout, stacked or full
    _write('scene-list.txt', ''.join('s%02d %7.2f %s%s%s\n' % (i + 1, sc['t'], sc['fn'].__name__ if sc['fn'] else 'FACE',
                                                             ' noface' if sc['kw'].get('face') is False else '',
                                                             ' ' + sc['kw']['layout'] if sc['kw'].get('layout') else '')
                                     for i, sc in enumerate(SCENES)))
    print('scenes', len(SCENES), 'sfx', len(SFX), 'total %.2fs' % CFG['total'])
