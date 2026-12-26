#!/usr/bin/env bash
# Remove OpenSky from this account: launcher, icon, commands, shortcut and floating assistant.
# Your API keys, history and settings stay unless you delete them in Settings > Privacy first.
set -euo pipefail
cd -- "$(dirname -- "$0")"
[[ -x .venv/bin/python ]] || { echo 'OpenSky is not installed from this folder.' >&2; exit 1; }
for app in claude codex claude-desktop vscode cursor gemini opencode; do
    .venv/bin/python -I connect_apps.py --if-connected "$app" || true
done
.venv/bin/python -I interrupt.py remove || true
.venv/bin/python -I desktop_entry.py remove
overlay/install-extension.sh remove || true
echo
echo 'OpenSky is removed from your desktop. To free the space too, delete:'
echo "  $PWD"
echo "  ${XDG_DATA_HOME:-$HOME/.local/share}/opensky-engines"
