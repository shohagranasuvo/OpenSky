#!/usr/bin/env bash
# Install or update OpenSky for the current user, from this folder. Keep the folder in place.
#   ./install.sh              asks before it needs your password
#   ./install.sh --yes        answers yes to every question
#   ./install.sh --no-engine  without the Fast Drive engine (74 MB download)
#   ./install.sh --test       also runs the test suites (from a Git checkout)
set -euo pipefail
cd -- "$(dirname -- "$0")"
yes='' engine=1 test='' relogin=''
for option in "$@"; do
    case $option in
        --yes) yes=1;; --no-engine) engine='';; --test) test=1;;
        *) echo "Unknown option $option" >&2; exit 1;;
    esac
done
step() { printf '\n\033[1m%s\033[0m\n' "$*"; }
stop() { printf '\n%s\n' "$*" >&2; exit 1; }
ask() { # a question; no terminal to ask on counts as no
    [[ $yes ]] && return 0
    local answer=''
    { printf '%s [y/N] ' "$1" >/dev/tty && read -r answer </dev/tty; } 2>/dev/null || return 1
    [[ $answer == [yY]* ]]
}
(( EUID )) || stop 'Run this as your normal desktop user, without sudo.'
[[ $(uname -s) == Linux ]] || stop 'OpenSky runs on Linux only.'
me=$(id -un)

step '1/6  System packages'
if command -v apt-get >/dev/null; then
    needed=(curl pulseaudio-utils python3-venv python3-gi python3-pil python3-gi-cairo
        gir1.2-gtk-4.0 gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-gstreamer-1.0 gir1.2-atspi-2.0
        gstreamer1.0-plugins-base gstreamer1.0-x gstreamer1.0-pipewire xdg-desktop-portal-gnome libglib2.0-bin
        dbus-daemon libnotify-bin tesseract-ocr tesseract-ocr-eng fonts-dejavu-core)
    command -v gnome-shell >/dev/null || needed+=(gir1.2-gtklayershell-0.1)
    missing=()
    for package in "${needed[@]}"; do
        [[ $(dpkg-query -W -f='${Status}' "$package" 2>/dev/null) == 'install ok installed' ]] || missing+=("$package")
    done
    if (( ${#missing[@]} )); then
        echo "These are missing: ${missing[*]}"
        ask 'Install them now? Ubuntu asks for your password.' || stop "Install them yourself, then run this again:
  sudo apt install ${missing[*]}"
        sudo apt-get update
        sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}"
    else
        echo 'All there.'
    fi
elif [[ ! -x /usr/bin/tesseract && ! -x ocr/usr/bin/tesseract ]]; then
    stop 'This installer knows only apt. Install the packages named in SETUP.md first.'
fi
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || stop 'OpenSky needs Python 3.12 or newer. Ubuntu 26.04 has it.'

step '2/6  Python parts'
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt
echo 'Done.'

step '3/6  Speech recognition on this computer (about 190 MB the first time)'
.venv/bin/python -I setup_voice.py
echo 'Done.'

step '4/6  Fast Drive engine (74 MB the first time)'
if [[ ! $engine ]]; then
    echo 'Skipped. Run ./install-engine.sh to add it.'
elif [[ $(uname -m) == x86_64 ]]; then
    ./install-engine.sh || echo 'Not installed. OpenSky works more slowly without it. Try ./install-engine.sh later.'
else
    echo 'Not available for this processor. OpenSky uses its slower planner.'
fi

step '5/6  Taking over with your mouse or keyboard'
readable() {
    .venv/bin/python -I - "$PWD" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
from interrupt import physical_devices
found = list(physical_devices())
sys.exit(not all(os.access(device, os.R_OK) for device in found))
PY
}
if readable; then
    echo 'Ready.'
else
    echo 'OpenSky stops the moment you touch the mouse or keyboard. For that your account must be allowed to'
    echo 'read input devices (the group "input"). Every program you run could then notice your key presses.'
    if ask "Add $me to that group?"; then
        sudo usermod -aG input "$me"
        relogin=1
    else
        echo 'Not changed. OpenSky opens, but it cannot control the desktop until this is allowed:'
        echo "  sudo usermod -aG input $me"
    fi
fi

step '6/6  App, icon and shortcut'
.venv/bin/python -I desktop_entry.py install
.venv/bin/python -I interrupt.py install || echo 'Ctrl+Alt+X could not be registered. Hands-free voice needs it. See SETUP.md.'
overlay/install-extension.sh || echo 'The floating assistant was not installed. See SETUP.md.'
if [[ $test ]]; then
    for suite in test_*.py; do .venv/bin/python -I "$suite"; done
fi

step "OpenSky $(<VERSION) is installed."
echo 'Open it: press Super, type OpenSky and press Enter.'
command -v codex >/dev/null || [[ -x $HOME/.local/bin/codex ]] ||
    echo 'AI tasks need one of: a ChatGPT plan through the Codex CLI, an API key, or your own server. OpenSky shows how.'
echo 'Use it from Claude, Codex, VS Code and other AI apps: ~/.local/bin/OpenSky --connect'
if [[ $relogin ]]; then echo 'First log out and in again once, so that the change in step 5 counts.'
elif command -v gnome-shell >/dev/null; then echo 'New here? Log out and in again once to get the floating assistant.'; fi
