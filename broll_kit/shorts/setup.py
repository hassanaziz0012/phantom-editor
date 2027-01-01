#!/usr/bin/env python3
"""Prepare <project>/shorts/<id>-<slug>/broll/ for a vertical B-roll build. Safe to re-run (never overwrites scenes.py).

    python3 setup.py "<project>" b45_48h46  # one Short, by clip ID (or by rank: 3)
    python3 setup.py "<project>" all        # every Short that has a meta.json

Needs `phantom shorts make` to have run first (shorts/<id>-*/meta.json gives the source segments).
Everything is in SHORT time (0 = the Short's first frame), including research/words.txt, so T('phrase')
works as in long-form. Real assets the long-form build already fetched are hard-linked in, not re-fetched.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(KIT)
sys.path[:0] = [REPO, os.path.join(KIT, 'scripts')]   # this runs from the repo: shared/ and shorts/ are importable
from plumbing import bgm as bgm_lib  # noqa: E402  (the kit's own BGM lookup: $BGM_DIR aware)
from plumbing.anchors import read_words  # noqa: E402
from shared.media import probe_duration  # noqa: E402
from shorts import plan as plans  # noqa: E402

HF = os.path.join(KIT, 'node/node_modules/.bin/hyperframes')   # the version pinned in node/package.json
FPS = 30


def sh(cmd, **kw):
    subprocess.run(cmd, check=True, **kw)


def load_words(project, parent):
    """Source-time words: the long-form build's words.txt, else converted from trimmed-1word.srt."""
    src = os.path.join(parent, 'research', 'words.txt')
    if os.path.exists(src):
        return read_words(src)
    with tempfile.TemporaryDirectory(prefix='shorts-words-') as tmp:   # private dir, removed also when the convert fails
        src = os.path.join(tmp, 'words.txt')
        sh([sys.executable, os.path.join(KIT, 'scripts/plumbing/srt_to_words.py'),
            os.path.join(project, 'trimmed-1word.srt'), src], stdout=subprocess.DEVNULL)
        return read_words(src)


def _word_run(words, first_last):
    """(first, last) index of the words starting at first_last's two source times, or None if not found."""
    first = next((k for k, (s, _, _) in enumerate(words) if abs(s - first_last[0]) < 0.005), None)
    if first is None:
        return None
    last = next((k for k in range(first, len(words)) if abs(words[k][0] - first_last[1]) < 0.005), None)
    return (first, last) if last is not None else None


def retime(words, segments, word_starts=None):
    """Words inside the segments, shifted to Short time (segments play back to back, hook first).

    word_starts (meta.json, per segment: the source start of its first and last word) says which words
    a segment plays: cuts sit in the real pause, so a word's transcript times can reach past them. Without
    it (an older meta.json), a word belongs to the segment its midpoint falls in."""
    out, o = [], 0.0
    for i, (a, z) in enumerate(segments):
        run = _word_run(words, word_starts[i]) if word_starts else None
        for k, (s, e, w) in enumerate(words):
            if run:   # by position: transcript start times aren't always in order
                inside = run[0] <= k <= run[1]
            else:
                inside = a <= (s + e) / 2 <= z
            if inside:
                s2 = min(max(s, a), z - 0.01)
                out.append((round(o + s2 - a, 3), round(o + max(min(e, z), s2 + 0.01) - a, 3), w))
        o += z - a
    return out, round(o, 3)


def parent_scenes(parent, segments):
    """Long-form scenes overlapping each segment, mapped to Short time: [(short_t0, short_t1, sid, fn)]."""
    sl = os.path.join(parent, 'scene-list.txt')
    if not os.path.exists(sl):
        return []
    rows = [l.split() for l in open(sl) if l.strip()]
    starts = [float(r[1]) for r in rows]
    out, o = [], 0.0
    for a, z in segments:
        for i, r in enumerate(rows):
            s0 = starts[i]
            s1 = starts[i + 1] if i + 1 < len(rows) else 1e9
            x0, x1 = max(a, s0), min(z, s1)
            if x1 - x0 > 0.3:
                out.append((round(o + x0 - a, 2), round(o + x1 - a, 2), r[0], r[2]))
        o += z - a
    return out


def write_brief(project, B, meta, words, total, rows):
    """research/brief.md: everything an agent needs to start, in one file (skips sections whose source is missing)."""
    parent = os.path.join(project, 'broll')
    out = ['# Brief: %s\nHook: %s\nLength: %.1f s. Everything below is in Short time unless marked long-form.\n'
           % (meta.get('title'), meta.get('hook'), total)]
    if rows:
        out.append('## Long-form scenes over these spans\n' + ''.join('%.2f-%.2f %s %s\n' % r for r in rows))
    # tools.py plan
    r = subprocess.run([sys.executable, 'scripts/tools.py', 'plan'], cwd=B, capture_output=True, text=True)
    if r.stdout.strip():
        out.append('## Sentences (tools.py plan: #, start, text)\n' + r.stdout)
    sb = os.path.join(parent, 'research/storyboard.md')
    if os.path.exists(sb) and rows:
        # storyboard ids can differ from scene-list ids: match by long-form time window
        sl = [l.split() for l in open(os.path.join(parent, 'scene-list.txt')) if l.strip()]
        span = {r[0]: (float(r[1]), float(sl[i + 1][1]) if i + 1 < len(sl) else 1e9) for i, r in enumerate(sl)}
        wins = [span[r[2]] for r in rows if r[2] in span and r[3] != 'FACE']
        lines = []
        for l in open(sb):
            m = re.match(r'\s*\S+\s*\|\s*([\d.]+)-([\d.]+)', l)
            if m and any(min(float(m.group(2)), b) - max(float(m.group(1)), a) > 1.0 for a, b in wins):
                lines.append(l.rstrip())
        if lines:
            out.append('## Long-form storyboard (id | window | concept | must be visible | assets | face square)\n'
                       + '\n'.join(lines) + '\n')
    sp = os.path.join(parent, 'scripts/scenes.py')
    if os.path.exists(sp) and rows:
        src = open(sp).read().split('\n')
        bodies = []
        for fn in dict.fromkeys(r[3] for r in rows if r[3] != 'FACE'):
            i = next((k for k, l in enumerate(src) if l.startswith('def %s(' % fn)), None)
            if i is None:
                continue
            j = i + 1
            while j < len(src) and not src[j].startswith(('def ', '@')) and j - i < 40:
                j += 1
            bodies.append('\n'.join(src[i:j]).rstrip())
        if bodies:
            out.append('## Long-form scene code (what assets and boxes they used; capped at 40 lines)\n```python\n'
                       + '\n\n'.join(bodies) + '\n```\n')
    ap = os.path.join(parent, 'research/assets.md')
    if os.path.exists(ap):
        keep = []
        for l in open(ap):
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if l.startswith('|') and len(c) >= 7 and not set(l) <= set('|- \n') and c[0] != 'name':
                # name, WxH, what it shows, texts not found (if any), status; drop file path and privacy notes
                extra = '' if c[4] in ('none', '') else ' [missing: %s]' % c[4]
                keep.append('%s | %s | %s%s | %s' % (c[0], c[2], c[3], extra, c[6]))
        if keep:
            out.append('## Long-form assets (name | WxH | shows | status; files in assets/img, assets/video, assets/logos)\n'
                       + '\n'.join(keep) + '\n')
    wl = ['%s@%.2f' % (w, a) for a, _, w in words]
    wrapped, cur = [], ''
    for x in wl:
        if len(cur) + len(x) > 110:
            wrapped.append(cur)
            cur = ''
        cur += (' ' if cur else '') + x
    out.append('## Words (word@start)\n' + '\n'.join(wrapped + [cur]) + '\n')
    open(os.path.join(B, 'research/brief.md'), 'w').write('\n'.join(out))


def ensure_node():
    """The pinned HyperFrames (node/package.json + lockfile) installed in the kit."""
    if not os.path.exists(HF):
        sh(['npm', 'ci', '--no-audit', '--no-fund'], cwd=os.path.join(KIT, 'node'), stdout=subprocess.DEVNULL)


def setup(project, clip_dir):
    ensure_node()
    meta = json.load(open(os.path.join(clip_dir, 'meta.json')))
    segments = meta['segments']
    parent = os.path.join(project, 'broll')
    B = os.path.join(clip_dir, 'broll')
    face_src = os.path.join(project, 'final-face.mp4')
    if not os.path.exists(face_src):
        face_src = os.path.join(project, 'final.mp4')

    if not os.path.exists(os.path.join(B, 'index.html')):
        if os.path.isdir(B) and os.listdir(B):   # e.g. a pre-set research/theme.txt: init refuses a non-empty dir
            tmp = os.path.join(clip_dir, '.broll-init')
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp)
            sh([HF, 'init', 'broll', '--example', 'blank'], cwd=tmp, stdout=subprocess.DEVNULL)
            shutil.copytree(os.path.join(tmp, 'broll'), B, dirs_exist_ok=True)
            shutil.rmtree(tmp)
        else:
            sh([HF, 'init', 'broll', '--example', 'blank'], cwd=clip_dir, stdout=subprocess.DEVNULL)
    for d in ('scripts', 'research', 'renders', 'assets/audio', 'assets/sfx', 'assets/img', 'assets/fonts',
              'assets/video', 'assets/logos'):
        os.makedirs(os.path.join(B, d), exist_ok=True)

    # kit code (always refreshed) + this Short's scenes.py (only if missing)
    sc = os.path.join(B, 'scripts')
    shutil.rmtree(os.path.join(sc, 'plumbing'), ignore_errors=True)
    shutil.copytree(os.path.join(KIT, 'scripts/plumbing'), os.path.join(sc, 'plumbing'),
                    ignore=shutil.ignore_patterns('__pycache__'))
    for f in ('sketch.py', 'doodles.py', 'tools.py'):
        shutil.copy(os.path.join(KIT, 'scripts', f), sc)
    shutil.copy(os.path.join(KIT, 'shorts/build.py'), os.path.join(sc, 'build.py'))
    shutil.copy(os.path.join(KIT, 'shorts/punch.py'), sc)
    if not os.path.exists(os.path.join(sc, 'scenes.py')):
        shutil.copy(os.path.join(KIT, 'shorts/scenes.py'), os.path.join(sc, 'scenes.py'))
    link = os.path.join(sc, 'node')
    if os.path.islink(link):
        os.remove(link)
    os.symlink(os.path.join(KIT, 'node'), link)

    # theme (research/theme.txt, see scripts/plumbing/theme.py): the long-form build's, unless this Short has its own;
    # with neither, dark (the kit default)
    theme_src = os.path.join(parent, 'research/theme.txt')
    if os.path.exists(theme_src) and not os.path.exists(os.path.join(B, 'research/theme.txt')):
        shutil.copy(theme_src, os.path.join(B, 'research/theme.txt'))

    # transcript in Short time
    words, total = retime(load_words(project, parent), segments, meta.get('word_starts'))
    with open(os.path.join(B, 'research/words.txt'), 'w') as f:
        f.write(''.join('%.3f %.3f %s\n' % w for w in words))
    info = os.path.join(B, 'research/short.json')
    if os.path.exists(info) and json.load(open(info)).get('segments') != segments:   # cut again: the sound is the old cut's
        for f in ('voice.m4a', 'bgm.m4a'):
            Path(B, 'assets/audio', f).unlink(missing_ok=True)
    json.dump(dict(title=meta.get('title'), hook=meta.get('hook'), hook_end=meta.get('hook_end'), segments=segments, total=total,
                   clip_dir=clip_dir, project=project), open(info, 'w'), indent=1)

    # fonts, SFX, the long-form build's real assets (hard links: no copies, no re-fetching)
    for f in os.listdir(os.path.join(KIT, 'assets/fonts')):
        shutil.copy(os.path.join(KIT, 'assets/fonts', f), os.path.join(B, 'assets/fonts'))
    for sub in ('sfx', 'img'):
        for f in os.listdir(os.path.join(KIT, 'assets', sub)):
            dst = os.path.join(B, 'assets', sub, f)
            if not os.path.exists(dst):
                shutil.copy(os.path.join(KIT, 'assets', sub, f), dst)
    for sub in ('img', 'logos', 'video'):
        src = os.path.join(parent, 'assets', sub)
        if not os.path.isdir(src):
            continue
        for f in os.listdir(src):
            s, dst = os.path.join(src, f), os.path.join(B, 'assets', sub, f)
            if f in ('face.mp4', 'pip.mp4', 'pip-deco.png', 'pip-mask.png') or f.endswith('.tmp.mp4') \
                    or not os.path.isfile(s) or os.path.exists(dst):
                continue
            try:
                os.link(s, dst)
            except OSError:
                shutil.copy(s, dst)
    peaks = os.path.join(B, 'research/sfx-peaks.json')
    if not os.path.exists(peaks):   # the kit ships its sounds measured; only a sound added to this Short is measured
        shutil.copy(os.path.join(KIT, 'assets/sfx/sfx-peaks.json'), peaks)
    sh([sys.executable, 'scripts/plumbing/sfx_peaks.py', 'assets/sfx', 'research/sfx-peaks.json'], cwd=B,
       stdout=subprocess.DEVNULL)

    # voice (previews only; make.py cuts the real audio) and BGM, both Short length
    voice = os.path.join(B, 'assets/audio/voice.m4a')
    if not os.path.exists(voice):
        parts = ''.join('[0:a]atrim=%.3f:%.3f,asetpts=PTS-STARTPTS[a%d];' % (a, z, i) for i, (a, z) in enumerate(segments))
        sh(['ffmpeg', '-v', 'error', '-y', '-i', face_src, '-filter_complex',
            parts + ''.join('[a%d]' % i for i in range(len(segments))) + 'concat=n=%d:v=0:a=1[o]' % len(segments),
            '-map', '[o]', '-c:a', 'aac', '-aac_tns', '0', '-b:a', '192k', voice])
    bgm = os.path.join(B, 'assets/audio/bgm.m4a')
    if not os.path.exists(bgm):
        src = os.path.join(parent, 'assets/audio/bgm.m4a')
        start = 0.0
        if os.path.exists(src):   # the long video's BGM at this Short's first source second (already -16 LUFS)
            start = max(0.0, min(segments[0][0], probe_duration(src) - total - 1))
            pre = ['-ss', '%.2f' % start, '-i', src]
            norm = ''
        else:
            pre = ['-stream_loop', '-1', '-i', bgm_lib.pick(project)]   # the long video's track (picked and saved if none yet)
            norm = ',loudnorm=I=-16:TP=-1.5'
        sh(['ffmpeg', '-v', 'error', '-y'] + pre + ['-t', '%.3f' % (total + 0.5), '-af',
            'afade=t=in:d=0.4,afade=t=out:st=%.3f:d=1.2%s' % (max(0.0, total - 1.2), norm), '-c:a', 'aac', '-aac_tns', '0', '-b:a', '160k', bgm])

    # what the long-form build drew for these spans (to reuse its assets and ideas)
    rows = parent_scenes(parent, segments)
    with open(os.path.join(B, 'research/source.md'), 'w') as f:
        f.write('# Source for this Short\n\nTitle: %s\nHook: %s\nLength: %.1f s, segments (source time): %s\n\n'
                % (meta.get('title'), meta.get('hook'), total, segments))
        if rows:
            f.write('## Long-form scenes over these spans (Short time)\n\n'
                    'Their scene code is in ../../../broll/scripts/scenes.py (`rg -n "def <fn>"`), their storyboard in\n'
                    '../../../broll/research/storyboard.md, their assets table in ../../../broll/research/assets.md.\n\n')
            f.write(''.join('- %6.2f-%6.2f  %s %s\n' % r for r in rows))
        else:
            f.write('The long-form video has no B-roll build: every picture is new.\n')
    write_brief(project, B, meta, words, total, rows)

    if not os.path.exists(os.path.join(B, 'HANDOFF.md')):
        with open(os.path.join(B, 'HANDOFF.md'), 'w') as f:
            f.write('# Shorts B-roll build: %s\nSkill: phantom-editor/.claude/skills/shorts-broll. Output: renders/broll.mp4 '
                    '+ renders/fx.m4a, used by `phantom shorts make --only <id>`.\n## Status\n- [done] setup.py\n'
                    '- [ ] beat board + scenes\n- [ ] layout.py + snap review\n- [ ] render.sh\n- [ ] shorts make --only <id>\n'
                    '## Notes\n' % os.path.basename(clip_dir))
    print('ready: %s  (%.1f s, %d words, %d long-form scenes in range)' % (B, total, len(words), len(rows)))


def clip_folder(project, which):
    """Folder name of a Short given by ID (b45_48h46) or rank (3), through shorts/plan.json (shorts.plan)."""
    shorts = os.path.join(project, 'shorts')
    plan = plans.load_plan(Path(project)) or {}
    if which.isdigit():
        n = int(which)
        clips = plan.get('clips', [])
        clip = clips[n - 1] if 1 <= n <= len(clips) else {}
        legacy = [d for d in os.listdir(shorts) if d.startswith('%02d-' % n)]   # before clip IDs
    else:
        clip = next((c for _, c in plans.all_clips(plan) if c.get('id') == which), {'id': which})
        legacy = []
    folder = plans.find_clip_dir(Path(project), clip) if clip else None
    if folder:
        return folder.name
    return legacy[0] if len(legacy) == 1 else None


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    project = os.path.abspath(os.path.expanduser(sys.argv[1]))
    shorts = os.path.join(project, 'shorts')
    dirs = sorted(d for d in os.listdir(shorts) if os.path.exists(os.path.join(shorts, d, 'meta.json')))
    if sys.argv[2] != 'all':
        dirs = [d for d in dirs if d == clip_folder(project, sys.argv[2])]
    if not dirs:
        sys.exit('no shorts/%s*/meta.json in %s: run `phantom shorts make` first' % (sys.argv[2], project))
    for d in dirs:
        setup(project, os.path.join(shorts, d))


if __name__ == '__main__':
    main()
