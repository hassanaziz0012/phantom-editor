#!/usr/bin/env python3
"""Measure SFX files: real length (ffprobe) + peak offset (the local `hyperframes audio --json`).

Usage (from the project root): python3 scripts/plumbing/sfx_peaks.py assets/sfx research/sfx-peaks.json [--all]
Output: {"whoosh": {"file": "assets/sfx/whoosh.mp3", "duration": 0.94, "peak": 0.41}, ...}
Only files missing from the output json are measured (setup copies the kit's committed assets/sfx/sfx-peaks.json
there first, so the kit's own sounds are never re-analysed). --all re-measures everything: use it after editing
an SFX file. After adding a sound to the kit's assets/sfx, run this from the kit root to refresh sfx-peaks.json:
    python3 scripts/plumbing/sfx_peaks.py assets/sfx assets/sfx/sfx-peaks.json
"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from plumbing.core import probe_length  # noqa: E402

EXTS = ('.mp3', '.wav', '.m4a', '.ogg')


def hyperframes_bin():
    """The pinned local hyperframes (broll_kit/node, reached as scripts/node in a project)."""
    for rel in ('../node', '../../node'):
        p = os.path.join(HERE, rel, 'node_modules/.bin/hyperframes')
        if os.path.exists(p):
            return p
    sys.exit('hyperframes is not installed: run `npm install` in broll_kit/node')


def peak(path):
    out = subprocess.run([hyperframes_bin(), 'audio', path, '--json'],
                         capture_output=True, text=True, check=True).stdout
    return float(json.loads(out)['items'][0]['moments']['peak'])


def measure(sfx_dir, have=None):
    """Peaks for every sound in sfx_dir that is not already in `have`; returns have + the new ones."""
    res = dict(have or {})
    for f in sorted(os.listdir(sfx_dir)):
        name, ext = os.path.splitext(f)
        if ext.lower() in EXTS and name not in res:
            p = os.path.join(sfx_dir, f)
            res[name] = dict(file=p, duration=round(probe_length(p), 3), peak=peak(p))
            print('%-24s dur %.3f peak %.3f' % (name, res[name]['duration'], res[name]['peak']))
    return res


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--all']
    if len(args) != 2:
        sys.exit(__doc__)
    have = {}
    if '--all' not in sys.argv and os.path.exists(args[1]):
        have = json.load(open(args[1]))
    with open(args[1], 'w') as f:
        json.dump(measure(args[0], have), f, indent=1)
