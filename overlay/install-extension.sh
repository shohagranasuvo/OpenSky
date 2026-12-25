#!/usr/bin/env bash
# Install, enable or remove the OpenSky Live Activity GNOME Shell extension for this user.
#   overlay/install-extension.sh            install and enable
#   overlay/install-extension.sh remove     disable and delete
set -euo pipefail
cd -- "$(dirname -- "$0")"
uuid=opensky-activity@opensky.local
dest="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$uuid"

enabled_list() { gsettings get org.gnome.shell enabled-extensions 2>/dev/null || echo "@as []"; }
set_list() { # $1 add|remove
    python3 -I - "$1" "$uuid" "$(enabled_list)" <<'PY'
import ast, subprocess, sys
action, uuid, current = sys.argv[1:]
items = [] if current.strip() in ("@as []", "[]") else ast.literal_eval(current.replace("@as ", ""))
items = [i for i in items if i != uuid] + ([uuid] if action == "add" else [])
subprocess.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", str(items)], check=True)
PY
}

if [ "${1:-install}" = remove ]; then
    gnome-extensions disable "$uuid" >/dev/null 2>&1 || true
    set_list remove
    rm -rf -- "$dest"
    echo "OpenSky Live Activity removed."
    exit 0
fi
if ! command -v gnome-shell >/dev/null; then
    echo "GNOME Shell not found. OpenSky shows its own overlay window on this desktop."
    exit 0
fi
glib-compile-schemas "gnome/$uuid/schemas"
rm -rf -- "$dest"
mkdir -p -- "$dest"
cp -r -- "gnome/$uuid/." "$dest/"
gnome-extensions enable "$uuid" >/dev/null 2>&1 || true
if gnome-extensions info "$uuid" 2>/dev/null | grep -qi "state: \(enabled\|active\)"; then
    echo "OpenSky Live Activity enabled."
else
    # A shell that has not seen the new folder yet (Wayland) loads it at the next login.
    case "$(enabled_list)" in *"$uuid"*) ;; *) set_list add ;; esac
    echo "OpenSky Live Activity installed. Log out and back in once to load it."
fi
if [ "$(gsettings get org.gnome.shell disable-user-extensions 2>/dev/null)" = true ]; then
    echo "Note: user extensions are turned off. Turn them on in the Extensions app."
fi
