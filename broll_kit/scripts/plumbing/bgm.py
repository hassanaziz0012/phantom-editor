#!/usr/bin/env python3
"""Background music for a build: pick the video's track, loop it with crossfades to the video length, -16 LUFS.

Usage:
  python3 bgm.py pick "<project dir>" ["<track name or path>"]   print the video's track (picks and saves one if needed)
  python3 bgm.py "<track name or path>" <video seconds> <out.m4a>  loop/normalize a track

The pool is every .mp3 directly in $BGM_DIR (default ~/Videos/Asset Library/BGM); a subfolder such as old/ is left
out, so the set changes by adding or moving files. Each video gets a random track that isn't one of the last
RECENT tracks other videos picked, saved in <project>/bgm.json so a re-run keeps it. A track named on the command
line wins and is saved the same way.
"""
import datetime, glob, json, math, os, random, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plumbing.core import probe_length  # noqa: E402

DEFAULT_DIR = '~/Videos/Asset Library/BGM'
PICK_FILE = 'bgm.json'
RECENT = 2   # never reuse the tracks of the last 2 videos (when the pool is big enough)


def bgm_dir():
    return os.path.expanduser(os.environ.get('BGM_DIR') or DEFAULT_DIR)


def find(name):
    """Existing file for a track name or path (BGM_DIR aware), or None."""
    for p in (os.path.expanduser(name), os.path.join(bgm_dir(), name), os.path.join(bgm_dir(), name + '.mp3')):
        if os.path.isfile(p):
            return p
    return None


def resolve(name):
    """Existing file for a track name or path. SystemExit with the folder searched if missing."""
    return find(name) or sys.exit("BGM track '%s' not found in '%s'" % (name, bgm_dir()))


def pool():
    """The track file names to pick from: every .mp3 directly in BGM_DIR, sorted."""
    d = bgm_dir()
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.lower().endswith('.mp3') and os.path.isfile(os.path.join(d, f)))


def _read(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data.get('track') else None
    except (OSError, ValueError):
        return None


def recent_tracks(project, n=RECENT):
    """Tracks the last `n` other videos (sibling project folders) picked, newest first."""
    project = os.path.abspath(project)
    picks = []
    for p in glob.glob(os.path.join(os.path.dirname(project), '*', PICK_FILE)):
        if os.path.dirname(os.path.abspath(p)) == project:
            continue
        data = _read(p)
        if data:
            picks.append((data.get('picked_at', ''), os.path.basename(data['track'])))
    return [t for _, t in sorted(picks, reverse=True)[:n]]


def choose(tracks, recent, rng=random):
    """A random track that isn't in `recent`; with too few tracks, only the newest recent one is avoided."""
    for avoid in (set(recent), set(recent[:1]), set()):
        left = [t for t in tracks if t not in avoid]
        if left:
            return rng.choice(left)
    return None


def save(project, track):
    with open(os.path.join(project, PICK_FILE), 'w') as f:
        json.dump({'track': track, 'picked_at': datetime.datetime.now().astimezone().isoformat(timespec='seconds')},
                  f, indent=2)
        f.write('\n')


def pick(project, name=None, rng=random):
    """Path of the video's track: `name` if given, else the saved pick, else a new random one. Saves it."""
    if name:
        path = resolve(name)
        track = os.path.basename(path) if os.path.dirname(os.path.abspath(path)) == os.path.abspath(bgm_dir()) else path
        save(project, track)
        return path
    saved = _read(os.path.join(project, PICK_FILE))
    if saved:
        path = find(saved['track'])
        if path:
            return path
        print("bgm: saved track '%s' is gone, picking another" % saved['track'], file=sys.stderr)
    track = choose(pool(), recent_tracks(project), rng)
    if not track:
        sys.exit("No .mp3 tracks in '%s'" % bgm_dir())
    save(project, track)
    return os.path.join(bgm_dir(), track)


def prepare(src, dur, out):
    """Loop `src` with crossfades to `dur` seconds (+1), fade out the last 6 s, loudnorm to -16 LUFS."""
    length = probe_length(src)
    xf = min(4.0, length / 4)   # a track of 4 s or less still gets a (shorter) crossfade instead of dividing by zero
    n = max(1, math.ceil((dur + 2) / (length - xf)))
    ins = sum([['-i', src] for _ in range(n)], [])
    chain, last = [], '[0]'
    for i in range(1, n):
        chain.append('%s[%d]acrossfade=d=%.2f[x%d]' % (last, i, xf, i)); last = '[x%d]' % i
    chain.append('%satrim=0:%.2f,afade=t=out:st=%.2f:d=6,loudnorm=I=-16:TP=-1.5[o]' % (last, dur + 1, max(0.0, dur - 5)))
    subprocess.run(['ffmpeg', '-y', '-v', 'error'] + ins + ['-filter_complex', ';'.join(chain), '-map', '[o]',
                    '-c:a', 'aac', '-aac_tns', '0', '-b:a', '160k', out], check=True)


if __name__ == '__main__':
    if len(sys.argv) in (3, 4) and sys.argv[1] == 'pick':
        print(pick(sys.argv[2], sys.argv[3] if len(sys.argv) == 4 and sys.argv[3] else None))
    elif len(sys.argv) == 4:
        prepare(resolve(sys.argv[1]), float(sys.argv[2]), sys.argv[3])
    else:
        sys.exit(__doc__)
