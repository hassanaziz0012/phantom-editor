#!/usr/bin/env python3
"""Rebuild the film from the packed B-roll render (render.sh step 'assemble'). Run from the broll/ folder:
    python3 scripts/plumbing/assemble.py renders/packed.mp4 renders/broll.mp4
Reads research/render-plan.json (written by build.py). After a fix, only the seconds of the film that changed are encoded
again and the rest is copied from the last cut (reassemble; ASSEMBLE_FULL=1 turns that off). The full pass is one ffmpeg run:
  * base = a concat of face.mp4 trims (the gaps between B-roll windows) and packed.mp4 trims (the windows), in
    film order, so face gaps cost no browser time and the hidden face under the B-roll is never decoded;
  * the face square = assets/video/pip.mp4 with a rounded mask, dark border and soft shadow (PNG decor made
    once with ffmpeg), popping in/out per B-roll run like the old in-browser version (back.out 1.6 / power3.in);
  * the soundtrack = voice + BGM (fade-in) + every SFX at its slot, mixed here instead of in the browser,
    with a peak limiter.
ffmpeg writes progress to research/assemble-progress.txt (progress.py reads it).
"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hwenc  # noqa: E402
from soundcheck import mix_of  # noqa: E402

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


STALL = float(os.environ.get('ASSEMBLE_STALL', '180'))   # seconds without progress before ffmpeg is killed


def run(cmd, progress=None):
    """Run ffmpeg; exit with its error on failure. With ``progress`` (its -progress file), a watchdog kills it when
    the file's frame count stops moving for STALL seconds: an assemble once sat at 340/360 frames with no CPU
    use and never exited (render-issues C5), which also held the shared CPU lock."""
    import tempfile
    with tempfile.TemporaryFile('w+') as err:
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err, text=True)
        last, since = None, time.time()
        while p.poll() is None:
            time.sleep(2)
            if progress is None:
                continue
            try:
                frames = re.findall(r'^frame=(\d+)', open(progress).read(), re.M)
            except OSError:
                frames = []
            now = frames[-1] if frames else None
            if now != last:
                last, since = now, time.time()
            elif time.time() - since > STALL:
                p.kill()
                p.wait()
                sys.exit('ffmpeg stalled: no progress for %.0f s at frame %s; killed it. Re-run render.sh.'
                         % (STALL, last))
        err.seek(0)
        if p.returncode:
            sys.exit('ffmpeg failed:\n' + err.read()[-2500:])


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


RATE = 44100   # of the SFX lanes: the kit's effects are 44.1 kHz, so they are placed sample-exact and unresampled


def sfx_lanes(sfx):
    """Greedy packing of SFX (file, start s, slot s, volume) into lanes where nothing overlaps.
    Returns (lanes: lists of sfx indexes in time order, {index: (silent samples before it, its length in samples)})."""
    lanes, ends, where = [], [], {}
    for i in sorted(range(len(sfx)), key=lambda i: sfx[i][1]):
        start = round(sfx[i][1] * 1000) * RATE // 1000
        length = max(1, math.ceil(sfx[i][2] * RATE - 1e-6))   # the samples atrim=0:slot keeps
        j = next((j for j, e in enumerate(ends) if e <= start), None)
        if j is None:
            j = len(lanes)
            lanes.append([])
            ends.append(0)
        lanes[j].append(i)
        where[i] = (start - ends[j], length)
        ends[j] = start + length
    return lanes, where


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
    # The SFX are laid end to end on a few lanes, each effect delayed from the end of the one before it, and only
    # the lanes are mixed. One delayed stream per effect made amix carry hundreds of mostly silent inputs through
    # the whole film (329 of them: 2/3 of assemble's time).
    lanes, where = sfx_lanes(ev['sfx'])
    for f in sorted({s[0] for s in ev['sfx']}):
        uses = [i for i, s in enumerate(ev['sfx']) if s[0] == f]
        args += ['-i', f]
        outs = ''.join('[x%d]' % i for i in uses)
        lines.append('[%d:a]asplit=%d%s' % (k, len(uses), outs) if len(uses) > 1 else '[%d:a]anull%s' % (k, outs))
        for i in uses:
            _, _, slot, vol = ev['sfx'][i]
            gap, length = where[i]
            lines.append('[x%d]atrim=0:%.3f,volume=%.3f,aresample=%d,aformat=sample_fmts=fltp:channel_layouts=stereo,'
                         'apad=whole_len=%d,atrim=end_sample=%d,adelay=%dS:all=1,asetpts=N/SR/TB[s%d]'
                         % (i, slot, vol, RATE, length, length, gap, i))
        k += 1
    for j, lane in enumerate(lanes):
        lines.append('%sconcat=n=%d:v=0:a=1[lane%d]' % (''.join('[s%d]' % i for i in lane), len(lane), j))
        labels.append('[lane%d]' % j)
    return args, lines, labels


def audio_graph(ev, first_input):
    """Inputs and filter lines for the film's soundtrack; returns (input args, filter lines, out label)."""
    args, lines, labels = audio_inputs(ev, first_input)
    lines.append('%samix=inputs=%d:normalize=0:dropout_transition=0,atrim=0:%.3f,'
                 'aresample=192000,alimiter=limit=0.84:level=disabled:latency=1:attack=5:release=50,aresample=48000,'
                 'aformat=channel_layouts=mono,pan=stereo|c0=c0|c1=c0[aout]'   # mono voice on both sides, as HyperFrames did
                 % (''.join(labels), len(labels), ev['total']))
    return args, lines, '[aout]'


def face_tb():
    """face.mp4's video time base (e.g. 1/15360), so the rebuilt base carries the timestamps a decode of it had."""
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=time_base',
                        '-of', 'csv=p=0', FACE], capture_output=True, text=True)
    tb = r.stdout.strip()
    return tb if r.returncode == 0 and re.fullmatch(r'\d+/\d+', tb) else '1/15360'


def segments(plan, f0, f1):
    """Film frames f0..f1 as [('face'|'pk', first frame, frame count)]; a pk first frame is a frame of packed.mp4."""
    fps, segs, cur_f = plan['fps'], [], f0
    for a, z, o in plan['windows']:
        fa, fz = max(round(a * fps), f0), min(round(z * fps), f1)
        if fz <= fa:
            continue
        if fa > cur_f:
            segs.append(('face', cur_f, fa - cur_f))
        segs.append(('pk', round(o * fps) + fa - round(a * fps), fz - fa))
        cur_f = fz
    if f1 > cur_f:
        segs.append(('face', cur_f, f1 - cur_f))
    return segs


def encode(plan, packed, out, s0, s1, audio=True, loc=''):
    """Film seconds s0..s1 into ``out`` in one ffmpeg run. Returns True when the iGPU encoded it. ``loc``: the
    chroma_location of the film. ffmpeg converts every frame to that of the first one, and face and B-roll frames differ in it."""
    fps = plan['fps']
    # ---- video
    # The base is built frame-exactly: film frame n shows B-roll when a window a..z has a*fps <= n < z*fps (what
    # the old overlay's between(t, a-0.5/fps, z-0.5/fps) picked), and that window's packed frame O + n - a*fps.
    # Only the span's frames (plus one: the final trim cuts it) are built. The concat is stamped n/fps in face.mp4's
    # time base, so every later filter sees the same timestamps as when the base was a full face.mp4 decode.
    # Old way (one overlay of every window on a full face decode): 670 s / 1044 CPU-s for a 928 s film.
    f0, f1 = math.ceil(s0 * fps - 1e-6), math.ceil(s1 * fps - 1e-6) + 1
    segs = segments(plan, f0, f1)
    conv = ',scale=out_chroma_loc=%s' % loc if loc and loc != 'unspecified' else ''
    a_args, a_lines, a_out = audio_graph(plan['audio'], 1) if audio else ([], [], '')
    # packed.mp4 is read from the keyframe before the first frame needed, up to the last one
    p0 = max(0, min((g[1] for g in segs if g[0] == 'pk'), default=0) - 2 * fps)
    pk_args = ['-ss', '%.4f' % ((p0 - 0.25) / fps)] if p0 else []
    if not audio:   # a stretch: stop reading after its last frame
        pk_args += ['-t', '%.4f' % ((max((g[1] + g[2] for g in segs if g[0] == 'pk'), default=1) - p0 + 1) / fps)]
    k = 1 + len(a_args) // 2
    n_pk = sum(1 for g in segs if g[0] == 'pk')
    v, base_args, labels = [], [], []
    if n_pk:   # one packed decode, split per window: the windows are consumed in packed order, so nothing queues
        v.append('[0:v]split=%d%s' % (n_pk, ''.join('[pks%d]' % j for j in range(n_pk))) if n_pk > 1
                 else '[0:v]null[pks0]')
    j = 0
    for i, (kind, first, n) in enumerate(segs):
        if kind == 'pk':
            v.append('[pks%d]trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS%s[g%d]' % (j, first - p0, first - p0 + n, conv, i))
            j += 1
        else:   # seek a quarter frame early (an accurate seek to the exact time can drop the first frame)
            base_args += ['-ss', '%.4f' % max((first - 0.25) / fps, 0), '-t', '%.4f' % ((n + 1) / fps), '-i', FACE]
            v.append('[%d:v]trim=end_frame=%d,setpts=PTS-STARTPTS%s[g%d]' % (k, n, conv, i))
            k += 1
        labels.append('[g%d]' % i)
    v.append("%sconcat=n=%d:v=1:a=0,settb=%s,setpts='(N+%d)/(%d*TB)'[base0]"
             % (''.join(labels), len(labels), face_tb(), f0, fps))
    # Face square: every run gets its OWN short inputs (pip.mp4 seeked to the run, decor + mask looped for its
    # length). One [pd]split=N + trims made ffmpeg queue raw RGBA frames for every not-yet-reached run: ~10 GB
    # by minute 5 of an 11 min film, and the laptop froze twice (Chinese-models video, Nov 2026).
    runs = [r for r in plan['pip_runs'] if r[1] > s0 and r[0] < s1]
    px, py, pw, ph = plan['pip_box']
    ax, ay = px + pw, py + ph                  # the square's bottom-right corner stays put while it scales
    pip_args = []
    cur = 'base0'
    for i, (a, z) in enumerate(runs):
        skip = max(0, f0 - 2 - round(a * fps))   # frames of the run that lie before this stretch: not decoded
        dur = min(z, s1 + 0.1) - a - skip / fps
        # seek a quarter frame early: a is rounded to ms, and an accurate seek to 651.767 drops the frame at
        # 651.7667, so the square started one frame ahead of the voice
        pip_args += ['-ss', '%.4f' % (a + (skip - 0.25) / fps), '-t', '%.3f' % dur, '-i', PIP,
                     '-loop', '1', '-framerate', str(fps), '-t', '%.3f' % dur, '-i', DECO,
                     '-loop', '1', '-framerate', str(fps), '-t', '%.3f' % dur, '-i', MASK]
        sx = scale_expr(a, z)
        v.append('[%d:v]scale=%d:%d,format=rgba[pv%d]' % (k, 360 - 2 * BORDER, 360 - 2 * BORDER, i))
        v.append('[pv%d][%d:v]alphamerge[pm%d]' % (i, k + 2, i))
        v.append("[%d:v][pm%d]overlay=%d:%d:shortest=1:format=auto,setpts=PTS-STARTPTS+(%.3f+%d/%d)/TB,"
                 "fade=t=in:st=%.3f:d=0.19:alpha=1,fade=t=out:st=%.3f:d=0.28:alpha=1,"
                 "scale=w='2*trunc(%d*(%s)/2)':h='2*trunc(%d*(%s)/2)':eval=frame:"
                 "out_color_matrix=bt709:out_range=tv,format=yuva420p[p%d]"
                 % (k + 1, i, M + BORDER, M + BORDER, a, skip, fps, a + 0.3, z - 0.55, CAN, sx, CAN, sx, i))
        # format=yuv420 keeps the film in its own pixel format. format=auto picked RGB because the square was RGBA,
        # so every full 1080p frame was converted to RGB and back.
        v.append("[%s][p%d]overlay=x='%d-%d*overlay_w/%d':y='%d-%d*overlay_h/%d':eof_action=pass:format=yuv420[b%d]"
                 % (cur, i, ax, M + pw, CAN, ay, M + ph, CAN, i))
        cur = 'b%d' % i
        k += 3
    use_vaapi = hwenc.vaapi_ok()
    # The frames go to the iGPU only as the last filter, after the trim has fixed every timestamp.
    upload = ',' + hwenc.VAAPI_UPLOAD if use_vaapi else ''
    v.append('[%s]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS%s[vout]' % (cur, s0, s1, upload))
    # ---- audio (inputs 1.. ; built above, before the face-gap and face-square inputs)
    if audio:
        a_lines.append('%satrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS,asplit[afin][apcm]' % (a_out, s0, s1))
    graph = ';\n'.join(v + a_lines)
    os.makedirs('renders', exist_ok=True)
    with open('renders/assemble-graph.txt', 'w') as f:
        f.write(graph)
    # Decoding stays on the CPU: an iGPU decode with the frames downloaded measured slower here (90 s span:
    # 109 s vs 98 s) and cost VMAF (the NV12 frames take another conversion path into the overlays).
    venc = (hwenc.vaapi_input_args() if use_vaapi else [])
    vargs = THREADS + (hwenc.encode_args(VAAPI_QP) if use_vaapi else X264)
    cmd = ['ffmpeg', '-v', 'error', '-y', '-nostdin', '-progress', 'research/assemble-progress.txt'] + venc + pk_args + [
           '-i', packed] + a_args + base_args + pip_args + [
           '-/filter_complex', 'renders/assemble-graph.txt', '-map', '[vout]', '-r', str(fps)] + vargs + (AAC if audio else []) + [
           '-movflags', '+faststart', '-t', '%.3f' % (s1 - s0), out] + (PCM + [mix_of(out)] if audio else [])
    if os.path.exists('research/assemble-progress.txt'):
        os.remove('research/assemble-progress.txt')
    run(cmd, progress='research/assemble-progress.txt')
    return use_vaapi


AAC = ['-map', '[afin]', '-c:a', 'aac', '-aac_tns', '0', '-b:a', '192k']
PCM = ['-map', '[apcm]', '-c:a', 'flac', '-sample_fmt', 's16']   # the same mix uncompressed, for qc.py (soundcheck.py)


# ---------------------------------------------------------------- after a fix: only the changed seconds
# Every encode here has a closed GOP that starts on each full second, so any whole second can be swapped with a stream copy.
# research/<out name>.recipe.json says, per second of the last cut, what it was made of (seconds); the next run compares.
def stamp(path):
    st = os.stat(path)
    return [path, st.st_size, st.st_mtime_ns]


def recipe(plan):
    """What the film is made of: 'base' (a change means a full pass), 'audio', and one fingerprint per second. None when the
    pieces can't be identified (no WIN_SALT: render.sh ran without its piece cache) or the span is not on whole seconds."""
    fps, (s0, s1) = plan['fps'], plan['span']
    if not os.environ.get('WIN_SALT') or not plan.get('pieces') or s0 != int(s0) or fps != 30 or os.environ.get('ASSEMBLE_FULL') == '1':
        return None
    import wincache
    keys = [w[2] for w in wincache.windows()]
    here = os.path.dirname(os.path.abspath(__file__))
    code = [hashlib.sha1(open(os.path.join(here, n), 'rb').read()).hexdigest() for n in ('assemble.py', 'hwenc.py')]
    ev = plan['audio']
    sounds = sorted({ev['voice'][0], *([ev['bgm'][0]] if ev['bgm'] else []), *(s[0] for s in ev['sfx'])})
    pieces = [(round(a * fps), round(z * fps), k) for (a, z, _), k in zip(plan['pieces'], keys)]
    seconds, f_end = [], math.ceil(s1 * fps - 1e-6)
    for f in range(round(s0 * fps), f_end, fps):
        g = min(f + fps, f_end)
        seconds.append(hashlib.sha1(json.dumps([
            g - f, [[k, max(a, f) - a, max(a, f) - f, min(z, g) - f] for a, z, k in pieces if a < g and z > f],
            [r for r in plan['pip_runs'] if r[0] * fps < g + 2 and r[1] * fps > f - 2]]).encode()).hexdigest())
    return dict(base=[code, hwenc.vaapi_ok(), plan['span'], plan['pip_box'], os.environ.get('FFMPEG_THREADS'),
                      *(stamp(p) for p in (FACE, PIP, DECO, MASK))],
                audio=hashlib.sha1(json.dumps([ev, [stamp(p) for p in sounds]]).encode()).hexdigest(), seconds=seconds)


def stretches(old, new, join=4):
    """Changed seconds as [[first, end)], stretches less than ``join`` s apart taken together (each is its own ffmpeg run)."""
    out = []
    for i, (a, b) in enumerate(zip(old, new)):
        if a == b:
            continue
        if out and i - out[-1][1] < join:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1])
    return out


def packets(path):
    """[(pts, is it a keyframe)] of the video in decoding order, the encoder's parameter sets, and the chroma_location tag."""
    j = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                   'packet=pts,flags:stream=extradata_hash,time_base,chroma_location', '-show_data_hash', 'md5', '-of', 'json', path],
                                  capture_output=True, text=True, check=True).stdout)
    st = j['streams'][0]
    return [(p['pts'], p['flags'].startswith('K')) for p in j['packets']], [st.get('extradata_hash'), st.get('time_base')], st.get('chroma_location')


def reassemble(plan, packed, out, old, new, work):
    """Write ``out`` from its last version, with only the changed seconds encoded again. Returns the seconds encoded.
    Raises ValueError (``out`` untouched) when the result would not have exactly the film's frames."""
    fps, (s0, s1) = plan['fps'], plan['span']
    todo, n = stretches(old['seconds'], new['seconds']), len(new['seconds'])
    edges = sorted({0, n} | {e for t in todo for e in t})
    parts = [(a, z, [a, z] in todo) for a, z in zip(edges, edges[1:])]
    os.makedirs(work)
    had, params, loc = packets(out)
    total = len(had)   # the plan's frames, or one more (its end is rounded to a millisecond)
    count = lambda a, z: (total if z == n else z * fps) - a * fps
    if not 0 <= total - round((s1 - s0) * fps) <= 1 or not all(had[a * fps][1] for a, _, _ in parts):
        raise ValueError('the last cut has no keyframe at a changed second')
    cuts = [a * fps for a, _, _ in parts[1:]]
    seg = os.path.join(work, 'old%03d.mp4')
    run(['ffmpeg', '-v', 'error', '-y', '-nostdin', '-i', out, '-map', '0:v:0', '-c', 'copy'] + (
        ['-f', 'segment', '-segment_frames', ','.join(map(str, cuts)), '-reset_timestamps', '1', '-segment_format', 'mp4', seg]
        if cuts else [seg % 0]))
    names = []
    for i, (a, z, changed) in enumerate(parts):
        name = seg % i
        if changed:
            name = os.path.join(work, 'new%03d.mp4' % i)
            encode(plan, packed, name, s0 + a, min(s0 + z, s1), audio=False,
                   loc=loc)
        got, par, _ = packets(name)
        if len(got) != count(a, z) or not got[0][1] or par != params:
            raise ValueError('second %d-%d: %d frames instead of %d, or other encoder settings' % (a, z, len(got), count(a, z)))
        names.append(name)
    lst = os.path.join(work, 'list.txt')
    with open(lst, 'w') as f:
        for (a, z, _), name in zip(parts, names):
            f.write("file '%s'\nduration %.6f\n" % (os.path.basename(name), count(a, z) / fps))
    sound = out
    if old['audio'] != new['audio']:
        sound = os.path.join(work, 'sound.mp4')
        args, lines, label = audio_graph(plan['audio'], 0)
        lines.append('%satrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS,asplit[afin][apcm]' % (label, s0, s1))
        with open(os.path.join(work, 'sound.txt'), 'w') as f:
            f.write(';\n'.join(lines))
        run(['ffmpeg', '-v', 'error', '-y', '-nostdin'] + args + ['-/filter_complex', os.path.join(work, 'sound.txt')] + AAC +
            ['-t', '%.3f' % (s1 - s0), sound] + PCM + [os.path.join(work, 'mix.flac')])
    joined = os.path.join(work, 'joined.mp4')
    run(['ffmpeg', '-v', 'error', '-y', '-nostdin', '-f', 'concat', '-safe', '0', '-i', lst, '-i', sound, '-map', '0:v:0', '-map', '1:a:0',
         '-c', 'copy', '-movflags', '+faststart', joined])
    got = packets(joined)[0]
    if sorted(p for p, _ in got) != sorted(p for p, _ in had):   # every frame there, each at its own time
        raise ValueError('the joined film does not have the same frame times as the last cut')
    os.replace(joined, out)
    if sound != out:
        os.replace(os.path.join(work, 'mix.flac'), mix_of(out))
    return sum(z - a for a, z in todo)


def main(packed, out):
    t_start = time.time()
    plan = json.load(open(PLAN))
    s0, s1 = plan['span']
    decor()
    note = 'research/%s.recipe.json' % os.path.basename(out)
    new, old = recipe(plan), None
    try:
        old = json.load(open(note))
    except (OSError, ValueError):
        pass
    if os.path.exists(note):   # it comes back once the cut is complete
        os.remove(note)
    took = None
    if new and old and os.path.exists(out) and old['out'] == stamp(out) and old['base'] == new['base']:
        changed = sum(z - a for a, z in stretches(old['seconds'], new['seconds']))
        if changed <= 0.7 * len(new['seconds']):
            work = out + '.parts'
            shutil.rmtree(work, ignore_errors=True)
            try:
                took = reassemble(plan, packed, out, old, new, work)
            except (ValueError, SystemExit, subprocess.CalledProcessError) as e:
                print('could not swap only the changed seconds (%s): assembling the whole film' % e)
            finally:
                shutil.rmtree(work, ignore_errors=True)
    if took is None:
        vaapi = encode(plan, packed, out, s0, s1)
        how = 'iGPU h264_vaapi qp %d' % VAAPI_QP if vaapi else 'x264'
    else:
        how = '%d s encoded again, the rest copied' % took
    if new:
        with open(note, 'w') as f:
            json.dump(dict(new, out=stamp(out)), f)
    print('assembled %s (%.1f s of film) in %.0f s (%s)' % (out, s1 - s0, time.time() - t_start, how))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
