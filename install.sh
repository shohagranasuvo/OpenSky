#!/usr/bin/env bash
# Prepare this checkout without changing Codex, desktop permissions or shortcuts.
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
for suite in test_setup.py test_live.py test_stream.py; do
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
echo 'Checks passed. Follow the registration steps in README.md.'
