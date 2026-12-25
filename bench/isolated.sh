#!/usr/bin/env bash
# Run a bench script on a private D-Bus whose every service (shell, portal, online
# accounts, keyring, apps) sees throwaway XDG folders and in-memory settings.
# HOME stays real so the Codex CLI keeps its sign-in.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
home=$(mktemp -d -t opensky-bench-XXXXXX)
trap 'rm -rf "$home"' EXIT
mkdir -p "$home"/{config,data,state,cache}
export XDG_CONFIG_HOME="$home/config" XDG_DATA_HOME="$home/data" XDG_STATE_HOME="$home/state" \
       XDG_CACHE_HOME="$home/cache" GSETTINGS_BACKEND=memory
exec dbus-run-session -- .venv/bin/python -I "$@"
