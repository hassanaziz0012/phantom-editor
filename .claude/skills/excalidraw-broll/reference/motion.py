"""Motion patterns the user approved, as working scenes: ghost outlines, ink early + focus, lift, glide, dominoes, load,
characters, one map, a full hook. `rg -n "^def s_"`, then read only the one you need. Copy the technique, not the layout.
Texts and times belong to their own videos (P vs NP explained, closed-source cloning, singularity)."""
import blocks, cast             # noqa
import doodles as D             # noqa
from plumbing.core import S, T, sfx
from sketch import *            # noqa
from sketch import Sk


def A(c, phrase, end=False, back=0.6): return T(phrase, after=c.t0 - back, end=end)
def at(c, phrase, off=0.0, lo=0.5): return max(A(c, phrase) + off, c.t0 + lo)
def K(c, kw, name): return Sk(c, name, kw.get('prev_face', False), kw.get('next_face', False), face=kw.get('face', True))


# ---- the board is never bare
def circles(k, t_np, t_h, t_ov, tn=None, th=None):
    k.ellipse('np', 560, 560, 760, 620, t=t_np, stroke=VIOLET, fill=VIO_BG, sw=3.4)
    k.ellipse('h', 1060, 560, 760, 620, t=t_h, stroke=RED, fill=RED_BG, sw=3.4)
    k.ellipse('ov', 810, 560, 230, 500, t=t_ov, stroke=ORANGE, fill=YEL_BG, fs='solid', sw=3)
    k.text('nl', 290, 520, 'NP', 90, t=tn or t_np + 0.2, color=VIOLET)
    k.text('hl', 990, 520, 'NP-hard', 76, t=th or t_h + 0.2, color=RED)
def npc(k, t):
    k.text('ol', 810, 80, 'NP-complete', 70, t=t, color=ORANGE, align='c', w=600)
    k.arrow('oa', [(810, 175), (810, 300)], t=t + 0.2, head=20, stroke=ORANGE, sw=3.4)


def s_outline(c, **kw):
    """Pencil outlines from the first frame, each part inked on its word."""
    k = K(c, kw, 'venn'); a, b, o = at(c, 'NP problems on one'), at(c, 'NP hard problems'), at(c, 'overlap')
    circles(k, a, b, o); npc(k, at(c, 'NP complete problems'))
    k.ghost('np', 'h', step=0.45, d=0.9)
    # the two names appear in pencil as he names the topic, before the circles exist
    for i, (x, y, s, ph, until) in enumerate(((1090, 535, '?', 'NP-hard', b), (755, 520, '?', 'NP-complete', o))):
        k.text('q%d' % i, x, y, s, 110, t=at(c, ph), color=GREY, anim='pop')
        k.js("tl.to('#@@-q%d',{opacity:0,duration:0.25},%.3f);" % (i, k.L(until)))
    k.text('q2', 330, 505, '?', 110, t=at(c, 'both of these'), color=GREY, anim='pop'); k.js("tl.to('#@@-q2',{opacity:0,duration:0.25},%.3f);" % k.L(a))
    # keep the hand busy: the outlines are gone over again as he says he'll draw them
    k.arrow('rel', [(600, 190), (810, 110), (1020, 190)], t=at(c, 'relate to'), both=True, stroke=GREY, sw=4, dash=[14, 12])
    k.js("tl.to('#@@-rel',{opacity:0,duration:0.3},%.3f);" % k.L(a - 0.2))
    g = at(c, 'bunch of circles')
    for i, cx in enumerate((560, 1060)):
        k.ellipse('re%d' % i, cx, 560, 776, 636, t=g + 0.55 * i, d=0.8, stroke='#5c636a', sw=3, rough_=1.6); k.js("tl.to('#@@-re%d',{opacity:0,duration:0.3},%.3f);" % (i, k.L((a, b)[i]) + 0.2))
    return k.done()


def s_ink_early(c, **kw):
    """Inked at once; the words then light up each part while the rest dims."""
    k = K(c, kw, 'venn'); t0 = c.t0 + 0.45
    a, b, o, z = at(c, 'NP problems on one'), at(c, 'NP hard problems'), at(c, 'overlap'), at(c, 'NP complete problems')
    circles(k, t0, t0 + 0.35, o, tn=at(c, 'NP-hard'), th=at(c, 'NP-hard', 0.25)); npc(k, z)
    k.arrow('rel', [(600, 180), (810, 110), (1020, 180)], t=at(c, 'relate to'), both=True, stroke=GREY, sw=4)
    k.text('rq', 810, 175, 'related how?', 54, t=at(c, 'relate to', 0.25), align='c', w=500, color=GREY)
    k.js("tl.to('#@@-rel,#@@-rq',{opacity:0,duration:0.3},%.3f);" % k.L(a - 0.3))
    both = ('np', 'nl', 'h', 'hl')
    k.focus(('np', 'nl'), a, among=both)
    k.focus(('h', 'hl'), b, among=both)
    k.focus((), o, among=both, lo=0.5)
    return k.done()


# ---- the camera and real pages
IMG = 'assets/img/artemis.png'
def page(k): return k.shot('sh', IMG, 110, 70, w=1330, url='github.com/google/artemis')


def s_glide(c, **kw):
    """Walk the viewer round a page: few slow moves, each arriving on its word."""
    k = K(c, kw, 'glide'); s = page(k)
    for i, (phrase, view, line, z) in enumerate((('software', (1400, 640, 380, 200), (1418, 774, 184, 30), 1.9), ('MCP server', (240, 640, 700, 200), (258, 720, 132, 32), 1.7),
                                                 ('Google', (20, 90, 700, 200), (26, 108, 152, 32), 1.7), ('Android phone', (1400, 330, 380, 300), (1420, 398, 283, 30), 1.9))):
        t = at(c, phrase); k.push(s.r_img(*view), max(t - 1.0, c.t0 + 0.5), z=z); k.underline_text('u%d' % i, [s.r_img(*line)], t + 0.3)
    return k.done()


def s_lift(c, **kw):
    """The quoted lines are pulled out of the page as readable cards."""
    k = K(c, kw, 'lift'); s = page(k)
    ts = [at(c, 'open source', lo=0.9), at(c, 'MCP server'), at(c, 'Google'), at(c, 'Android phone')]
    k.lift('c0', s, s.r_img(1414, 768, 200, 42), ts[0], 260, 150, 700, out=ts[2] - 0.35, tilt=-1.5)
    k.lift('c1', s, s.r_img(244, 713, 300, 46), ts[1], 520, 420, 800, out=ts[2] - 0.3, tilt=1.2)
    k.lift('c2', s, s.r_img(14, 98, 176, 54), ts[2], 180, 110, 640, tilt=-1)
    card = k.lift('c3', s, s.r_img(1408, 366, 346, 96), ts[3], 300, 400, 1125)
    k.underline_text('u', [card.r_img(1420, 398, 283, 30), card.r_img(1420, 428, 112, 30)], ts[3] + 0.65, color=GREEN, sw=7)
    return k.done()


# ---- draw the verb
G = 830; X0, GAP, DW, DH = 240, 190, 84, 392
SET = [('one NP-complete', ORANGE, YEL_BG), ('Sudoku', VIOLET, VIO_BG), ('password hashes', BLUE, BLUE_BG), ('proof of work', GREEN, GREEN_BG), ('all of NP', RED, RED_BG)]
def s_domino(c, **kw):
    """The big payoff: each domino lands, the robot strains, everything falls."""
    k = K(c, kw, 'domino'); k.line('gr', 120, G + 3, 1470, G + 3, stroke=INK, sw=3.4)
    ds = [cast.domino(k, 'd%d' % i, X0 + i * GAP, G, DW, DH, lab, st, fl, color='#1e1e1e', size=46) for i, (lab, st, fl) in enumerate(SET)]
    first = (X0 - 160, G - DH - 40, 420, DH + 90)
    for i in range(1, 5): k.js("tl.set('#@@-d%d',{opacity:0},0);" % i)
    k.look(first, z=1.55, at=(760, 520))
    k.drop('d0', c.t0 + 0.72, h=900, jolt=16)
    k.push((X0 - 60, G - DH - 60, 300, DH + 80), at(c, 'really fast', -0.3), z=1.75, d=0.55, ease='expo.inOut')
    k.text('fs', 400, G - DH + 30, 'solve this\none fast', 52, t=at(c, 'np complete problem'), color=ORANGE); k.js("tl.to('#@@-fs',{opacity:0,duration:0.25},%.3f);" % k.L(at(c, 'every single', -0.3)))
    t = at(c, 'every single', -0.2); k.pull(t, d=0.7, ease='expo.inOut')
    for i in range(1, 5):
        k.js("tl.to('#@@-d%d',{opacity:1,duration:0.05},%.3f);" % (i, k.L(t + 0.5 + i * 0.42) - 0.3))
        k.js("tl.fromTo('#@@-d%d',{y:-900},{y:0,duration:0.3,ease:'power2.in'},%.3f);" % (i, k.L(t + 0.5 + i * 0.42) - 0.3)); sfx('impact-bass-1', t + 0.5 + i * 0.42, 0.16)
        k.jolt(t + 0.5 + i * 0.42, 7, 3)
    k.text('lt', 760, 150, 'all of NP leans on one', 72, t=at(c, 'reduce to all'), align='c', w=1200, color=GREY)
    go = at(c, 'any single'); k.js("tl.to('#@@-lt',{opacity:0,duration:0.2},%.3f);" % k.L(go - 0.9))
    b = cast.bot(k, 'rb', 165, G - 36, s=0.95, mood='sneaky', moods=('strain', 'shock', 'smug'), t=at(c, 'if you can find'), enter='walk')
    k.push((60, G - DH - 60, 460, DH + 90), at(c, 'one np', -0.45), z=1.6, d=0.55, ease='expo.inOut')
    b.mood('strain', at(c, 'one np')); b.shake(at(c, 'one np', 0.2), d=1.6, amp=3); cast.tilt(k, ds[0], 8, at(c, 'one np', 0.3), 1.5, 'power1.inOut')
    k.pull(go - 0.25, d=0.5, ease='expo.inOut'); b.mood('shock', go + 0.5)
    cast.topple(k, ds, go)
    for i, (ph, s) in enumerate((('inverting', 'hashes: open'), ('proof of work', 'blockchains: open'))):
        k.text('w%d' % i, 300 + i * 620, 330, s, 66, t=at(c, ph), color=RED)
    end = at(c, 'all of that'); k.slam('al', 760, 120, 'ALL OF IT', 170, end, color=RED, jolt=16); b.mood('smug', end + 0.2)
    return k.done()


def s_load(c, **kw):
    """The load drops on you, box by box, each on its word."""
    k = K(c, kw, 'load'); g = 900; w = lambda p, o=0: at(c, p, o)
    k.line('gr', 120, g, 1440, g, stroke=INK, sw=3.4); k.text('ht', 760, 90, 'open source: everyone carries it', 60, align='c', w=1200, color=GREEN)
    for i, (x, dx) in enumerate(((250, -420), (430, -420), (1090, 420), (1270, 420))):
        D.person(k, 'h%d' % i, x, g - 100, s=1.25, color='#868e96')
        k.js("tl.fromTo('#@@-h%d',{x:0,opacity:1},{x:%d,opacity:0,duration:0.7,ease:'power2.in',immediateRender:false},%.3f);" % (i, dx, k.L(w('closed source')) + 0.1 * i))
    k.js("tl.to('#@@-ht',{opacity:0,duration:0.25},%.3f);" % k.L(w('closed source')))
    m = cast.me(k, 'me', 760, g - 52, s=1.3, mood='happy', moods=('shock', 'strain', 'panic'))
    m.mood('shock', w('closed source', 0.3)); m.mood('strain', w('responsibility', -0.1))
    cast.load(k, m, [('code', 'all the code', w('responsibility'), INK, '#fff'), ('sec', 'security', w('security'), RED, RED_BG),
                     ('feat', 'new features', w('new features'), BLUE, BLUE_BG), ('every', 'EVERYTHING', w('everything'), ORANGE, YEL_BG)])
    k.text('jy', 1130, 560, 'just you', 72, t=w('now solely'), color=RED); m.mood('panic', w('everything'), hop=False)
    return k.done()


# ---- characters: the robot alone (moods), or you against the robot (one running story)
def s_robot_moods(c, **kw):
    k = K(c, kw, 'gauge'); r, a = at(c, 'reduce'), at(c, 'not the answer')
    D.gauge(k, 'g', 520, 560, 320, t=at(c, 'hiding'), to_deg=140, label=None); k.text('gl', 520, 640, 'chance of finding bugs', 50, align='c', color=GREY); k.text('lt', 520, 720, 'a little lower', 60, t=r + 0.6, align='c', color=ORANGE)
    b = cast.bot(k, 'rb', 1120, 760, s=1.6, mood='calm', moods=('sleep', 'shock', 'smug'), t=at(c, 'somewhat agree'), enter='walk'); b.mood('sleep', r + 0.2); b.zzz(r + 0.4)
    b.mood('shock', at(c, 'but making')); k.js("tl.to('[id^=\"@@-rb-z\"]',{opacity:0,duration:0.15},%.3f);" % k.L(at(c, 'but making')))
    k.text('cs', 1120, 150, 'closed source = safe', 64, t=at(c, 'whole app'), align='c', w=760); k.strike('st', 820, 195, 600, t=a, sw=7); b.mood('smug', a + 0.2)
    return k.done()


def s_story(c, **kw):
    k = K(c, kw, 'story'); G = 850; w = lambda p, o=0: at(c, p, o)
    k.line('gr', 110, G, 1470, G, stroke=INK, sw=3.4)
    k.rect('bx', 600, 430, 380, 416, stroke=INK, fill='#343a40', fs='solid', sw=3.4); k.text('ya', 790, 590, 'your app', 64, align='c', w=380, color='#fff', code=True); D.padlock(k, 'pl', 790, 285, w=130)
    m = cast.me(k, 'me', 1230, G - 62, s=1.5, mood='smug', moods=('shock', 'panic', 'calm', 'happy', 'sad'))
    b = cast.bot(k, 'rb', 300, G - 56, s=1.4, mood='calm', moods=('sneaky', 'happy', 'strain', 'smug', 'shock'), t=w('models', -0.2), enter='walk')
    b.mood('sneaky', w("don't really")); b.walk(470, w('source code'), 0.6)
    v = w('vulnerabilities')
    for i, (x, y) in enumerate(((660, 490), (920, 520), (680, 760), (900, 780))): k.cross('x%d' % i, x, y, 1.1, t=v - 0.3 + 0.13 * i, snd=(i == 0))
    b.mood('happy', v); b.hop(v + 0.1, n=2); m.mood('shock', v + 0.25); m.sweat(v + 0.4)
    k.js("tl.to('#@@-x0,#@@-x1,#@@-x2,#@@-x3',{opacity:0,duration:0.3},%.3f);" % k.L(w('hiding', -0.4)))
    b.walk(300, w('somewhat agree', -0.2), 0.8); b.mood('calm', w('somewhat agree', 0.7)); m.mood('smug', w('hiding', -0.2))
    # the sheet: hide the source
    k.poly('sh', [(560, 846), (572, 470), (600, 300), (700, 262), (880, 262), (980, 300), (1008, 470), (1022, 846), (960, 826), (900, 848), (830, 826), (760, 848), (690, 826), (620, 848)], closed=True, stroke=INK, fill='#ced4da', fs='solid', sw=3.4)
    k.text('sht', 790, 520, "can't see\nme", 60, align='c', w=400); k.js("tl.to('#@@-ya',{opacity:0,duration:0.02},%.3f);tl.to('#@@-ya',{opacity:1,duration:0.02},%.3f);" % (k.L(w('hiding', 0.2)), k.L(w('not the answer')) - 0.15))
    k.drop(['sh', 'sht'], w('hiding', 0.25), h=900, hit='pop-low', jolt=6)
    k.text('q', 300, 325, '?', 120, t=w('reduce'), align='c', w=100, color=ORANGE, anim='pop'); k.js("tl.to('#@@-q',{opacity:0,duration:0.2},%.3f);" % k.L(w('but making')))
    k.text('bl', 300, 240, 'a bit harder', 56, t=w('reduce', 0.3), align='c', w=500, color=ORANGE); k.js("tl.to('#@@-bl',{opacity:0,duration:0.2},%.3f);" % k.L(w('but making')))
    b.mood('sneaky', w('but making')); b.walk(430, w('whole app'), 0.8)
    n = w('not the answer'); b.mood('smug', n)
    k.js("tl.fromTo('#@@-sh,#@@-sht',{x:0,rotation:0,opacity:1},{x:-1500,rotation:-24,opacity:1,duration:0.45,ease:'power3.in',immediateRender:false},%.3f);" % (k.L(n) - 0.2)); sfx('whoosh', n, 0.25)
    k.jolt(n + 0.2, 10); m.mood('shock', n + 0.2); m.hop(n + 0.25)
    # reverse engineering
    r = w('reverse engineer'); k.push((230, 380, 800, 480), r - 0.3, z=1.45, d=0.55, ease='expo.inOut'); b.mood('strain', r); b.shake(r + 0.1, 1.6, 4)
    e = w('entire app'); k.pull(e - 0.6, d=0.6, ease='expo.inOut')
    k.rect('cl', 140, 130, 360, 250, t=e, stroke=CLAUDE, fill=CLAUDE_BG, fs='solid', sw=3.4); k.text('clt', 320, 205, "robot's\nyour app", 52, t=e + 0.15, align='c', w=340, code=True)
    b.mood('happy', e + 0.1); b.hop(e + 0.2, n=2); m.mood('panic', e + 0.3); m.sweat(e + 0.5, n=3)
    my = w('done that myself'); m.mood('smug', my); k.text('mm', 1180, 250, "ok, I've done\nthis too", 58, t=my + 0.1, align='c', w=520, color=GREEN); k.js("tl.to('#@@-mm',{opacity:0,duration:0.25},%.3f);" % k.L(w('but it can')))
    # and the holes
    s = w('security vulnerabilities'); b.mood('sneaky', w('but it can', 0.1)); b.walk(480, w('also find'), 0.5)
    for i, (x, y) in enumerate(((660, 490), (920, 520), (680, 760), (900, 780), (790, 510), (790, 740))): k.cross('y%d' % i, x, y, 1.1, t=s + 0.12 * i, snd=(i % 2 == 0))
    m.mood('panic', s + 0.3); m.shake(s + 0.35, 0.8); m.sweat(s + 0.4, n=3)
    f = w('need the source'); k.slam('ns', 1005, 70, 'no source needed', 108, f, color=RED, jolt=12); b.mood('smug', f + 0.3); m.mood('sad', f + 0.5)
    return k.done()


# ---- one map (explainers): everything learned stays where it was put, the camera travels
NP, P, HARD, LENS = (560, 560, 820, 720), (400, 640, 300, 240), (1130, 560, 640, 640), (890, 560, 140, 430)
box = lambda e: (e[0] - e[2] / 2, e[1] - e[3] / 2, e[2], e[3])
VIEWS = {'all': (0, 0, 1920, 1080, 1.0),
         'P': box(P) + (2.3,), 'NP': (170, 250, 760, 560, 1.32), 'lens': box(LENS) + (1.9,), 'hard': (930, 300, 520, 500, 1.5), 'rim': (1000, 460, 440, 240, 2.0)}
def map_words(c):
    w = lambda p, o=0: at(c, p, o)
    return dict(talk=w("let's talk"), hard0=w('NP-hard'), npc0=w('NP-complete'), both=w('both of these'), rel=w('relate to'), imp=w('important that'), draw=w('bunch of circles'), np=w('NP problems on one'), h=w('NP hard problems'), ov=w('overlap'), npc=w('NP complete problems'),
                sum=w('NP complete basically'), hardest=w('hardest set'), rev=w('to review'), quick=w('check quickly'), sol=w('Given the solution'), again=w('NP complete is'), hp=w('hardest possible'), still=w('still inside'),
                chk=w('still check'), when=w('But when it comes'), may=w('may or'), notin=w('in the NP set'), why=w('Why'), out=w('outside that overlap'), cchk=w('cannot check'), csol=w('can not solve'), notp=w('not in P'), notnp=w('not in NP either'))
def map_world(k, W):
    k.ellipse('np', *NP, stroke=VIOLET, fill=VIO_BG, sw=3.6); k.text('nl', 260, 330, 'NP', 78, color=VIOLET)
    k.ellipse('p', *P, stroke=BLUE, fill=BLUE_BG, fs='solid', sw=3.4); k.text('pl', 400, 570, 'P', 76, align='c', w=200, color=BLUE); k.text('pn', 400, 660, 'solve fast', 34, align='c', w=280, color=BLUE)
    k.ellipse('h', *HARD, t=W['h'], stroke=RED, fill=RED_BG, sw=3.6); k.text('hl', 1190, 400, 'NP-hard', 64, t=W['h'] + 0.2, align='c', w=360, color=RED)
    k.ellipse('ov', *LENS, t=W['ov'], stroke=ORANGE, fill=YEL_BG, fs='solid', sw=3.4)
    k.text('ol', 890, 70, 'NP-complete', 64, t=W['npc'], align='c', w=500, color=ORANGE); k.arrow('oa', [(890, 158), (890, 325)], t=W['npc'] + 0.2, head=20, stroke=ORANGE, sw=3.4)
    k.ghost('h', 'ov', t=W['hard0'], step=W['npc0'] - W['hard0'])
    for sid, x, y, t, z in (('q1', 1190, 480, W['hard0'], W['h']), ('q2', 890, 480, W['npc0'], W['ov'])):
        k.text(sid, x, y, '?', 120, t=t, align='c', w=100, color='#5c636a', anim='pop'); k.js("tl.to('#@@-%s',{opacity:0,duration:0.2},%.3f);" % (sid, k.L(z)))
    # what we learn about each region stays on the map
    D.flag(k, 'fl', 872, 520, t=W['hardest'], color=ORANGE, fill='#fff', s=0.62)
    k.text('ft', 890, 545, 'hardest\nin NP', 29, t=W['hardest'] + 0.2, align='c', w=140, color='#1e1e1e')
    k.check('c1', 480, 300, 0.9, t=W['quick']); k.text('c1t', 515, 275, 'check fast', 42, t=W['quick'] + 0.1, color=GREEN)
    k.check('c2', 890, 660, 0.7, t=W['chk']); k.text('c2t', 890, 685, 'check\nfast', 29, t=W['chk'] + 0.1, align='c', w=130, color=GREEN)
    k.cross('x1', 1060, 540, 0.9, t=W['cchk']); k.text('x1t', 1095, 510, "can't check fast", 38, t=W['cchk'] + 0.1, color=RED)
    k.cross('x2', 1060, 640, 0.9, t=W['csol']); k.text('x2t', 1095, 610, "can't solve fast", 38, t=W['csol'] + 0.1, color=RED)


def s_map(c, **kw):
    k = K(c, kw, 'map'); W = map_words(c); map_world(k, W)
    k.travel(VIEWS, [(None, 'P'), (W['talk'] - 0.2, 'all'), (W['sum'] - 0.2, 'lens'), (W['rev'] - 0.2, 'NP'), (W['again'] - 0.2, 'lens'), (W['when'], 'all'),
                     (W['may'] - 0.2, 'hard'), (W['out'] - 0.2, 'rim'), (W['notp'] - 0.1, 'all')])
    for i, (e, t, col) in enumerate(((LENS, W['both'], GREY), (HARD, W['rel'], GREY), (NP, W['imp'], GREY), (HARD, W['draw'], GREY), (NP, W['np'], VIOLET), (LENS, W['still'], ORANGE),
                                     (LENS, W['hp'], ORANGE), (HARD, W['may'] + 0.3, RED), (P, W['notp'], BLUE), (NP, W['notnp'], VIOLET))):
        k.pulse('pu%d' % i, e[0], e[1], e[2] + 30, e[3] + 30, t, col)
    return k.done()


# ---- a whole hook: outlines, camera, weight and characters together
HG = 850   # the hook's ground line


def app(k, sid, x, y, w, h, color=INK, fill='#fff', n=5):
    k.rect(sid, x, y, w, h, stroke=color, fill=fill, fs='solid', sw=3.4); ids = [sid]
    k.line(sid + 'b', x, y + 46, x + w, y + 46, stroke=color, sw=2.6); ids.append(sid + 'b')
    for i in range(n):
        k.line('%sl%d' % (sid, i), x + 36, y + 90 + i * (h - 120) / n, x + 36 + (w - 90) * (0.55 + 0.4 * ((i * 37) % 10) / 10), y + 90 + i * (h - 120) / n, stroke=color, sw=6); ids.append('%sl%d' % (sid, i))
    return ids


def s_hook_lock(c, **kw):
    k = K(c, kw, 'lock'); w = lambda p, o=0: at(c, p, o); k.line('gr', 110, HG, 1470, HG, stroke=INK, sw=3.4)
    app(k, 'ap', 480, 360, 520, 486); k.text('ya', 740, 295, 'your app', 54, align='c', w=500, color=GREY)
    m = cast.me(k, 'me', 1230, HG - 60, s=1.45, mood='happy', moods=('smug', 'calm'), t=c.t0 + 0.35)
    D.padlock(k, 'pl', 740, 420, w=300); k.drop('pl', w('closed source', 0.15), h=1000, jolt=18, vol=0.3)
    m.mood('smug', w('closed source', 0.3)); m.hop(w('closed source', 0.32))
    k.text('sf', 1230, 330, 'safe from AI', 64, t=w('protect', -0.35), align='c', w=520, color=GREEN)
    b = cast.bot(k, 'rb', 270, HG - 54, s=1.35, mood='sneaky', moods=('smug',), t=w('protect', -0.2), enter='walk')
    k.push((90, 440, 400, 400), w('them from', -0.1), z=1.7, d=0.35, ease='expo.inOut')
    return k.done()


def s_hook_clone(c, **kw):
    k = K(c, kw, 'clone'); w = lambda p, o=0: at(c, p, o, 0.3); k.line('gr', 110, HG, 1470, HG, stroke=INK, sw=3.4)
    app(k, 'ap', 130, 500, 330, 346); D.padlock(k, 'pl', 295, 580, w=150)
    b = cast.bot(k, 'rb', 610, HG - 56, s=1.4, mood='strain', moods=('happy',)); b.shake(c.t0 + 0.3, 0.5, 5)
    t = w('cloning')
    for i, (x, y) in enumerate(((800, 90), (1130, 90), (800, 400), (1130, 400))):
        ids = app(k, 'c%d' % i, x, y, 300, 270, BLUE, BLUE_BG, 4); tt = k.L(t) + i * 0.17
        sel = ','.join('#@@-' + s for s in ids)
        k.js("tl.fromTo('%s',{opacity:0,x:%d,y:%d,scale:0.25,transformOrigin:'%dpx %dpx'},{opacity:1,x:0,y:0,scale:1,transformOrigin:'%dpx %dpx',duration:0.3,ease:'back.out(1.4)'},%.3f);" % (sel, 610 - x - 150, 640 - y - 135, x + 150, y + 135, x + 150, y + 135, tt))
        sfx('pop', t + i * 0.17 + 0.1, 0.25)
    b.mood('happy', t); b.hop(t + 0.1, n=4)
    k.slam('cl', 450, 130, 'cloned!', 140, w('features', -0.25), color=RED, w=600, jolt=16)
    return k.done()


def s_hook_moat(c, **kw):
    k = K(c, kw, 'moat'); w = lambda p, o=0: at(c, p, o); k.line('g1', 110, HG, 560, HG, stroke=INK, sw=3.4); k.line('g2', 850, HG, 1470, HG, stroke=INK, sw=3.4)
    k.poly('mo', [(560, HG), (585, 960), (825, 960), (850, HG)], closed=True, stroke=BLUE, fill=BLUE_BG, sw=3.4)
    k.curve('wv', [(566, 872), (630, 860), (700, 876), (770, 860), (844, 874)], stroke=BLUE, sw=4)
    k.rect('cb', 960, 480, 400, 366, stroke=INK, fill='#e9ecef', fs='solid', sw=3.4)
    for i, x in enumerate((900, 1300)):
        k.rect('tw%d' % i, x, 400, 120, 446, stroke=INK, fill='#e9ecef', fs='solid', sw=3.4)
        for j in range(3): k.rect('bt%d%d' % (i, j), x + j * 43, 366, 34, 36, stroke=INK, fill='#e9ecef', fs='solid', sw=2.4)
    k.text('yc', 1160, 640, 'your code', 54, align='c', w=260, code=True)
    m = cast.me(k, 'me', 1160, 446, s=0.95, mood='smug', moods=('shock', 'panic'))
    k.text('mq', 705, 960, 'moat', 46, t=w('moat'), align='c', w=300, color=BLUE); k.js("tl.fromTo('#@@-mo,#@@-wv',{y:0},{y:-10,duration:0.18,yoyo:true,repeat:1,ease:'power2.out',immediateRender:false},%.3f);" % k.L(w('moat')))
    b = cast.bot(k, 'rb', 320, HG - 46, s=1.15, mood='calm', moods=('sneaky', 'smug'), t=c.t0 + 0.4, enter='walk'); b.mood('sneaky', w('moat', 0.3))
    k.rect('br', 520, HG - 18, 370, 22, stroke=ORANGE, fill=YEL_BG, fs='solid', sw=3.4); k.drop('br', w('protection', -0.25), h=700, hit='pop-low', vol=0.35, jolt=8)
    b.walk(800, w('protection', -0.1), 1.1); m.mood('shock', w('against')); m.hop(w('against', 0.05)); b.mood('smug', w('against', 0.45))
    k.push((560, 330, 760, 520), w('against', -0.1), z=1.35, d=0.4, ease='expo.inOut')
    return k.done()
