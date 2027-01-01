#!/bin/bash
# Makes a new version of the Phantom app on GitHub, from everything that's merged to master. Any agent can run it.
# The app on each computer then shows an Update button. Run it on the PC: that's where it's built.
#
#   release-app.sh                        says what's new since the last version and how to publish it; changes nothing
#   release-app.sh --notes <file>         builds the app, tries it, and publishes it with this change log
#       --minor | --major | --version 1.4.0   which number it gets (without these the last one goes up: 1.2.3 -> 1.2.4)
#       --dry-run                             everything except publishing; says where the files are
#
# It builds the newest master from GitHub in a folder of its own, so it doesn't matter what is checked out or
# half done here. Pull requests that are still open are listed, never merged.
set -euo pipefail

main() {
SHELL_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
REPO="$(dirname "$(dirname "$SHELL_DIR")")"
WORK="${PHANTOM_BUILD_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/phantom-build}"
TREE="$WORK/release"        # master as it is on GitHub
OUT="$WORK/release-files"   # what gets published
NOTES="" BUMP=patch WANT="" DRY=""
while [ $# -gt 0 ]; do
    case "$1" in
        --notes) NOTES="${2:-}"; [ -n "$NOTES" ] || { echo "--notes needs a file." >&2; exit 2; }; shift 2 ;;
        --minor) BUMP=minor; shift ;;
        --major) BUMP=major; shift ;;
        --version) WANT="${2:-}"; WANT="${WANT#v}"; [[ "$WANT" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "--version needs a number like 1.4.0." >&2; exit 2; }; shift 2 ;;
        --dry-run) DRY=1; shift ;;
        -h | --help) sed -n '2,13p' "$SHELL_DIR/release-app.sh" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done
stop() { echo "$1" >&2; exit 1; }
if [ -n "$NOTES" ]; then
    [ -s "$NOTES" ] || stop "There's nothing in the change log $NOTES."
    NOTES="$(readlink -f "$NOTES")"
fi
command -v gh >/dev/null || stop "GitHub's own command is missing. Install it once with: sudo pacman -S --needed github-cli"
gh auth status >/dev/null 2>&1 || stop "gh isn't signed in to GitHub. Run once: gh auth login"
SLUG="$(cd "$REPO" && gh repo view --json nameWithOwner --jq .nameWithOwner)" || stop "This folder's GitHub repo wasn't found."

# --- what would be in it -------------------------------------------------------------------------
git -C "$REPO" fetch -q --tags origin +refs/heads/master:refs/remotes/origin/master || stop "GitHub couldn't be reached."
COMMIT="$(git -C "$REPO" rev-parse origin/master)"
LAST="$(git -C "$REPO" tag --list 'v[0-9]*.[0-9]*.[0-9]*' --merged origin/master --sort=-v:refname | head -1)"
if [ -n "$WANT" ]; then
    VERSION="$WANT"
elif [ -z "$LAST" ]; then
    VERSION=1.0.0
else
    IFS=. read -r A B C <<<"${LAST#v}"
    case "$BUMP" in major) VERSION="$((A + 1)).0.0" ;; minor) VERSION="$A.$((B + 1)).0" ;; *) VERSION="$A.$B.$((C + 1))" ;; esac
fi
if [ -n "$LAST" ]; then
    [ "$(git -C "$REPO" rev-parse "$LAST^{commit}")" != "$COMMIT" ] || { echo "Nothing is new on master since $LAST."; return 0; }
    [ "$(printf '%s\n%s\n' "${LAST#v}" "$VERSION" | sort -V | tail -1)" = "$VERSION" ] && [ "$VERSION" != "${LAST#v}" ] || stop "Version $VERSION isn't newer than $LAST."
fi
[ -z "$(git -C "$REPO" tag --list "v$VERSION")" ] || stop "Version $VERSION is there already."

echo "Next version: $VERSION (${COMMIT:0:7}, the newest master on GitHub)"
echo
if [ -n "$LAST" ]; then echo "Merged since $LAST:"; RANGE="$LAST..origin/master"; else echo "The first version. The last things merged:"; RANGE="-20 origin/master"; fi
# A merged pull request by its title, anything else by its own first line
# shellcheck disable=SC2086
git -C "$REPO" log --first-parent --format='%s%x09%b%x1e' $RANGE | tr '\n' ' ' | tr '\036' '\n' |
    sed -nE 's/^ *//; s/^Merge pull request (#[0-9]+) from [^\t]*\t(.*[^ ]) *$/  \1 \2/p; t; s/^([^\t]+)\t.*$/  \1/p'
echo
OPEN="$(gh pr list --repo "$SLUG" --state open --base master --json number,title --jq '.[] | "  #\(.number) \(.title)"' || true)"
if [ -n "$OPEN" ]; then echo "Still open, so NOT in it (merge them first if they should be):"; echo "$OPEN"; echo; fi
HERE="$(git -C "$REPO" log --oneline --branches --not --remotes 2>/dev/null | wc -l)"
if [ "$HERE" -gt 0 ] || [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]; then echo "This computer also has work that isn't on GitHub, so it's not in it either (git status, git log --branches --not --remotes)."; echo; fi
if [ -z "$NOTES" ]; then
    echo "To publish it, write a short change log for the person who uses the app: one \"- \" line for each change they'd notice, in plain words. Then:"
    echo "  phantom app release --notes <file>          (--minor when there are new features, --dry-run to try without publishing)"
    return 0
fi

# --- build it --------------------------------------------------------------------------------------
echo "Building version $VERSION..."
mkdir -p "$WORK"
exec 9>"$WORK/release.lock"
flock -n 9 || stop "Another release is being made."
git -C "$REPO" worktree prune
if [ -e "$TREE/.git" ] && [ "$(git -C "$TREE" rev-parse --git-common-dir 2>/dev/null)" = "$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir)" ]; then
    git -C "$TREE" checkout -q --force --detach "$COMMIT"
else
    [ ! -e "$TREE" ] || stop "$TREE is in the way. Look at it, delete it, then run this again."
    git -C "$REPO" worktree add -q --detach "$TREE" "$COMMIT"
fi
# In a build folder of its own: in the one other builds use, cargo can take screens from a branch that was built later
PHANTOM_VERSION="$VERSION" PHANTOM_BUILD_DIR="$WORK" CARGO_TARGET_DIR="$WORK/target-release" nice -n 10 "$TREE/app/native/build.sh" 9>&-
APP="$TREE/app/native/bin/phantom-app"

# --- try it: it says its version, and its engine answers (on made-up data) -------------------------
[ "$("$APP" --version)" = "Phantom $VERSION" ] || stop "The new app doesn't say it's version $VERSION, so nothing was published."
echo "Trying it..."
PORT="$(/usr/bin/python3 -I -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
PYTHON="$REPO/.venv/bin/python"; [ -x "$PYTHON" ] || PYTHON=python3
PHANTOM_REPO="$TREE" PHANTOM_PYTHON="$PYTHON" "$APP" serve --demo --port "$PORT" >"$WORK/release-try.log" 2>&1 9>&- &
TRY=$!
trap 'kill "$TRY" 2>/dev/null; wait "$TRY" 2>/dev/null || true' EXIT
GOOD=""
for _ in $(seq 120); do
    kill -0 "$TRY" 2>/dev/null || break
    if curl -fsS --noproxy 127.0.0.1 --max-time 3 "http://127.0.0.1:$PORT/api/update" 2>/dev/null |
        /usr/bin/python3 -I -c 'import json, sys; sys.exit(json.load(sys.stdin)["version"] != sys.argv[1])' "$VERSION" 2>/dev/null; then GOOD=1; break; fi
    sleep 0.5
done
kill "$TRY" 2>/dev/null || true; wait "$TRY" 2>/dev/null || true; trap - EXIT
[ -n "$GOOD" ] || { tail -5 "$WORK/release-try.log" >&2; stop "The new app's engine didn't start, so nothing was published."; }

# --- the files -------------------------------------------------------------------------------------
rm -rf "$OUT"
mkdir -p "$OUT"
FILE="phantom-app-$VERSION-$(uname -m).gz"
gzip -9nc "$APP" >"$OUT/$FILE"
/usr/bin/python3 -I - "$OUT" "$FILE" "$VERSION" "$COMMIT" "$(uname -m)" "$NOTES" <<'PY'
import datetime, hashlib, json, os, sys
out, file, version, commit, arch, notes = sys.argv[1:]
data = open(os.path.join(out, file), "rb").read()
with open(os.path.join(out, "phantom-app.json"), "w", encoding="utf-8") as f:
    json.dump({"version": version, "commit": commit, "arch": arch, "file": file, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
               "published": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "notes": open(notes, encoding="utf-8").read().strip()}, f, indent=2, ensure_ascii=False)
PY
if [ -n "$DRY" ]; then
    echo "Version $VERSION works. Nothing was published (--dry-run). The files are in $OUT"
    return 0
fi

# --- publish ----------------------------------------------------------------------------------------
# gh keeps it a draft until both files are up, so no computer sees half a release
gh release create "v$VERSION" "$OUT/$FILE" "$OUT/phantom-app.json" --repo "$SLUG" --target "$COMMIT" --title "Phantom $VERSION" --notes-file "$NOTES" --latest >"$OUT/url"
git -C "$REPO" fetch -q --tags origin || true
echo "Published: $(cat "$OUT/url")"
echo "Each computer finds it within a day, or right away with Settings > Check for updates, or: phantom app update"
}

main "$@"
exit
