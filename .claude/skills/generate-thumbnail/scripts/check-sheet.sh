#!/usr/bin/env bash
# Build one picture for checking a generated thumbnail before the user sees it.
# Usage: check-sheet.sh THUMBNAIL OUT.png [FACE_PHOTO [left|center|right]]
# The last argument is where the face is in the thumbnail (default: right).
# Rows: the thumbnail; phone size (168x94), the face photo and a zoom of the face
# in the thumbnail; the outer 24 px of all four edges, enlarged (stray strips show up here).
set -euo pipefail
[ $# -ge 2 ] || { sed -n '2,6p' "$0"; exit 2; }
img=$1 out=$2 face=${3:-} side=${4:-right}
[ -f "$img" ] || { echo "No such image: $img" >&2; exit 1; }
[ -z "$face" ] || [ -f "$face" ] || { echo "No such face photo: $face" >&2; exit 1; }

case $side in left) g=west ;; center) g=center ;; right) g=east ;;
  *) echo "Face position must be left, center or right" >&2; exit 2 ;; esac

read -r w h < <(magick identify -format '%w %h\n' "${img}[0]")
awk -v w="$w" -v h="$h" 'BEGIN { r = w / h; ok = (r > 1.74 && r < 1.82 && w >= 1280)
  printf "%dx%d %s\n", w, h, ok ? "OK" : "FAIL: must be 16:9 and at least 1280 wide" }'

d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
magick "$img" -resize 1400x "$d/full.png"
magick "$img" -resize 168x94! -bordercolor '#0f0f0f' -border 40 "$d/phone.png"
row=("$d/phone.png")
if [ -n "$face" ]; then
  magick "$face" -resize x640 "$d/face.png"
  magick "$img" -gravity "$g" -crop 45%x100%+0+0 +repage -resize x640 "$d/beside.png"
  row+=("$d/face.png" "$d/beside.png")
fi
magick "${row[@]}" -background '#444' -gravity center +append "$d/row.png"
magick "$img" -gravity west  -crop 24x0+0+0 +repage -rotate 90 -resize 1400x96! "$d/e1.png"
magick "$img" -gravity east  -crop 24x0+0+0 +repage -rotate 90 -resize 1400x96! "$d/e2.png"
magick "$img" -gravity north -crop 0x24+0+0 +repage -resize 1400x96! "$d/e3.png"
magick "$img" -gravity south -crop 0x24+0+0 +repage -resize 1400x96! "$d/e4.png"
magick "$d/full.png" "$d/row.png" "$d"/e[1-4].png -background '#444' -bordercolor '#444' -border 0x6 -gravity center -append "$out"
echo "Sheet: $out (edges at the bottom: left, right, top, bottom)"
