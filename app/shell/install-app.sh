#!/bin/bash
# Sets up the Phantom app for this user: engine service, launcher entry, icon and tray autostart.
# Safe to run again. --uninstall removes what it added (settings and data stay).
#
#   install-app.sh [--role pc|laptop] [--peer <ssh host of the other computer>] [--uninstall]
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
SHELL_PY="$SHELL_DIR/phantom_shell.py"

ROLE="" PEER="" UNINSTALL=""
while [ $# -gt 0 ]; do
    case "$1" in
        --role) ROLE="${2:-}"; shift 2 || shift ;;
        --peer) PEER="${2:-}"; shift 2 || shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h | --help) sed -n '2,5p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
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

if [ -n "$UNINSTALL" ]; then
    /usr/bin/python3 "$SHELL_PY" --quit >/dev/null 2>&1 || true
    systemctl --user disable --now phantom-app.service >/dev/null 2>&1 || true
    rm -f "$UNIT" "$LAUNCHER" "$AUTOSTART" "$ICON"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
    echo "Removed. Settings ($APP_CONFIG/app.json) and data (~/.local/share/phantom-app) were kept."
    exit 0
fi

# --- packages ----------------------------------------------------------------------------------
PACKAGES=(python-gobject webkit2gtk-4.1 libayatana-appindicator gst-libav gst-plugins-good gst-plugin-va libnotify)
if command -v pacman >/dev/null; then
    missing="$(pacman -T "${PACKAGES[@]}" || true)"
    if [ -n "$missing" ]; then
        echo "Missing packages. Install them with:"
        echo "  sudo pacman -S --needed $(echo $missing)"
        if echo "$missing" | grep -qxE 'python-gobject|webkit2gtk-4.1'; then
            echo "The window can't run without them. Nothing was changed."
            exit 1
        fi
        echo "Going on: the app works, but the tray, video playback or popups may be missing until then."
    fi
else
    echo "pacman not found, so packages were not checked."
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
place "$SHELL_DIR/phantom-app.service" "$UNIT"
place "$SHELL_DIR/phantom.desktop" "$LAUNCHER"
place "$SHELL_DIR/phantom-tray.desktop" "$AUTOSTART"
mkdir -p "$(dirname "$ICON")"
cp "$SHELL_DIR/phantom.svg" "$ICON"

systemctl --user daemon-reload
systemctl --user enable phantom-app.service
systemctl --user restart phantom-app.service
if [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
    /usr/bin/python3 "$SHELL_PY" --quit >/dev/null 2>&1 || true
    setsid -f /usr/bin/python3 "$SHELL_PY" --tray >/dev/null 2>&1 </dev/null || true
fi
echo "Installed. Open Phantom from the launcher or run: phantom app"
