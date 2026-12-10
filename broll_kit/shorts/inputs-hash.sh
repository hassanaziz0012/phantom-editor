#!/usr/bin/env bash
# Print one hash of everything a Short's B-roll render depends on. Run from the Short's broll/ folder.
# render.sh stores it in renders/.inputs-hash after a successful render; finish.sh re-renders only when it differs.
# research/storyboard.md is not an input: editing the notes never changes the picture (the scenes do, via scenes.py
# and the compositions/render.html that build.py wrote from them).
set -euo pipefail
{
  for f in render.html scripts/scenes.py scripts/build.py scripts/punch.py scripts/doodles.py scripts/sketch.py \
           research/words.txt research/short.json research/render-plan.json; do
    if [ -f "$f" ]; then echo "== $f"; cat "$f"; fi
  done
  if [ -d scripts/plumbing ]; then
    find scripts/plumbing -name '*.py' ! -path '*__pycache__*' | LC_ALL=C sort | while read -r f; do echo "== $f"; cat "$f"; done
  fi
  if [ -d compositions ]; then
    find compositions -type f | LC_ALL=C sort | while read -r f; do echo "== $f"; cat "$f"; done
  fi
  if [ -d assets ]; then find assets -type f -printf '%p %s %T@\n' | LC_ALL=C sort; fi
} | sha1sum | cut -d' ' -f1
