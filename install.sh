#!/usr/bin/env bash
# Install OpenSky for the current user. Keep this checkout in place.
set -euo pipefail
cd -- "$(dirname -- "$0")"
if (( EUID == 0 )); then
    echo 'Run install.sh as your regular desktop user.' >&2
    exit 1
fi
if [[ ! -x /usr/bin/tesseract && ! -x ocr/usr/bin/tesseract ]]; then
    echo 'Install Tesseract and English language data first. See README.md.' >&2
    exit 1
fi
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -I setup_voice.py
for suite in test_setup.py test_live.py test_stream.py test_voice.py test_background.py test_redirect.py test_access.py test_engine.py test_permissions.py test_context.py test_speech.py test_online.py test_models.py; do
    .venv/bin/python -I "$suite"
done
.venv/bin/python -I - <<'PY'
import os, sys
sys.path.insert(0, os.getcwd())
from interrupt import physical_devices
devices = list(physical_devices())
if not devices or not all(os.access(device, os.R_OK) for device in devices):
    sys.exit("Manual takeover needs access to physical input devices. See README.md.")
PY
command -v codex >/dev/null || echo "Codex is optional for local commands. Install it for AI tasks."
bin="$HOME/.local/bin"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$bin" "$apps"
entry="$apps/opensky.desktop"
for name in OpenSky opensky freeSky; do
    dest="$bin/$name"
    if [[ ( -e "$dest" || -L "$dest" ) && ! "$dest" -ef "$PWD/OpenSky" ]]; then
        echo "Existing command at $dest. Resolve the conflict before installing." >&2
        exit 1
    fi
done
if [[ -L "$entry" || ( -e "$entry" && "$(grep -Fx 'X-OpenSky-Launcher=true' "$entry" || true)" == "" ) ]]; then
    echo "Existing launcher at $entry. Resolve the conflict before installing." >&2
    exit 1
fi
.venv/bin/python -I interrupt.py install
./OpenSky --check
for name in OpenSky opensky freeSky; do
    ln -sfn "$PWD/OpenSky" "$bin/$name"
done
install -Dm644 opensky.svg "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/opensky.svg"
cat > "$entry" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=OpenSky
Comment=Control Ubuntu by text or voice
Exec=/bin/bash -lc "exec ~/.local/bin/OpenSky"
Terminal=false
Icon=opensky
Categories=Utility;Accessibility;
Keywords=OpenSky;Voice;Codex;Desktop;Screen;
X-OpenSky-Launcher=true
DESKTOP
overlay/install-extension.sh || echo "Live activity overlay not installed. See README.md."
echo 'OpenSky installed. Run OpenSky or open OpenSky from Applications.'
echo 'If your shell cannot find it, run ~/.local/bin/OpenSky.'
