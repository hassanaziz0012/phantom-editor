#!/usr/bin/env python3
"""Rebuild the film from the packed B-roll render (render.sh step 'assemble'). Run from the broll/ folder:
    python3 scripts/plumbing/assemble.py renders/packed.mp4 renders/broll.mp4
Reads research/render-plan.json (written by build.py). One ffmpeg pass:
  * base = assets/video/face.mp4 (the face-only film); every packed B-roll window is laid back over it at its
    original time (setpts remap + overlay enabled only inside the windows), so face gaps cost no browser time;
  * the face square = assets/video/pip.mp4 with a rounded mask, dark border and soft shadow (PNG decor made
    once with ffmpeg), popping in/out per B-roll run like the old in-browser version (back.out 1.6 / power3.in);
  * the soundtrack = voice + BGM (fade-in) + every SFX at its slot, mixed here instead of in the browser,
    with a peak limiter.
ffmpeg writes progress to research/assemble-progress.txt (progress.py reads it).
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hwenc  # noqa: E402

PLAN = os.environ.get('RENDER_PLAN', 'research/render-plan.json')
FACE, PIP = 'assets/video/face.mp4', 'assets/video/pip.mp4'
DECO, MASK = 'assets/video/pip-deco.png', 'assets/video/pip-mask.png'
M = 50          # decor margin around the 360 px square (room for the shadow)
CAN = 480       # decor canvas size
BORDER, RAD = 4, 40
X264 = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '15', '-pix_fmt', 'yuv420p', '-g', '30',
        '-x264-params', 'aq-mode=3:aq-strength=0.8:deblock=1,1', '-colorspace', 'bt709', '-color_primaries', 'bt709',
        '-color_trc', 'bt709']
# The iGPU encode takes the encode off the CPU quota (90 s span: 98 s / 158 CPU-s vs 128 s / 218 CPU-s; the
# overlay graph then sets the pace). qp 16 gives VMAF 95 against the X264 settings above on the full film.
# BROLL_X264=1 forces X264.
VAAPI_QP = 16
THREADS = []
if os.environ.get('FFMPEG_THREADS'):   # cap CPU: encoder + filter graph threads
    THREADS = ['-threads', os.environ['FFMPEG_THREADS'], '-filter_complex_threads', os.environ['FFMPEG_THREADS']]


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit('ffmpeg failed:\n' + r.stderr[-2500:])


def rrect(cx, cy, half, rad):
    """geq expression: 0..1 coverage of a rounded square (anti-aliased edge)."""
    dx = 'max(abs(X-%s)-%s,0)' % (cx, half - rad)
    dy = 'max(abs(Y-%s)-%s,0)' % (cy, half - rad)
    return 'clip(%s+0.5-hypot(%s,%s),0,1)' % (rad, dx, dy)


def decor():
    """pip-deco.png: shadow + dark rounded border square (480x480 RGBA, square at M,M).
    pip-mask.png: rounded mask for the 352 px video inside the border."""
    if os.path.exists(DECO) and os.path.exists(MASK):
        return
    inner = 360 - 2 * BORDER
    run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=black:s=%dx%d,format=gray' % (inner, inner),
         '-vf', "geq=lum='255*%s'" % rrect((inner - 1) / 2, (inner - 1) / 2, inner / 2, RAD - BORDER),
         '-frames:v', '1', MASK])
    c = M + 180 - 0.5
    shadow = "geq=r=0:g=0:b=0:a='77*%s'" % rrect(c, c + 12, 180, RAD)          # rgba(0,0,0,.3), 12 px down
    border = "geq=r=30:g=30:b=30:a='255*%s'" % rrect(c, c, 180, RAD)            # #1e1e1e
    run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=black@0:s=%dx%d,format=rgba' % (CAN, CAN),
         '-filter_complex', "[0]split[a][b];[a]%s,gblur=sigma=20:planes=8[s];[b]%s[o];[s][o]overlay=format=auto"
         % (shadow, border), '-frames:v', '1', DECO])


def scale_expr(a, z):
    """Scale of the decor at time t for a run a..z: pop in at a+0.3 (0.5 s back.out 1.6, from 0.35),
    shrink from z-0.55 (0.28 s power3.in, to 0.4)."""
    ti, to = a + 0.3, z - 0.55
    p = 'min(max((t-%.3f)/0.5,0),1)' % ti
    back = '(1+2.6*pow(%s-1,3)+1.6*pow(%s-1,2))' % (p, p)
    q = 'min(max((t-%.3f)/0.28,0),1)' % to
    return "if(lt(t,%.3f),0.35+0.65*%s,1-0.6*pow(%s,3))" % (to, back, q)


def audio_inputs(ev, first_input, voice=True):
    """Inputs and filter lines for the soundtrack's parts: (input args, filter lines, labels to mix). Shared with
    shorts/fx.py (a Short's fx.m4a is the same mix without the voice). Several uses of one SFX file share one input."""
    args, lines, labels = [], [], []
    k = first_input
    if voice:
        args += ['-i', ev['voice'][0]]
        lines.append('[%d:a]volume=%.3f[av]' % (k, ev['voice'][1]))
        labels.append('[av]')
        k += 1
    if ev['bgm']:
        f, vol, fade = ev['bgm']
        args += ['-i', f]
        lines.append('[%d:a]volume=%.3f,afade=t=in:st=0:d=%.2f[ab]' % (k, vol, fade))
        labels.append('[ab]')
        k += 1
    files = sorted({s[0] for s in ev['sfx']})
    for f in files:
        uses = [s for s in ev['sfx'] if s[0] == f]
        args += ['-i', f]
        outs = ''.join('[x%d_%d]' % (k, j) for j in range(len(uses)))
        lines.append('[%d:a]asplit=%d%s' % (k, len(uses), outs) if len(uses) > 1 else '[%d:a]anull%s' % (k, outs))
        for j, (_, start, slot, vol) in enumerate(uses):
            lab = '[s%d_%d]' % (k, j)
            lines.append('[x%d_%d]atrim=0:%.3f,volume=%.3f,adelay=%d:all=1%s' % (k, j, slot, vol, round(start * 1000), lab))
            labels.append(lab)
        k += 1
    return args, lines, labels


def audio_graph(ev, first_input):
    """Inputs and filter lines for the film's soundtrack; returns (input args, filter lines, out label)."""
    args, lines, labels = audio_inputs(ev, first_input)
    lines.append('%samix=inputs=%d:normalize=0:dropout_transition=0,atrim=0:%.3f,'
                 'alimiter=limit=0.9:level=disabled:attack=5:release=50,aresample=48000,'
                 'aformat=channel_layouts=mono,pan=stereo|c0=c0|c1=c0[aout]'   # mono voice on both sides, as HyperFrames did
                 % (''.join(labels), len(labels), ev['total']))
    return args, lines, '[aout]'


def main(packed, out):
    t_start = time.time()
    plan = json.load(open(PLAN))
    fps, (s0, s1) = plan['fps'], plan['span']
    decor()
    # ---- video
    wins = plan['windows']
    remap = '0'
    for a, z, o in wins:   # packed frame N -> film time (latest window tested first: it wraps the earlier ones)
        remap = 'if(gte(N,%d),(N-%d)/%d+%.6f,%s)' % (round(o * fps), round(o * fps), fps, a, remap)
    enable = '+'.join('between(t,%.4f,%.4f)' % (a - 0.5 / fps, z - 0.5 / fps) for a, z, _ in wins) or '0'
    px, py, pw, ph = plan['pip_box']
    ax, ay = px + pw, py + ph                  # the square's bottom-right corner stays put while it scales
    v = ['[0:v]setpts=PTS-STARTPTS[face]',
         "[1:v]setpts='(%s)/TB'[pk]" % remap,
         "[face][pk]overlay=eof_action=pass:repeatlast=0:enable='%s'[base0]" % enable]
    a_args, a_lines, a_out = audio_graph(plan['audio'], 2)
    # Face square: every run gets its OWN short inputs (pip.mp4 seeked to the run, decor + mask looped for its
    # length). One [pd]split=N + trims made ffmpeg queue raw RGBA frames for every not-yet-reached run: ~10 GB
    # by minute 5 of an 11 min film, and the laptop froze twice (Chinese-models video, Nov 2026).
    runs = [r for r in plan['pip_runs'] if r[1] > s0 and r[0] < s1]
    pip_args, k = [], 2 + len(a_args) // 2
    cur = 'base0'
    for i, (a, z) in enumerate(runs):
        dur = z - a
        # seek a quarter frame early: a is rounded to ms, and an accurate seek to 651.767 drops the frame at
        # 651.7667, so the square started one frame ahead of the voice
        pip_args += ['-ss', '%.4f' % (a - 0.25 / fps), '-t', '%.3f' % dur, '-i', PIP,
                     '-loop', '1', '-framerate', str(fps), '-t', '%.3f' % dur, '-i', DECO,
                     '-loop', '1', '-framerate', str(fps), '-t', '%.3f' % dur, '-i', MASK]
        sx = scale_expr(a, z)
        v.append('[%d:v]scale=%d:%d,format=rgba[pv%d]' % (k, 360 - 2 * BORDER, 360 - 2 * BORDER, i))
        v.append('[pv%d][%d:v]alphamerge[pm%d]' % (i, k + 2, i))
        v.append("[%d:v][pm%d]overlay=%d:%d:shortest=1:format=auto,setpts=PTS-STARTPTS+%.3f/TB,"
                 "fade=t=in:st=%.3f:d=0.19:alpha=1,fade=t=out:st=%.3f:d=0.28:alpha=1,"
                 "scale=w='2*trunc(%d*(%s)/2)':h='2*trunc(%d*(%s)/2)':eval=frame[p%d]"
                 % (k + 1, i, M + BORDER, M + BORDER, a, a + 0.3, z - 0.55, CAN, sx, CAN, sx, i))
        v.append("[%s][p%d]overlay=x='%d-%d*overlay_w/%d':y='%d-%d*overlay_h/%d':eof_action=pass:format=auto[b%d]"
                 % (cur, i, ax, M + pw, CAN, ay, M + ph, CAN, i))
        cur = 'b%d' % i
        k += 3
    use_vaapi = hwenc.vaapi_ok()
    # The frames go to the iGPU only as the last filter, after the trim has fixed every timestamp.
    upload = ',' + hwenc.VAAPI_UPLOAD if use_vaapi else ''
    v.append('[%s]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS%s[vout]' % (cur, s0, s1, upload))
    # ---- audio (inputs 2.. ; built above, before the face-square inputs)
    a_lines.append('%satrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS[afin]' % (a_out, s0, s1))
    graph = ';\n'.join(v + a_lines)
    os.makedirs('renders', exist_ok=True)
    with open('renders/assemble-graph.txt', 'w') as f:
        f.write(graph)
    # Decoding stays on the CPU: an iGPU decode with the frames downloaded measured slower here (90 s span:
    # 109 s vs 98 s), because the overlay graph, not the decode, sets the pace.
    venc = (hwenc.vaapi_input_args() if use_vaapi else [])
    vargs = THREADS + (hwenc.encode_args(VAAPI_QP) if use_vaapi else X264)
    cmd = ['ffmpeg', '-v', 'error', '-y', '-nostdin', '-progress', 'research/assemble-progress.txt'] + venc + [
           '-i', FACE, '-i', packed] + a_args + pip_args + [
           '-/filter_complex', 'renders/assemble-graph.txt', '-map', '[vout]', '-map', '[afin]', '-r', str(fps)] + vargs + [
           '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', '-t', '%.3f' % (s1 - s0), out]
    run(cmd)
    print('assembled %s (%.1f s of film) in %.0f s (%s)' % (out, s1 - s0, time.time() - t_start,
                                                            'iGPU h264_vaapi qp %d' % VAAPI_QP if use_vaapi else 'x264'))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
