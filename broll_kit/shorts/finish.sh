#!/usr/bin/env bash
# Render + compose + switch sheet for one Short, in one foreground command that never blocks past --wait.
#   bash finish.sh "<project>/shorts/<id>-<slug>/broll" [--wait SECS] [--force]      (default 100; --force retries a failed render)
# Exit 0 = done (summary printed), 3 = render still running or inputs changed under it (re-run the same command),
# 4 = the plan has no B-roll beats, 1 = failed.
# Safe to re-run: starts render.sh detached only if none is running and the output is missing or older than its
# inputs; composes only when short.mp4 is older than the render. Renders go through heavy.sh: one heavy job at a
# time across all Shorts and long-form B-roll, core 0 left to the desktop (3 renders at once on 4 cores once got
# GNOME Shell SIGKILLed). The compose runs under the same limits without waiting for the lock.
set -uo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
B="$(cd "$1" && pwd)"; shift
WAIT=100; FORCE=0   # under the 120 s an agent's command gets by default
while [ $# -gt 0 ]; do
  case "$1" in
    --wait) [ $# -ge 2 ] || { echo "--wait needs a number of seconds"; exit 2; }; WAIT="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    *) shift ;;
  esac
done
R="$B/research"; PIDF="$R/render.pid"; STAT="$R/render.status"; LOG="$R/render.log"
cd "$B"; mkdir -p "$R"

newest() { ls -t "$@" 2>/dev/null | head -1; }
# research/storyboard.md is not an input: editing the notes doesn't change the picture (scenes.py does).
INPUTS=(scripts/scenes.py research/words.txt research/short.json scripts/build.py scripts/punch.py scripts/doodles.py scripts/sketch.py scripts/plumbing)
running() { [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF" 2>/dev/null)" 2>/dev/null; }
# $1 is older than any input? (mtime: used for the failed-render marker, and for renders from before the hash existed)
stale_mtime() { [ ! -f "$1" ] || [ -n "$(find "${INPUTS[@]}" -newer "$1" ! -path "*__pycache__*" 2>/dev/null | head -1)" ]; }
# Render outputs are stale when missing, or when the hash of what they were built from (render.sh writes
# renders/.inputs-hash after a good render) differs from the current inputs: touching a file or editing
# the storyboard no longer re-renders. No stored hash (a render from before this existed): the mtime check.
HASHF=renders/.inputs-hash
stale() {
  [ -f "$1" ] || return 0
  if [ "$1" = renders/fx.m4a ] || [ "$1" = renders/broll.mp4 ]; then
    [ -f "$HASHF" ] || { stale_mtime "$1"; return; }
    [ "$(cat "$HASHF")" != "$(bash "$KIT/shorts/inputs-hash.sh")" ]
    return
  fi
  stale_mtime "$1"
}

# Two finish.sh calls at once must not both start a render: the check + start below runs under one lock.
exec {LK}>"$R/finish.lock"; flock "$LK"
if ! running; then
  if stale renders/fx.m4a || stale renders/broll.mp4; then
    if [ "$FORCE" = 0 ] && [ -f "$STAT" ] && [ "$(cat "$STAT")" != 0 ] && ! stale "$STAT"; then
      :   # last render failed and nothing changed since: report it below instead of looping
    else
      rm -f "$STAT"
      setsid nohup bash -c '
        KIT=$1; B=$2; R=$3; STAT=$4
        bash "$KIT/heavy.sh" bash "$KIT/shorts/render.sh" "$B" > "$R/render.out" 2>&1; echo $? > "$STAT"' _ "$KIT" "$B" "$R" "$STAT" > /dev/null 2>&1 < /dev/null {LK}>&- &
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
if [ "$(cat "$STAT" 2>/dev/null)" = 4 ]; then
  echo "NO B-ROLL: research/render-plan.json has only face beats, so nothing was rendered or composed"
  exit 4
fi
if [ "$(cat "$STAT" 2>/dev/null)" = 0 ] && [ -f renders/fx.m4a ] && stale renders/broll.mp4; then
  echo "CHANGED while it rendered. Re-run the same command to render again."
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
  HEAVY_NOLOCK=1 bash "$KIT/heavy.sh" phantom shorts make "$PROJECT" --only "$CLIP" --no-sheet > "$R/compose.log" 2>&1 \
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
