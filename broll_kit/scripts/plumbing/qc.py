#!/usr/bin/env python3
"""Quality check of a rendered B-roll cut (render.sh stage 'qc'). Run from the broll/ folder:
    python3 <kit>/scripts/plumbing/qc.py renders/broll.mp4      # or ../final.mp4, renders/test.mp4
Reads research/render-plan.json (windows, face-square runs, span). Checks, on the finished video:
  * black frames: any frame whose mean luma is near black (one frame is enough to fail);
  * freezes: the picture frozen >= 0.5 s outside the B-roll runs (where only the face is on screen); a freeze
    that face.mp4 itself has at the same film time is in the recording, so it is noted, not failed;
  * cut alignment: at every B-roll window edge the face is matched frame by frame against face.mp4;
    the face inside a window running a frame early/late is a stutter at the cut.
  * layout: research/layout.txt (layout.py on the whole film, run by render.sh) must have no HARD finding
    (layout_codes.HARD: overlapping text, a ring through text, text under the face square, ...).
  * sound: every AAC frame against the uncompressed mix assemble.py kept (renders/<cut>.mix.flac): a frame the
    encoder damaged is a pop.
Separate from the repo's qc/ package on purpose: the kit must stay copyable into projects, and the checks differ.
Writes research/qc.txt; exit 1 when anything fails (render.sh then does not deliver).
QC_ALLOW_DARK=1 skips the black-frame check for a film that shows dark frames on purpose.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hwenc  # noqa: E402
import soundcheck  # noqa: E402
from layout_codes import hard_lines  # noqa: E402

PLAN, FACE = os.environ.get('RENDER_PLAN', 'research/render-plan.json'), 'assets/video/face.mp4'
DARK = 24          # mean luma (16 = video black); the whiteboard and the face sit far above
W, H = 64, 48      # match size; the crop is the middle-left of the frame (the face, away from the
CROP = 'crop=800:600:520:120'   # face square and the side the paper slides in from)


def ffmpeg(args, **kw):
    """Run ffmpeg with the video decoded on the iGPU (frames downloaded: H.264 decoding is bit-exact, so every
    filter and threshold below sees the same pixels as a CPU decode); retried on the CPU if that fails.
    ``args`` start at the input options (e.g. ['-ss', t, '-i', video, ...])."""
    hw = hwenc.decode_args()
    if hw:
        r = subprocess.run(['ffmpeg'] + hw + args, **kw)
        if r.returncode == 0:
            return r
    return subprocess.run(['ffmpeg'] + args, **kw)


def scan(video):
    """One decode: per-frame mean luma + freezedetect. Returns (fps, [(t, yavg)], [(start, end)])."""
    vf = ('scale=192:108,freezedetect=n=0.003:d=0.5,signalstats,'
          'metadata=print:key=lavfi.signalstats.YAVG:file=-')
    tail = ['-f', 'null', '-']
    # Shrunk on the iGPU first (several times faster than downloading 1080p frames). The luma means it feeds the
    # black-frame check move by under 0.5 (a black frame is ~20 under the darkest real one); freezes it finds outside the B-roll are confirmed against face.mp4 as before.
    hw, r = hwenc.decode_scaled(384, 216), None
    if hw:
        r = subprocess.run(['ffmpeg', '-v', 'info', '-nostats'] + hw[0] + ['-i', video, '-an', '-vf', hw[1] + vf] + tail,
                           capture_output=True, text=True)
    if r is None or r.returncode:
        r = ffmpeg(['-v', 'info', '-nostats', '-i', video, '-an', '-vf', vf] + tail, capture_output=True, text=True)
    lum, t = [], None
    for line in r.stdout.splitlines():
        m = re.search(r'pts_time:([\d.]+)', line)
        if m:
            t = float(m.group(1))
        m = re.search(r'YAVG=([\d.]+)', line)
        if m and t is not None:
            lum.append((t, float(m.group(1))))
    starts = [float(x) for x in re.findall(r'freeze_start: ([\d.]+)', r.stderr)]
    ends = [float(x) for x in re.findall(r'freeze_end: ([\d.]+)', r.stderr)]
    if len(ends) < len(starts):
        ends.append(lum[-1][0] if lum else 0.0)
    return lum, list(zip(starts, ends))


def source_frozen(fa, fz):
    """True when face.mp4 (film timeline) is itself frozen over film fa-fz: a freeze in the recording, not the render."""
    if not os.path.exists(FACE):
        return False
    t0 = max(0.0, fa - 1.0)
    r = ffmpeg(['-v', 'info', '-nostats', '-ss', '%.3f' % t0, '-t', '%.3f' % (fz - fa + 2.0),
                        '-i', FACE, '-an', '-vf', 'scale=192:108,freezedetect=n=0.003:d=0.3', '-f', 'null', '-'],
                       capture_output=True, text=True)
    starts = [float(x) + t0 for x in re.findall(r'freeze_start: ([\d.]+)', r.stderr)]
    ends = [float(x) + t0 for x in re.findall(r'freeze_end: ([\d.]+)', r.stderr)]
    ends += [fz + 1.0] * (len(starts) - len(ends))
    return any(a <= fa + 0.1 and fz - 0.1 <= z for a, z in zip(starts, ends))


def frames(video, k0, n, fps):
    """n frames from frame index k0 (seek a quarter frame early: an accurate seek keeps frames >= the time)."""
    r = ffmpeg(['-v', 'error', '-ss', '%.4f' % max(0.0, (k0 - 0.25) / fps), '-i', video,
                        '-frames:v', str(n), '-vf', '%s,scale=%d:%d,format=gray' % (CROP, W, H),
                        '-f', 'rawvideo', '-'], capture_output=True).stdout
    return [r[i:i + W * H] for i in range(0, len(r), W * H)]


def diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def matches_face(video, fa, fz, s0, fps, tol=2.5):
    """True when the output shows face.mp4's own frames over film fa-fz (every frame within tol grey levels).
    A sitter holding very still trips freezedetect in both files, but the two encodes' noise puts the freeze
    edges in slightly different places, so source_frozen can miss it. A render-made freeze (a stuck frame
    while the face moves on) differs from face.mp4 and still fails."""
    if not os.path.exists(FACE):
        return False
    k, n = round(fa * fps), max(3, round((fz - fa) * fps))
    out, ref = frames(video, k - round(s0 * fps), n, fps), frames(FACE, k, n, fps)
    return len(out) == len(ref) == n and max(diff(a, b) for a, b in zip(out, ref)) < tol


def edge_shift(video, film_k, out_k, fps, n=12):
    """Shift (frames) between the output's face and face.mp4 over n frames: 0 = aligned, None = no clear match."""
    out, ref = frames(video, out_k, n, fps), frames(FACE, film_k - 2, n + 4, fps)
    votes = {}
    for i in range(min(len(out), len(ref) - 4)):
        e = [diff(out[i], ref[i + 2 + s]) for s in range(-2, 3)]
        if sorted(e)[1] - min(e) > 0.3:          # only frames where one shift clearly wins (the face moved)
            s = e.index(min(e)) - 2
            votes[s] = votes.get(s, 0) + 1
    if sum(votes.values()) < 3:
        return None
    return max(votes, key=votes.get)


def main(video):
    plan = json.load(open(PLAN))
    fps, (s0, s1) = plan['fps'], plan['span']
    problems, notes = [], []
    lum, freezes = scan(video)
    if not lum:
        sys.exit('qc: could not read %s' % video)
    if os.environ.get('QC_ALLOW_DARK') != '1':
        dark = [t for t, y in lum if y < DARK]
        if dark:
            problems.append('black frames (%d) at film %s' % (len(dark), ', '.join('%.3f' % (t + s0) for t in dark[:12])))
    runs = plan['pip_runs']
    for a, z in freezes:
        fa, fz = a + s0, z + s0
        if not any(ra - 0.4 <= fa and fz <= rz + 0.4 for ra, rz in runs):
            if source_frozen(fa, fz):
                notes.append('source freeze (in face.mp4 too, ignored): film %.2f-%.2f' % (fa, fz))
            elif matches_face(video, fa, fz, s0, fps):
                notes.append('still face (cut matches face.mp4 frame by frame, ignored): film %.2f-%.2f' % (fa, fz))
            else:
                problems.append('frozen picture outside B-roll: film %.2f-%.2f' % (fa, fz))
    bad_edges, checked, eligible = [], 0, 0
    for a, z, _ in plan['windows']:
        # face from the packed render: from the window start until the paper covers it, and the last frames
        # before the window end. (a, z are frame-aligned film times.)
        for label, k in (('start', round(a * fps) + 1), ('end', round(z * fps) - 13)):
            if not (s0 * fps <= k and k + 12 <= s1 * fps):
                continue
            eligible += 1
            sh = edge_shift(video, k, k - round(s0 * fps), fps)
            if sh is None:
                continue
            checked += 1
            if sh != 0:
                bad_edges.append('%s %.2f: face %+d frame' % (label, k / fps, sh))
    if bad_edges:
        problems.append('face off by a frame at B-roll cuts (stutter): ' + '; '.join(bad_edges))
    if eligible and checked < 0.8 * eligible:
        # An edge where the face holds still has no clear match and is skipped: say how many went unchecked, so a
        # PASS isn't read as "every cut checked" (render-issues C2).
        notes.append('only %d of %d cut edges could be checked (the face holds still at the others)' % (checked, eligible))
    mix = soundcheck.mix_of(video)
    if os.path.exists(mix):
        hurt = soundcheck.damaged(video, mix)
        if hurt is None:
            problems.append('the sound of the cut does not match its own mix (%s)' % mix)
        elif hurt:
            problems.append('sound damaged by the encoder (pops) in %d frame(s) at film %s'
                            % (len(hurt), ', '.join('%.2f' % (t + s0) for t in hurt[:12])))
    else:
        notes.append('no %s: the encoded sound was not checked' % mix)
    lay = 'research/layout.txt'   # layout.py on the whole film (render.sh runs it before Chrome)
    if os.path.exists(lay):
        hard = [' '.join(l.split()) for l in hard_lines(open(lay))]
        if hard:
            problems.append('layout problems that must be fixed (%d): %s' % (len(hard), '; '.join(hard)[:900]))
        if os.path.getmtime(lay) < os.path.getmtime('index.html') - 1:
            notes.append('research/layout.txt is older than the build: re-run layout.py (layout not re-checked)')
    else:
        notes.append('no research/layout.txt: layout not checked (run scripts/plumbing/layout.py)')
    lines = ['qc %s: %d frames, %d freezes, %d cut edges checked' % (video, len(lum), len(freezes), checked)]
    lines += ['note ' + n for n in notes]
    lines += ['FAIL ' + p for p in problems] or ['PASS']
    os.makedirs('research', exist_ok=True)
    with open('research/qc.txt', 'w') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    return 1 if problems else 0


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
