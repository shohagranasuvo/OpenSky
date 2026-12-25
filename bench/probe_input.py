"""Probe whether the first input after a screenshot is dropped. Nested desktop only."""
import os
from pathlib import Path
import shutil
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nested  # noqa: E402
from run_drive import ocr  # noqa: E402


def trial(shell, label, before_type):
    app = shell.launch("gnome-text-editor", "--new-window")
    time.sleep(4)
    s = nested.NestedSession()
    s.start()
    s.monitor()
    s.screenshot()
    before_type(s)
    s.type_text("Ocean 42 Probe")
    time.sleep(.6)
    shot = Path(shell.home) / f"{label}.jpg"
    shot.write_bytes(s.capture.picture()[0])
    text = ocr(shot)
    print(label, "->", "Ocean 42 Probe" in text, [line for line in text.splitlines() if "Probe" in line], flush=True)
    s.close()
    os.killpg(app.pid, signal.SIGTERM)
    app.wait(5)
    for name in ("data", "state", "cache"):
        shutil.rmtree(Path(shell.home) / name, ignore_errors=True)
        (Path(shell.home) / name).mkdir()
    time.sleep(1)


if __name__ == "__main__":
    shell = nested.Shell("/dev/null")
    try:
        trial(shell, "immediate", lambda s: None)
        trial(shell, "immediate-again", lambda s: None)
        trial(shell, "wait-300ms", lambda s: time.sleep(.3))
        trial(shell, "shift-tap", lambda s: s.chord([0xffe1]))
    finally:
        shell.close()
