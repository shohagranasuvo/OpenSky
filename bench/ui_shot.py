"""Open the OpenSky window in the nested desktop and save screenshots. Optional clicks.

    dbus-run-session -- .venv/bin/python -I bench/ui_shot.py NAME [x,y ...]
"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nested  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
out = Path(__file__).resolve().parent / "results" / "ui"
out.mkdir(parents=True, exist_ok=True)
name = sys.argv[1] if len(sys.argv) > 1 else "home"
shell = nested.Shell(out / "shell.log")
try:
    app = shell.launch(str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "voice_window.py"))
    time.sleep(6)
    s = nested.NestedSession()
    s.start()
    s.monitor()
    s.screenshot()
    (out / f"{name}-0.jpg").write_bytes(s.capture.picture()[0])
    for i, spec in enumerate(sys.argv[2:], 1):
        if spec.startswith("wait:"):
            time.sleep(float(spec[5:]))
        elif spec.startswith("key:"):
            from portal import key_symbols
            s.chord(key_symbols(spec[4:], []))
        elif spec.startswith("type:"):
            s.type_text(spec[5:])
        else:
            x, y = map(int, spec.split(","))
            s.screenshot()
            s.pointer(x, y, "left")
        time.sleep(1.5)
        (out / f"{name}-{i}.jpg").write_bytes(s.capture.picture()[0])
    s.close()
finally:
    shell.close()
print("saved", out)
