#!/bin/bash
# Updates the Phantom app on this computer to the newest release on GitHub (release-app.sh makes those).
# The app's Update button runs this; `phantom app update` does the same from a terminal.
#
#   update-app.sh [--check]
#
# It downloads the program and checks it, brings the code here to the same version, swaps the program and restarts
# it. If the new one doesn't start, the code and the program you had are put back. Settings and data are never touched.
# --check only says whether there's a newer version.
#
# From the environment: PHANTOM_UPDATE_STATUS, a file that says how it's going, for the app (JSON);
# PHANTOM_RELEASES_URL, another place to get releases from (tests).
set -euo pipefail

main() {   # a function, so the shell has read all of it before the update replaces this file
SHELL_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
REPO="$(dirname "$(dirname "$SHELL_DIR")")"
APP="$REPO/app/native/bin/phantom-app"
DATA="${PHANTOM_APP_DATA_DIR:-$HOME/.local/share/phantom-app}"
KEPT="$DATA/previous-app"
PORT_FILE="$DATA/port"
CHECK=""
while [ $# -gt 0 ]; do
    case "$1" in
        --check) CHECK=1; shift ;;
        -h | --help) sed -n '2,13p' "$SHELL_DIR/update-app.sh" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done
# The engine's service puts ~/.local/bin in front of the PATH install-app.sh gives it: without this it would grow with every update
PATH="${PATH#"$HOME/.local/bin:"}"; command -v uv >/dev/null || PATH="$HOME/.local/bin:$PATH"

VERSION="" MERGED="" SWAPPED="" SAID=""
NEW="$(mktemp -d)"
mkdir -p "$DATA"

# note <running|done|failed> <text>
note() {
    SAID="$1"
    echo "$2"
    [ -z "${PHANTOM_UPDATE_STATUS:-}" ] || /usr/bin/python3 -I - "$PHANTOM_UPDATE_STATUS" "$1" "$2" "$VERSION" <<'PY'
import json, os, sys, time
path, state, text, version = sys.argv[1:]
with open(path + ".tmp", "w", encoding="utf-8") as f:
    json.dump({"state": state, "text": text, "version": version, "at": time.time()}, f)
os.replace(path + ".tmp", path)
PY
}
# What was changed goes back, and why is said
fail() {
    trap - ERR INT TERM
    set +e
    [ -z "$SWAPPED$MERGED" ] || put_back
    note failed "$1" >&2
    exit 1
}
# The Python packages the code here needs; quick when they're there already
packages() { [ ! -d "$REPO/.venv" ] || (cd "$REPO" && env -u VIRTUAL_ENV uv sync -q); }
put_back() {
    [ -z "$MERGED" ] || [ "$(git -C "$REPO" rev-parse HEAD)" != "$COMMIT" ] || { git -C "$REPO" reset -q --keep "$BEFORE"; packages >/dev/null 2>&1; }
    if [ -n "$SWAPPED" ] && [ -x "$KEPT" ]; then
        "$SHELL_DIR/install-app.sh" --binary "$KEPT" >/dev/null 2>&1 9>&-   # the lock isn't for the app it starts
        reopen
    fi
}
trap 'rm -rf "$NEW"; [ "$SAID" != running ] || note failed "The update stopped halfway." >&2' EXIT
trap 'fail "The update was stopped."' INT TERM
trap 'fail "The update stopped at: $BASH_COMMAND"' ERR
set -E

exec 9>"$DATA/update.lock"
flock -n 9 || fail "Another update is running. Try again when it's done."

# --- is there a newer one ------------------------------------------------------------------------
SLUG="$(git -C "$REPO" remote get-url origin 2>/dev/null | sed -nE 's#^(https://([^@/]*@)?github\.com/|(ssh://)?git@github\.com[:/])([^/]+/[^/]+)$#\4#p' | sed 's#\.git$##')" || true
URL="${PHANTOM_RELEASES_URL:-https://github.com/$SLUG/releases/latest/download}"
ONLY=(--proto '=https'); [ -z "${PHANTOM_RELEASES_URL:-}" ] || ONLY=()
get() { curl -fsSL --retry 2 --connect-timeout 15 --max-time 900 "${ONLY[@]}" -o "$1" "$2"; }
get "$NEW/release.json" "$URL/phantom-app.json" || fail "The newest release couldn't be looked up on GitHub."
MANIFEST="$(/usr/bin/python3 -I - "$NEW/release.json" <<'PY'
import json, re, sys
r = json.load(open(sys.argv[1], encoding="utf-8"))
for key, form in (("version", r"\d+\.\d+\.\d+"), ("commit", r"[0-9a-f]{40}"), ("sha256", r"[0-9a-f]{64}"), ("size", r"[1-9]\d{0,9}"), ("arch", r"\w+"), ("file", r"[A-Za-z0-9][A-Za-z0-9._-]*")):
    value = str(r[key])
    if not re.fullmatch(form, value):
        sys.exit(f"release.json: {key} looks wrong")
    print(value)
PY
)" || fail "The newest release isn't described the way it should be, so it's left alone."
{ read -r VERSION; read -r COMMIT; read -r SHA256; read -r SIZE; read -r ARCH; read -r FILE; } <<<"$MANIFEST"
# An app from before there were releases doesn't know --version and would open a window: here it finds no screen and leaves
HAVE=""; [ ! -x "$APP" ] || HAVE="$(env -u DISPLAY -u WAYLAND_DISPLAY XDG_RUNTIME_DIR="$NEW" timeout 5 "$APP" --version 2>/dev/null | sed -nE 's/^Phantom ([0-9])/\1/p' || true)"
HAVE="${HAVE:-0.0.0}"
if [ "${HAVE%%-*}" = "$VERSION" ] || [ "$(printf '%s\n%s\n' "${HAVE%%-*}" "$VERSION" | sort -V | tail -1)" != "$VERSION" ]; then
    note done "You have the newest version ($HAVE)."
    return 0
fi
if [ -n "$CHECK" ]; then
    echo "Version $VERSION is out. You have $HAVE."
    return 0
fi

# --- the program: downloaded and tried, with nothing changed yet ---------------------------------
note running "Getting version $VERSION"
[ "$ARCH" = "$(uname -m)" ] || fail "Version $VERSION is for another kind of computer ($ARCH)."
get "$NEW/app.gz" "$URL/$FILE" || fail "Version $VERSION couldn't be downloaded. Nothing was changed."
if [ "$(stat -c %s "$NEW/app.gz")" != "$SIZE" ] || ! echo "$SHA256  $NEW/app.gz" | sha256sum --check --status; then
    fail "The download is damaged. Nothing was changed. Try again."
fi
gzip -dc "$NEW/app.gz" >"$NEW/phantom-app"
chmod 755 "$NEW/phantom-app"
if [ -n "$(ldd "$NEW/phantom-app" 2>&1 | grep 'not found' || true)" ]; then
    fail "Version $VERSION needs newer system packages. Run sudo pacman -Syu, then try again. Nothing was changed."
fi
[ "$("$NEW/phantom-app" --version 2>/dev/null)" = "Phantom $VERSION" ] || fail "Version $VERSION doesn't run on this computer. Nothing was changed."

# --- the code: the phantom commands belong to the same version -----------------------------------
note running "Updating the code"
export GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh -oBatchMode=yes -oConnectTimeout=15}"
BRANCH="$(git -C "$REPO" symbolic-ref -q --short HEAD || true)"
[ "$BRANCH" = master ] || fail "The code in $REPO is on ${BRANCH:-no branch}, not master. Switch it to master, then update again."
git -C "$REPO" fetch -q --tags origin +refs/heads/master:refs/remotes/origin/master 2>/dev/null \
    || { [ -n "$SLUG" ] && git -C "$REPO" fetch -q --tags "https://github.com/$SLUG.git" +refs/heads/master:refs/remotes/origin/master; } \
    || fail "The code couldn't be fetched from GitHub. Nothing was changed."
git -C "$REPO" merge-base --is-ancestor "$COMMIT" origin/master 2>/dev/null || fail "Version $VERSION wasn't made from master, so it's left alone."
BEFORE="$(git -C "$REPO" rev-parse HEAD)"
if ! git -C "$REPO" merge-base --is-ancestor "$COMMIT" HEAD; then
    git -C "$REPO" merge-base --is-ancestor HEAD "$COMMIT" || fail "master on this computer has commits that aren't on GitHub. Push them or move them to a branch, then update again."
    if ! git -C "$REPO" merge -q --ff-only "$COMMIT" >"$NEW/merge.log" 2>&1; then
        MINE="$(sed -n 's/^\t//p' "$NEW/merge.log" | head -3 | paste -sd, | sed 's/,/, /g')"
        fail "Changes made on this computer are in the way${MINE:+: $MINE}. Commit or undo them, then update again."
    fi
    MERGED=1
fi
# Also when the code was here already: the update before this one may have been cut off in between
[ ! -d "$REPO/.venv" ] || note running "Updating the Python packages"
packages >"$NEW/uv.log" 2>&1 || fail "The Python packages couldn't be updated: $(tail -1 "$NEW/uv.log")"

# --- swap it ---------------------------------------------------------------------------------------
note running "Installing version $VERSION"
WINDOW="${XDG_RUNTIME_DIR:-/tmp}/phantom-window-$(cat "$PORT_FILE" 2>/dev/null || echo 8765).open"
OPEN=""; [ ! -e "$WINDOW" ] || OPEN=1
reopen() {
    [ -n "$OPEN" ] && [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ] || return 0
    # Once the tray that install-app.sh started listens, or there would be two of them
    local _; for _ in $(seq 30); do [ ! -S "${WINDOW%.open}.sock" ] || break; sleep 0.1; done
    setsid -f "$APP" >/dev/null 2>&1 </dev/null 9>&- || true
}
rm -f "$KEPT"; [ ! -x "$APP" ] || cp -p "$APP" "$KEPT"
engine() { systemctl --user show -p MainPID --value phantom-app.service 2>/dev/null || true; }
OLD_ENGINE="$(engine)"
if ! "$SHELL_DIR/install-app.sh" --binary "$NEW/phantom-app" >"$NEW/install.log" 2>&1 9>&-; then
    [ "$(engine)" = "$OLD_ENGINE" ] && cmp -s "$APP" "$KEPT" || SWAPPED=1
    WHY="$(grep -m1 'sudo pacman' "$NEW/install.log" | sed 's/^ *//' || true)"
    if [ -n "$WHY" ]; then WHY="Run $WHY, then update again."; else WHY="$(tail -1 "$NEW/install.log")"; fi
    fail "Version $VERSION couldn't be installed. $WHY"
fi
SWAPPED=1

# The engine that answers is the new one, and it stays up
answers() { curl -fsS --noproxy 127.0.0.1 --max-time 3 "http://127.0.0.1:$(cat "$PORT_FILE" 2>/dev/null || echo 8765)/api/update" 2>/dev/null |
    /usr/bin/python3 -I -c 'import json, sys; sys.exit(json.load(sys.stdin)["version"] != sys.argv[1])' "$VERSION" 2>/dev/null; }
UP=""
for _ in $(seq 60); do if answers; then UP=1; break; fi; sleep 0.5; done
if [ -n "$UP" ]; then PID="$(engine)"; sleep "${PHANTOM_UPDATE_SETTLE:-5}"; [ "$(engine)" = "$PID" ] && answers || UP=""; fi
[ -n "$UP" ] || fail "Version $VERSION didn't start, so the one you had is back."
trap - ERR
reopen
note done "Updated to version $VERSION."
}

main "$@"
exit
