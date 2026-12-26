#!/usr/bin/env bash
# Run a bench script on a private D-Bus whose every service (shell, portal, online
# accounts, keyring, apps) sees throwaway XDG folders and in-memory settings.
# HOME stays real for everything except the planner, so a run never blocks your own OpenSky.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
home=$(mktemp -d -t opensky-bench-XXXXXX)
# Planners a killed test left behind end with it (they hold this folder in their command line).
trap 'pkill -f -- "--runs-dir $home/" || true; rm -rf "$home"' EXIT
mkdir -p "$home"/{config,data,state,cache}
# The planner gets this folder as HOME (OPENSKY_BRAIN_HOME) but keeps the Codex sign-in.
[ -d "$HOME/.codex" ] && ln -s "$HOME/.codex" "$home/.codex"
# Your own agy must not run here: without your login keyring it would look signed out for an hour.
export OPENSKY_AGY=
export XDG_CONFIG_HOME="$home/config" XDG_DATA_HOME="$home/data" XDG_STATE_HOME="$home/state" \
       XDG_CACHE_HOME="$home/cache" GSETTINGS_BACKEND=memory OPENSKY_BRAIN_HOME="$home"
dbus-run-session -- .venv/bin/python -I "$@"
