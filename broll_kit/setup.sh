#!/usr/bin/env bash
# Prepare <project>/broll for an Excalidraw B-roll build. Safe to re-run (never overwrites scenes.py).
#   bash setup.sh "<project dir>" ["BGM file name in Asset Library/BGM; default: a random track (scripts/plumbing/bgm.py),
#   saved in <project>/bgm.json"]
# Needs in <project>: final.mp4, trimmed-1word.srt (trimmed.srt is for you to read).
# After a delivered build, final.mp4 is the B-roll cut and the face-only original is final-face.mp4
# (render.sh does that), so the face source is final-face.mp4 when it exists.
set -euo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
P="$(cd "$1" && pwd)"
# not under heavy.sh yet: start again under it (heavy.sh sets HEAVY_ACTIVE, so this happens once)
[ -n "${HEAVY_ACTIVE:-}" ] || exec bash "$KIT/heavy.sh" bash "$KIT/setup.sh" "$P" "${@:2}"
B="$P/broll"
SRC="$P/final.mp4"; [ -f "$P/final-face.mp4" ] && SRC="$P/final-face.mp4"
for f in final.mp4 trimmed-1word.srt; do [ -f "$P/$f" ] || { echo "missing $P/$f"; exit 1; }; done

source "$KIT/lib.sh"
# the pinned HyperFrames (broll_kit/node/package.json), never a fresh `npx` download
[ -x "$HF" ] || (cd "$KIT/node" && npm ci --no-audit --no-fund >/dev/null)
if [ ! -f "$B/index.html" ]; then (cd "$P" && "$HF" init broll --example blank >/dev/null); fi
mkdir -p "$B"/{scripts,research,renders,assets/{audio,sfx,img,fonts,video,logos}}

# theme (scripts/plumbing/theme.py): a new build gets research/theme.txt = dark, the default. A build from
# before dark was the default (scenes.py already written, no theme.txt) was light: pin it, so re-running
# setup or render does not flip it. An existing theme.txt (e.g. the user asked for light) is kept.
if [ ! -f "$B/research/theme.txt" ]; then
  if [ -f "$B/scripts/scenes.py" ]; then echo light; else echo dark; fi > "$B/research/theme.txt"
fi
# kit code (always refreshed) + this video's scenes.py (only if missing)
refresh_kit_scripts force
[ -f "$B/scripts/scenes.py" ] || cp "$KIT/scripts/scenes.py" "$B/scripts/scenes.py"
ln -sfn "$KIT/node" "$B/scripts/node"
# transcript first: tools.py plan/find work from here on, while the media steps below still run (~2 min)
python3 "$B/scripts/plumbing/srt_to_words.py" "$P/trimmed-1word.srt" "$B/research/words.txt" >/dev/null
echo "words ready: $B/research/words.txt"
cp "$KIT"/assets/fonts/*.woff2 "$B/assets/fonts/"
cp -n "$KIT"/assets/sfx/* "$B/assets/sfx/" 2>/dev/null || true
cp -n "$KIT"/assets/img/* "$B/assets/img/" 2>/dev/null || true   # blank.png: transparent placeholder k.video draws its frame with

DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$SRC")

# a re-edit since the last setup: the face, voice and music files are the old video's
if source_changed "$SRC"; then
  echo "$(basename "$SRC") changed since this build: making face.mp4, pip.mp4, voice.m4a and bgm.m4a again"
  # (a face encode of the old video still running finishes first, so it can't land afterwards)
  flock "$B/research/face-encode.lock" rm -f "$B"/assets/video/{face,pip}.mp4 "$B"/assets/audio/{voice,bgm}.m4a
fi
stat -c '%s %Y' "$SRC" > "$B/research/source.stamp"

# face footage, seekable: HyperFrames needs keyframes <= ~1 s apart, or face clips show frozen frames.
# The pipeline now encodes final.mp4 that way, so its video stream is copied as is (seconds, no quality
# loss). An older final.mp4 with keyframes seconds apart is re-encoded in the background (~4 min).
# (the background encode holds face-encode.lock while it runs)
if [ ! -f "$B/assets/video/face.mp4" ] && flock -n "$B/research/face-encode.lock" true; then
  MAXGAP=$(ffprobe -v error -select_streams v:0 -show_entries packet=pts_time,flags -of csv=p=0 "$SRC" \
    | awk -F, '$2 ~ /K/ { if (seen && $1 - last > max) max = $1 - last; last = $1; seen = 1 }
               { end = $1 } END { if (end - last > max) max = end - last; printf "%.3f", max }')
  if awk "BEGIN { exit !($MAXGAP <= 1.05) }"; then
    ffmpeg -y -v error -i "$SRC" -an -c:v copy -movflags +faststart "$B/assets/video/face.tmp.mp4"
    mv "$B/assets/video/face.tmp.mp4" "$B/assets/video/face.mp4"
    echo "face.mp4: copied from $(basename "$SRC") without re-encoding (keyframes ${MAXGAP} s apart)"
  else
    echo "face.mp4: $(basename "$SRC") keyframes are up to ${MAXGAP} s apart, re-encoding in the background"
    # On the iGPU when it can (qp 14 ~ the old x264 medium CRF 15, in about a third of the time and almost
    # no CPU), else x264 veryfast. Only the keyframe spacing has to change; the frames themselves don't.
    if vaapi_ok; then
      VENC=(-vaapi_device "$VAAPI_DEVICE" -i "$SRC" -an -vf format=nv12,hwupload -c:v h264_vaapi -qp 14)
    else
      VENC=(-i "$SRC" -an -c:v libx264 -preset veryfast -crf 14 -pix_fmt yuv420p)
    fi
    nohup flock "$B/research/face-encode.lock" bash -c 'ffmpeg -y -v error "${@:3}" -g 30 -keyint_min 30 -movflags +faststart "$2/assets/video/face.tmp.mp4" \
      && mv "$2/assets/video/face.tmp.mp4" "$2/assets/video/face.mp4"' _ "$SRC" "$B" "${VENC[@]}" \
      > "$B/research/face-encode.log" 2>&1 &
  fi
fi

# the face square over the B-roll (build.py, PIP in sketch.py): a 360x360 centre crop of the face, 1 s keyframes.
# Its own small file, because the renderer extracts video frames at the source size: square clips cut from the
# 1080p face.mp4 put the extracted frames at ~2x HyperFrames' 2 GB plan cap (PLAN_TOO_LARGE).
if [ ! -f "$B/assets/video/pip.mp4" ]; then
  ffmpeg -y -v error -i "$SRC" -an -vf "crop=ih:ih:(iw-ih)/2:0,scale=360:360" -c:v libx264 -preset veryfast -crf 18 \
    -g 30 -keyint_min 30 -pix_fmt yuv420p -movflags +faststart "$B/assets/video/pip.tmp.mp4"
  mv "$B/assets/video/pip.tmp.mp4" "$B/assets/video/pip.mp4"
fi

# Copy the AAC track as is (the native aac encoder can hang forever on some processed audio); re-encode
# only if the source isn't AAC. Write to a temp file so an interrupted run never leaves a stub behind.
if [ ! -s "$B/assets/audio/voice.m4a" ] || [ "$(stat -c%s "$B/assets/audio/voice.m4a")" -lt 1024 ]; then
  ffmpeg -nostdin -y -v error -i "$SRC" -vn -c:a copy "$B/assets/audio/voice.tmp.m4a" \
    || ffmpeg -nostdin -y -v error -i "$SRC" -vn -c:a aac -aac_tns 0 -b:a 192k "$B/assets/audio/voice.tmp.m4a"
  mv "$B/assets/audio/voice.tmp.m4a" "$B/assets/audio/voice.m4a"
fi

# BGM: this video's track (the one named here, else its saved pick, else a random one that isn't one of the last two
# videos' tracks; bgm.py saves it in <project>/bgm.json), looped with crossfades to the video length, faded out,
# -16 LUFS (played at volume 0.048 in build.py)
if [ ! -f "$B/assets/audio/bgm.m4a" ] || [ -n "${2:-}" ]; then
  TRACK="$(python3 "$B/scripts/plumbing/bgm.py" pick "$P" "${2:-}")"
  echo "BGM: $(basename "$TRACK")"
  python3 "$B/scripts/plumbing/bgm.py" "$TRACK" "$DUR" "$B/assets/audio/bgm.tmp.m4a"
  mv "$B/assets/audio/bgm.tmp.m4a" "$B/assets/audio/bgm.m4a"
fi

# SFX peaks: the kit ships them measured; only a sound added to this project's assets/sfx is measured here
[ -f "$B/research/sfx-peaks.json" ] || cp "$KIT/assets/sfx/sfx-peaks.json" "$B/research/sfx-peaks.json"
(cd "$B" && python3 scripts/plumbing/sfx_peaks.py assets/sfx research/sfx-peaks.json >/dev/null)

if [ ! -f "$B/HANDOFF.md" ]; then cat > "$B/HANDOFF.md" <<EOF
# Excalidraw B-roll build: $(basename "$P")
Skill: phantom-editor/.claude/skills/excalidraw-broll. Output: ../final.mp4 (face-only original kept as ../final-face.mp4)
## Status
- [done] setup.sh
- [ ] storyboard (scripts/scenes.py board())
- [ ] scenes written, build + tools.py share
- [ ] snap.sh review + fixes
- [ ] render.sh -> ../final.mp4 verified
## Notes
EOF
fi

echo "ready: $B  (video $(printf %.1f "$DUR") s, $(wc -l < "$B/research/words.txt") words)"
echo "face.mp4 encoding in background: $( [ -f "$B/assets/video/face.mp4" ] && echo done || echo running )"
