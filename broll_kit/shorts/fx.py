#!/usr/bin/env python3
"""Mix a Short's SFX + BGM (no voice) into renders/fx.m4a from research/render-plan.json. Run from the Short's broll/.
make.py lays it under the voice."""
import json, subprocess, sys

ev = json.load(open('research/render-plan.json'))['audio']
args, lines, labels, k = [], [], [], 0
if ev['bgm']:
    f, vol, fade = ev['bgm']
    args += ['-i', f]
    lines.append('[%d:a]volume=%.3f,afade=t=in:st=0:d=%.2f[ab]' % (k, vol, fade))
    labels.append('[ab]')
    k += 1
for j, (f, start, slot, vol) in enumerate(ev['sfx']):
    args += ['-i', f]
    lines.append('[%d:a]atrim=0:%.3f,volume=%.3f,adelay=%d:all=1[s%d]' % (k, slot, vol, round(start * 1000), j))
    labels.append('[s%d]' % j)
    k += 1
if not labels:
    args, labels = ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo'], ['[0:a]']
lines.append('%samix=inputs=%d:normalize=0:dropout_transition=0,apad,atrim=0:%.3f,aresample=48000,'
             'aformat=channel_layouts=stereo[o]' % (''.join(labels), len(labels), ev['total']))
r = subprocess.run(['ffmpeg', '-v', 'error', '-y'] + args + ['-filter_complex', ';'.join(lines), '-map', '[o]',
                    '-c:a', 'aac', '-b:a', '192k', 'renders/fx.m4a'], capture_output=True, text=True)
if r.returncode:
    sys.exit('fx mix failed:\n' + r.stderr[-2000:])
print('fx.m4a: %d sfx%s' % (len(ev['sfx']), ' + bgm' if ev['bgm'] else ''))
