"""Local readiness check. No portal session, input events or screenshots."""
from pathlib import Path
import os
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from interrupt import physical_devices, shortcut
from portal import capabilities
from vision import TESS, LANG

print("OpenSky:", capabilities())
if not os.access(TESS, os.X_OK) or not (LANG / "eng.traineddata").is_file():
    sys.exit("Missing Tesseract or English OCR data. See README.md.")
devices = list(physical_devices())
if not devices or not all(os.access(device, os.R_OK) for device in devices):
    sys.exit("Manual takeover needs access to physical input devices. See README.md.")
print("OCR and manual takeover prerequisites available.")
if not shortcut():
    sys.exit("Ctrl+Alt+X is not registered. Check GNOME shortcuts and run ./install.sh.")
print("Ctrl+Alt+X registered.")

from voice import Decoder, microphones
Decoder()
if not shutil.which("parec") or not shutil.which("pactl"):
    sys.exit("Install pulseaudio-utils for voice input.")
if not microphones():
    print("No microphone available. Connect one for voice control.")
else:
    print("Offline English recognition ready. Audio devices found. Microphone not opened.")
