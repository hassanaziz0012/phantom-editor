# Shared by setup.sh and render.sh (source it; needs KIT set). Not run on its own.
HF="$KIT/node/node_modules/.bin/hyperframes"   # the version pinned in node/package.json, never `npx` + the latest

# Fingerprint of the kit-owned scripts a long-form project copies.
kit_rev() {
  (cd "$KIT/scripts" && find plumbing sketch.py doodles.py blocks.py build.py tools.py -name '*.py' ! -path '*__pycache__*' \
     | LC_ALL=C sort | xargs cat | sha1sum | cut -d' ' -f1)
}

# Copy the kit's scripts into $B/scripts (never scenes.py) unless they already match; $1=force. Prints when it copies.
refresh_kit_scripts() {
  local rev; rev="$(kit_rev)"
  if [ "${1:-}" != force ] && [ "$(cat "$B/scripts/.kit-rev" 2>/dev/null)" = "$rev" ] && [ -f "$B/scripts/plumbing/assemble.py" ]; then
    return 0
  fi
  mkdir -p "$B/scripts"
  rm -rf "$B/scripts/plumbing"
  cp -r "$KIT/scripts/plumbing" "$KIT"/scripts/{sketch.py,doodles.py,blocks.py,build.py,tools.py} "$B/scripts/"
  rm -rf "$B/scripts/plumbing/__pycache__"
  echo "$rev" > "$B/scripts/.kit-rev"
  echo "updated kit scripts in $B/scripts (scenes.py untouched)"
}

# hf_render <composition.html> <out.mp4> <crf>: HyperFrames render into research/render.log; exits 1 on failure.
hf_render() {
  "$HF" render -c "$1" -o "$2" --quality delivery --crf "$3" --quiet -w "${RENDER_WORKERS:-auto}" > research/render.log 2>&1 \
    || { echo "RENDER FAILED, see research/render.log"; rg -i "error|fail" research/render.log | tail -5; exit 1; }
}

# contact_sheet <frames dir> <columns> <out.jpg>: tile the dir's pngs
contact_sheet() {
  local n; n=$(ls "$1" | wc -l)
  [ "$n" -gt 0 ] || { echo "no frames in $1, skipping contact sheet"; return 0; }
  local c=$(( n < $2 ? n : $2 ))
  ffmpeg -v error -y -pattern_type glob -i "$1/*.png" -vf "tile=${c}x$(( (n + c - 1) / c ))" -frames:v 1 "$3"
}
