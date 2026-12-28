#!/bin/bash
# Builds the app into app/native/bin/phantom-app: first a small FFmpeg for the player (once), then the app itself.
# What it makes on the way stays in ~/.cache/phantom-build, so the next build is quick. That folder can be deleted.
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
WORK="${PHANTOM_BUILD_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/phantom-build}"
VERSION=6.1.1
SHA256=8684f4b00f94b85461884c3719382f1261f0d9eb3d59640a1f4ac0873616f968

export FFMPEG_DIR="${FFMPEG_DIR:-$WORK/ffmpeg-$VERSION-$(sha256sum "$HERE/player/build-ffmpeg.sh" | cut -c1-8)}"
if [ ! -f "$FFMPEG_DIR/lib/libavcodec.a" ]; then
    echo "Building the player's FFmpeg $VERSION (once, a few minutes)..."
    mkdir -p "$WORK"
    archive="$WORK/ffmpeg-$VERSION.tar.xz"
    if ! echo "$SHA256  $archive" | sha256sum --check --status 2>/dev/null; then
        curl -fL --progress-bar -o "$archive" "https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz"
        echo "$SHA256  $archive" | sha256sum --check --quiet || { echo "The download isn't the FFmpeg $VERSION that was expected." >&2; exit 1; }
    fi
    source="$(mktemp -d "$WORK/source.XXXXXX")"
    trap 'rm -rf "$source"' EXIT
    tar -xf "$archive" -C "$source" --strip-components=1
    if ! "$HERE/player/build-ffmpeg.sh" "$source" "$FFMPEG_DIR.new" >"$WORK/ffmpeg.log" 2>&1; then
        tail -20 "$WORK/ffmpeg.log" >&2
        echo "FFmpeg didn't build. All of it is in $WORK/ffmpeg.log" >&2
        exit 1
    fi
    rm -rf "$FFMPEG_DIR"
    mv "$FFMPEG_DIR.new" "$FFMPEG_DIR"
fi

echo "Building the app (the first time takes several minutes)..."
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$WORK/target}"
cargo build --release --locked --quiet --manifest-path "$HERE/Cargo.toml"
mkdir -p "$HERE/bin"
cp "$CARGO_TARGET_DIR/release/phantom-app" "$HERE/bin/phantom-app.new"
mv "$HERE/bin/phantom-app.new" "$HERE/bin/phantom-app"   # a running one keeps its old file until it's restarted
echo "Built $HERE/bin/phantom-app"
