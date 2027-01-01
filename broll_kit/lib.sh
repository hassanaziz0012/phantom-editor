# Shared by setup.sh and render.sh (source it; needs KIT set). Not run on its own.
HF="$KIT/node/node_modules/.bin/hyperframes"   # the version pinned in node/package.json, never `npx` + the latest

# Fingerprint of the kit-owned scripts a long-form project copies.
kit_rev() {
  (cd "$KIT/scripts" && find plumbing sketch.py doodles.py cast.py blocks.py build.py tools.py -name '*.py' ! -path '*__pycache__*' \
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
  cp -r "$KIT/scripts/plumbing" "$KIT"/scripts/{sketch.py,doodles.py,cast.py,blocks.py,build.py,tools.py} "$B/scripts/"
  rm -rf "$B/scripts/plumbing/__pycache__"
  echo "$rev" > "$B/scripts/.kit-rev"
  echo "updated kit scripts in $B/scripts (scenes.py untouched)"
}

# source_changed <video>: are the face, voice and music files in $B made from another video than this one? Told by
# the size + mtime setup.sh saved (the first delivery's rename keeps both); a build without that stamp: by a video
# newer than one of the files.
source_changed() {
  if [ -f "$B/research/source.stamp" ]; then
    [ "$(cat "$B/research/source.stamp")" != "$(stat -c '%s %Y' "$1")" ]
    return
  fi
  local f
  for f in video/face.mp4 video/pip.mp4 audio/voice.m4a audio/bgm.m4a; do
    if [ -f "$B/assets/$f" ] && [ "$1" -nt "$B/assets/$f" ]; then return 0; fi
  done
  return 1
}

# vaapi_ok: true when h264_vaapi can encode on the Intel iGPU (cached per shell). BROLL_X264=1 / PHANTOM_X264=1
# force software. Twin of shared/hwenc.py (the kit can't import the repo).
# The Intel node is looked up by vendor: which GPU gets renderD128 and which renderD129 changes between boots.
intel_render_node() {
  local v
  for v in /sys/class/drm/renderD*/device/vendor; do
    [ "$(cat "$v" 2>/dev/null)" = 0x8086 ] || continue
    v="${v%/device/vendor}"; echo "/dev/dri/${v##*/}"; return 0
  done
}
VAAPI_DEVICE="${PHANTOM_VAAPI_DEVICE:-$(intel_render_node)}"
vaapi_ok() {
  if [ -z "${_VAAPI_OK:-}" ]; then
    _VAAPI_OK=no
    if [ "${BROLL_X264:-}" != 1 ] && [ "${PHANTOM_X264:-}" != 1 ] && [ -e "$VAAPI_DEVICE" ] \
       && ffmpeg -v error -vaapi_device "$VAAPI_DEVICE" -f lavfi -i testsrc=size=320x240:rate=30 -frames:v 5 \
            -vf format=nv12,hwupload -c:v h264_vaapi -f null - 2>/dev/null; then
      _VAAPI_OK=yes
    fi
  fi
  [ "$_VAAPI_OK" = yes ]
}

# hf_render <composition.html> <out.mp4> <crf>: HyperFrames render into research/render.log; exits 1 on failure.
# The output is an intermediate (assemble/compose re-encode it), so with the iGPU it is encoded there (--gpu,
# constant QP = <crf>) and the CPU quota stays with Chrome. Frames are still captured at full JPEG quality
# (--quality delivery); only the encoder moves. bin/ffmpeg-hf points HyperFrames' VAAPI at the right device.
hf_render() {
  local gpu=()
  if vaapi_ok; then gpu=(--gpu); export PHANTOM_VAAPI_DEVICE="$VAAPI_DEVICE"; export HYPERFRAMES_FFMPEG_PATH="$KIT/bin/ffmpeg-hf"; fi
  "$HF" render -c "$1" -o "$2" --quality delivery --crf "$3" "${gpu[@]}" --quiet -w "${RENDER_WORKERS:-auto}" > research/render.log 2>&1 \
    || { echo "RENDER FAILED, see research/render.log"; rg -i "error|fail" research/render.log | tail -5; exit 1; }
}

# contact_sheet <frames dir> <columns> <out.jpg>: tile the dir's pngs
contact_sheet() {
  local n; n=$(ls "$1" | wc -l)
  [ "$n" -gt 0 ] || { echo "no frames in $1, skipping contact sheet"; return 0; }
  local c=$(( n < $2 ? n : $2 ))
  ffmpeg -v error -y -pattern_type glob -i "$1/*.png" -vf "tile=${c}x$(( (n + c - 1) / c ))" -frames:v 1 "$3"
}
