#!/bin/bash
# Builds the app into app/native/bin/phantom-app: first a small FFmpeg for the player (once) and winit with our fix (once), then the app itself.
# What it makes on the way stays in ~/.cache/phantom-build, so the next build is quick. That folder can be deleted.
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
WORK="${PHANTOM_BUILD_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/phantom-build}"
VERSION=6.1.1
SHA256=8684f4b00f94b85461884c3719382f1261f0d9eb3d59640a1f4ac0873616f968

OWN="$WORK/ffmpeg-$VERSION-$(sha256sum "$HERE/player/build-ffmpeg.sh" | cut -c1-8)"
export FFMPEG_DIR="${FFMPEG_DIR:-$OWN}"
if [ ! -f "$FFMPEG_DIR/lib/libavcodec.a" ]; then
    # Another folder isn't ours to fill or replace
    [ "$FFMPEG_DIR" = "$OWN" ] || { echo "There is no lib/libavcodec.a in $FFMPEG_DIR. Unset FFMPEG_DIR to build the FFmpeg the player needs." >&2; exit 1; }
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

# winit, which makes the window, from crates.io with our fix put on. Cargo.toml points at winit/patched, which isn't in git.
WINIT=0.30.13
WINIT_SHA256=a6755fa58a9f8350bd1e472d4c3fcc25f824ec358933bba33306d0b63df5978d
made_from="$WINIT $(sha256sum <"$HERE/winit/touch-on-frame.patch")"
if [ "$(cat "$HERE/winit/patched/.made-from" 2>/dev/null)" != "$made_from" ]; then
    mkdir -p "$WORK"
    archive="$WORK/winit-$WINIT.crate"
    if ! echo "$WINIT_SHA256  $archive" | sha256sum --check --status 2>/dev/null; then
        curl -fsSL -o "$archive" "https://static.crates.io/crates/winit/winit-$WINIT.crate"
        echo "$WINIT_SHA256  $archive" | sha256sum --check --quiet || { echo "The download isn't the winit $WINIT that was expected." >&2; exit 1; }
    fi
    rm -rf "$HERE/winit/patched.new"
    mkdir "$HERE/winit/patched.new"
    tar -xmf "$archive" -C "$HERE/winit/patched.new" --strip-components=1
    # The ceiling keeps git from seeing the repo around it, where it would skip these files without a word
    GIT_CEILING_DIRECTORIES="$HERE/winit" git -C "$HERE/winit/patched.new" apply "$HERE/winit/touch-on-frame.patch"
    echo "$made_from" >"$HERE/winit/patched.new/.made-from"
    rm -rf "$HERE/winit/patched"
    mv "$HERE/winit/patched.new" "$HERE/winit/patched"
fi

# The version it says it is: a release gives it (app/shell/release-app.sh). Built here, it's the release its code comes after, so this only
# changes, and the app is only built again, when app/native did. With the same app/native as the newest release here, it is that release.
if [ -z "${PHANTOM_VERSION:-}" ]; then
    commit="$(git -C "$HERE" log -1 --format=%H -- . 2>/dev/null || true)"
    tag="$(git -C "$HERE" describe --tags --match 'v[0-9]*' --abbrev=0 2>/dev/null || true)"
    if [ -n "$tag" ] && git -C "$HERE" diff --quiet "$tag" HEAD -- . 2>/dev/null; then commit="$tag"; fi
    PHANTOM_VERSION="$(git -C "$HERE" describe --tags --match 'v[0-9]*' ${commit:+"$commit"} 2>/dev/null || echo "0.0.0${commit:+-${commit:0:7}}")"
fi
export PHANTOM_VERSION="${PHANTOM_VERSION#v}"

echo "Building the app (the first time takes several minutes)..."
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$WORK/target}"
cargo build --release --locked --quiet --manifest-path "$HERE/Cargo.toml"
mkdir -p "$HERE/bin"
cp "$CARGO_TARGET_DIR/release/phantom-app" "$HERE/bin/phantom-app.new"
mv "$HERE/bin/phantom-app.new" "$HERE/bin/phantom-app"   # a running one keeps its old file until it's restarted
echo "Built $HERE/bin/phantom-app"
