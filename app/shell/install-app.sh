#!/bin/bash
# Builds the Phantom app and sets it up for this user: engine service, launcher entry, icon and tray autostart.
# Safe to run again (do so after a git pull). --uninstall removes what it added (settings and data stay).
#
#   install-app.sh [--role pc|laptop] [--peer <ssh host of the other computer>] [--binary <phantom-app>] [--uninstall]
#
# The first build takes several minutes. --binary uses one that was built on the other computer instead.
set -euo pipefail

SHELL_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
REPO="$(dirname "$(dirname "$SHELL_DIR")")"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_CONFIG="${PHANTOM_APP_CONFIG_DIR:-$HOME/.config/phantom}"

UNIT="$CONFIG_HOME/systemd/user/phantom-app.service"
LAUNCHER="$DATA_HOME/applications/phantom.desktop"
AUTOSTART="$CONFIG_HOME/autostart/phantom-tray.desktop"
ICON="$DATA_HOME/icons/hicolor/scalable/apps/phantom.svg"
APP="$REPO/app/native/bin/phantom-app"

ROLE="" PEER="" UNINSTALL="" BINARY=""
while [ $# -gt 0 ]; do
    case "$1" in
        --role) ROLE="${2:-}"; shift 2 || shift ;;
        --peer) PEER="${2:-}"; shift 2 || shift ;;
        --binary) BINARY="${2:-}"; shift 2 || shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h | --help) sed -n '2,7p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done
if [ -n "$ROLE" ] && [ "$ROLE" != pc ] && [ "$ROLE" != laptop ]; then
    echo "--role must be pc or laptop." >&2
    exit 2
fi
if [ -n "$PEER" ] && ! [[ "$PEER" =~ ^[A-Za-z0-9_][A-Za-z0-9_.@-]*$ ]]; then
    echo "That computer name can't be used: $PEER" >&2
    exit 2
fi

# Closes the window and tray, also those of the app before it was rebuilt (phantom_shell.py)
quit_app() {
    [ ! -x "$APP" ] || "$APP" --quit >/dev/null 2>&1 || true
    pkill -u "$(id -u)" -f "^/usr/bin/python3 $REPO/app/shell/phantom_shell.py" || true
}

if [ -n "$UNINSTALL" ]; then
    quit_app
    systemctl --user disable --now phantom-app.service >/dev/null 2>&1 || true
    rm -f "$UNIT" "$LAUNCHER" "$AUTOSTART" "$ICON" "$APP"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
    echo "Removed. Settings ($APP_CONFIG/app.json) and data (~/.local/share/phantom-app) were kept."
    exit 0
fi

# --- packages ----------------------------------------------------------------------------------
# To run it, and (without --binary) to build it
PACKAGES=(fontconfig libpulse libxkbcommon libxkbcommon-x11 wayland libnotify ffmpeg)
[ -n "$BINARY" ] || PACKAGES+=(rust nasm gcc make pkgconf curl)
if command -v pacman >/dev/null; then
    missing="$(pacman -T "${PACKAGES[@]}" || true)"
    if [ -n "$missing" ]; then
        echo "Missing packages. Install them, then run this again:"
        echo "  sudo pacman -S --needed $(echo $missing)"
        echo "Nothing was changed."
        exit 1
    fi
else
    echo "pacman not found, so packages were not checked."
fi

# --- the program ---------------------------------------------------------------------------------
if [ -n "$BINARY" ]; then
    [ -x "$BINARY" ] || { echo "There is no program at $BINARY." >&2; exit 2; }
    mkdir -p "$(dirname "$APP")"
    cp "$BINARY" "$APP.new"
    mv "$APP.new" "$APP"
else
    "$REPO/app/native/build.sh"
fi

# --- which computer is this --------------------------------------------------------------------
if [ -z "$ROLE" ] && [ ! -f "$APP_CONFIG/app.json" ] && [ -t 0 ]; then
    read -rp "Is this the PC with the videos, or the laptop? [pc/laptop] " ROLE
    [ "$ROLE" = laptop ] || ROLE=pc
fi
if [ -n "$ROLE" ] && [ -z "$PEER" ]; then
    [ "$ROLE" = laptop ] && PEER=arch || PEER=hassan-laptop
fi
if [ -n "$ROLE$PEER" ]; then
    /usr/bin/python3 -I - "$APP_CONFIG/app.json" "$ROLE" "$PEER" <<'PY'
import json, os, sys
path, role, host = sys.argv[1:]
try:
    with open(path, encoding="utf-8") as f:
        settings = json.load(f)
except FileNotFoundError:
    settings = {}
except ValueError:
    sys.exit(f"{path} is not valid JSON. Fix or delete it, then run this again.")
peer = settings.setdefault("peer", {})
if role:
    peer["role"] = role
if host:
    peer["ssh_host"] = host
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path + ".tmp", "w", encoding="utf-8") as f:
    json.dump(settings, f, indent=2)
os.replace(path + ".tmp", path)
PY
    echo "Settings: role ${ROLE:-unchanged}, other computer ${PEER:-unchanged}"
fi

# --- files --------------------------------------------------------------------------------------
# In unit and desktop files % starts a code of its own, so a % in the repo path is doubled.
place() {
    local escaped="${REPO//%/%%}"
    escaped="${escaped//\\/\\\\}"
    escaped="${escaped//&/\\&}"
    escaped="${escaped//|/\\|}"
    # The service gets the PATH of this terminal: node, claude and others may live anywhere.
    local path="${PATH//%/%%}"
    path="${path//\\/\\\\}"
    path="${path//&/\\&}"
    path="${path//|/\\|}"
    mkdir -p "$(dirname "$2")"
    sed -e "s|@REPO@|$escaped|g" -e "s|@PATH@|$path|g" "$1" >"$2.tmp"
    mv "$2.tmp" "$2"
}
quit_app
place "$SHELL_DIR/phantom-app.service" "$UNIT"
place "$SHELL_DIR/phantom.desktop" "$LAUNCHER"
place "$SHELL_DIR/phantom-tray.desktop" "$AUTOSTART"
mkdir -p "$(dirname "$ICON")"
cp "$SHELL_DIR/phantom.svg" "$ICON"

systemctl --user daemon-reload
systemctl --user enable phantom-app.service
systemctl --user restart phantom-app.service
if [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
    setsid -f "$APP" --tray >/dev/null 2>&1 </dev/null || true
fi
echo "Installed. Open Phantom from the launcher or run: phantom app"
