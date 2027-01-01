#!/bin/bash
# screens.sh <folder> [line...]: pictures of the app on demo data, without a phone.
# A line is "name | light or dark | /route | tap | tap". Without lines it takes <folder>/shots.txt as it is.
# Needs a demo engine: PHANTOM_APP_PHONE_AT=127.0.0.1:8766 phantom app serve --demo --port 8799
set -e
mkdir -p "$1"; out=$(realpath "$1"); shift
[ $# -gt 0 ] && printf '%s\n' "$@" >"$out/shots.txt"
cd "$(dirname "$0")"
SHOTS="$out/shots.txt" ./gradlew --no-daemon --console=plain :app:testDebugUnitTest --tests '*.Screens' --rerun -i 2>&1 | grep -E "^(saved|FAILED|e: |BUILD)|java.lang|Error|nothing to tap" || true
