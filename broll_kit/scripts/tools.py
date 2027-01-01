#!/usr/bin/env python3
"""Cheap helpers. Run from the broll/ folder.
  python3 scripts/tools.py words [FROM TO]   compact transcript "t:word" (14 per line) for planning anchors
  python3 scripts/tools.py plan              the whole transcript as numbered sentences, one line each with its
                                             start time: read this once instead of trimmed.srt for storyboarding
  python3 scripts/tools.py find "phrase" ["phrase2" ...]
                                             start times of each phrase. One phrase: every match with context.
                                             Several: one compact line per phrase "phrase: t1 t2 ..." (use it to
                                             collect all of a storyboard's anchors in one call)
  python3 scripts/tools.py share             face vs B-roll seconds and % (needs a build: reads scene-list.txt)
  python3 scripts/tools.py snaptimes [BACK]  comma list: each B-roll scene's end - BACK (default 0.6 s), for
                                             `hyperframes snapshot --at ...` (every element should be on screen).
                                             snaptimes motion: three times per scene (1 s in, middle, end)
  python3 scripts/tools.py check             run `hyperframes check` and print only errors/warnings, one line each
                                             (in a Short's broll/: anchors, build, share, layout, snap in one go;
                                             stops at the first stage with problems; --no-snap skips the snap)
  python3 scripts/tools.py anchors           before the first build: every T() phrase in board() (NOT FOUND, with
                                             the closest transcript words; AMBIGUOUS when said more than once
                                             without after=) and every A()/at() phrase in scenes.py, checked
                                             against its scene window. Prints NOT FOUND, BEFORE (matched before the
                                             scene), AFTER (past its end) and LATE (in the last 0.8 s, where the exit
                                             animation starts). Silent = all good. Loop offsets like 0.15 * i are ignored
  python3 scripts/tools.py montage IMG... [--out research/montage.jpg] [--cols 3]
                                             one grid of screenshots (each fit into 640x400) to check content and
                                             privacy in a single Read
  python3 scripts/tools.py api [NAME ...] [--src NAME]
                                             exact signatures + one-line docs of the scene API: K methods
                                             (sketch.py), D doodles (doodles.py), blocks. Names filter it
                                             ("api doodles", "api shot ring"). --src NAME prints one function's
                                             source (a pattern for a new doodle). Use it instead of grepping the kit
  python3 scripts/tools.py switchsheet [--all] [--video PATH] [--out PATH]
                                             Shorts step 8: one contact sheet of the composed ../short.mp4, two
                                             frames (-0.25 s, +0.3 s) around every layout switch (face / stacked /
                                             full; --all: around every cut), plus the last frame, each labelled
                                             with its time and layout. Writes research/switch-sheet.jpg
  python3 scripts/tools.py compare NEW.mp4 REF.mp4
                                             frame-by-frame SSIM (at 320x180, ~1 min for 7 min of video): mean,
                                             frames under 0.95 and the worst moments. Use it after changing the
                                             kit's render path: a timing bug shows as a low mean (in sync ~0.99+)
"""
import json, os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from plumbing.anchors import read_words  # noqa: E402
from plumbing.core import probe_length  # noqa: E402
from plumbing.layout_codes import HARD  # noqa: E402

# the broll folder; BROLL=<project>/broll lets $KIT/scripts/tools.py run before setup.sh has copied the scripts
ROOT = os.path.abspath(os.environ.get('BROLL') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
# hyperframes check findings that are expected in this kit (verified), so `check` doesn't print them:
# render.html is a second root on purpose (render.sh passes -c render.html); k.video clips use scene-local starts
EXPECTED = {'multiple_root_compositions', 'nested_media_start_basis_ambiguous'}


def words():
    # setup.sh writes words.txt in its first seconds; when it runs in the background, wait for it here
    # (up to 90 s) so nobody has to poll
    import time
    f = os.path.join(ROOT, 'research/words.txt')
    for _ in range(90):
        if os.path.exists(f) and os.path.getsize(f):
            break
        time.sleep(1)
    else:
        sys.exit('no %s after 90 s: run setup.sh first' % f)
    return [(a, w) for a, _, w in read_words(f)]


def scene_rows():
    rows = [l.split() for l in open(os.path.join(ROOT, 'scene-list.txt')) if l.strip()]
    html = open(os.path.join(ROOT, 'index.html')).read()
    total = float(re.search(r'data-composition-id="main" data-start="0" data-duration="([\d.]+)"', html).group(1))
    return [(r[0], float(r[1]), r[2]) for r in rows], total


def api(args):
    import ast
    here = os.path.dirname(os.path.abspath(__file__))
    files = [(p, f) for p, f in (('K', 'sketch.py'), ('D', 'doodles.py'), ('cast', 'cast.py'), ('blocks', 'blocks.py'), ('P', 'punch.py'))
             if os.path.exists(os.path.join(here, f))]   # blocks: long-form only; punch: Shorts only
    if '--src' in args:
        name = args[args.index('--src') + 1]
        for _, fn in files:
            src = open(os.path.join(here, fn)).read()
            for n in ast.walk(ast.parse(src)):
                if isinstance(n, ast.FunctionDef) and n.name == name:
                    print('# %s:%d' % (fn, n.lineno))
                    print(ast.get_source_segment(src, n))
                    return
        sys.exit('no function %r' % name)
    want = {a.lower() for a in args}
    for prefix, fn in files:
        tree = ast.parse(open(os.path.join(here, fn)).read())
        if prefix == 'K':   # the scene builder (class Sk, used as k = K(...)) plus Shot (what k.shot returns)
            defs = [m for cname in ('Sk', 'Shot') for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cname
                    for m in n.body if not (cname == 'Shot' and isinstance(m, ast.FunctionDef) and m.name not in ('r', 'pt', 'r_img'))]
        elif prefix == 'cast':   # bot / me / domino / tilt, then what a character can do
            defs = tree.body + [m for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Actor'
                                for m in n.body if isinstance(m, ast.FunctionDef) and m.name != 'eyes']
        else:
            defs = tree.body
        rows = []
        for n in defs:
            if not isinstance(n, ast.FunctionDef) or n.name.startswith('_'):
                continue
            if want and not (want & {prefix.lower(), fn[:-3], 'doodles' if prefix == 'D' else '', n.name.lower()}):
                continue
            a = ast.unparse(n.args)
            a = re.sub(r'^(self|k|c)(, ?|$)', '', a)
            a = re.sub(r'^k, sid', 'sid', a) if prefix == 'D' else a
            doc = ' '.join((ast.get_docstring(n) or '').split('\n\n')[0].split())   # first paragraph
            rows.append('%s.%s(%s)%s' % (('s' if n.name in ('r', 'pt', 'r_img') else 'k') if prefix == 'K' else prefix, n.name, a, ('   # ' + doc) if doc else ''))
        if rows:
            print('## %s (%s)' % (prefix, fn))
            print('\n'.join(rows))


def switchsheet(args):
    import shutil, tempfile
    def opt(name, default):
        if name in args:
            j = args.index(name); v = args[j + 1]; del args[j:j + 2]; return v
        return default
    every = '--all' in args
    video = opt('--video', os.path.join(ROOT, '..', 'short.mp4'))
    out = opt('--out', os.path.join(ROOT, 'research', 'switch-sheet.jpg'))
    if not os.path.exists(video):
        sys.exit('no %s: compose the Short first (phantom shorts make <project> --only <id>)' % video)
    dur = probe_length(video)
    kind = lambda r: 'face' if r[2] == 'FACE' else (r[3] if len(r) > 3 else 'stacked')
    rows = [l.split() for l in open(os.path.join(ROOT, 'scene-list.txt')) if l.strip()]
    shots, prev = [], None
    for r in rows:
        t, k = float(r[1]), kind(r)
        if prev is not None and (k != prev[1] or every):
            shots += [(t - 0.25, '%s %s' % (prev[0], prev[1])), (t + 0.3, '%s %s' % (r[0], k))]
        prev = (r[0], k)
    shots.append((dur - 0.2, '%s %s end' % prev))
    tmp = tempfile.mkdtemp()
    try:
        for i, (t, label) in enumerate(shots):
            t = min(max(t, 0), dur - 0.05)
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '%.2f' % t, '-i', video, '-frames:v', '1', '-vf',
                            "scale=270:480,drawtext=text='%.2f %s':fontcolor=yellow:fontsize=20:x=5:y=5:box=1:boxcolor=black@0.7"
                            % (t, label), os.path.join(tmp, '%03d.png' % i)], check=True)
        cols = min(8, len(shots))
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', os.path.join(tmp, '%03d.png'), '-vf',
                        'tile=%dx%d:padding=4:color=white' % (cols, (len(shots) + cols - 1) // cols), '-frames:v', '1', out],
                       check=True)
    finally:
        shutil.rmtree(tmp)
    print('%s  %d frames (pairs: just before / just after each %s)' % (out, len(shots), 'cut' if every else 'layout switch'))


def check_all(args):
    """anchors -> build -> share -> layout -> snap. Stops at the first stage with problems a human must fix."""
    py, here = sys.executable, os.path.join(ROOT, 'scripts')

    def run(*cmd):
        r = subprocess.run(list(cmd), cwd=ROOT, capture_output=True, text=True)
        return r.returncode, (r.stdout + r.stderr).strip()

    def fail(stage, text):
        print('CHECK FAILED at %s:\n%s' % (stage, text))
        return 1

    rc, out = run(py, os.path.join(here, 'tools.py'), 'anchors')   # prints only problems
    if out or rc:
        return fail('anchors', out)
    rc, built = run(py, os.path.join(here, 'build.py'))
    if rc:
        return fail('build', built)
    rc, out = run(py, os.path.join(here, 'tools.py'), 'share')     # problems first, last line is the summary
    lines = out.splitlines()
    problems = lines[:-1] if lines and lines[-1].startswith('face ') else lines
    if rc or problems:
        return fail('share', '\n'.join(problems))
    share = lines[-1]
    # layout (Chrome) and snap run under heavy.sh's limits (core 0 free, nice 19, capped) but without its lock,
    # so this foreground check never waits behind a long render.
    kit = os.path.dirname(os.path.realpath(os.path.join(here, 'node')))
    heavy = ['env', 'HEAVY_NOLOCK=1', 'bash', os.path.join(kit, 'heavy.sh')]
    rc, out = run(*heavy, py, os.path.join(here, 'plumbing/layout.py'))
    lines = out.splitlines()
    hard = [l for l in lines if re.search(r'\b(%s)\b' % '|'.join(HARD), l)]
    if rc or hard:
        return fail('layout', '\n'.join(hard or lines))
    print(built.splitlines()[-1] if built else 'build ok')
    print(share)
    print(lines[-1] if lines else 'layout: no output')
    if '--no-snap' not in args:
        rc, out = run(*heavy, 'bash', os.path.join(kit, 'snap.sh'), '--no-build', ROOT)   # check just built
        if rc:
            return fail('snap', out)
        print('snap: ' + ' '.join(out.replace(ROOT + '/', '').split()))
    return 0


def main(argv):
    cmd = argv[0] if argv else ''
    if cmd == 'words':
        lo, hi = (float(argv[1]), float(argv[2])) if len(argv) > 2 else (0, 1e9)
        ws = [(t, w) for t, w in words() if lo <= t <= hi]
        for i in range(0, len(ws), 14):
            print(' '.join('%.2f:%s' % x for x in ws[i:i + 14]))
    elif cmd == 'plan':
        ws, n, cur = words(), 0, []
        for t, w in ws:
            cur.append((t, w))
            if re.search(r'[.?!]["\')]*$', w) or len(cur) >= 28:
                n += 1
                print('%3d %7.2f  %s' % (n, cur[0][0], ' '.join(x for _, x in cur)))
                cur = []
        if cur:
            print('%3d %7.2f  %s' % (n + 1, cur[0][0], ' '.join(x for _, x in cur)))
    elif cmd == 'find':
        norm = lambda s: re.sub(r"[^a-z0-9%$]", '', s.lower())
        ws = [(t, part) for t, w in words() for part in w.split('-') if part]   # "self-promo" matches "self"
        nw = [norm(w) for _, w in ws]
        for phrase in argv[1:]:
            q = [norm(x) for x in phrase.replace('-', ' ').split()]
            hits = [i for i in range(len(ws) - len(q) + 1) if nw[i:i + len(q)] == q]
            if len(argv) == 2:
                for i in hits:
                    print('%.2f  %s' % (ws[i][0], ' '.join(w for _, w in ws[max(0, i - 4):i + len(q) + 6])))
            else:
                print('%-28s %s' % (phrase + ':', ' '.join('%.2f' % ws[i][0] for i in hits[:8]) or 'NOT FOUND'))
    elif cmd == 'share':
        rows, total = scene_rows()
        cj = os.path.join(ROOT, 'research', 'canvas.json')
        shorts = json.load(open(cj)) if os.path.exists(cj) else None
        lo, hi = (shorts['min_scene'], shorts['max_scene']) if shorts else (2.3, 1e9)
        lay = {r[0]: (r[3:] or [''])[-1] for r in (l.split() for l in open(os.path.join(ROOT, 'scene-list.txt')) if l.strip())}
        f = b = full = 0.0
        for i, (sid, t0, name) in enumerate(rows):
            d = (rows[i + 1][1] if i + 1 < len(rows) else total) - t0
            if name == 'FACE':
                f += d
            else:
                b += d
                full += d if lay.get(sid) == 'full' else 0
            if 0 < d < lo:
                print('short scene: %s %s %.2fs' % (sid, name, d))
            elif d > (hi if name != 'FACE' else hi * 1.5):
                print('long %s: %s %s %.2fs (split it into beats)' % ('face beat' if name == 'FACE' else 'scene', sid, name, d))
        pct = 100 * b / (f + b)
        if shorts and not shorts['share'][0] <= pct <= shorts['share'][1]:
            print('b-roll %.0f%% is outside the %d-%d%% target: %s face beats' % (pct, shorts['share'][0], shorts['share'][1],
                                                                         'add' if pct > shorts['share'][1] else 'drop'))
        print('face %.1fs  b-roll %.1fs  b-roll %.0f%%' % (f, b, pct)
              + ('  (full-screen %.1fs, stacked %.1fs)' % (full, b - full) if shorts else ''))
    elif cmd == 'snaptimes':
        rows, total = scene_rows()
        if argv[1:] == ['motion']:   # three moments per scene: 1 s in, the middle, 0.6 s before the end
            ts = []
            for i, (_, t, name) in enumerate(rows):
                z = rows[i + 1][1] if i + 1 < len(rows) else total
                if name != 'FACE':
                    ts += ['%.2f' % v for v in (min(t + 1.0, (t + z) / 2), (t + z) / 2, z - 0.6)]
            return print(','.join(ts))
        back = float(argv[1]) if len(argv) > 1 else 0.6
        ts = ['%.2f' % ((rows[i + 1][1] if i + 1 < len(rows) else total) - back)
              for i, (_, _, name) in enumerate(rows) if name != 'FACE']
        print(','.join(ts))
    elif cmd == 'check' and os.path.exists(os.path.join(ROOT, 'research/short.json')):   # a Short's build
        sys.exit(check_all(argv[1:]))
    elif cmd in ('hfcheck', 'check'):
        r = subprocess.run([os.path.join(ROOT, 'scripts/node/node_modules/.bin/hyperframes'), 'check', '--json'], cwd=ROOT, capture_output=True, text=True)
        d = json.loads(r.stdout)
        shown, hidden = [], set()
        for k, v in d.items():
            if isinstance(v, dict) and 'findings' in v:
                for f in v['findings']:
                    if f.get('severity') not in ('error', 'warning'):
                        continue
                    if f.get('code') in EXPECTED:
                        hidden.add(f.get('code'))
                    else:
                        shown.append(f)
        # hyperframes' own ok is False because of the expected findings; judge only what is left
        print('ok' if not any(f['severity'] == 'error' for f in shown) else 'ERRORS',
              '(hidden, expected: %s)' % ', '.join(sorted(hidden)) if hidden else '')
        for f in shown:
            print('%-8s %-22s %8s %-16s %s' % (f['severity'], f.get('code'), f.get('time', ''),
                                              f.get('selector', ''), (f.get('message') or '')[:110]))
    elif cmd == 'anchors':
        import inspect
        sys.path.insert(0, os.path.join(ROOT, 'scripts'))
        from plumbing.anchors import load, T
        load(os.path.join(ROOT, 'research/words.txt'))
        import scenes
        b = scenes.board()
        end = words()[-1][0] + 1.0
        from plumbing.anchors import matches
        try:
            bsrc = inspect.getsource(scenes.board)
        except (OSError, TypeError):
            bsrc = ''
        for m in re.finditer(r"""\bT\((["'])(.+?)\1\s*([,)])""", bsrc):
            ph, rest = m.group(2), bsrc[m.end(3) - 1:m.end(3) + 40]
            ts = matches(ph)
            if not ts:
                try:
                    T(ph)
                except KeyError as e:
                    print('%-14s %-30r NOT FOUND: %s' % ('board', ph, str(e.args[0] if e.args else e).split('. ', 1)[-1]))
            elif len(ts) > 1 and not rest.lstrip(',) ').startswith('after'):
                print('%-14s %-30r AMBIGUOUS: said at %s; T() takes the first. Add after=, or a longer phrase'
                      % ('board', ph, ' '.join('%.2f' % x for x in ts)))
        pat = re.compile(r"""\b(A|at)\(c, (["'])(.+?)\2(?:, (-?[\d.]+)\))?""")
        # how far before its scene A() looks: 0.6 s long-form, 0.3 s in Shorts
        back = inspect.signature(scenes.A).parameters['back'].default if hasattr(scenes, 'A') else 0.6
        for i, (t0, fn, kw) in enumerate(b):
            if fn is None or getattr(fn, '__module__', '') != 'scenes':
                continue
            t1 = b[i + 1][0] if i + 1 < len(b) else end
            for m in pat.finditer(inspect.getsource(fn)):
                kind, ph, off = m.group(1), m.group(3), float(m.group(4) or 0)
                try:
                    tt, miss = T(ph, after=t0 - back), ''
                except Exception as e:
                    tt, miss = None, str(e.args[0] if e.args else e).split('. ', 1)[-1]
                tag = '%-14s [%7.2f-%7.2f] %-30r' % (fn.__name__, t0, t1, ph)
                if tt is None:
                    print(tag, 'NOT FOUND in this scene or later.', miss)
                    continue
                el = tt + off if kind == 'A' else max(tt + off, t0 + 0.5)
                if tt > t1:
                    print(tag, 'AFTER: matched at %.2f, past the scene end' % tt)
                elif el > t1 - 0.8:
                    print(tag, 'LATE: lands at %.2f, %.2f s before the end (needs >= 0.8)' % (el, t1 - el))
                elif tt < t0 - back:
                    print(tag, 'BEFORE: matched at %.2f' % tt)
    elif cmd == 'montage':
        args, out, cols = argv[1:], os.path.join(ROOT, 'research/montage.jpg'), 3
        if '--out' in args:
            j = args.index('--out'); out = args[j + 1]; del args[j:j + 2]
        if '--cols' in args:
            j = args.index('--cols'); cols = int(args[j + 1]); del args[j:j + 2]
        n = len(args)
        cols = max(1, min(cols, n))
        ins, chains, lay = [], '', []
        for k, a in enumerate(args):
            ins += ['-i', a]
            chains += '[%d]scale=640:400:force_original_aspect_ratio=decrease,pad=640:400:-1:-1:white[v%d];' % (k, k)
            lay.append('%d_%d' % (640 * (k % cols), 400 * (k // cols)))
        if n == 1:
            fc = chains + '[v0]null'
        else:
            fc = chains + ''.join('[v%d]' % k for k in range(n)) + 'xstack=inputs=%d:layout=%s:fill=white' % (n, '|'.join(lay))
        subprocess.run(['ffmpeg', '-v', 'error', '-y'] + ins + ['-filter_complex', fc, '-frames:v', '1', out], check=True)
        print(out)
    elif cmd == 'api':
        api(argv[1:])
    elif cmd == 'switchsheet':
        switchsheet(argv[1:])
    elif cmd == 'compare':
        import tempfile
        fd, log = tempfile.mkstemp(suffix='.ssim')
        os.close(fd)
        subprocess.run(['ffmpeg', '-nostats', '-v', 'error', '-i', argv[1], '-i', argv[2], '-lavfi',
                        '[0:v]scale=320:180[a];[1:v]scale=320:180[b];[a][b]ssim=stats_file=%s' % log, '-f', 'null', '-'],
                       check=True)
        rows = []
        for l in open(log):
            d = dict(x.split(':') for x in l.split() if ':' in x)
            rows.append((float(d['All']), (int(d['n']) - 1) / 30))
        os.remove(log)
        print('frames %d  mean SSIM %.4f  under 0.95: %d  under 0.9: %d' % (
            len(rows), sum(r[0] for r in rows) / len(rows), sum(r[0] < 0.95 for r in rows), sum(r[0] < 0.9 for r in rows)))
        seen = []
        for v, t in sorted(rows):
            if all(abs(t - x) > 1.0 for x in seen):
                seen.append(t)
                print('  %.3f at %.2fs' % (v, t))
            if len(seen) >= 6:
                break
    else:
        print(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
