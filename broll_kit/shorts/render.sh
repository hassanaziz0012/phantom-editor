#!/usr/bin/env bash
# Render one Short's B-roll. Run it with run_in_background (about 1-2 min for a 45 s Short).
#   bash render.sh "<project>/shorts/<id>-<slug>/broll"
# Writes renders/render-plan.rendered.json (the plan it was rendered from), renders/broll.mp4 (1080x1920, silent, only the stacked/full-screen beats packed back to back: research/render-plan.json 'windows' maps Short time to file time), renders/fx.m4a (SFX + BGM, no voice) and
# research/final-sheet.jpg (the end of every B-roll beat, cropped to what the viewer sees). Then run
# `phantom shorts make "<project>" --only <id>` to compose the Short with it.
set -euo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
B="$(cd "$1" && pwd)"; cd "$B"
# not under heavy.sh yet: start again under it (heavy.sh sets HEAVY_ACTIVE, so this happens once)
[ -n "${HEAVY_ACTIVE:-}" ] || exec bash "$KIT/heavy.sh" bash "$KIT/shorts/render.sh" "$B"
source "$KIT/lib.sh"
python3 scripts/build.py | tail -1
# Taken now: an edit made while this renders is not in it.
HASH=$(bash "$KIT/shorts/inputs-hash.sh")
mkdir -p renders
python3 -c "import json,sys; sys.exit(0 if any(k != 'face' for _, _, k in json.load(open('research/render-plan.json'))['beats']) else 1)" || {
  # an older render stays, under the all-face plan, and counts as stale
  if [ -f renders/broll.mp4 ]; then cp research/render-plan.json renders/render-plan.rendered.json; echo none > renders/.inputs-hash; fi
  echo "no B-roll beats in research/render-plan.json: nothing to render (an all-face Short needs no B-roll)"; exit 4; }
# The plan of this render: checks rewrite research/render-plan.json at any time. It goes beside the video with it.
export RENDER_PLAN=renders/render-plan.part.json
cp research/render-plan.json "$RENDER_PLAN"
hf_render render.html renders/broll.part.mp4 14
python3 "$KIT/shorts/fx.py"
mv renders/broll.part.mp4 renders/broll.mp4
mv "$RENDER_PLAN" renders/render-plan.rendered.json
export RENDER_PLAN=renders/render-plan.rendered.json
D=$(ffprobe -v error -show_entries format=duration -of csv=p=0 renders/broll.mp4)
echo "broll.mp4: $D s (plan: $(python3 -c "import json;p=json.load(open('$RENDER_PLAN'));print('%.2f' % p['packed_total'], 's packed from', len(p['windows']), 'windows of the', p['total'])") s Short)"
rm -rf research/fin && mkdir -p research/fin
python3 - <<'PY'
import json, os, subprocess
p = json.load(open(os.environ['RENDER_PLAN']))
i = 0
for a, z, kind in p['beats']:
    if kind == 'face':
        continue
    t = max(a, z - 0.3)
    ft = t
    for ws, we, o in p['windows']:   # broll.mp4 holds only the windows: Short time -> file time
        if ws - 1e-6 <= t < we:
            ft = o + t - ws
            break
    crop = 'crop=1080:960:0:0,scale=360:320,pad=360:640:0:0:color=gray' if kind == 'stacked' else 'scale=360:640'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '%.2f' % ft, '-i', 'renders/broll.mp4', '-frames:v', '1', '-vf',
                    "%s,drawtext=text='%.1f %s':x=8:y=8:fontsize=22:fontcolor=red" % (crop, t, kind),
                    'research/fin/%02d.png' % i], check=True)
    i += 1
print('sheet frames', i)
PY
contact_sheet research/fin 6 research/final-sheet.jpg
echo "sheet: $B/research/final-sheet.jpg"
echo "$HASH" > renders/.inputs-hash   # finish.sh re-renders only when this changes
CLIP=$(python3 -c "import json; print(json.load(open('../meta.json')).get('id') or '')" 2>/dev/null || true)
echo "next: phantom shorts make \"$(cd ../../.. && pwd)\" --only ${CLIP:-$(basename "$(dirname "$B")" | cut -d- -f1)}"
