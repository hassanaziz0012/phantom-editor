#!/bin/bash

# Exit immediately if a command exits with a non-zero status
set -e

# Get the directory where this script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )"
PHANTOM_SRC="$SCRIPT_DIR/phantom"
PHANTOM_DEST="$HOME/.local/bin/phantom"

# Ensure the phantom source file exists
if [ ! -f "$PHANTOM_SRC" ]; then
    echo "Error: Source file '$PHANTOM_SRC' not found."
    exit 1
fi

# Ensure target directory exists
mkdir -p "$HOME/.local/bin"

# uv is required (it runs everything); the other tools are used by specific commands
if ! command -v uv >/dev/null 2>&1; then
    echo "Error: 'uv' is not installed. See https://docs.astral.sh/uv/getting-started/installation/"
    exit 1
fi
for tool in ffmpeg ffprobe deep-filter node rg; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Warning: '$tool' was not found on PATH. Some phantom commands need it."
    fi
done

# Make sure the source script is executable
chmod +x "$PHANTOM_SRC"

# A symlink, not a copy: phantom finds the repo by following it, and edits to the
# script take effect without reinstalling.
echo "Linking $PHANTOM_DEST to $PHANTOM_SRC..."
ln -sfn "$PHANTOM_SRC" "$PHANTOM_DEST"

# The commit-msg hook kept in .githooks. Hooks already set up some other way are left as they are.
if git -C "$SCRIPT_DIR" rev-parse --git-dir >/dev/null 2>&1; then
    hooks="$(git -C "$SCRIPT_DIR" config core.hooksPath || true)"
    if [ -z "$hooks" ]; then
        git -C "$SCRIPT_DIR" config core.hooksPath .githooks
    elif [ "$hooks" != .githooks ]; then
        echo "Warning: git's hooks are in '$hooks', so .githooks/commit-msg isn't turned on."
    fi
fi

echo "Installing Python dependencies (uv sync)..."
(cd "$SCRIPT_DIR" && unset VIRTUAL_ENV && uv sync)

echo "Successfully installed phantom CLI at $PHANTOM_DEST!"
