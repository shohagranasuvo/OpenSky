#!/usr/bin/env bash
# OpenSky @VERSION@ installer. Holds the whole app.  https://github.com/shohagranasuvo/OpenSky
#   bash OpenSky-*-installer.sh [--yes] [--no-engine]
# Installs for your user into ~/.local/share/OpenSky. Run a newer installer to update.
set -euo pipefail

main() {
    local dest=${OPENSKY_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/OpenSky} version='@VERSION@' old part
    (( EUID )) || { echo 'Run this as your normal desktop user, without sudo.' >&2; exit 1; }
    command -v xz >/dev/null || { echo 'Install xz first: sudo apt install xz-utils' >&2; exit 1; }
    if [[ -e $dest/.git ]]; then
        echo "$dest is a Git checkout. Update it with: cd '$dest' && git pull && ./install.sh" >&2
        exit 1
    fi
    if [[ -e $dest && ! -f $dest/.opensky-release ]]; then
        echo "$dest already exists and was not made by this installer. Move it away first." >&2
        exit 1
    fi
    echo "OpenSky $version → $dest"
    mkdir -p "$(dirname "$dest")"
    new=$(mktemp -d "$dest.new.XXXXXX")
    trap 'rm -rf -- "${new:?}"' EXIT
    payload | tar -xJ -C "$new"
    echo "$version" > "$new/.opensky-release"
    chmod 755 "$new"
    if [[ -d $dest ]]; then
        # An update keeps the downloads. The old folder goes only after the new one is in place.
        old=$dest.old.$$
        mv -T "$dest" "$old"
        mv -T "$new" "$dest"
        for part in .venv models ocr; do
            [[ ! -e $old/$part ]] || mv -T "$old/$part" "$dest/$part"
        done
        rm -rf -- "${old:?}"
        echo 'Updated. If OpenSky is open, quit and start it again when this is finished.'
    else
        mv -T "$new" "$dest"
    fi
    trap - EXIT
    exec "$dest/install.sh" "$@"
}

