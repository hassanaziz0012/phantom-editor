#!/usr/bin/env python3
"""Render progress for render.sh, deterministic and cheap: one line, no tokens spent reading logs.
    python3 progress.py "<project>/broll"
Follows render.sh's stage (research/render-stage.txt). During 'chrome' it reads the window list render.sh wrote
(research/render-windows.tsv): a window is done when its renders/win/<sha1>.mp4 exists. For the window being
rendered (and for a WIN_CACHE=0 render of the whole film) it counts the frames HyperFrames has already encoded into
work-*/video-only.mp4 (H.264 slices with first_mb == 0 in the mdat). The time left comes from the speed so far. During 'assemble' it reads ffmpeg's -progress file. Reads only the bytes added since the last call (state in
renders/.progress.json), so it is safe to run every few seconds. render.sh also writes its output to
research/progress.txt every 30 s.
"""
import glob
import json
import os
import struct
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
from plumbing.core import probe_length  # noqa: E402

FPS = 30
TAIL_MIN = 2.0   # audio mux, loudness pass, contact sheet, delivery (minutes)


def duration(path):
    try:
        return probe_length(path)
    except (subprocess.CalledProcessError, ValueError):   # a file still being written
        return None


def birth(path):
    out = subprocess.run(['stat', '-c', '%W', path], capture_output=True, text=True).stdout.strip()
    b = int(out) if out.isdigit() else 0
    return b or os.stat(path).st_mtime


def count(path, state):
    """Frames in an unfinished mp4 (no moov yet). Resumes from the saved offset."""
    st = state if state.get('path') == path else {'path': path, 'off': None, 'n': 0}
    with open(path, 'rb') as f:
        if st['off'] is None:   # locate mdat payload
            i = 0
            while True:
                f.seek(i)
                h = f.read(16)
                if len(h) < 8:
                    return st
                sz, typ = struct.unpack('>I4s', h[:8])
                if typ == b'mdat':
                    st['off'] = i + (16 if sz == 1 else 8)
                    break
                if sz < 8:
                    return st
                i += sz
        f.seek(st['off'])
        data = f.read()
    p = 0
    while p + 5 <= len(data):
        ln = struct.unpack('>I', data[p:p + 4])[0]
        if ln == 0 or p + 4 + ln > len(data):
            break
        if data[p + 4] & 0x1f in (1, 5) and data[p + 5] & 0x80:
            st['n'] += 1
        p += 4 + ln
    st['off'] += p
    return st


def plan_info(broll):
    try:   # a --test render follows its own plan
        current = open(os.path.join(broll, 'research', 'render-plan.current')).read().strip()
    except OSError:
        current = ''
    try:
        p = json.load(open(os.path.join(broll, os.environ.get('RENDER_PLAN') or current or 'research/render-plan.json')))
        return p['packed_total'], p['span'][1] - p['span'][0]
    except (OSError, ValueError, KeyError):
        return None, None


def encoded(broll, folder, since=0.0):
    """(seconds encoded so far, work folder, its video) of the newest HyperFrames work folder in `folder`."""
    works = [w for w in glob.glob(os.path.join(broll, folder, 'work-*')) if os.path.getmtime(w) >= since]
    if not works:
        return 0.0, None, None
    work = max(works, key=os.path.getmtime)
    vid = os.path.join(work, 'video-only.mp4')
    if not os.path.exists(vid):
        return 0.0, work, None
    sf = os.path.join(broll, 'renders', '.progress.json')
    try:
        state = json.load(open(sf))
    except (OSError, ValueError):
        state = {}
    st = count(vid, state)
    try:
        json.dump(st, open(sf, 'w'))
    except OSError:
        pass
    return st['n'] / FPS, work, vid


def windows_line(broll, film):
    """Chrome stage, one render per window. None when this render has no window list (WIN_CACHE=0)."""
    tsv = os.path.join(broll, 'research', 'render-windows.tsv')
    try:
        rows = [l.rstrip('\n').split('\t') for l in open(tsv) if l.strip()]
        start = os.path.getmtime(tsv)
        todo = [(os.path.join(broll, r[2]), float(r[4])) for r in rows if r[3] == 'miss']
    except (OSError, ValueError, IndexError):
        return None
    left = [(p, s) for p, s in todo if not os.path.exists(p)]
    ready, cached = len(rows) - len(left), len(rows) - len(todo)
    if not left:
        return 'chrome done (%d sections, %d of them cached); next: ffmpeg assemble' % (len(rows), cached)
    total = sum(s for _, s in todo)
    done = total - sum(s for _, s in left)
    since = max([start] + [os.path.getmtime(p) for p, _ in todo if os.path.exists(p)])
    done += min(encoded(broll, os.path.join('renders', 'win'), since - 1)[0], left[0][1])
    head = 'chrome %.0f%%  section %d of %d%s  %.0f / %.0f s rendered' % (
        100 * done / total, ready + 1, len(rows), ' (%d cached)' % cached if cached else '', done, total)
    if done < min(20, 0.3 * total):   # Chrome's start-up dominates the first seconds
        return head + '  (too early to estimate)'
    eta = (time.time() - start) / 60 * (total - done) / done
    return head + '  ~%.0f min left (+~%.0f min assemble/finish)' % (eta, film / 60 if film else TAIL_MIN)


def assemble_line(broll, film):
    """ffmpeg -progress file of the assemble stage."""
    try:
        kv = dict(l.strip().split('=', 1) for l in open(os.path.join(broll, 'research', 'assemble-progress.txt'))
                  if '=' in l)
    except OSError:
        return 'assemble: starting ffmpeg'
    done = int(kv.get('out_time_us', '0') or 0) / 1e6
    speed = kv.get('speed', '?').strip()
    if not film:
        return 'assemble: %.0f s written (%s)' % (done, speed)
    pct = min(100.0, 100 * done / film)
    try:
        sp = float(speed.rstrip('x'))
        eta = ' ~%.0f min left' % ((film - done) / sp / 60) if sp > 0 and pct >= 5 else ''   # ffmpeg's speed still counts its start-up before that
    except ValueError:
        eta = ''
    return 'assemble (ffmpeg) %.0f%%  %.0f / %.0f s  %s%s' % (pct, done, film, speed, eta)


def main(broll):
    try:
        stage = open(os.path.join(broll, 'research', 'render-stage.txt')).read().strip()
    except OSError:
        stage = ''
    packed_total, film = plan_info(broll)
    if stage == 'assemble':
        print(assemble_line(broll, film))
        return
    if stage in ('verify', 'qc', 'sheet', 'deliver'):
        print('render finishing: %s (a minute or two)' % stage)
        return
    if stage in ('wait-face', 'build', 'layout'):
        print('render stage: %s' % stage)
        return
    if stage == 'done':
        print('render done')
        return
    line = windows_line(broll, film) if stage == 'chrome' else None
    if line:
        print(line)
        return
    total = packed_total or duration(os.path.join(broll, 'assets', 'video', 'face.mp4'))
    done_s, work, vid = encoded(broll, 'renders')
    if not work:
        print('chrome starting' if stage == 'chrome' else 'render not started')
        return
    if not vid:
        m = (time.time() - os.path.getmtime(work)) / 60
        print('chrome preparing: extracting video frames / loading page (%.0f min in)' % m)
        return
    mins = max((time.time() - birth(vid)) / 60, 0.01)
    rate = done_s / mins   # seconds of video per minute
    if not total:
        print('chrome: %.1f s done, %.1f s/min' % (done_s, rate))
        return
    pct = min(100.0, 100 * done_s / total)
    if pct >= 99.9:
        print('chrome done (%.0f s); next: ffmpeg assemble' % total)
        return
    eta = (total - done_s) / rate if rate > 0 else float('nan')
    tail = film / 60 if film else TAIL_MIN   # assemble runs at very roughly 1x realtime
    print('chrome %.0f%%  %.1f / %.1f s rendered  %.1f s/min  ~%.0f min left (+~%.0f min assemble/finish)'
          % (pct, done_s, total, rate, eta, tail))


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(os.path.abspath(sys.argv[1]))
