#!/usr/bin/env bash
# Build, then snapshot every B-roll scene 0.6 s before it ends (everything should be on screen).
#   bash snap.sh "<project>/broll" [OUT_NAME] [TIMES]   TIMES = comma list to override (e.g. seam checks)
#   --no-build (anywhere): skip build.py, for a caller that has just built (tools.py check).
# Prints the contact sheet paths: Read those (4-5 images), not the single frames.
set -euo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# not under heavy.sh yet: start again under it (heavy.sh sets HEAVY_ACTIVE, so this happens once)
[ -n "${HEAVY_ACTIVE:-}" ] || exec bash "$KIT/heavy.sh" bash "$KIT/snap.sh" "$@"
BUILD=1; ARGS=(); for a in "$@"; do [ "$a" = --no-build ] && BUILD=0 || ARGS+=("$a"); done
set -- "${ARGS[@]}"
source "$KIT/lib.sh"
B="$(cd "$1" && pwd)"; OUT="$B/research/${2:-snap}"
cd "$B"
[ "$BUILD" = 1 ] && python3 scripts/build.py >/dev/null
TIMES="${3:-$(python3 scripts/tools.py snaptimes)}"
rm -rf "$OUT"
"$HF" snapshot --at "$TIMES" --no-end -o "$OUT" > research/snap.log 2>&1 \
  || { echo "snapshot failed (research/snap.log):"; tail -8 research/snap.log; exit 1; }
# Three frames per scene, one row each, so the reviewer can see a bare opening or a promised action that never happens.
if [ -z "${3:-}" ] && [ ! -f research/short.json ]; then
  M="$OUT/motion"
  if "$HF" snapshot --at "$(python3 scripts/tools.py snaptimes motion)" --no-end -o "$M" > research/snap-motion.log 2>&1; then
    rm -f "$M"/contact-sheet*; i=0; n=1; mkdir -p "$M/s1"
    for f in "$M"/frame-*.png; do
      [ "$i" -gt 0 ] && [ $((i % 24)) = 0 ] && { n=$((n + 1)); mkdir -p "$M/s$n"; }
      ffmpeg -nostdin -v error -y -i "$f" -vf scale=560:-1 "$M/s$n/$(printf %03d "$i").png"; i=$((i + 1))
    done
    for d in "$M"/s[0-9]*; do contact_sheet "$d" 3 "$OUT/contact-sheet-motion-${d##*/s}.jpg"; done
  else
    echo "motion snapshot failed (research/snap-motion.log): reviewing the end frames only"
  fi
fi
ls "$OUT"/contact-sheet*.jpg
