#!/usr/bin/env python3
"""Per-piece render cache for the Chrome stage (render.sh). Run from the broll/ folder, after build.py.

    WIN_SALT=... python3 scripts/plumbing/wincache.py plan          one line per piece: idx, html, cache file, hit|miss, seconds
    WIN_SALT=... python3 scripts/plumbing/wincache.py starts        where the pieces of render-batch.html begin (s), for ffmpeg-hf's keyframes
    WIN_SALT=... python3 scripts/plumbing/wincache.py split FILE    cut a render of render-batch.html into the cache files of its pieces
    WIN_SALT=... python3 scripts/plumbing/wincache.py concat OUT    the cached pieces in order as one file (concat demuxer, -c copy)
    WIN_SALT=... python3 scripts/plumbing/wincache.py prune         delete cache files no piece of the full plan uses and older than 14 days

build.py writes one composition per piece (render-wNN.html: one scene of a render window, placed at 0) and lists them in
research/render-plan.json ('pieces', 'window_html'). A piece's cache key is the sha1 of: its html, every compositions/sXX.html
it hosts, every asset those reference (files up to 8 MB by content, bigger videos by size + mtime) and WIN_SALT
(render.sh passes the HyperFrames version, the hf_render definition and the crf: anything that changes the encoder
output). The render lands in renders/win/<sha1>.mp4. Every piece is rendered with the same settings and starts on its
own keyframe, so split and concat are plain stream copies and the frame count is the sum of the pieces'.
"""
import hashlib, json, os, re, shutil, subprocess, sys, time

ROOT = os.getcwd()
BIG = 8 << 20
REF = re.compile(r'''(?:compositions|assets)/[^"'\s)<>,;]+''')
SALT = os.environ.get('WIN_SALT', '')


def plan_path():
    return os.path.join(ROOT, os.environ.get('RENDER_PLAN', 'research/render-plan.json'))


def digest(rel, h, seen):
    """Fold file `rel` (and the compositions / assets it references) into h."""
    if rel in seen:
        return
    seen.add(rel)
    path = os.path.join(ROOT, rel)
    if not os.path.isfile(path):
        h.update(('%s:missing;' % rel).encode())
        return
    size = os.path.getsize(path)
    if size > BIG:
        h.update(('%s:%d:%d;' % (rel, size, os.stat(path).st_mtime_ns)).encode())
        return
    data = open(path, 'rb').read()
    h.update(('%s:' % rel).encode() + hashlib.sha1(data).digest())
    if rel.endswith(('.html', '.css', '.js', '.svg')):
        for ref in sorted(set(REF.findall(data.decode('utf-8', 'replace')))):
            digest(ref, h, seen)


def window_key(html):
    h, seen = hashlib.sha1(SALT.encode()), set()
    digest(html, h, seen)
    return h.hexdigest()


def spans(plan):
    return plan.get('pieces') or plan['windows']


def windows():
    plan = json.load(open(plan_path()))
    names = plan.get('window_html')
    if not names or len(names) != len(spans(plan)):
        sys.exit('no window_html in %s: run build.py (kit scripts too old?)' % plan_path())
    out = []
    for i, html in enumerate(names):
        cache = 'renders/win/%s.mp4' % window_key(html)
        path = os.path.join(ROOT, cache)
        out.append((i, html, cache, 'hit' if os.path.isfile(path) and os.path.getsize(path) > 0 else 'miss'))
    return out


def concat(out):
    ws = windows()
    missing = [w[1] for w in ws if w[3] == 'miss']
    if missing:
        sys.exit('window cache incomplete: %s' % ', '.join(missing))
    lst = os.path.join(ROOT, 'renders', '.win-concat.txt')
    with open(lst, 'w') as f:
        for _, _, cache, _ in ws:
            f.write("file '%s'\n" % os.path.join(ROOT, cache).replace("'", "'\\''"))
    tmp = out + '.tmp.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', tmp], check=True)
    os.replace(tmp, out)
    os.remove(lst)


def batch():
    return json.load(open(os.path.join(ROOT, 'research', 'render-batch.json')))


def frames_of(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'packet=flags', '-of', 'csv=p=0', path],
                         capture_output=True, text=True, check=True).stdout.split()
    return len(out), bool(out) and out[0].startswith('K')


def split(src):
    """The batch render, cut at its pieces' first frames (keyframes: bin/ffmpeg-hf) without re-encoding. A piece only gets its
    cache name when it has exactly its frames and starts on a keyframe; anything else leaves the cache untouched."""
    b, files = batch(), {w[0]: w[2] for w in windows()}
    at = [sum(b['frames'][:i]) for i in range(1, len(b['frames']))]
    tmp = [os.path.join(ROOT, 'renders/win', '.batch-%03d.mp4' % i) for i in range(len(b['frames']) + 1)]
    try:
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', src, '-map', '0:v:0', '-c', 'copy', '-f', 'segment',
                        '-segment_frames', ','.join(map(str, at)), '-reset_timestamps', '1', '-segment_format', 'mp4',
                        os.path.join(ROOT, 'renders/win', '.batch-%03d.mp4')], check=True)
        got = [frames_of(t) for t in tmp if os.path.exists(t)]
        if got != [(n, True) for n in b['frames']]:
            sys.exit('batch render does not split into its pieces: frames %s, expected %s' % ([g[0] for g in got], b['frames']))
        for n, t in zip(b['pieces'], tmp):
            os.replace(t, os.path.join(ROOT, files[n]))
    finally:
        for t in tmp:
            if os.path.exists(t):
                os.remove(t)


def prune():
    keep = {w[2] for w in windows()}
    d = os.path.join(ROOT, 'renders/win')
    for n in os.listdir(d) if os.path.isdir(d) else []:
        path = os.path.join(d, n)
        try:   # tidying up: never stops a render
            if 'renders/win/' + n in keep or time.time() - os.path.getmtime(path) <= 14 * 86400:
                continue
            if os.path.isdir(path) and not os.path.islink(path):   # a crashed render's work folder
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError as e:
            print('wincache: could not delete %s: %s' % (path, e), file=sys.stderr)


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'plan':
        os.makedirs(os.path.join(ROOT, 'renders/win'), exist_ok=True)
        secs = [b - a for a, b, _ in spans(json.load(open(plan_path())))]
        for w, s in zip(windows(), secs):
            print('\t'.join(map(str, w)) + '\t%.3f' % s)
    elif cmd == 'concat' and len(sys.argv) > 2:
        concat(sys.argv[2])
    elif cmd == 'starts':
        f, fps = batch()['frames'], json.load(open(plan_path()))['fps']   # a quarter frame early: the first frame at or after it
        print(','.join('%.5f' % ((sum(f[:i]) - 0.25) / fps) for i in range(1, len(f))))
    elif cmd == 'split' and len(sys.argv) > 2:
        split(sys.argv[2])
    elif cmd == 'prune':
        prune()
    else:
        sys.exit(__doc__)
