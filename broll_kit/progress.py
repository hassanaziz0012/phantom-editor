#!/usr/bin/env python3
"""Render progress for render.sh, deterministic and cheap: one line, no tokens spent reading logs.
    python3 progress.py "<project>/broll"
    python3 progress.py "<project>/broll" --watch PID     render.sh runs this next to itself (PID = render.sh)
    python3 progress.py "<project>/broll" --end CODE      and this when it stops
Follows render.sh's stage (research/render-stage.txt). During 'chrome' it reads the window list render.sh wrote
(research/render-windows.tsv): a window is done when its renders/win/<sha1>.mp4 exists. For the window being
rendered (and for a WIN_CACHE=0 render of the whole film) it counts the frames HyperFrames has already encoded into
work-*/video-only.mp4 (H.264 slices with first_mb == 0 in the mdat). The time left comes from the speed so far. During 'assemble' it reads ffmpeg's -progress file. Reads only the bytes added since the last call (state in
renders/.progress.json), so it is safe to run every few seconds. --watch writes the line to research/progress.txt
and the same thing as numbers to research/progress.json every 3 s; the Phantom app draws its bar from that file
(app/native/src/engine/renders.rs): {state: running|done|failed, stage, text, share: 0-1 of the whole render,
left: minutes or null, test, started, at}. A "running" file whose `at` stands still is a render that was cut off.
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
EVERY = 3.0      # seconds between two looks of --watch
# How long each part takes against the others, for one bar over the whole render: Chrome draws ~43 s of video a
# minute, assemble runs at very roughly 1x realtime. Fixed, so the bar never goes back; `left` uses the real speed.
CHROME_RATE = 43.0
PREP_MIN = 0.5
FINISH = {'verify': 0.0, 'qc': 0.1, 'sheet': 0.85, 'deliver': 0.95}   # where in the finishing part each stage starts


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


def step(line, text, part=0.0, left=None):
    """What a stage says: the line, the words for the app, how much of the stage is done, the minutes it still needs."""
    return {'line': line, 'text': text, 'part': min(max(part, 0.0), 1.0), 'left': left}


def windows_step(broll, film):
    """Chrome stage: the pieces (scenes) of render-windows.tsv. None when this render has no window list (WIN_CACHE=0)."""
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
        return step('chrome done (%d sections, %d of them cached); next: ffmpeg assemble' % (len(rows), cached), 'Scenes drawn', 1.0, 0.0)
    total = sum(s for _, s in todo)
    done = total - sum(s for _, s in left)
    since = max([start] + [os.path.getmtime(p) for p, _ in todo if os.path.exists(p)])
    one_run = os.path.exists(os.path.join(broll, 'research', 'render-batch.on'))   # every missing piece in one Chrome run
    drawn = encoded(broll, os.path.join('renders', 'win'), since - 1)[0]
    if one_run:
        done = min(drawn, total)
        ready += sum(1 for i in range(len(left)) if sum(s for _, s in left[:i + 1]) <= done)
        ready = min(ready, len(rows) - 1)
    else:
        done += min(drawn, left[0][1])
    head = 'chrome %.0f%%  section %d of %d%s  %.0f / %.0f s rendered' % (
        100 * done / total, ready + 1, len(rows), ' (%d cached)' % cached if cached else '', done, total)
    text = 'Drawing section %d of %d' % (ready + 1, len(rows)) if len(rows) > 1 else 'Drawing the scenes'
    if done < min(20, 0.3 * total):   # Chrome's start-up dominates the first seconds
        return step(head + '  (too early to estimate)', text, done / total)
    eta = (time.time() - start) / 60 * (total - done) / done
    return step(head + '  ~%.0f min left (+~%.0f min assemble/finish)' % (eta, film / 60 if film else TAIL_MIN), text, done / total, eta)


def assemble_step(broll, film):
    """ffmpeg -progress file of the assemble stage."""
    text = 'Putting the film together'
    try:
        kv = dict(l.strip().split('=', 1) for l in open(os.path.join(broll, 'research', 'assemble-progress.txt'))
                  if '=' in l)
    except OSError:
        return step('assemble: starting ffmpeg', text)
    done = int(kv.get('out_time_us', '0') or 0) / 1e6
    speed = kv.get('speed', '?').strip()
    if not film:
        return step('assemble: %.0f s written (%s)' % (done, speed), text)
    pct = min(100.0, 100 * done / film)
    left = None
    try:
        sp = float(speed.rstrip('x'))
        if sp > 0 and pct >= 5:   # ffmpeg's speed still counts its start-up before that
            left = max(0.0, film - done) / sp / 60
    except ValueError:
        pass
    eta = '' if left is None else ' ~%.0f min left' % left
    return step('assemble (ffmpeg) %.0f%%  %.0f / %.0f s  %s%s' % (pct, done, film, speed, eta), text, pct / 100, left)


def stage_of(broll):
    try:
        return open(os.path.join(broll, 'research', 'render-stage.txt')).read().strip()
    except OSError:
        return ''


def look(broll, stage):
    """The step the render is at."""
    packed_total, film = plan_info(broll)
    if stage == 'assemble':
        return assemble_step(broll, film)
    if stage in FINISH:
        return step('render finishing: %s (a minute or two)' % stage, 'Checking the finished video', FINISH[stage], TAIL_MIN * (1 - FINISH[stage]))
    if stage in ('wait-face', 'build', 'layout'):
        return step('render stage: %s' % stage, 'Getting your face video ready' if stage == 'wait-face' else 'Checking the scenes')
    if stage == 'done':
        return step('render done', 'Done', 1.0, 0.0)
    found = windows_step(broll, film) if stage == 'chrome' else None
    if found:
        return found
    text = 'Drawing the scenes'
    total = packed_total or duration(os.path.join(broll, 'assets', 'video', 'face.mp4'))
    done_s, work, vid = encoded(broll, 'renders')
    if not work:
        return step('chrome starting' if stage == 'chrome' else 'render not started', text)
    if not vid:
        m = (time.time() - os.path.getmtime(work)) / 60
        return step('chrome preparing: extracting video frames / loading page (%.0f min in)' % m, text)
    mins = max((time.time() - birth(vid)) / 60, 0.01)
    rate = done_s / mins   # seconds of video per minute
    if not total:
        return step('chrome: %.1f s done, %.1f s/min' % (done_s, rate), text)
    pct = min(100.0, 100 * done_s / total)
    if pct >= 99.9:
        return step('chrome done (%.0f s); next: ffmpeg assemble' % total, text, 1.0, 0.0)
    eta = (total - done_s) / rate if rate > 0 else None
    tail = film / 60 if film else TAIL_MIN   # assemble runs at very roughly 1x realtime
    return step('chrome %.0f%%  %.1f / %.1f s rendered  %.1f s/min  ~%s min left (+~%.0f min assemble/finish)'
                % (pct, done_s, total, rate, '?' if eta is None else '%.0f' % eta, tail), text, pct / 100, eta)


def to_draw(broll, packed_total):
    """Seconds of video this render has to draw: cached windows cost nothing."""
    try:
        rows = [l.rstrip('\n').split('\t') for l in open(os.path.join(broll, 'research', 'render-windows.tsv')) if l.strip()]
        return sum(float(r[4]) for r in rows if r[3] == 'miss')
    except (OSError, ValueError, IndexError):
        return packed_total or 60.0


def overall(broll, stage, at):
    """(share of the whole render that is done, minutes left or None)."""
    packed_total, film = plan_info(broll)
    parts = {'prep': PREP_MIN, 'chrome': to_draw(broll, packed_total) / CHROME_RATE, 'assemble': (film or 60.0) / 60, 'finish': TAIL_MIN}
    now = 'finish' if stage in FINISH else stage if stage in parts else 'prep'
    names = list(parts)
    after = sum(parts[n] for n in names[names.index(now) + 1:])
    before = sum(parts[n] for n in names[:names.index(now)])
    share = (before + at['part'] * parts[now]) / sum(parts.values())
    return round(share, 4), None if at['left'] is None else round(at['left'] + after, 1)


def put(path, text):
    """Whole or not at all: someone may be reading it."""
    with open(path + '.tmp', 'w') as f:
        f.write(text)
    os.replace(path + '.tmp', path)


def note(broll, state, started, share=0.0):
    """Write progress.txt and progress.json. The share never goes back within one render. Gives the share."""
    stage = stage_of(broll)
    at = look(broll, stage)
    done, left = overall(broll, stage, at)
    share = max(share, done)
    try:
        test = 'test' in open(os.path.join(broll, 'research', 'render-plan.current')).read()
    except OSError:
        test = False
    put(os.path.join(broll, 'research', 'progress.txt'), at['line'] + '\n')
    put(os.path.join(broll, 'research', 'progress.json'), json.dumps(
        {'state': state, 'stage': stage, 'text': at['text'], 'share': share, 'left': left, 'test': test, 'started': started, 'at': time.time()}))
    return share


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def watch(broll, pid):
    started, share = time.time(), 0.0
    while alive(pid):
        try:
            share = note(broll, 'running', started, share)
        except Exception as e:   # files change under it: the next look is in 3 s, and a bar is no reason to disturb a render
            print('progress: %r' % e, file=sys.stderr)
        time.sleep(EVERY)
    end(broll, 1)   # render.sh went without saying so


def end(broll, code):
    """The last word on this render: done, or the stage it stopped at."""
    path = os.path.join(broll, 'research', 'progress.json')
    try:
        now = json.load(open(path))
    except (OSError, ValueError):
        now = {}
    stage = stage_of(broll)
    if code == 0:
        now.update(state='done', stage='done', text='Done', share=1.0, left=0)
    else:
        now.update(state='failed', stage=stage, text=look(broll, stage)['text'], left=None)
    put(path, json.dumps({**now, 'at': time.time()}))
    put(os.path.join(broll, 'research', 'progress.txt'), 'render done\n' if code == 0 else 'render stopped at: %s\n' % (stage or 'the start'))


def main(argv):
    if len(argv) not in (1, 3) or (len(argv) == 3 and argv[1] not in ('--watch', '--end')):
        sys.exit(__doc__)
    broll = os.path.abspath(argv[0])
    if len(argv) == 1:
        print(look(broll, stage_of(broll))['line'])
    elif argv[1] == '--watch':
        watch(broll, int(argv[2]))
    else:
        end(broll, int(argv[2]))


if __name__ == '__main__':
    main(sys.argv[1:])
