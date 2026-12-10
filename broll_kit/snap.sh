#!/usr/bin/env bash
# Build, then snapshot every B-roll scene 0.6 s before it ends (everything should be on screen).
#   bash snap.sh "<project>/broll" [OUT_NAME] [TIMES]   TIMES = comma list to override (e.g. seam checks)
#   --no-build (anywhere): skip build.py, for a caller that has just built (tools.py check).
# Prints the contact sheet paths: Read those (4-5 images), not the single frames.
set -euo pipefail
BUILD=1; ARGS=(); for a in "$@"; do [ "$a" = --no-build ] && BUILD=0 || ARGS+=("$a"); done
set -- "${ARGS[@]}"
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; source "$KIT/lib.sh"
B="$(cd "$1" && pwd)"; OUT="$B/research/${2:-snap}"
cd "$B"
[ "$BUILD" = 1 ] && python3 scripts/build.py >/dev/null
TIMES="${3:-$(python3 scripts/tools.py snaptimes)}"
rm -rf "$OUT"
"$HF" snapshot --at "$TIMES" --no-end -o "$OUT" > research/snap.log 2>&1 \
  || { echo "snapshot failed (research/snap.log):"; tail -8 research/snap.log; exit 1; }
ls "$OUT"/contact-sheet*.jpg
