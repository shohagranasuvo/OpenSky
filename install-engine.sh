#!/bin/bash
# Optional upstream Linux runtime. Do not rebuild or modify the extracted bundle.
set -euo pipefail
[[ $(uname -sm) == 'Linux x86_64' && $EUID != 0 ]] || { echo 'Run as your normal user on x86-64 Linux.' >&2; exit 1; }
version=v0.3.1
base="${XDG_DATA_HOME:-$HOME/.local/share}/opensky-engines"
dest="$base/freefall-$version"
mkdir -p "$base"
if [[ -x "$dest/AppRun" ]]; then echo "Already installed in $dest"; exit 0; fi
dir=$(mktemp -d "$base/temp.XXXXXXXX")
trap 'rm -rf -- "$dir"' EXIT
if [[ $# -eq 1 ]]; then
    cp -- "$1" "$dir/runtime"
else
    curl --proto '=https' --proto-redir '=https' -fSL --retry 2 "https://github.com/walidboulanouar/freefall/releases/download/$version/Freefall-linux-x86_64.AppImage" -o "$dir/runtime"
fi
cd "$dir"
echo '9d714061fb3cb787a58a54334ef540fcc6ecc954c8d513412edadee6ec584aa7  runtime' | sha256sum -c -
chmod 700 runtime
./runtime --appimage-extract >/dev/null
test -x squashfs-root/usr/bin/freefall-linux
mv -T squashfs-root "$dest"
echo "Installed Freefall $version in $dest"
