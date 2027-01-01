#!/usr/bin/env bash
# Render, verify and deliver. Run it with run_in_background.
#   bash render.sh "<project>/broll"                  full film, delivered as ../final.mp4
#   bash render.sh "<project>/broll" --test FROM TO   a short span only -> renders/test.mp4 (not delivered)
# Stages (each one timed; the table is printed at the end and appended to research/render-timings.log):
#   wait-face  setup.sh's background face.mp4 encode
#   build      build.py -> index.html (previews) + render.html (packed B-roll windows) + research/render-plan.json (a --test render writes render-plan.test.json instead)
#   layout     layout.py on the whole film (research/layout.txt): any HARD code (layout_codes.py) stops the render
#   chrome     HyperFrames renders render.html: only the B-roll windows, no face square, no audio
#   assemble   assemble.py (ffmpeg): face gaps from face.mp4 + packed B-roll + face square + voice/BGM/SFX
#   verify     duration + loudness
#   qc         qc.py on the cut: black frames, a frozen face, the face a frame off at B-roll cuts. A failure stops
#              delivery (renders/broll.mp4 is kept; see research/qc.txt). QC_FORCE=1 delivers anyway.
#   sheet      research/final-sheet.jpg (24 frames across the film) for one spot-check Read
#   deliver    ../final.mp4 (the face-only original is kept as ../final-face.mp4)
# Progress at any time: python3 <kit>/progress.py "<project>/broll"  (or cat research/progress.txt), and as a bar on
#   the video's card in the Phantom app (research/progress.json)
# Load (env): RENDER_WORKERS=N caps Chrome workers (default auto); FFMPEG_THREADS=N caps assemble's ffmpeg;
#   every scene is cached in renders/win/<sha1>.mp4 (WIN_CACHE=0: one render of render.html, no cache); after an edit only
#   the scenes whose code/assets changed are drawn again, all in one Chrome run (research/render-windows.log).
#   REUSE_PACKED=1 skips Chrome when renders/packed.mp4 already has the plan's packed length (resume after a
#   crash in assemble). REUSE_CUT=1 also skips assemble when renders/broll.mp4 is newer than packed.mp4, has the
#   film's length and decodes to the end (resume after a crash in verify/qc/sheet/deliver; set both).
#   It runs itself under heavy.sh (shared lock, core 0 free, nice 19, CPU/memory capped).
set -euo pipefail
B="$(cd "$1" && pwd)"; cd "$B"
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# not under heavy.sh yet: start again under it (heavy.sh sets HEAVY_ACTIVE, so this happens once)
[ -n "${HEAVY_ACTIVE:-}" ] || exec bash "$KIT/heavy.sh" bash "$KIT/render.sh" "$B" "${@:2}"
TEST=""; [ "${2:-}" = "--test" ] && TEST="$3:$4"
PLAN=research/render-plan.json; [ -n "$TEST" ] && PLAN=research/render-plan.test.json
export RENDER_PLAN="$PLAN"
echo "$PLAN" > research/render-plan.current   # which plan this render follows (progress.py)
SRC=../final.mp4; [ -f ../final-face.mp4 ] && SRC=../final-face.mp4   # the face-only video

source "$KIT/lib.sh"
# Kit-owned scripts (never scenes.py): re-copied whenever the kit's differ from the project's copy (lib.sh).
refresh_kit_scripts

TIMES=(); CUR=""; T0=0; START=$(date +%s)
stage() {
  local now; now=$(date +%s)
  [ -n "$CUR" ] && TIMES+=("$(printf '%-10s %6ds' "$CUR" $((now - T0)))")
  CUR="$1"; T0=$now
  echo "$1" > research/render-stage.txt
}
report() {
  stage done
  local total=$(( $(date +%s) - START ))
  { echo "== $(date '+%F %T')  ${TEST:+test $TEST  }film ${FILM:-?} s, Chrome rendered ${PACKED:-?} s"
    printf '%s\n' "${TIMES[@]}"
    printf '%-10s %6ds\n' total "$total"; } | tee -a research/render-timings.log
}
# Progress for the whole run: progress.txt (a line) and progress.json (the bar in the Phantom app), every 3 s.
# The exit trap says how it ended. || true: under set -e a failing kill (already gone) would make every run exit 1
rm -f research/render-batch.on renders/.progress.json research/render-windows.tsv research/assemble-progress.txt
stage wait-face
python3 "$KIT/progress.py" "$B" --watch $$ > /dev/null 2> research/progress.log &
PROG=$!
trap 'RC=$?; kill "$PROG" 2>/dev/null || true; wait "$PROG" 2>/dev/null || true; python3 "$KIT/progress.py" "$B" --end "$RC" || true' EXIT
trap 'exit 143' TERM INT HUP   # without this the EXIT trap of a killed render sees status 0: "done"
echo "progress: python3 $KIT/progress.py \"$B\"   (or cat \"$B/research/progress.txt\")"
w=0
while [ ! -f assets/video/face.mp4 ]; do
  [ -s research/face-encode.log ] && { echo "face.mp4 encode failed, see research/face-encode.log"; exit 1; }
  [ "$w" -ge "${FACE_WAIT:-1800}" ] && { echo "face.mp4 still missing after ${FACE_WAIT:-1800}s: re-run setup.sh"; exit 1; }
  sleep 10; w=$((w + 10))
done
[ -f assets/video/pip.mp4 ] || { echo "no assets/video/pip.mp4 (the face square): re-run setup.sh"; exit 1; }
! source_changed "$SRC" || { echo "$(basename "$SRC") changed after setup.sh made the face, voice and music files from it: re-run setup.sh"; exit 1; }

stage build
RENDER_SPAN="$TEST" python3 scripts/build.py | tail -1
read -r FILM PACKED < <(python3 -c "import json;p=json.load(open('$PLAN'));print('%.1f %.1f'%(p['span'][1]-p['span'][0],p['packed_total']))")

stage layout
# Overlapping text, a ring through text, a label under the face square... none of these is caught by a check on the
# rendered video: layout.py reads them from the page and the screenshots, on the WHOLE film (cached per scene, so
# this is quick). Scene-scoped layout runs during review miss a scene that changed without an edit to its code (a
# screenshot that arrived or was re-shot later), so this is the gate: every HARD code in layout_codes.py stops it.
LRC=0; python3 scripts/plumbing/layout.py > research/layout.log 2>&1 || LRC=$?
if [ "${QC_FORCE:-}" != 1 ]; then
  if ! python3 scripts/plumbing/layout_codes.py research/layout.txt; then
    echo "layout problems that must be fixed (above, research/layout.txt): fix the scenes before rendering (QC_FORCE=1 to render anyway)"
    exit 1
  fi
  if [ "$LRC" != 0 ] || [ ! research/layout.txt -nt index.html ]; then
    tail -20 research/layout.log
    echo "layout.py failed (research/layout.log): the film's layout is not checked (QC_FORCE=1 to render anyway)"
    exit 1
  fi
fi

stage chrome
PK=renders/packed.mp4; [ -n "$TEST" ] && PK=renders/packed-test.mp4   # a test never clobbers the full packed render
HAVE=$( [ -f "$PK" ] && ffprobe -v error -show_entries format=duration -of csv=p=0 "$PK" || echo 0)
# The plan of this packed.mp4, kept beside it for the Shorts: checks rewrite research/render-plan.json at any time
PKPLAN=renders/packed-plan.part.json; rm -f "$PKPLAN"
[ -n "$TEST" ] || { mkdir -p renders; cp "$PLAN" "$PKPLAN"; }
if [ "${REUSE_PACKED:-}" = 1 ] && python3 -c "import sys;sys.exit(abs($HAVE-$PACKED)>0.2)"; then
  echo "reusing $PK ($HAVE s)"; rm -f "$PKPLAN"
elif [ "${WIN_CACHE:-1}" = 0 ] || ! python3 -c "import json,sys;sys.exit('window_html' not in json.load(open('$PLAN')))"; then
  hf_render render.html "$PK" 12   # one render of the whole packed composition (WIN_CACHE=0, or a plan without per-window files)
else
  # Every scene is a piece, cached by content in renders/win/<sha1>.mp4 (plumbing/wincache.py): only a piece whose scene,
  # assets, HyperFrames version or hf_render settings changed is drawn again. All missing pieces go through one Chrome run
  # (each run costs 17-37 s before its first frame), which is then split at the pieces' keyframes; the pieces are joined
  # with -c copy. If that run or its split fails, the loop below draws the pieces one by one.
  export WIN_SALT="hf=$(python3 -c "import json;print(json.load(open('$KIT/node/node_modules/hyperframes/package.json'))['version'])" 2>/dev/null) crf=12 render=$(declare -f hf_render | sha1sum | cut -c1-12)"
  : > research/render-windows.log
  NWIN=0; NMISS=0
  python3 scripts/plumbing/wincache.py plan > research/render-windows.tmp   # progress.py reads the list: written whole, then moved
  mv research/render-windows.tmp research/render-windows.tsv
  MISS=$(awk -F'\t' '$4 == "miss" { printf "%s%s", s, $1; s = "," }' research/render-windows.tsv)
  if [[ "$MISS" == *,* ]]; then
    echo "drawing pieces $MISS in one run" | tee -a research/render-windows.log
    BATCH=renders/win/batch.part.mp4
    touch research/render-batch.on   # progress.py: this run covers every missing piece
    if RENDER_SPAN="$TEST" RENDER_ONLY="$MISS" python3 scripts/build.py > /dev/null \
       && ( export HF_KEYFRAMES="$(python3 scripts/plumbing/wincache.py starts)" HYPERFRAMES_FFMPEG_PATH="$KIT/bin/ffmpeg-hf"
            hf_render render-batch.html "$BATCH" 12 < /dev/null ) \
       && python3 scripts/plumbing/wincache.py split "$BATCH"; then
      { echo "== one run"; cat research/render.log; } >> research/render-windows.log
    else
      echo "the one run failed: drawing the pieces one by one" | tee -a research/render-windows.log
    fi
    rm -f "$BATCH" render-batch.html research/render-batch.on
  fi
  while IFS=$'\t' read -r wi whtml wcache whit _; do
    NWIN=$((NWIN + 1))
    if [ "$whit" = hit ]; then echo "piece $wi: cached" | tee -a research/render-windows.log; continue; fi
    NMISS=$((NMISS + 1))
    [ -s "$wcache" ] && continue   # drawn in the one run above
    echo "piece $wi: rendering $whtml -> $wcache" | tee -a research/render-windows.log
    hf_render "$whtml" "$wcache.part.mp4" 12 < /dev/null
    mv "$wcache.part.mp4" "$wcache"
    { echo "== piece $wi"; cat research/render.log; } >> research/render-windows.log
  done < research/render-windows.tsv
  echo "pieces: $NWIN, rendered $NMISS, cached $((NWIN - NMISS))" | tee -a research/render-windows.log
  python3 scripts/plumbing/wincache.py concat "$PK"
  [ -n "$TEST" ] || python3 scripts/plumbing/wincache.py prune
fi
[ ! -f "$PKPLAN" ] || mv "$PKPLAN" renders/packed-plan.json

stage assemble
OUT=renders/broll.mp4; [ -n "$TEST" ] && OUT=renders/test.mp4
CUT=$( [ -f "$OUT" ] && ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT" || echo 0)
if [ "${REUSE_CUT:-}" = 1 ] && [ "$OUT" -nt "$PK" ] && python3 -c "import sys;sys.exit(abs($CUT-$FILM)>0.2)" \
   && [ -z "$(ffmpeg -nostdin -v error -sseof -3 -i "$OUT" -f null - 2>&1 | head -1)" ]; then
  echo "reusing $OUT ($CUT s, newer than $PK, decodes to the end)"
else
  python3 "$KIT/scripts/plumbing/assemble.py" "$PK" "$OUT"
fi

stage verify
D=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT")
echo "duration $D s (expected $FILM s; face-only video: $(ffprobe -v error -show_entries format=duration -of csv=p=0 "$SRC") s)"
ffmpeg -nostats -i "$OUT" -vn -af ebur128=peak=true -f null - 2>&1 | rg -A14 Summary | rg "I:|Peak:" || true   # informational: never throw away a finished render

stage qc
QC=0; python3 "$KIT/scripts/plumbing/qc.py" "$OUT" || QC=$?

stage sheet
SHEET=research/final-sheet.jpg; [ -n "$TEST" ] && SHEET=research/test-sheet.jpg
rm -rf research/fin && mkdir -p research/fin
python3 - "$D" "$OUT" "${TEST%%:*}" <<'EOF'
import subprocess, sys
d, out, off = float(sys.argv[1]), sys.argv[2], float(sys.argv[3] or 0)
for i in range(24):
    t = min(d - 0.1, 2 + i * (d - 4) / 23) if d > 6 else i * d / 24
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '%.2f' % t, '-i', out, '-frames:v', '1', '-vf',
                    "scale=480:-1,drawtext=text='%.1f':x=8:y=8:fontsize=22:fontcolor=red" % (t + off),
                    'research/fin/%02d.png' % i], check=True)
EOF
contact_sheet research/fin 4 "$SHEET"

if [ -n "$TEST" ]; then
  report
  [ "$QC" = 0 ] || echo "QC FAILED (test render): see $B/research/qc.txt"
  echo "test render: $B/$OUT  (not delivered)  sheet: $B/$SHEET"
  exit 0
fi

if [ "$QC" != 0 ] && [ "${QC_FORCE:-}" != 1 ]; then
  report
  echo qc > research/render-stage.txt   # not done: this is where it stopped (progress.py)
  echo "QC FAILED: not delivered. Cut: $B/$OUT  problems: $B/research/qc.txt  (QC_FORCE=1 to deliver anyway)"
  exit 1
fi

stage deliver
# The first delivery moves the face-only video aside; later ones only replace the B-roll cut.
# (Named final-face so `phantom status` does not take it for a raw recording.)
# The copy comes first and on its own line: in `cp && mv`, set -e ignores a failed cp (a full disk).
cp "$OUT" ../final.tmp.mp4 || { rm -f ../final.tmp.mp4; echo "could not copy the cut beside final.mp4: not delivered"; exit 1; }
[ -f ../final-face.mp4 ] || mv ../final.mp4 ../final-face.mp4
mv ../final.tmp.mp4 ../final.mp4
report
echo "delivered: $(cd .. && pwd)/final.mp4  (face-only original: final-face.mp4)"
echo "spot-check: $B/$SHEET"
