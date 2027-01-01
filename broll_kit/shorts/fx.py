#!/usr/bin/env python3
"""Mix a Short's SFX + BGM (no voice) into renders/fx.m4a from research/render-plan.json. Run from the Short's broll/.
make.py lays it under the voice. The inputs and filters are plumbing/assemble.py's (the long-form soundtrack's mix)."""
import json, os, subprocess, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts'))
from plumbing.assemble import audio_inputs  # noqa: E402

ev = json.load(open(os.environ.get('RENDER_PLAN', 'research/render-plan.json')))['audio']
args, lines, labels = audio_inputs(ev, 0, voice=False)
if not labels:
    args, labels = ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo'], ['[0:a]']
lines.append('%samix=inputs=%d:normalize=0:dropout_transition=0,apad,atrim=0:%.3f,aresample=48000,'
             'aformat=channel_layouts=stereo[o]' % (''.join(labels), len(labels), ev['total']))
r = subprocess.run(['ffmpeg', '-v', 'error', '-y'] + args + ['-filter_complex', ';'.join(lines), '-map', '[o]',
                    '-c:a', 'aac', '-aac_tns', '0', '-b:a', '192k', 'renders/fx.m4a'], capture_output=True, text=True)
if r.returncode:
    sys.exit('fx mix failed:\n' + r.stderr[-2000:])
print('fx.m4a: %d sfx%s' % (len(ev['sfx']), ' + bgm' if ev['bgm'] else ''))
