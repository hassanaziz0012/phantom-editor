#!/usr/bin/env python3
"""Per-window render cache for the Chrome stage (render.sh). Run from the broll/ folder, after build.py.

    WIN_SALT=... python3 scripts/plumbing/wincache.py plan          one line per window: idx, html, cache file, hit|miss, seconds
    WIN_SALT=... python3 scripts/plumbing/wincache.py concat OUT    the cached windows in order as one file (concat demuxer, -c copy)
    WIN_SALT=... python3 scripts/plumbing/wincache.py prune         delete cache files no window of the full plan uses and older than 14 days

build.py writes one composition per render window (render-wNN.html, the window placed at 0) and lists them in
research/render-plan.json ('window_html'). A window's cache key is the sha1 of: its html, every compositions/sXX.html
it hosts, every asset those reference (files up to 8 MB by content, bigger videos by size + mtime) and WIN_SALT
(render.sh passes the HyperFrames version, the hf_render definition and the crf: anything that changes the encoder
output). The render lands in renders/win/<sha1>.mp4. Every window is rendered with the same settings and starts on its
own keyframe, so the concat is a plain stream copy and its frame count is the sum of the windows'.
"""
import hashlib, json, os, re, subprocess, sys, time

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


def windows():
    plan = json.load(open(plan_path()))
    names = plan.get('window_html')
    if not names or len(names) != len(plan['windows']):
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


def prune():
    keep = {w[2] for w in windows()}
    d = os.path.join(ROOT, 'renders/win')
    for n in os.listdir(d) if os.path.isdir(d) else []:
        rel = 'renders/win/' + n
        if rel not in keep and time.time() - os.path.getmtime(os.path.join(d, n)) > 14 * 86400:
            os.remove(os.path.join(d, n))


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'plan':
        os.makedirs(os.path.join(ROOT, 'renders/win'), exist_ok=True)
        secs = [b - a for a, b, _ in json.load(open(plan_path()))['windows']]
        for w, s in zip(windows(), secs):
            print('\t'.join(map(str, w)) + '\t%.3f' % s)
    elif cmd == 'concat' and len(sys.argv) > 2:
        concat(sys.argv[2])
    elif cmd == 'prune':
        prune()
    else:
        sys.exit(__doc__)
