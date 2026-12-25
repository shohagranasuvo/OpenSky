"""Probe calculator clicks right after a session starts. Nested desktop only."""
import csv, io, os, signal, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nested  # noqa: E402
from run_drive import ocr  # noqa: E402
from vision import LANG, TESS  # noqa: E402


def boxes(jpg):
    out = subprocess.run([str(TESS), str(jpg), "-", "--tessdata-dir", str(LANG), "-l", "eng", "--psm", "11", "tsv"],
                         capture_output=True, text=True).stdout
    found = {}
    for row in csv.DictReader(io.StringIO(out), delimiter="\t"):
        t = (row.get("text") or "").strip()
        if t in ("9", "4", "+", "=") and t not in found:
            found[t] = (int(row["left"]) + int(row["width"]) // 2, int(row["top"]) + int(row["height"]) // 2)
    return found


def trial(shell, label, prep):
    app = shell.launch("gnome-calculator")
    time.sleep(3)
    s = nested.NestedSession()
    s.start()
    s.monitor()
    data, view = s.screenshot()
    jpg = Path(__file__).parent / "results" / f"probe-{label}.jpg"
    jpg.write_bytes(data)
    b = {"9": (640, 545), "+": (707, 642), "4": (503, 593), "=": (775, 665)}
    prep(s, b)
    for key in ("9", "+", "4", "="):
        if key in b:
            s.pointer(*b[key], "left")
            time.sleep(.12)
    time.sleep(.5)
    jpg.write_bytes(s.capture.picture()[0])
    text = ocr(jpg)
    print(label, "->", "13" in text, [l for l in text.splitlines() if l.strip()][:6], flush=True)
    s.close()
    os.killpg(app.pid, signal.SIGTERM)
    app.wait(5)
    time.sleep(1)


if __name__ == "__main__":
    shell = nested.Shell("/dev/null")
    try:
        trial(shell, "clicks", lambda s, b: None)

    finally:
        shell.close()
