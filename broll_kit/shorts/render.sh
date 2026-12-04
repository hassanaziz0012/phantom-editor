#!/usr/bin/env bash
# Render one Short's B-roll. Run it with run_in_background (about 1-2 min for a 45 s Short).
#   bash render.sh "<project>/shorts/<id>-<slug>/broll"
# Writes renders/broll.mp4 (1080x1920, silent, Short length), renders/fx.m4a (SFX + BGM, no voice) and
# research/final-sheet.jpg (the end of every B-roll beat, cropped to what the viewer sees). Then run
# `phantom shorts make "<project>" --only <id>` to compose the Short with it.
set -euo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
B="$(cd "$1" && pwd)"; cd "$B"
python3 scripts/build.py | tail -1
npx hyperframes render -c render.html -o renders/broll.mp4 --quality delivery --crf 14 --quiet \
    -w "${RENDER_WORKERS:-auto}" > research/render.log 2>&1 \
  || { echo "RENDER FAILED, see research/render.log"; rg -i "error|fail" research/render.log | tail -5; exit 1; }
python3 "$KIT/shorts/fx.py"
D=$(ffprobe -v error -show_entries format=duration -of csv=p=0 renders/broll.mp4)
echo "broll.mp4: $D s (plan $(python3 -c "import json;print(json.load(open('research/render-plan.json'))['total'])") s)"
rm -rf research/fin && mkdir -p research/fin
python3 - <<'PY'
import json, subprocess
p = json.load(open('research/render-plan.json'))
i = 0
for a, z, kind in p['beats']:
    if kind == 'face':
        continue
    t = max(a, z - 0.3)
    crop = 'crop=1080:960:0:0,scale=360:320,pad=360:640:0:0:color=gray' if kind == 'stacked' else 'scale=360:640'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '%.2f' % t, '-i', 'renders/broll.mp4', '-frames:v', '1', '-vf',
                    "%s,drawtext=text='%.1f %s':x=8:y=8:fontsize=22:fontcolor=red" % (crop, t, kind),
                    'research/fin/%02d.png' % i], check=True)
    i += 1
print('sheet frames', i)
PY
N=$(ls research/fin | wc -l); C=$(( N < 6 ? N : 6 )); R=$(( (N + C - 1) / C ))
ffmpeg -v error -y -pattern_type glob -i 'research/fin/*.png' -vf "tile=${C}x${R}" -frames:v 1 research/final-sheet.jpg
echo "sheet: $B/research/final-sheet.jpg"
CLIP=$(python3 -c "import json; print(json.load(open('../meta.json')).get('id') or '')" 2>/dev/null || true)
echo "next: phantom shorts make \"$(cd ../../.. && pwd)\" --only ${CLIP:-$(basename "$(dirname "$B")" | cut -d- -f1)}"
