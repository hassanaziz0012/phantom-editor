"""Scene blocks for listicle videos ("7 things...", "5 mistakes..."): a chapter card per item and a recap.
Optional: use them only when the video really is a numbered list. Configure LIST from scenes.py:

    blocks.LIST.update(title='7 tasks for idle agents', recap_title='7 things my agents do for me',
                       items=['Filter job listings', 'Take lectures & exams', ...])

Then in board():  (T('number two'), blocks.s_listcard, dict(n=2, sub='...', item_at=T(...), sub_at=T(...)))
and the recap:    (T('so those are'), blocks.s_listcard, dict(recap=True))
Change the right-hand side (big number + sub line) per video if you want the cards to feel different; e.g. swap
the circled number for a doodle of the item, or put the list on the right.
"""
from plumbing.core import sfx
from sketch import Sk, INK, GREY, LGREY, FAINT, RED, RED_BG, GREEN, GREEN_BG, BLUE, BLUE_BG, ORANGE, YEL_BG, VIOLET, VIO_BG

LIST = dict(title='', recap_title='', items=[])
COLS = [(BLUE, BLUE_BG), (VIOLET, VIO_BG), (GREEN, GREEN_BG), (ORANGE, YEL_BG), (RED, RED_BG)]


def col(n):
    return COLS[(n - 1) % len(COLS)]


def tag(n):
    """tag=(n, label) for Sk(..., tag=blocks.tag(n)) on the other scenes of item n."""
    return (n, LIST['items'][n - 1]) if LIST['items'] else None


def s_listcard(c, n=1, sub='', sub_at=None, item_at=None, head_at=None, recap=False, check_x=None, **kw):
    items = LIST['items']
    k = Sk(c, 'list%d' % (0 if recap else n), kw.get('prev_face', False), kw.get('next_face', False),
           face=kw.get('face', True))
    x0, y0 = 150, 250
    step = min(98, 700 / max(1, len(items) - 1))
    # long lists (10+ items): shrink the circles and labels with the row step so rows never overlap
    cs = min(70, int(step - 6))
    fz = min(44, int(step * 0.74))
    nz = int(cs * 0.55)
    if check_x is None:   # with the face square the big number sits further left: the ticks clear it
        check_x = 860 if k.face and not recap else 975
    title = LIST['recap_title'] if recap else LIST['title']
    k.text('ttl', x0, 140, title, 46, t=head_at, color=INK if recap else GREY)
    k.underline('ttlu', x0, 205, min(620, len(title) * 23), t=head_at and head_at + 0.4,
                color=ORANGE if recap else LGREY)
    for i, name in enumerate(items):
        y = y0 + i * step
        num = i + 1
        cc, bg = col(num)
        if recap or num < n:
            k.box('n%d' % num, x0, y, cs, cs, str(num), nz, stroke=cc if recap else GREY, shape='ellipse',
                  color=INK if recap else GREY, sw=2.2)
            k.text('i%d' % num, x0 + cs + 25, y + 6 * cs / 70, name, fz, color=INK if recap else GREY)
            k.check('ck%d' % num, check_x, y + cs * 0.43, 1.0 if recap else 0.9,
                    t=(c.t0 + 0.55 + i * 0.22) if recap else None, snd=(i % 2 == 0))
        elif num == n:
            k.mark('mk', x0 + cs + 10, y + 4 * cs / 70, len(name) * fz * 0.52 + 40, cs - 8, t=item_at, color=bg)
            k.box('n%d' % num, x0, y, cs, cs, str(num), nz + 2, stroke=cc, fill=bg, fs='solid', shape='ellipse',
                  t=c.t0 + 0.25, sw=3)
            k.text('i%d' % num, x0 + cs + 25, y + 4 * cs / 70, name, fz + 2, t=item_at)
        else:
            k.box('n%d' % num, x0, y, cs, cs, str(num), nz, stroke=LGREY, shape='ellipse', color=LGREY, sw=2)
            k.line('ph%d' % num, x0 + cs + 30, y + cs * 0.68, x0 + cs + 30 + 260 + (i * 53) % 140, y + cs * 0.68, stroke=FAINT, sw=3,
                   rough_=1.5)
    if recap:
        sfx('sparkle', c.t0 + 0.6, 0.25)
        return k.done()
    cc, bg = col(n)
    # with the face square in the bottom-right corner, the big number moves up and left to clear it
    cx, cy, ew, eh, sw_, sy = (1200, 400, 480, 470, 560, 690) if k.face else (1390, 470, 560, 540, 860, 800)
    k.ellipse('big', cx, cy, ew, eh, t=c.t0 + 0.15, d=0.6, stroke=cc, fill=bg, sw=4, gap=11, fw=2.6)
    # Excalifont digits sit high in their 400 px line box: cy - 205 puts the glyph's centre on the ellipse's
    nfs = 400 if n < 10 else 330   # two digits fill the ellipse edge to edge at 400
    k.text('num', cx, cy - nfs * 0.5125, str(n), nfs, t=c.t0 + 0.35, align='c', w=600, anim='pop', color=INK)
    sfx('pop', c.t0 + 0.45, 0.3)
    if sub:
        k.text('sub', cx, sy, sub, 46, t=sub_at or c.t0 + 0.9, align='c', w=sw_, color=INK)
    return k.done()
