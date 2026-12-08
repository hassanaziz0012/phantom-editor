#!/usr/bin/env python3
"""Background music for a build: find the track, loop it with crossfades to the video length, -16 LUFS.

Usage: python3 bgm.py "<track name or path>" <video seconds> <out.m4a>
The track is a path, or a file name in $BGM_DIR (default ~/Videos/Asset Library/BGM), with or without .mp3.
"""
import math, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plumbing.core import probe_length  # noqa: E402

DEFAULT_DIR = '~/Videos/Asset Library/BGM'
DEFAULT_TRACK = 'Hello World.mp3'


def resolve(name=None):
    """Existing file for a track name or path (BGM_DIR aware). SystemExit with the folder searched if missing."""
    name = name or DEFAULT_TRACK
    bgm_dir = os.path.expanduser(os.environ.get('BGM_DIR') or DEFAULT_DIR)
    for p in (os.path.expanduser(name), os.path.join(bgm_dir, name), os.path.join(bgm_dir, name + '.mp3')):
        if os.path.isfile(p):
            return p
    sys.exit("BGM track '%s' not found in '%s'" % (name, bgm_dir))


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
                    '-c:a', 'aac', '-b:a', '160k', out], check=True)


if __name__ == '__main__':
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    prepare(resolve(sys.argv[1]), float(sys.argv[2]), sys.argv[3])
