"""Press calculator buttons through AT-SPI in the nested desktop."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nested  # noqa: E402
from run_drive import ocr  # noqa: E402
import elements  # noqa: E402

shell = nested.Shell("/dev/null")
try:
    for app_args in (["gnome-calculator"], ["gnome-text-editor", "--new-window"]):
        app = shell.launch(*app_args)
        time.sleep(3.5)
        t = time.monotonic(); name, rows = elements.snapshot(); dt = time.monotonic() - t
        print(app_args[0], "app=", name, "rows=", len(rows), "%.2fs" % dt)
        print("   " + "\n   ".join(rows[:45]))
        if app_args[0] == "gnome-calculator":
            want = {"9", "+", "4", "="}
            ids = {r.split('"')[1]: int(r.split()[0][1:]) for r in rows if r.split('"')[1] in want}
            for key in ("9", "+", "4", "="):
                print("press", key, elements.press(ids[key])); time.sleep(.15)
            time.sleep(1); s = nested.NestedSession(); s.start()
            shot = Path(__file__).parent / "results" / "elements.jpg"; shot.write_bytes(s.capture.picture()[0]); s.close()
            print("RESULT 13 shown:", "13" in ocr(shot))
        import os, signal
        os.killpg(app.pid, signal.SIGTERM); app.wait(5); time.sleep(1)
finally:
    shell.close()
