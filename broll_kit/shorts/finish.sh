#!/usr/bin/env bash
# Render + compose + switch sheet for one Short, in one foreground command that never blocks past --wait.
#   bash finish.sh "<project>/shorts/<id>-<slug>/broll" [--wait SECS] [--force]      (default 240; --force retries a failed render)
# Exit 0 = done (summary printed), 3 = render still running (re-run the same command), 1 = failed.
# Safe to re-run: starts render.sh detached only if none is running and the output is missing or older than its
# inputs; composes only when short.mp4 is older than the render. At most $RENDER_SLOTS (default 3) renders run
# at once across all Shorts (4 cores: more just makes each one slower, the total about the same).
set -uo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
B="$(cd "$1" && pwd)"; shift
WAIT=240; FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --wait) [ $# -ge 2 ] || { echo "--wait needs a number of seconds"; exit 2; }; WAIT="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    *) shift ;;
  esac
done
R="$B/research"; PIDF="$R/render.pid"; STAT="$R/render.status"; LOG="$R/render.log"
SLOTS="${RENDER_SLOTS:-3}"
# slot lock files: a private per-user folder, not a guessable name in the shared /tmp
LOCKDIR="${XDG_RUNTIME_DIR:-$HOME/.cache/phantom}/render-slots"; mkdir -p "$LOCKDIR"
cd "$B"; mkdir -p "$R"

newest() { ls -t "$@" 2>/dev/null | head -1; }
INPUTS=(scripts/scenes.py research/storyboard.md research/words.txt research/short.json scripts/build.py scripts/punch.py scripts/doodles.py scripts/sketch.py scripts/plumbing)
running() { [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF" 2>/dev/null)" 2>/dev/null; }
# $1 is older than any input?
stale() { [ ! -f "$1" ] || [ -n "$(find "${INPUTS[@]}" -newer "$1" ! -path "*__pycache__*" 2>/dev/null | head -1)" ]; }

# Two finish.sh calls at once must not both start a render: the check + start below runs under one lock.
exec {LK}>"$R/finish.lock"; flock "$LK"
if ! running; then
  if stale renders/fx.m4a || stale renders/broll.mp4; then
    if [ "$FORCE" = 0 ] && [ -f "$STAT" ] && [ "$(cat "$STAT")" != 0 ] && ! stale "$STAT"; then
      :   # last render failed and nothing changed since: report it below instead of looping
    else
      rm -f "$STAT"
      setsid nohup bash -c '
        KIT=$1; B=$2; R=$3; STAT=$4; SLOTS=$5; LOCKDIR=$6
        for ((;;)); do
          for i in $(seq 0 $((SLOTS - 1))); do
            exec {fd}>"$LOCKDIR/slot.$i"
            if flock -n $fd; then
              bash "$KIT/shorts/render.sh" "$B" > "$R/render.out" 2>&1; echo $? > "$STAT"; exit
            fi
            exec {fd}>&-
          done
          sleep 3
        done' _ "$KIT" "$B" "$R" "$STAT" "$SLOTS" "$LOCKDIR" > /dev/null 2>&1 < /dev/null {LK}>&- &
      echo $! > "$PIDF"
    fi
  fi
fi
flock -u "$LK"

T0=$(stat -c %Y "$PIDF" 2>/dev/null || date +%s)
for ((i = 0; i < WAIT; i += 2)); do running || break; sleep 2; done
if running; then
  echo "RUNNING render ($(( $(date +%s) - T0 ))s elapsed). Re-run the same command to keep waiting."
  exit 3
fi
if [ -f "$STAT" ] && [ "$(cat "$STAT")" != 0 ] || stale renders/fx.m4a; then
  echo "RENDER FAILED (exit $(cat "$STAT" 2>/dev/null || echo '?')); tail of research/render.out and render.log:"
  tail -5 "$R/render.out" 2>/dev/null; tail -8 "$LOG" 2>/dev/null
  exit 1
fi

IFS=$'\t' read -r PROJECT CLIP < <(python3 - <<'PY'
import json, os
sj = json.load(open('research/short.json'))
print(os.path.basename(sj['project'].rstrip('/')) + '\t' + json.load(open('../meta.json'))['id'])
PY
)
[ -n "$PROJECT" ] && [ -n "$CLIP" ] || { echo "cannot read the project and clip ID from research/short.json and ../meta.json"; exit 1; }
SHORT="$(cd .. && pwd)/short.mp4"
if [ ! -f "$SHORT" ] || [ "$SHORT" -ot renders/broll.mp4 ] || [ "$SHORT" -ot renders/fx.m4a ]; then
  phantom shorts make "$PROJECT" --only "$CLIP" --no-sheet > "$R/compose.log" 2>&1 \
    || { echo "COMPOSE FAILED:"; tail -15 "$R/compose.log"; exit 1; }
fi
python3 scripts/tools.py switchsheet > "$R/switchsheet.out" 2>&1 || { echo "switchsheet failed:"; tail -5 "$R/switchsheet.out"; exit 1; }
python3 - <<'PY'
import json
b = json.load(open('research/render-plan.json'))['beats']
t = {}
for a, z, k in b: t[k] = t.get(k, 0) + z - a
n = sum(t.values())
print('layout: ' + ', '.join('%s %.0f%%' % (k, 100 * v / n) for k, v in t.items()) + ' (%d beats, %.1fs)' % (len(b), n))
PY
echo "short: $SHORT"
echo "switch sheet: $B/research/switch-sheet.jpg"
rg -i "⚠|warn|stale" "$R/compose.log" "$R/switchsheet.out" 2>/dev/null | sed 's/^[^:]*://' | sort -u
exit 0
